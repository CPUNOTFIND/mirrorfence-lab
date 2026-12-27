"""Loopback-only web app and unexposed one-time synthetic receiver."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import socket
from typing import Any

from .lab import Lab,LabError
from .store import receive
from .wire import MAX_BODY,ContractError

WEB=Path(__file__).resolve().parents[1]/"web"
ASSETS={"/":"index.html","/index.html":"index.html","/styles.css":"styles.css",
        "/app.js":"app.js","/icon.svg":"icon.svg","/favicon.ico":"icon.svg"}
CONTENT={".html":"text/html; charset=utf-8",".css":"text/css; charset=utf-8",
         ".js":"text/javascript; charset=utf-8",".svg":"image/svg+xml"}
CSP="default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; object-src 'none'; frame-ancestors 'none'; form-action 'none'"


def _unique(pairs):
    result={}
    for k,v in pairs:
        if k in result:
            raise ValueError("duplicate JSON key")
        result[k]=v
    return result


def _invalid(_):
    raise ValueError("invalid JSON number")


class Handler(BaseHTTPRequestHandler):
    protocol_version="HTTP/1.1"
    server_version="MirrorFenceLab"
    sys_version=""

    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def log_message(self,*_):
        # No request path, header, raw body or credential logging.
        pass

    def _safe_headers(self):
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Security-Policy",CSP)
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("X-Frame-Options","DENY")
        self.send_header("Permissions-Policy","camera=(), microphone=(), geolocation=()")

    def _bytes(self,status,body,mime):
        self.send_response(status)
        self._safe_headers()
        self.send_header("Content-Type",mime)
        self.send_header("Content-Length",str(len(body)))
        self.end_headers()
        if self.command!="HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError,ConnectionResetError,socket.timeout):
                self.close_connection=True

    def _json(self,status,body,close=False):
        if close:
            self.close_connection=True
        self._bytes(status,json.dumps(body,ensure_ascii=False,separators=(",",":")).encode("utf-8"),
                    "application/json; charset=utf-8")

    def send_error(self,code,message=None,explain=None):
        # Never render caller-controlled HTTP metadata in an error response.
        self._json(code,{"error":"Unsupported or invalid HTTP request."},close=True)

    def handle_expect_100(self):
        # Do not issue a preliminary continue before the loopback/auth guards.
        self._json(417,{"error":"Expect / 100-continue is not supported."},close=True)
        return False

    def _one(self,name):
        values=self.headers.get_all(name,[])
        if len(values)>1:
            raise LabError(400,"Duplicate request header.")
        return values[0] if values else None

    def _guard(self):
        if self.client_address[0]!="127.0.0.1":
            raise LabError(403,"Loopback only.")
        host=self._one("Host")
        port=self.server.server_port
        allowed={f"127.0.0.1:{port}",f"localhost:{port}"}
        if host not in allowed:
            raise LabError(403,"Loopback Host required.")
        origin=self._one("Origin")
        if origin is not None and origin!="http://"+host:
            raise LabError(403,"Same-origin requests only.")
        self._one("Content-Length")
        if self.headers.get("Transfer-Encoding") is not None:
            raise LabError(400,"Transfer encoding is not supported.")

    def _read(self,limit):
        raw_len=self._one("Content-Length")
        if raw_len is None or not raw_len.isascii() or not raw_len.isdecimal() or len(raw_len)>8:
            raise LabError(411,"Explicit bounded Content-Length required.")
        length=int(raw_len)
        if not 0<length<=limit:
            raise LabError(413,"Synthetic request exceeds the limit.")
        try:
            body=self.rfile.read(length)
        except (OSError,socket.timeout):
            raise LabError(400,"Incomplete synthetic request.") from None
        if len(body)!=length:
            raise LabError(400,"Incomplete synthetic request.")
        return body

    def _control(self):
        if self._one("X-MirrorFence-Lab")!="synthetic":
            raise LabError(403,"Explicit synthetic lab control header required.")
        if (self._one("Content-Type") or "").split(";")[0].strip().lower()!="application/json":
            raise LabError(415,"JSON control request required.")
        try:
            data=json.loads(self._read(4096).decode("utf-8"),object_pairs_hook=_unique,parse_constant=_invalid)
        except (UnicodeError,ValueError,RecursionError):
            raise LabError(400,"Invalid JSON control request.") from None
        if not isinstance(data,dict):
            raise LabError(400,"JSON object required.")
        return data

    def _error(self,e):
        body={"error":e.message} if isinstance(e,LabError) else {"error":"Local experiment could not be completed. Inspect current state."}
        status=e.status if isinstance(e,LabError) else 503
        if isinstance(e,LabError) and e.state is not None:
            body["state"]=e.state
        self._json(status,body,close=True)

    def do_GET(self):
        try:
            self._guard()
            if self._one("Content-Length") not in (None,"0"):
                raise LabError(400,"GET bodies are not supported.")
            if self.path in ASSETS:
                f=WEB/ASSETS[self.path]
                if not f.is_file():
                    raise LabError(404,"Resource not found.")
                self._bytes(200,f.read_bytes(),CONTENT[f.suffix])
            elif self.path=="/api/catalog":
                self._json(200,self.server.lab.catalog())
            elif self.path=="/api/state":
                self._json(200,self.server.lab.state())
            elif self.path=="/api/report":
                self._json(200,self.server.lab.report())
            else:
                raise LabError(404,"Resource not found.")
        except LabError as e:
            self._error(e)
        except Exception as e:
            self._error(e)

    def do_POST(self):
        try:
            self._guard()
            # Internal-only one-time ticket. Browser controls cannot submit
            # arbitrary captured payloads, keys or remote destinations.
            if self.path=="/_lab/delivery":
                ticket=self.server.lab.take_ticket(self._one("X-MirrorFence-Ticket"))
                if ticket is None:
                    raise LabError(403,"Internal synthetic delivery only.")
                if (self._one("Content-Type") or "").split(";")[0].strip().lower()!="application/json":
                    raise LabError(415,"Synthetic JSON body required.")
                body=self._read(MAX_BODY)
                # Reject duplicate provider metadata/header values instead of
                # using whichever value a server/parser happens to prefer.
                headers={}
                for name in self.headers.keys():
                    value=self._one(name)
                    headers[name.lower()]=value
                result=receive(ticket.store,self.server.lab.ring,ticket.step,headers,body,
                               ticket.attempt_key,ticket.mode)
                if result["http_status"] is None:
                    # Actual TCP-level missing acknowledgement after SQLite
                    # commits and the receipt is recorded; do not send an
                    # HTTP status line or response body.
                    self.close_connection=True
                    try:
                        self.connection.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                    return
                self._json(result["http_status"],result)
                return
            routes={"/api/load":self.server.lab.load,"/api/step":self.server.lab.step,
                    "/api/run":self.server.lab.run_remaining,"/api/explore":self.server.lab.explore}
            if self.path not in routes:
                raise LabError(404,"Resource not found.")
            result=routes[self.path](self._control())
            self._json(200,result)
        except LabError as e:
            self._error(e)
        except Exception as e:
            self._error(e)


class Server(ThreadingHTTPServer):
    daemon_threads=True
    allow_reuse_address=False

    def __init__(self,port=8765):
        # No configurable bind host, proxy, or arbitrary destination URL.
        if type(port) is not int or not 0<=port<=65535:
            raise ValueError("Invalid loopback port.")
        self.lab=Lab()
        try:
            super().__init__(("127.0.0.1",port),Handler)
        except BaseException:
            self.lab.close()
            raise
        self.lab.port=self.server_port

    def server_close(self):
        try:
            super().server_close()
        finally:
            self.lab.close()
