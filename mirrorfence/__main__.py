"""Run the local lab or a reproducible CLI scenario."""
from argparse import ArgumentParser
import json
import sys
from threading import Thread

from .scenarios import DEFAULT,SCENARIOS
from .server import Server
from .lab import LabError


def main(argv=None):
    p=ArgumentParser(prog="mirrorfence",description="Synthetic local commerce webhook consistency lab.")
    sub=p.add_subparsers(dest="command",required=True)
    serve=sub.add_parser("serve",help="open the loopback browser workbench")
    serve.add_argument("--port",type=int,default=8765)
    sub.add_parser("list",help="list fictional scenarios")
    demo=sub.add_parser("demo",help="execute a scenario through real loopback HTTP")
    demo.add_argument("scenario",choices=list(SCENARIOS),nargs="?",default=DEFAULT)
    demo.add_argument("--json",action="store_true")
    explore=sub.add_parser("explore",help="run all bounded schedules through real SQLite")
    explore.add_argument("scenario",choices=[s.id for s in SCENARIOS.values() if s.explorable])
    explore.add_argument("--json",action="store_true")
    check=sub.add_parser("check",help="run all scenarios over loopback and both bounded schedule explorations")
    check.add_argument("--json",action="store_true")
    args=p.parse_args(argv)
    if args.command=="list":
        for s in SCENARIOS.values():
            print(f"{s.id:20} {s.title}")
        return 0
    try:
        server=Server(args.port if args.command=="serve" else 0)
    except (OSError,ValueError):
        print("Could not start the isolated loopback lab.",file=sys.stderr)
        return 2
    if args.command=="serve":
        print(f"MirrorFence Lab: http://127.0.0.1:{server.server_port}",flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
        return 0
    worker=Thread(target=server.serve_forever,daemon=True)
    worker.start()
    try:
        if args.command=="explore":
            result=server.lab.explore({"scenario_id":args.scenario})
            if args.json:
                print(json.dumps(result,indent=2,ensure_ascii=False))
            else:
                print(f"{args.scenario}: {result['passed']}/{result['schedules']} schedules matched the projection/claim/review oracle")
            return 1 if result["failed"] else 0
        if args.command=="check":
            cases=[]
            for scenario in SCENARIOS.values():
                curr=server.lab.state()
                curr=server.lab.load({"run_id":curr["run_id"],"expected_revision":curr["revision"],"scenario_id":scenario.id})
                result=server.lab.run_remaining({"run_id":curr["run_id"],"expected_revision":curr["revision"]})
                ok=not any(i["status"]=="fail" for i in result["invariants"]) and result["complete"]
                cases.append({"scenario_id":scenario.id,"passed":ok,"stats":result["stats"],
                              "outcomes":[a["outcome"] for a in result["timeline"]],
                              "invariants":result["invariants"]})
            explorations=[]
            for scenario in SCENARIOS.values():
                if scenario.explorable:
                    exp=server.lab.explore({"scenario_id":scenario.id})
                    explorations.append({k:exp[k] for k in ("scenario_id","schedules","passed","failed")})
            passed=all(c["passed"] for c in cases) and not any(e["failed"] for e in explorations)
            summary={"schema":"mirrorfence.check.v1","synthetic_only":True,"passed":passed,
                     "cases":cases,"explorations":explorations}
            if args.json:
                print(json.dumps(summary,ensure_ascii=False,indent=2))
            else:
                for c in cases:
                    print(f"{'PASS' if c['passed'] else 'FAIL'}  {c['scenario_id']:20} {c['stats']['attempts']} attempts")
                for e in explorations:
                    print(f"{e['scenario_id']}: {e['passed']}/{e['schedules']} schedules matched")
                print(f"{sum(c['passed'] for c in cases)}/{len(cases)} scenarios passed")
            return 0 if passed else 1
        st=server.lab.state()
        st=server.lab.load({"run_id":st["run_id"],"expected_revision":st["revision"],"scenario_id":args.scenario})
        st=server.lab.run_remaining({"run_id":st["run_id"],"expected_revision":st["revision"]})
        if args.json:
            print(json.dumps(server.lab.report(),indent=2,ensure_ascii=False))
        else:
            print(f"MirrorFence Lab · {args.scenario}")
            for r in st["timeline"]:
                status="NO ACK" if r["http_status"] is None else str(r["http_status"])
                print(f"  {r['ordinal']:2}. {status:6} {r['outcome']:20} claims={r['claims_after']}")
            print(f"  Final mirror: {st['stats']['mirrors']} record(s); {st['stats']['claims']} durable claims; {st['stats']['reviews']} review item(s)")
            for i in st["invariants"]:
                print(f"  {i['status'].upper():7} {i['label']}")
        return int(any(i["status"]=="fail" for i in st["invariants"]))
    except LabError:
        print("The local experiment did not complete. No automatic retry.",file=sys.stderr)
        return 2
    finally:
        server.shutdown()
        worker.join(timeout=5)
        server.server_close()


if __name__=="__main__":
    raise SystemExit(main())
