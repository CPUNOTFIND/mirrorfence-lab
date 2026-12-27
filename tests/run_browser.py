"""Start an isolated actual local server for the optional Playwright UI test."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import os
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

from mirrorfence.server import Server


def main():
    with TemporaryDirectory(prefix="mirrorfence-browser-") as temp:
        server=Server(0)
        worker=Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            env={**os.environ,"MIRRORFENCE_URL":f"http://127.0.0.1:{server.server_port}",
                 "MIRRORFENCE_UI_OUTPUT":os.environ.get("MIRRORFENCE_UI_OUTPUT",temp)}
            return subprocess.run(["node","tests/browser-ui.cjs"],cwd=ROOT,env=env,
                                  timeout=150,check=False).returncode
        finally:
            server.shutdown()
            worker.join(timeout=5)
            server.server_close()


if __name__=="__main__":
    raise SystemExit(main())
