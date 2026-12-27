"""awnix-console HTTP(S) server: routes, auth enforcement, static bundle.

Routes (contract `appliance-web-api`):
  GET  /api/health                         open
  POST /api/login {code}                   sets the session cookie
  POST /api/logout
  GET  /api/session                        {mode, authenticated, profile, brand, variant}
  setup mode only:
  GET  /api/setup/steps | /api/setup/state
  POST /api/setup/steps/{id} {value} | /api/setup/finish      -> awnix_setup.api
  console mode only:
  GET  /api/appliance/{overview|license|updates|components|endpoints|surfaces|setup|
                       mesh|renewal|offline-update}
  POST /api/appliance/actions/{verb}       -> actions.ACTIONS
  GET  /guide.json                         /usr/share/doc/awnix/guide.json
  GET  /*                                  /usr/share/awnix-console (CSP default-src 'self')

Auth: a session cookie from /api/login, or -- from a loopback peer only -- an
`Authorization: Bearer <console token>` (the awkit-backend proxy). Every POST also needs
`X-Awnix-Console: 1` and, when the browser sends an Origin, a same-origin one; a POST
authenticated by cookie must carry an Origin.
"""
from __future__ import annotations

import base64
import binascii
import http.server
import importlib
import json
import math
import os
import re
import socket
import ssl
import subprocess
import sys
import threading
import time
from http import HTTPStatus
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import unquote, urlsplit

from . import BOOTC_DIR, VERSION, Settings, auth, read_release, resolve_bind, usertheme
from . import actions as act
from . import tls as tlsmod

MAX_BODY = 64 * 1024
MAX_UPLOAD_BODY = 14 * 1024 * 1024
MAX_VOICE_REF_BYTES = 10 * 1024 * 1024
TZ_RE = re.compile(r"^[A-Za-z0-9_+.-]+(?:/[A-Za-z0-9_+.-]+){0,2}$")
VOICE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:_.-]{0,95}$")
VOICE_REF_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}\.(wav|mp3)$", re.I)
POSTURE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
MODEL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$", re.I)
DISPLAY_MONITOR_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
DISPLAY_MODE_RE = re.compile(r"^(?:preferred|\d{3,5}x\d{3,5}(?:@\d+(?:\.\d+)?)?)$")
DEFAULT_VOICES = [
    {"id": "local:aither", "engine": "local", "label": "Local Aither (Piper / ONNX, offline)"},
    {"id": "chatterbox:aither", "engine": "chatterbox", "label": "Aither (Chatterbox-Turbo)"},
    {"id": "chatterbox:atlas", "engine": "chatterbox", "label": "Atlas (Chatterbox-Turbo)"},
    {"id": "chatterbox:demiurge", "engine": "chatterbox", "label": "Demiurge (Chatterbox-Turbo)"},
    {"id": "chatterbox:lyra", "engine": "chatterbox", "label": "Lyra (Chatterbox-Turbo)"},
    {"id": "chatterbox:iris", "engine": "chatterbox", "label": "Iris (Chatterbox-Turbo)"},
    {"id": "chatterbox:saga", "engine": "chatterbox", "label": "Saga (Chatterbox-Turbo)"},
    {"id": "chatterbox:vera", "engine": "chatterbox", "label": "Vera (Chatterbox-Turbo)"},
    {"id": "chatterbox:hera", "engine": "chatterbox", "label": "Hera (Chatterbox-Turbo)"},
]
DEFAULT_POSTURES = ["dual-spirit", "fleet-multi", "heavy-moe", "creator", "quiet"]
# A peer gets this long to finish the TLS handshake, and each request this long per
# socket read/write. Both run on the connection's own thread, never the accept loop.
HANDSHAKE_TIMEOUT = 10.0
REQUEST_TIMEOUT = 30.0
# Concurrent connections: overall, and per client key (IPv4 address / IPv6 /64).
# Loopback (the awkit-backend proxy, the doctor) is held only to the overall cap.
MAX_CONNECTIONS = 64
MAX_CONNECTIONS_PER_CLIENT = 8
SECTIONS = ("overview", "license", "updates", "components", "endpoints", "surfaces",
            "setup", "mesh", "renewal", "offline-update")
# The literal routes the wave-2 planes add (read by check_awnix_mesh AMS008 and the tests):
MESH_ROUTE = "/api/appliance/mesh"
CSP = ("default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; "
       "frame-ancestors 'none'; form-action 'self'")
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".mjs": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".json": "application/json", ".svg": "image/svg+xml", ".png": "image/png",
         ".ico": "image/x-icon", ".woff2": "font/woff2", ".woff": "font/woff",
         ".txt": "text/plain; charset=utf-8", ".map": "application/json",
         ".webp": "image/webp"}

STUB_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>awnix console</title></head>
<body style="font-family:sans-serif;max-width:40em;margin:2em auto;padding:0 16px">
<h1>awnix console</h1><p>The web console is not included in this build.
Administer this machine with the <code>awnix</code> command
(<code>awnix help</code>). The JSON API at <code>/api/</code> is available.</p>
</body></html>"""


# --------------------------------------------------------------------------- helpers

def load_surfaces(settings: Settings) -> Optional[Dict[str, Any]]:
    """awnix-surfaces.yaml is a JSON document with full-line `#` comments (valid YAML,
    readable by the stdlib on the box). Installed path first, repo copy as dev fallback."""
    for p in (settings.surfaces_file, str(BOOTC_DIR / "awnix-surfaces.yaml")):
        try:
            with open(p, encoding="utf-8") as fh:
                text = fh.read()
        except OSError:
            continue
        body = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))
        try:
            data = json.loads(body)
        except ValueError:
            return None
        return data if isinstance(data, dict) else None
    return None


def _read_json(path: str) -> Optional[Dict[str, Any]]:
    try:
        with open(path, encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) else None


def _safe_host(host_header: str) -> str:
    h = (host_header or "").strip()
    if h.startswith("["):
        h = h[: h.find("]") + 1] if "]" in h else ""
    else:
        h = h.split(":", 1)[0]
    ok = all(c.isalnum() or c in "-.[]:" for c in h)
    return h if (h and ok and len(h) <= 253) else "localhost"


def primary_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("192.0.2.1", 9))  # TEST-NET-1: selects a route, sends nothing
            return s.getsockname()[0]
        finally:
            s.close()
    except OSError:
        return "127.0.0.1"


def console_url(settings: Settings) -> str:
    bind = resolve_bind(settings)
    host = "127.0.0.1" if bind.startswith("127.") or bind == "::1" else primary_ip()
    scheme = "https" if settings.tls else "http"
    return f"{scheme}://{host}:{settings.port}/"


class SetupApi:
    """Lazy import of awnix_setup.api (installer-setup gap). Import failure -> 501."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._mod: Any = None
        self._err: Optional[str] = None
        self._lock = threading.Lock()

    def get(self) -> Tuple[Any, Optional[str]]:
        with self._lock:
            if self._mod is not None or self._err is not None:
                return self._mod, self._err
            for p in (self.settings.setup_api_path, str(BOOTC_DIR)):
                if os.path.isdir(os.path.join(p, "awnix_setup")) and p not in sys.path:
                    sys.path.insert(0, p)
            try:
                self._mod = importlib.import_module("awnix_setup.api")
            except Exception as exc:  # noqa: BLE001 -- any import failure is a 501
                self._err = f"awnix_setup.api unavailable: {type(exc).__name__}: {exc}"
            return self._mod, self._err


# --------------------------------------------------------------------------- server

class ConsoleServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr: Tuple[str, int], settings: Settings, *,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.settings = settings
        self.clock = clock
        self.sessions = auth.Sessions(clock=clock)
        self.guards = {
            # The setup code is never rotated by failures: see auth.py.
            "setup": auth.CodeGuard(settings.setup_code, clock=clock, on_rotate=self._rotated,
                                    rotate=False),
            "console": auth.CodeGuard(settings.console_token, clock=clock,
                                      on_rotate=self._rotated),
        }
        # Set by build_server when TLS is on. The handshake is done per connection in
        # finish_request (the handler thread), so one silent client cannot stall accept.
        self.ssl_ctx: Optional[ssl.SSLContext] = None
        self._conn_lock = threading.Lock()
        self._conns: Dict[str, int] = {}
        self._conn_total = 0
        self._code_lock = threading.Lock()
        self.login_rate = auth.RateLimiter(10, 60.0, clock=clock)
        self.setup_api = SetupApi(settings)
        self.release = read_release(settings)
        self.scheme = "https" if settings.tls else "http"
        super().__init__(addr, Handler)

    def handle_error(self, request: Any, client_address: Any) -> None:
        exc = sys.exc_info()[1]
        if isinstance(exc, (ssl.SSLError, ConnectionError, TimeoutError)):
            return  # a client that hung up or failed the handshake is not our error
        sys.stderr.write(f"awnix-console: error serving {client_address[0]}: {exc!r}\n")

    # -- connection admission + per-connection TLS --------------------------------

    def process_request(self, request: Any, client_address: Any) -> None:
        key = auth.client_key(client_address[0])
        with self._conn_lock:
            per = self._conns.get(key, 0)
            if self._conn_total >= MAX_CONNECTIONS or (
                    key != "loopback" and per >= MAX_CONNECTIONS_PER_CLIENT):
                admitted = False
            else:
                admitted = True
                self._conns[key] = per + 1
                self._conn_total += 1
        if not admitted:
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._release(key)
            raise

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)  # type: ignore[misc]
        finally:
            self._release(auth.client_key(client_address[0]))

    def _release(self, key: str) -> None:
        with self._conn_lock:
            n = self._conns.get(key, 0) - 1
            if n > 0:
                self._conns[key] = n
            else:
                self._conns.pop(key, None)
            self._conn_total = max(0, self._conn_total - 1)

    def finish_request(self, request: Any, client_address: Any) -> None:
        if self.ssl_ctx is None:
            request.settimeout(REQUEST_TIMEOUT)
            self.RequestHandlerClass(request, client_address, self)
            return
        request.settimeout(HANDSHAKE_TIMEOUT)
        try:
            tls_sock = self.ssl_ctx.wrap_socket(request, server_side=True)
        except (ssl.SSLError, OSError):
            return  # silent, slow or non-TLS client: drop it, on this thread only
        try:
            tls_sock.settimeout(REQUEST_TIMEOUT)
            self.RequestHandlerClass(tls_sock, client_address, self)
        finally:
            # shutdown(SHUT_WR) before close, as socketserver does for the plain socket:
            # a bare close() with an unread request body left on the socket (an early
            # 401/403) sends RST, and the client loses the response it has not read.
            self.shutdown_request(tls_sock)

    # -- login codes --------------------------------------------------------------

    def ensure_mode_code(self, mode: str) -> None:
        """The mode is re-derived on every request, so it can flip under a running
        server (setup-rerun removes setup.json; finishing setup writes it). Make sure
        the code for the CURRENT mode exists, and refresh the banner when one is minted,
        instead of only at service start."""
        path = self.settings.code_path(mode)
        if auth.read_secret(path):
            return
        with self._code_lock:
            if auth.read_secret(path) or os.path.exists(path):
                return  # minted meanwhile, or present but unreadable: never clobber it
            try:
                auth.ensure_code(path)
            except OSError as exc:
                sys.stderr.write(f"awnix-console: cannot mint the {mode} code: {exc}\n")
                return
        try:
            self._rotated(path)
        except (OSError, subprocess.SubprocessError) as exc:
            sys.stderr.write(f"awnix-console: could not refresh the console banner: {exc}\n")

    def _rotated(self, path: str) -> None:
        # The banner shows the setup code; refresh it after a rotation.
        helper = self.settings.issue_helper
        if os.path.isfile(helper) and os.access(helper, os.X_OK):
            subprocess.run([helper], timeout=10, check=False, capture_output=True,
                           env=act.child_env(self.settings.child_env))


class Handler(http.server.BaseHTTPRequestHandler):
    server: ConsoleServer
    server_version = "awnix-console/" + VERSION
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = REQUEST_TIMEOUT  # StreamRequestHandler applies it to the socket

    # -- plumbing -----------------------------------------------------------------

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 -- stdlib name
        if os.environ.get("AWNIX_CONSOLE_QUIET"):
            return
        sys.stderr.write("awnix-console: %s %s\n" % (self.client_address[0], format % args))

    def _headers(self, status: int, ctype: str, length: int,
                 extra: Optional[Dict[str, str]] = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        # One request per connection: an early refusal leaves an unread body on the
        # socket, and a low-traffic admin console gains nothing from keep-alive.
        self.send_header("Connection", "close")
        self.close_connection = True
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()

    def _json(self, status: int, body: Any, extra: Optional[Dict[str, str]] = None) -> None:
        data = json.dumps(body, sort_keys=True).encode("utf-8")
        hdrs = {"Cache-Control": "no-store"}
        hdrs.update(extra or {})
        self._headers(status, "application/json", len(data), hdrs)
        if self.command != "HEAD":
            self.wfile.write(data)

    def _err(self, status: int, detail: str, state: str = "error",
             extra: Optional[Dict[str, str]] = None, **more: Any) -> None:
        body = {"state": state, "detail": detail}
        body.update(more)
        self._json(status, body, extra)

    def _body(self, max_bytes: int = MAX_BODY) -> Optional[Dict[str, Any]]:
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if n < 0 or n > max_bytes:
            self._err(413, "request body too large")
            return None
        raw = self.rfile.read(n) if n else b""
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self._err(400, "body is not JSON")
            return None
        if not isinstance(data, dict):
            self._err(400, "body must be a JSON object")
            return None
        return data

    def _cookie(self) -> Optional[str]:
        raw = self.headers.get("Cookie") or ""
        for part in raw.split(";"):
            k, _, v = part.strip().partition("=")
            if k == auth.COOKIE_NAME and v:
                return v
        return None

    def _bearer_ok(self) -> bool:
        h = self.headers.get("Authorization") or ""
        if not h.startswith("Bearer ") or not auth.is_loopback(self.client_address[0]):
            return False
        tok = auth.read_secret(self.server.settings.console_token)
        return bool(tok) and auth.same(h[len("Bearer "):].strip(), tok)

    def _authed(self, mode: str) -> Tuple[bool, str]:
        if self._bearer_ok():
            return True, "bearer"
        if self.server.sessions.valid(self._cookie(), mode):
            return True, "cookie"
        return False, ""

    def _mutation_ok(self, how: str) -> bool:
        """X-Awnix-Console: 1 always; a same-origin Origin whenever one is sent, and
        always for cookie-authenticated (browser) requests."""
        if self.headers.get("X-Awnix-Console") != "1":
            self._err(403, "missing X-Awnix-Console header")
            return False
        origin = self.headers.get("Origin")
        if origin is None:
            if how == "cookie":
                self._err(403, "cross-origin check failed: no Origin")
                return False
            return True
        expected = f"{self.server.scheme}://{self.headers.get('Host', '')}"
        if origin != expected:
            self._err(403, "cross-origin request refused")
            return False
        return True

    # -- verbs --------------------------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802 -- stdlib name
        self._route("GET")

    def do_HEAD(self) -> None:  # noqa: N802
        self._route("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._route("POST")

    def _not_allowed(self) -> None:
        self._err(405, "method not allowed")

    do_PUT = do_DELETE = do_PATCH = _not_allowed  # noqa: N815

    def _route(self, method: str) -> None:
        path = urlsplit(self.path).path
        try:
            if path.startswith("/api/"):
                self._api(method, path)
            elif method != "GET":
                self._not_allowed()
            elif path == "/guide.json":
                self._file(self.server.settings.guide_json, missing_404=True)
            elif path == usertheme.ROUTE and self.server.settings.user_theme:
                self._user_theme()
            else:
                self._static(path)
        except BrokenPipeError:
            return  # the client went away mid-answer; there is nobody left to tell
        except Exception as exc:  # noqa: BLE001 -- never leak a traceback to a client
            sys.stderr.write(f"awnix-console: internal error on {path}: {exc!r}\n")
            try:
                self._err(500, "internal error")
            except OSError as exc2:
                sys.stderr.write(f"awnix-console: could not send the 500 for {path}: {exc2!r}\n")

    # -- API ----------------------------------------------------------------------

    def _api(self, method: str, path: str) -> None:
        s = self.server.settings
        mode = s.mode()
        self.server.ensure_mode_code(mode)
        if path == "/api/health" and method == "GET":
            self._json(200, {"ok": True, "mode": mode, "version": VERSION})
            return
        if path == "/api/session" and method == "GET":
            ok, _ = self._authed(mode)
            self._json(200, {"mode": mode, "authenticated": ok, "profile": s.profile,
                             "brand": s.brand,
                             "variant": self.server.release.get("AWNIX_VARIANT", "awnix"),
                             "version": VERSION})
            return
        if path == "/api/login" and method == "POST":
            self._login(mode)
            return
        if path == "/api/logout" and method == "POST":
            if self.headers.get("X-Awnix-Console") != "1":
                self._err(403, "missing X-Awnix-Console header")
                return
            self.server.sessions.revoke(self._cookie())
            self._json(200, {"authenticated": False}, {"Set-Cookie": self._set_cookie("", 0)})
            return

        ok, how = self._authed(mode)
        if not ok:
            self._err(401, "sign in with the console code", state="refused")
            return
        if method == "POST" and not self._mutation_ok(how):
            return

        if path.startswith("/api/setup/"):
            self._setup(method, path[len("/api/setup/"):], mode)
            return
        if path.startswith("/api/desktop/"):
            self._desktop(method, path[len("/api/desktop/"):])
            return
        if path.startswith("/api/appliance/"):
            if mode != "console":
                self._err(409, "the appliance is in setup mode; finish setup first",
                          state="refused")
                return
            rest = path[len("/api/appliance/"):]
            if method == "POST" and rest.startswith("actions/"):
                verb = rest[len("actions/"):]
                body = self._body()
                if body is None:
                    return
                extra_env = s.child_env
                user_ids = None
                if verb.startswith("desktop-") and verb != "desktop-timezone":
                    peer = self._resolve_desktop_user()
                    if peer is None:
                        return
                    uid, gid, home, use_setpriv = peer
                    extra_env = self._desktop_env(uid, home, s.child_env)
                    if use_setpriv:
                        user_ids = (uid, gid)
                status, env = act.run_action(
                    verb, body, dirs=s.tool_dirs(),
                    lock_path=s.components_lock,
                    extra_env=extra_env,
                    user_ids=user_ids,
                )
                self._json(status, env)
                return
            if method == "GET" and rest in SECTIONS:
                self._section(rest)
                return
            self._err(404, "no such appliance route")
            return
        self._err(404, "no such API route")

    def _set_cookie(self, value: str, max_age: int) -> str:
        return (f"{auth.COOKIE_NAME}={value}; Path=/; HttpOnly; Secure; SameSite=Strict; "
                f"Max-Age={max_age}")

    def _login(self, mode: str) -> None:
        if self.headers.get("X-Awnix-Console") != "1":
            self._err(403, "missing X-Awnix-Console header")
            return
        origin = self.headers.get("Origin")
        own = f"{self.server.scheme}://{self.headers.get('Host', '')}"
        if origin is not None and origin != own:
            self._err(403, "cross-origin request refused")
            return
        client = auth.client_key(self.client_address[0])
        if not self.server.login_rate.hit(client):
            self._err(429, "too many attempts; slow down", extra={"Retry-After": "60"})
            return
        body = self._body()
        if body is None:
            return
        code = body.get("code")
        if not isinstance(code, str):
            self._err(400, "'code' is required")
            return
        verdict, retry = self.server.guards[mode].check(code, client)
        if verdict == "locked":
            self._err(423, "too many wrong codes; login is locked", state="locked",
                      extra={"Retry-After": str(retry)}, retry_after=retry)
            return
        if verdict == "unavailable":
            self._err(503, "no login code has been issued yet", state="unavailable")
            return
        if verdict != "ok":
            self._err(401, "wrong code", state="refused")
            return
        tok = self.server.sessions.create(mode)
        self._json(200, {"authenticated": True, "mode": mode},
                   {"Set-Cookie": self._set_cookie(tok, auth.SESSION_TTL)})

    def _setup(self, method: str, rest: str, mode: str) -> None:
        if mode != "setup":
            self._err(409, "setup is complete; rerun it from the Setup tab",
                      state="refused")
            return
        api, err = self.server.setup_api.get()
        if api is None:
            self._err(501, err or "setup API unavailable", state="unavailable",
                      available=False)
            return
        try:
            if method == "GET" and rest == "steps":
                self._json(200, api.steps())
            elif method == "GET" and rest == "state":
                self._json(200, api.state())
            elif method == "POST" and rest == "finish":
                if self._body() is None:
                    return
                self._json(200, api.finish())
            elif method == "POST" and rest.startswith("steps/"):
                sid = rest[len("steps/"):]
                if not act.ID_RE.match(sid):
                    self._err(422, "invalid step id")
                    return
                body = self._body()
                if body is None:
                    return
                self._json(200, api.apply(sid, body.get("value")))
            else:
                self._err(404, "no such setup route")
        except (ValueError, KeyError) as exc:
            # awnix_setup.api errors carry the status they mean (404 unknown step, 409
            # conflict); a bare ValueError/KeyError from anywhere else stays 422.
            code = getattr(exc, "status", 422)
            self._err(code if isinstance(code, int) and 400 <= code < 600 else 422,
                      str(exc))
        except PermissionError as exc:
            # SetupCompleteError (.status 410) says setup already ran; others are 403.
            code = getattr(exc, "status", 403)
            self._err(code if isinstance(code, int) and 400 <= code < 600 else 403,
                      str(exc), state="refused")

    def _section(self, name: str) -> None:
        s = self.server.settings
        if name == "surfaces":
            self._surfaces()
            return
        if name == "overview":
            self._json(200, act.envelope("overview", 200, "ok", exit_code=0,
                                         result=self._overview())[1])
            return
        status, env = act.run_read(name, dirs=s.tool_dirs(), extra_env=s.child_env)
        self._json(status, env)

    def _overview(self) -> Dict[str, Any]:
        s = self.server.settings
        rel = self.server.release
        lic = _read_json(s.license_status)
        upd = _read_json(s.update_status)
        days_left: Optional[int] = None
        if lic and isinstance(lic.get("exp"), (int, float)) and lic["exp"] > 0:
            days_left = int((lic["exp"] - time.time()) // 86400)
        try:
            with open("/proc/uptime", encoding="ascii") as fh:
                uptime: Optional[int] = int(float(fh.read().split()[0]))
        except (OSError, ValueError, IndexError):
            uptime = None
        return {
            "hostname": socket.gethostname(),
            "variant": rel.get("AWNIX_VARIANT", "awnix"),
            "image_repo": rel.get("AWNIX_IMAGE_REPO", ""),
            "profile": s.profile,
            "brand": s.brand,
            "uptime_s": uptime,
            "console": {"url": console_url(s), "fingerprint": tlsmod.read_fp(s.tls_dir)},
            "license": ({"state": lic.get("state", "unlicensed"), "sku": lic.get("sku"),
                         "tier": lic.get("tier"), "exp": lic.get("exp"),
                         "days_left": days_left,
                         "registry": (lic.get("registry") or {}).get("state")}
                        if lic else {"state": "unavailable"}),
            "updates": ({"state": upd.get("state"), "channel": upd.get("channel"),
                         "booted_digest": upd.get("booted_digest"),
                         "available_digest": upd.get("available_digest"),
                         "checked_at": upd.get("checked_at")}
                        if upd else {"state": "unavailable"}),
        }

    def _surfaces(self) -> None:
        s = self.server.settings
        data = load_surfaces(s)
        variant = self.server.release.get("AWNIX_VARIANT", "awnix")
        if not data:
            self._json(503, act.envelope("surfaces", 503, "unavailable",
                                         detail="surfaces manifest unreadable")[1])
            return
        row = (data.get("variants") or {}).get(variant)
        if not isinstance(row, dict):
            self._json(503, act.envelope("surfaces", 503, "unavailable",
                                         detail=f"no surfaces row for variant {variant}")[1])
            return
        catalog = data.get("surface_catalog") or {}
        host = _safe_host(self.headers.get("Host", ""))
        out = []
        for sid, ent in (row.get("surfaces") or {}).items():
            if not isinstance(ent, dict) or ent.get("delivery") == "absent":
                continue
            meta = catalog.get(sid) or {}
            item = {"id": sid, "label": meta.get("label", sid),
                    "delivery": ent.get("delivery"),
                    "licence": ent.get("licence") or meta.get("licence"),
                    "description": meta.get("description", "")}
            url = ent.get("url") or (meta.get("url") if ent.get("delivery") == "link" else None)
            if url:
                item["url"] = url.replace("<host>", host)
            cmd = ent.get("command") or meta.get("command")
            if cmd:
                item["command"] = cmd
            out.append(item)
        console = dict(row.get("console") or {})
        self._json(200, act.envelope("surfaces", 200, "ok", exit_code=0,
                                     result={"variant": variant, "console": console,
                                             "surfaces": out})[1])

    # -- desktop settings (loopback + peer_uid scoped) ----------------------------

    def _resolve_desktop_user(self) -> Optional[Tuple[int, int, Path, bool]]:
        if not auth.is_loopback(self.client_address[0]):
            self._err(403, "desktop settings are loopback-only", state="refused")
            return None
        s = self.server.settings
        if s.desktop_home:
            return os.geteuid(), os.getegid(), Path(s.desktop_home), False
        if os.geteuid() == 0:
            uid = usertheme.peer_uid(self.client_address[1], self.server.server_address[1])
            if uid is None or uid <= 0:
                self._err(403, "desktop settings require a non-root loopback desktop session",
                          state="refused")
                return None
            try:
                import pwd  # noqa: PLC0415
                pw = pwd.getpwuid(uid)
            except (ImportError, KeyError):
                self._err(403, f"unknown desktop user uid {uid}", state="refused")
                return None
            return uid, pw.pw_gid, Path(pw.pw_dir), True
        return os.geteuid(), os.getegid(), Path(os.environ.get("HOME", str(Path.home()))), False

    @staticmethod
    def _desktop_env(uid: int, home: Path, extra_env: Optional[Dict[str, str]]) -> Dict[str, str]:
        env = act.child_env(extra_env)
        env["HOME"] = str(home)
        env["XDG_CONFIG_HOME"] = str(home / ".config")
        env["XDG_DATA_HOME"] = str(home / ".local" / "share")
        explicit_rt = (extra_env or {}).get("XDG_RUNTIME_DIR", "").strip()
        runtime = Path(explicit_rt) if explicit_rt else Path(f"/run/user/{uid}")
        if runtime.is_dir():
            env["XDG_RUNTIME_DIR"] = str(runtime)
            if (runtime / "bus").exists():
                env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={runtime / 'bus'}"
            try:
                wlist = sorted(
                    (p for p in runtime.glob("wayland-*") if not p.name.endswith(".lock")),
                    key=lambda p: p.stat().st_mtime,
                    reverse=True,
                )
                if wlist:
                    env["WAYLAND_DISPLAY"] = wlist[0].name
            except OSError:
                pass
            hypr_dir = runtime / "hypr"
            if hypr_dir.is_dir() and not env.get("HYPRLAND_INSTANCE_SIGNATURE"):
                try:
                    hlist = sorted(
                        (p for p in hypr_dir.iterdir() if p.is_dir() and (p / ".socket.sock").exists()),
                        key=lambda p: (p / ".socket.sock").stat().st_mtime,
                        reverse=True,
                    )
                    if not hlist:
                        hlist = sorted(
                            (p for p in hypr_dir.iterdir() if p.is_dir()),
                            key=lambda p: p.stat().st_mtime,
                            reverse=True,
                        )
                    if hlist:
                        env["HYPRLAND_INSTANCE_SIGNATURE"] = hlist[0].name
                except OSError:
                    pass
        return env

    def _run_desktop_cli(
        self,
        argv: List[str],
        *,
        uid: int,
        gid: int,
        home: Path,
        use_setpriv: bool,
        timeout: int = 15,
    ) -> Tuple[Optional[int], str, str]:
        s = self.server.settings
        dirs = list(s.tool_dirs())
        for d in ("/usr/libexec/awnix", "/usr/bin"):
            if d not in dirs:
                dirs.append(d)
        prefix = act.resolve_tool(argv[0], dirs)
        if prefix is None:
            return None, "", f"{argv[0]} is not installed"
        cmd = prefix + argv[1:]
        if use_setpriv:
            sp = act.resolve_tool("setpriv", ["/usr/bin", "/bin"])
            if sp is None:
                return None, "", "setpriv is not available"
            cmd = sp + [f"--reuid={uid}", f"--regid={gid}", "--clear-groups"] + cmd
        env = self._desktop_env(uid, home, s.child_env)
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                env=env,
                stdin=subprocess.DEVNULL,
                shell=False,
                check=False,
            )
            return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
        except (OSError, subprocess.TimeoutExpired) as exc:
            return 1, "", str(exc)

    def _run_root_cli(self, argv: List[str], timeout: int = 15) -> Tuple[Optional[int], str, str]:
        s = self.server.settings
        dirs = list(s.tool_dirs())
        for d in ("/usr/libexec/awnix", "/usr/bin"):
            if d not in dirs:
                dirs.append(d)
        prefix = act.resolve_tool(argv[0], dirs)
        if prefix is None:
            return None, "", f"{argv[0]} is not installed"
        try:
            proc = subprocess.run(
                prefix + argv[1:],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                env=act.child_env(s.child_env),
                stdin=subprocess.DEVNULL,
                shell=False,
                check=False,
            )
            return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
        except (OSError, subprocess.TimeoutExpired) as exc:
            return 1, "", str(exc)

    @staticmethod
    def _read_voice_cfg(home: Path) -> Dict[str, Any]:
        default: Dict[str, Any] = {
            "engine": "local",
            "voice": "local:aither",
            "speed": 1.0,
            "exaggeration": 0.5,
            "reference_clip": "",
        }
        for cfg_path in (
            home / ".config" / "awnix" / "voice.json",
            home / ".config" / "aither" / "voice.json",
        ):
            data = _read_json(str(cfg_path))
            if not data:
                continue
            for k in ("engine", "voice"):
                if isinstance(data.get(k), str):
                    default[k] = data[k]
            if "ref_clip" in data and isinstance(data["ref_clip"], str):
                default["reference_clip"] = Path(data["ref_clip"]).name if data["ref_clip"] else ""
            elif isinstance(data.get("reference_clip"), str):
                default["reference_clip"] = Path(data["reference_clip"]).name if data["reference_clip"] else ""
            for k, lo, hi in (("speed", 0.5, 2.0), ("exaggeration", 0.0, 1.0)):
                v = data.get(k)
                if isinstance(v, (int, float)) and not isinstance(v, bool) and lo <= float(v) <= hi:
                    default[k] = round(float(v), 2)
            break
        return default

    @staticmethod
    def _write_user_file(
        path: Path,
        data: bytes,
        uid: int,
        gid: int,
        mode: int,
        *,
        home: Optional[Path] = None,
    ) -> None:
        missing: List[Path] = []
        cur = path.parent
        stop = home.resolve() if home is not None else None
        while not cur.exists():
            if stop is not None and cur.resolve() == stop:
                missing.append(cur)
                break
            missing.append(cur)
            if cur.parent == cur:
                break
            cur = cur.parent
        path.parent.mkdir(parents=True, exist_ok=True)
        if os.geteuid() == 0 and uid > 0:
            for anc in reversed(missing):
                if anc.is_dir():
                    try:
                        if anc.stat().st_uid == 0:
                            os.chown(anc, uid, gid)
                    except OSError:
                        pass
            if home is not None:
                anc = path.parent
                while anc != home and home in anc.parents:
                    if anc.is_dir():
                        try:
                            if anc.stat().st_uid == 0:
                                os.chown(anc, uid, gid)
                        except OSError:
                            pass
                    anc = anc.parent
        tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}")
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(str(tmp), flags, mode)
        try:
            os.write(fd, data)
            if os.geteuid() == 0 and uid > 0:
                os.fchown(fd, uid, gid)
        finally:
            os.close(fd)
        os.replace(str(tmp), str(path))

    @staticmethod
    def _voice_ref_dirs(home: Path) -> Tuple[Path, Path]:
        primary = home / ".local" / "share" / "awnix" / "voice" / "ref_clips"
        legacy = home / ".local" / "share" / "awnix" / "voice" / "refs"
        return primary, legacy

    @classmethod
    def _list_voice_refs(cls, home: Path) -> List[str]:
        found: set[str] = set()
        for d in cls._voice_ref_dirs(home):
            if not d.is_dir():
                continue
            for p in d.iterdir():
                if p.is_file() and VOICE_REF_NAME_RE.match(p.name):
                    found.add(p.name)
        return sorted(found)

    @classmethod
    def _resolve_voice_ref(cls, home: Path, name: str) -> Optional[Path]:
        if not name or not VOICE_REF_NAME_RE.match(name):
            return None
        for d in cls._voice_ref_dirs(home):
            cand = d / name
            if cand.is_file():
                return cand
        return None

    def _merge_write_voice_cfg(
        self, home: Path, updates: Dict[str, Any], uid: int, gid: int
    ) -> None:
        awnix_path = home / ".config" / "awnix" / "voice.json"
        aither_path = home / ".config" / "aither" / "voice.json"
        seed = _read_json(str(awnix_path)) or _read_json(str(aither_path)) or {}
        for target in (awnix_path, aither_path):
            existing = _read_json(str(target))
            merged: Dict[str, Any] = dict(seed) if not existing else dict(existing)
            merged.setdefault("schema", 1)
            merged.update(updates)
            raw = (json.dumps(merged, indent=2, sort_keys=True) + "\n").encode("utf-8")
            self._write_user_file(target, raw, uid, gid, 0o600, home=home)

    @staticmethod
    def _valid_audio_magic(raw: bytes, ext: str = "") -> bool:
        if len(raw) < 2 or len(raw) > MAX_VOICE_REF_BYTES:
            return False
        ext_l = ext.lower()
        if ext_l == ".wav":
            return len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WAVE"
        if ext_l == ".mp3":
            return raw[:3] == b"ID3" or (raw[0] == 0xFF and (raw[1] & 0xE0) == 0xE0)
        if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WAVE":
            return True
        if raw[:3] == b"ID3" or (raw[0] == 0xFF and (raw[1] & 0xE0) == 0xE0):
            return True
        return False

    @staticmethod
    def _posture_nodes_from_devices(ddata: Dict[str, Any]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        seen: set[str] = set()

        def add_node(node: Dict[str, Any]) -> None:
            base = str(node.get("name") or "node").strip() or "node"
            name = base
            idx = 2
            while name in seen:
                name = f"{base} #{idx}"
                idx += 1
            seen.add(name)
            node["name"] = name
            out.append(node)

        for g in ddata.get("gpus") or []:
            if not isinstance(g, dict):
                continue
            gname = str(g.get("name") or g.get("kind") or "local-gpu").strip()
            vram = g.get("vram_mb")
            gpu_desc = (
                f"{gname} ({vram} MiB)"
                if isinstance(vram, int) and not isinstance(vram, bool) and vram > 0
                else gname
            )
            bus_id = str(g.get("bus_id") or "").strip()
            node_name = gname if not bus_id else f"{gname} [{bus_id}]"
            add_node({"name": node_name, "host": "127.0.0.1", "gpu": gpu_desc, "status": "local"})

        for ep in ddata.get("endpoints") or []:
            if not isinstance(ep, dict) or not ep.get("online"):
                continue
            host = str(ep.get("host") or "").strip()
            port = ep.get("port")
            role = str(ep.get("role") or "").strip()
            host_str = f"{host}:{port}" if host and port else host
            models = [str(m) for m in (ep.get("models") or []) if m]
            status = "online (protected)" if ep.get("protected") else "online"
            entry: Dict[str, Any] = {
                "name": role or host_str or "endpoint",
                "status": status,
            }
            if host_str:
                entry["host"] = host_str
            if models:
                entry["gpu"] = ", ".join(models[:2])
            add_node(entry)

        for mp in ddata.get("mesh_peers") or []:
            if not isinstance(mp, dict):
                continue
            mp_name = str(
                mp.get("name") or mp.get("hostname") or mp.get("id")
                or mp.get("ip") or mp.get("host") or "mesh-peer"
            ).strip()
            mp_host = str(mp.get("ip") or mp.get("host") or mp.get("address") or "").strip()
            mp_gpu = str(mp.get("gpu") or "").strip()
            mp_status = str(mp.get("status") or ("online" if mp.get("online", True) else "offline")).strip()
            entry = {"name": mp_name, "status": mp_status}
            if mp_host:
                entry["host"] = mp_host
            if mp_gpu:
                entry["gpu"] = mp_gpu
            add_node(entry)

        return out

    def _desktop_snapshot(self, uid: int, gid: int, home: Path, use_setpriv: bool) -> Dict[str, Any]:
        # 1. Timezone (root)
        tz_cur = "UTC"
        tz_opts: List[str] = ["UTC", "America/Los_Angeles", "America/New_York", "Europe/London"]
        rc, out, _ = self._run_root_cli(["awnix-timezone", "get"])
        if rc == 0 and out:
            try:
                tz_cur = str(json.loads(out).get("timezone") or tz_cur)
            except ValueError:
                pass
        rc, out, _ = self._run_root_cli(["awnix-timezone", "list"])
        if rc == 0 and out:
            try:
                lst = json.loads(out).get("timezones")
                if isinstance(lst, list) and lst:
                    tz_opts = [str(x) for x in lst if isinstance(x, str)]
            except ValueError:
                pass

        # 2. Scroll (user)
        scroll_mode = "traditional"
        rc, out, _ = self._run_desktop_cli(
            ["awnix-scroll", "get", "--json"], uid=uid, gid=gid, home=home, use_setpriv=use_setpriv
        )
        if rc == 0 and out:
            try:
                scroll_mode = str(json.loads(out).get("mode") or scroll_mode)
            except ValueError:
                pass

        # 3. Voice (user config + ref_clips)
        voice_cfg = self._read_voice_cfg(home)
        refs = self._list_voice_refs(home)
        voices = list(DEFAULT_VOICES)
        seen_stems: set[str] = set()
        for clip in refs:
            stem = Path(clip).stem
            if stem not in seen_stems:
                seen_stems.add(stem)
                voices.append({
                    "id": f"custom:{stem}",
                    "engine": "custom",
                    "label": f"{stem} (Reference Clip)",
                })
        voice_cfg["available_voices"] = voices
        voice_cfg["reference_clips"] = refs

        # 4. Posture (user)
        posture_cur = "fleet-multi"
        postures = list(DEFAULT_POSTURES)
        nodes: List[Dict[str, Any]] = []
        rc, out, _ = self._run_desktop_cli(
            ["awnix-posture", "status", "--json"], uid=uid, gid=gid, home=home, use_setpriv=use_setpriv
        )
        if rc == 0 and out:
            try:
                pdata = json.loads(out)
                if isinstance(pdata, dict):
                    posture_cur = str(pdata.get("posture") or pdata.get("current") or posture_cur)
                    if isinstance(pdata.get("nodes"), list) and pdata["nodes"]:
                        nodes = pdata["nodes"]
                    if isinstance(pdata.get("postures"), list) and pdata["postures"]:
                        postures = [str(x) for x in pdata["postures"]]
            except ValueError:
                posture_cur = out.splitlines()[0].strip() or posture_cur
        else:
            rc2, out2, _ = self._run_desktop_cli(
                ["awnix-posture", "status"], uid=uid, gid=gid, home=home, use_setpriv=use_setpriv
            )
            if rc2 == 0 and out2:
                posture_cur = out2.splitlines()[0].strip() or posture_cur
        rc_dev, out_dev, _ = self._run_desktop_cli(
            ["awnix-posture", "devices"],
            uid=uid, gid=gid, home=home, use_setpriv=use_setpriv, timeout=5,
        )
        if rc_dev == 0 and out_dev:
            try:
                ddata = json.loads(out_dev)
                if isinstance(ddata, dict):
                    dev_nodes = self._posture_nodes_from_devices(ddata)
                    if dev_nodes or not nodes:
                        nodes = dev_nodes
            except ValueError:
                pass
        rc_ls, out_ls, _ = self._run_desktop_cli(
            ["awnix-posture", "list"], uid=uid, gid=gid, home=home, use_setpriv=use_setpriv
        )
        if rc_ls == 0 and out_ls:
            listed = [ln.strip() for ln in out_ls.splitlines() if ln.strip()]
            if listed:
                postures = listed

        # 5. Display & UI Scale (user)
        display_cfg: Dict[str, Any] = {
            "monitor": "eDP-1",
            "mode": "preferred",
            "scale": 1.0,
            "text_scale": 1.0,
            "monitors": [],
            "available_modes": [],
            "has_manual_override": False,
        }
        rc_dp, out_dp, _ = self._run_desktop_cli(
            ["awnix-display", "get", "--json"],
            uid=uid, gid=gid, home=home, use_setpriv=use_setpriv, timeout=5,
        )
        if rc_dp == 0 and out_dp:
            try:
                dp_data = json.loads(out_dp)
                if isinstance(dp_data, dict):
                    for key in ("monitor", "mode", "scale", "text_scale", "monitors",
                                "available_modes", "has_manual_override"):
                        if key in dp_data:
                            display_cfg[key] = dp_data[key]
            except ValueError as exc:
                display_cfg["parse_error"] = str(exc)

        # 6. Reduce Motion (Hyprland user override) & Calm Mode (user)
        reduce_motion = self._read_reduce_motion(home)
        calm_enabled = True
        rc_cm, out_cm, _ = self._run_desktop_cli(
            ["awnix-calm", "status", "--json"],
            uid=uid, gid=gid, home=home, use_setpriv=use_setpriv, timeout=5,
        )
        if rc_cm == 0 and out_cm:
            try:
                cm_data = json.loads(out_cm)
                if isinstance(cm_data, dict) and isinstance(cm_data.get("enabled"), bool):
                    calm_enabled = cm_data["enabled"]
            except ValueError as exc:
                sys.stderr.write(f"awnix-console: calm status parse warning: {exc}\n")

        return {
            "timezone": {"current": tz_cur, "options": tz_opts},
            "scroll": {"mode": scroll_mode, "natural_scroll": scroll_mode == "natural"},
            "voice": voice_cfg,
            "posture": {"current": posture_cur, "postures": postures, "nodes": nodes},
            "display": display_cfg,
            "motion": {"reduce_motion": reduce_motion},
            "calm": {"enabled": calm_enabled},
        }

    @staticmethod
    def _read_reduce_motion(home: Path) -> bool:
        uc = home / ".config" / "hypr" / "awnix-user.conf"
        if not uc.is_file():
            return False
        try:
            text = uc.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return False
        return "awnix-reduce-motion:on" in text

    def _write_reduce_motion(
        self, home: Path, reduce_motion: bool, uid: int, gid: int, use_setpriv: bool,
    ) -> None:
        uc = home / ".config" / "hypr" / "awnix-user.conf"
        existing = ""
        if uc.is_file():
            try:
                existing = uc.read_text(encoding="utf-8", errors="replace")
            except OSError:
                existing = ""
        cleaned = re.sub(
            r"\n?# awnix-motion-start.*?# awnix-motion-end\n?",
            "\n",
            existing,
            flags=re.S,
        ).rstrip()
        if reduce_motion:
            block = (
                "\n# awnix-motion-start\n"
                "# awnix-reduce-motion:on\n"
                "animations {\n"
                "    enabled = false\n"
                "}\n"
                "# awnix-motion-end\n"
            )
            new_text = (cleaned + "\n" + block).lstrip("\n")
        else:
            new_text = (cleaned + "\n") if cleaned else ""
        self._write_user_file(uc, new_text.encode("utf-8"), uid, gid, 0o644, home=home)
        self._run_desktop_cli(
            ["hyprctl", "keyword", "animations:enabled", "0" if reduce_motion else "1"],
            uid=uid, gid=gid, home=home, use_setpriv=use_setpriv, timeout=3,
        )

    @staticmethod
    def _sample_grouped_processes(limit: int = 12) -> List[Dict[str, Any]]:
        """On-demand /proc snapshot grouped by cgroup unit or comm, keyed by (pid, starttime)."""
        proc_root = Path("/proc")
        if not proc_root.is_dir():
            return []
        page_bytes = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096
        groups: Dict[str, Dict[str, Any]] = {}
        try:
            entries = list(proc_root.iterdir())
        except OSError:
            return []
        for entry in entries:
            if not entry.name.isdigit():
                continue
            pid = int(entry.name)
            try:
                stat_text = (entry / "stat").read_text(encoding="utf-8", errors="replace")
                statm_parts = (entry / "statm").read_text(
                    encoding="utf-8", errors="replace"
                ).split()
            except OSError:
                continue
            lp = stat_text.find("(")
            rp = stat_text.rfind(")")
            if lp < 0 or rp <= lp or len(statm_parts) < 2:
                continue
            comm = stat_text[lp + 1 : rp]
            fields = stat_text[rp + 2 :].split()
            if len(fields) < 20:
                continue
            try:
                starttime = int(fields[19])
                rss_bytes = int(statm_parts[1]) * page_bytes
            except ValueError:
                continue
            group_key = comm
            try:
                cg = (entry / "cgroup").read_text(encoding="utf-8", errors="replace")
                m = re.search(r"/([A-Za-z0-9_.@:-]+\.(?:service|scope))\b", cg)
                if m:
                    unit = m.group(1)
                    if not unit.startswith(("init.scope", "session-", "user@")):
                        group_key = unit
            except OSError:
                group_key = comm
            row = groups.get(group_key)
            if row is None:
                groups[group_key] = {
                    "id": group_key,
                    "name": comm if group_key == comm else group_key,
                    "process_count": 1,
                    "rss_bytes": rss_bytes,
                    "sample_identities": [f"{pid}:{starttime}"],
                }
            else:
                row["process_count"] += 1
                row["rss_bytes"] += rss_bytes
                if len(row["sample_identities"]) < 4:
                    row["sample_identities"].append(f"{pid}:{starttime}")
        ranked = sorted(groups.values(), key=lambda g: g["rss_bytes"], reverse=True)[:limit]
        for r in ranked:
            r["rss_mb"] = round(r["rss_bytes"] / (1024 * 1024), 1)
        return ranked

    def _desktop_system_care(
        self, uid: int, gid: int, home: Path, use_setpriv: bool
    ) -> Dict[str, Any]:
        """On-demand System Care aggregate (zero background polling when tab is closed)."""
        # 1. Honest 3-state OS Security Posture
        security: Dict[str, Any] = {
            "findings": [],
            "counts": {"enabled": 0, "disabled": 0, "unknown": 0},
        }
        sec_bin = shutil.which("awnix-security") or "/usr/bin/awnix-security"
        if Path(sec_bin).is_file():
            try:
                sp = subprocess.run(
                    [sec_bin, "status", "--json"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=12,
                    stdin=subprocess.DEVNULL,
                )
                if sp.returncode == 0 and sp.stdout.strip():
                    parsed = json.loads(sp.stdout)
                    if isinstance(parsed, dict):
                        security = parsed
            except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
                sys.stderr.write(f"awnix-console: security audit warning: {exc}\n")

        # 2. Calm Mode & live memory pressure
        calm: Dict[str, Any] = {
            "enabled": False, "daemon_running": False,
            "calmed_count": 0, "calmed": [], "memory": {},
        }
        rc_c, out_c, _ = self._run_desktop_cli(
            ["awnix-calm", "status", "--json"],
            uid=uid, gid=gid, home=home, use_setpriv=use_setpriv, timeout=5,
        )
        if rc_c == 0 and out_c:
            try:
                parsed_c = json.loads(out_c)
                if isinstance(parsed_c, dict):
                    calm = parsed_c
            except ValueError as exc:
                sys.stderr.write(f"awnix-console: calm status warning: {exc}\n")

        # 3. Grouped process consumers (sampled only during this GET)
        processes = self._sample_grouped_processes(limit=12)

        # 4. App orphans via awnix-apps (fail-soft if absent)
        orphans: Optional[Dict[str, Any]] = None
        apps_candidates = [home / ".local" / "bin" / "awnix-apps", Path("/usr/bin/awnix-apps")]
        apps_bin = next((str(p) for p in apps_candidates if p.is_file()), None)
        if apps_bin:
            rc_o, out_o, _ = self._run_desktop_cli(
                [apps_bin, "orphans", "--json"],
                uid=uid, gid=gid, home=home, use_setpriv=use_setpriv, timeout=10,
            )
            if rc_o == 0 and out_o:
                try:
                    parsed_o = json.loads(out_o)
                    if isinstance(parsed_o, dict):
                        orphans = parsed_o
                except ValueError as exc:
                    sys.stderr.write(f"awnix-console: orphans status warning: {exc}\n")

        # 5. Host hygiene policy & last receipt (read-only)
        hygiene: Dict[str, Any] = {"settings": None, "last_sweep": None}
        for key, fname in (("settings", "hygiene.json"), ("last_sweep", "hygiene-last.json")):
            fp = home / ".aither" / fname
            if fp.is_file():
                try:
                    hygiene[key] = json.loads(fp.read_text(encoding="utf-8"))
                except (OSError, ValueError) as exc:
                    sys.stderr.write(f"awnix-console: hygiene read warning ({fname}): {exc}\n")

        # 6. User startup items (enabled user systemd units + XDG autostart entries)
        startup: List[Dict[str, str]] = []
        rc_su, out_su, _ = self._run_desktop_cli(
            [
                "systemctl", "--user", "list-unit-files",
                "--state=enabled", "--no-legend", "--no-pager",
            ],
            uid=uid, gid=gid, home=home, use_setpriv=use_setpriv, timeout=5,
        )
        if rc_su == 0 and out_su:
            for ln in out_su.splitlines()[:30]:
                parts = ln.split()
                if parts:
                    st_val = parts[1] if len(parts) > 1 else "enabled"
                    startup.append({
                        "name": parts[0], "source": "systemd-user", "state": st_val,
                    })
        autostart_dir = home / ".config" / "autostart"
        if autostart_dir.is_dir():
            for df in sorted(autostart_dir.glob("*.desktop"))[:20]:
                startup.append({"name": df.name, "source": "xdg-autostart", "state": "enabled"})

        return {
            "checked_at": time.time(),
            "security": security,
            "calm": calm,
            "processes": processes,
            "orphans": orphans,
            "hygiene": hygiene,
            "startup": startup,
        }

    @staticmethod
    def _load_model_selector() -> Tuple[Any, Optional[Dict[str, Any]], Optional[str]]:
        import importlib.util

        sel_path = None
        for cand in (BOOTC_DIR / "awnix-model-select.py", Path("/usr/local/sbin/awnix-model-select.py")):
            if cand.is_file():
                sel_path = cand
                break
        if sel_path is None:
            return None, None, "awnix-model-select.py not found"
        cat_path = None
        for cand in (BOOTC_DIR / "awnix-models.yaml", Path("/usr/local/share/awnix/models.yaml")):
            if cand.is_file():
                cat_path = cand
                break
        if cat_path is None:
            return None, None, "awnix-models.yaml not found"
        try:
            spec = importlib.util.spec_from_file_location("awnix_model_select_console", sel_path)
            if spec is None or spec.loader is None:
                return None, None, "cannot load awnix-model-select.py"
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            cfg = mod._load(cat_path)
            return mod, cfg, None
        except Exception as exc:  # noqa: BLE001
            return None, None, f"model selector error: {exc}"

    def _desktop_models_snapshot(self, home: Path) -> Tuple[int, Dict[str, Any]]:
        sel, cfg, err = self._load_model_selector()
        if sel is None or cfg is None:
            return 501, {"state": "unavailable", "detail": err or "model selector unavailable"}
        models_dir = home / ".local" / "share" / "awnix" / "models"
        state_file = home / ".local" / "state" / "awnix" / "active-model.json"
        active = _read_json(str(state_file)) or {}
        installed_files: Dict[str, int] = {}
        if models_dir.is_dir():
            try:
                for p in models_dir.iterdir():
                    if p.is_file() and not p.is_symlink() and not p.name.endswith((".part", ".tmp")):
                        installed_files[p.name] = p.stat().st_size
            except OSError:
                pass
        hw = sel.detect_hardware(models_dir=models_dir)
        matrix = sel.fit_matrix(cfg, hw)
        active_id = str(active.get("id") or "")
        for row in matrix.get("models") or []:
            fname = str(row.get("file") or "")
            row["installed"] = fname in installed_files
            row["installed_bytes"] = installed_files.get(fname, 0)
            row["active"] = bool(active_id and row.get("id") == active_id)
        return 200, {
            "hardware": matrix.get("hardware") or hw,
            "recommended": matrix.get("recommended"),
            "presets": matrix.get("presets") or {},
            "models": matrix.get("models") or [],
            "attachments": sorted((cfg.get("attachments") or {}).keys()),
            "active": active or None,
            "models_dir": str(models_dir),
            "installed_files": sorted(installed_files.keys()),
        }

    def _desktop_models_post(
        self,
        body: Dict[str, Any],
        uid: int,
        gid: int,
        home: Path,
        use_setpriv: bool,
    ) -> Tuple[int, Dict[str, Any]]:
        sel, cfg, err = self._load_model_selector()
        if sel is None or cfg is None:
            return 501, {"state": "unavailable", "detail": err or "model selector unavailable"}
        action = str(body.get("action") or "").strip()
        model_id = str(body.get("id") or "").strip()
        models = cfg.get("models") or {}
        if not model_id or not MODEL_ID_RE.match(model_id) or model_id not in models:
            return 422, {"state": "error", "detail": f"unknown model id: {model_id or '(empty)'}"}
        m = models[model_id]
        models_dir = home / ".local" / "share" / "awnix" / "models"
        state_file = home / ".local" / "state" / "awnix" / "active-model.json"

        if action == "plan":
            try:
                plan = sel.cartridge_plan(cfg, model_id)
            except Exception as exc:  # noqa: BLE001
                return 409, {"state": "error", "detail": str(exc)}
            return 200, {"ok": True, "action": "plan", "plan": plan}

        if action == "activate":
            fname = str(m.get("file") or "")
            target = models_dir / fname
            if not fname or not target.is_file():
                return 409, {
                    "state": "error",
                    "detail": f"model file not installed ({fname}); download it before activating",
                }
            atts = cfg.get("attachments") or {}
            def _att_installed(key: str) -> str:
                aid = m.get(key)
                if not aid or aid not in atts:
                    return ""
                af = str((atts[aid] or {}).get("file") or "")
                cand = models_dir / af
                return str(cand) if (af and cand.is_file()) else ""
            payload = {
                "schema": 1,
                "id": model_id,
                "runtime": str(m.get("runtime") or "awzeal-bonsai"),
                "file": str(target),
                "ple_file": _att_installed("ple_attachment"),
                "mmproj": _att_installed("vision_attachment"),
                "drafter_file": _att_installed("drafter_attachment"),
                "updated_at": int(time.time()),
            }
            raw_state = (json.dumps(payload, indent=2) + "\n").encode("utf-8")
            self._write_user_file(state_file, raw_state, uid, gid, 0o644, home=home)
            self._write_user_file(
                home / ".config" / "awnix" / "model",
                (model_id + "\n").encode("utf-8"),
                uid,
                gid,
                0o644,
                home=home,
            )
            cur_link = models_dir / "current.gguf"
            try:
                if cur_link.is_symlink() or cur_link.exists():
                    cur_link.unlink()
                cur_link.symlink_to(target)
            except OSError:
                pass
            rc, _, _ = self._run_desktop_cli(
                ["systemctl", "--user", "restart", "awnix-model.service"],
                uid=uid, gid=gid, home=home, use_setpriv=use_setpriv, timeout=20,
            )
            return 200, {
                "ok": True,
                "action": "activate",
                "active": payload,
                "service_restarted": rc == 0,
            }

        if action == "remove":
            active = _read_json(str(state_file)) or {}
            if str(active.get("id") or "") == model_id:
                return 409, {"state": "error", "detail": "cannot remove the currently active model"}
            fname = str(m.get("file") or "")
            if not fname or "/" in fname or "\\" in fname or ".." in fname:
                return 422, {"state": "error", "detail": "invalid model filename"}
            target = models_dir / fname
            removed = False
            if target.is_file() and not target.is_symlink():
                try:
                    if target.resolve().parent == models_dir.resolve():
                        target.unlink()
                        removed = True
                except OSError as exc:
                    return 409, {"state": "error", "detail": f"failed to remove model: {exc}"}
            return 200, {"ok": True, "action": "remove", "id": model_id, "removed": removed}

        return 422, {"state": "error", "detail": "action must be plan, activate, or remove"}

    def _desktop(self, method: str, rest: str) -> None:
        peer = self._resolve_desktop_user()
        if peer is None:
            return
        uid, gid, home, use_setpriv = peer

        if method == "GET" and rest == "settings":
            snap = self._desktop_snapshot(uid, gid, home, use_setpriv)
            self._json(200, snap)
            return

        if method == "GET" and rest == "models":
            code, payload = self._desktop_models_snapshot(home)
            self._json(code, payload)
            return

        if method == "POST" and rest == "models":
            body = self._body()
            if body is None:
                return
            code, payload = self._desktop_models_post(body, uid, gid, home, use_setpriv)
            self._json(code, payload)
            return

        if method == "GET" and rest == "system-care":
            care = self._desktop_system_care(uid, gid, home, use_setpriv)
            self._json(200, care)
            return

        if method == "POST" and rest == "voice-ref":
            body = self._body(max_bytes=MAX_UPLOAD_BODY)
            if body is None:
                return
            fname = str(body.get("filename") or "").strip()
            b64 = body.get("data_b64")
            if not VOICE_REF_NAME_RE.match(fname) or "/" in fname or "\\" in fname or ".." in fname:
                self._err(422, "filename must match <name>.(wav|mp3)")
                return
            if not isinstance(b64, str) or not b64.strip():
                self._err(422, "data_b64 is required")
                return
            try:
                raw = base64.b64decode(b64.strip(), validate=True)
            except (binascii.Error, ValueError):
                self._err(422, "invalid base64 audio payload")
                return
            if len(raw) > MAX_VOICE_REF_BYTES:
                self._err(413, "reference clip exceeds 10 MiB")
                return
            if not self._valid_audio_magic(raw, Path(fname).suffix):
                self._err(422, "uploaded file is not a valid WAV/MP3 audio clip")
                return
            dest = home / ".local" / "share" / "awnix" / "voice" / "ref_clips" / fname
            self._write_user_file(dest, raw, uid, gid, 0o600, home=home)
            self._merge_write_voice_cfg(
                home,
                {"reference_clip": fname, "ref_clip": str(dest)},
                uid,
                gid,
            )
            self._json(200, {
                "ok": True,
                "filename": fname,
                "reference_clips": self._list_voice_refs(home),
            })
            return

        if method == "POST" and rest == "settings":
            body = self._body()
            if body is None:
                return
            section = str(body.get("section") or "").strip()
            if section == "timezone":
                tz = str(body.get("timezone") or "").strip()
                if not tz or ".." in tz or not TZ_RE.match(tz):
                    self._err(422, "invalid timezone")
                    return
                rc, out, err = self._run_root_cli(["awnix-timezone", "set", tz])
                if rc is None:
                    self._err(501, err or "awnix-timezone is not installed", state="unavailable")
                    return
                if rc != 0:
                    self._err(422 if rc == 2 else 409, err or out or "timezone update failed")
                    return
                self._json(200, {"ok": True, "section": "timezone", "timezone": tz})
                return

            if section == "scroll":
                mode_val = str(body.get("mode") or "").strip()
                if mode_val not in ("traditional", "natural"):
                    self._err(422, "scroll mode must be traditional or natural")
                    return
                rc, out, err = self._run_desktop_cli(
                    ["awnix-scroll", "set", mode_val, "--json"],
                    uid=uid, gid=gid, home=home, use_setpriv=use_setpriv,
                )
                if rc is None:
                    self._err(501, err or "awnix-scroll is not installed", state="unavailable")
                    return
                if rc != 0:
                    self._err(409, err or out or "scroll update failed")
                    return
                self._json(200, {"ok": True, "section": "scroll", "mode": mode_val,
                                 "natural_scroll": mode_val == "natural"})
                return

            if section == "voice":
                engine = str(body.get("engine") or "local").strip()
                voice = str(body.get("voice") or "local:aither").strip()
                ref = str(body.get("reference_clip") or "").strip()
                raw_speed = body.get("speed", 1.0)
                raw_exag = body.get("exaggeration", 0.5)
                if isinstance(raw_speed, bool) or isinstance(raw_exag, bool):
                    self._err(422, "speed and exaggeration must be numbers")
                    return
                try:
                    speed = float(raw_speed)
                    exag = float(raw_exag)
                except (TypeError, ValueError):
                    self._err(422, "speed and exaggeration must be numbers")
                    return
                if not (math.isfinite(speed) and math.isfinite(exag)):
                    self._err(422, "speed and exaggeration must be finite numbers")
                    return
                if engine not in ("local", "chatterbox", "custom"):
                    self._err(422, "voice engine must be local, chatterbox, or custom")
                    return
                if not VOICE_ID_RE.match(voice):
                    self._err(422, "invalid voice identifier")
                    return
                if not (0.5 <= speed <= 2.0) or not (0.0 <= exag <= 1.0):
                    self._err(422, "speed must be 0.5..2.0 and exaggeration 0.0..1.0")
                    return
                ref_path_str = ""
                if ref:
                    resolved = self._resolve_voice_ref(home, ref)
                    if resolved is None:
                        self._err(422, "unknown reference clip")
                        return
                    ref_path_str = str(resolved)
                cfg = {
                    "engine": engine,
                    "voice": voice,
                    "speed": round(speed, 2),
                    "exaggeration": round(exag, 2),
                    "reference_clip": ref,
                }
                ctl_argv = [
                    "awnix-voice-ctl", "set", "--engine", engine, "--voice", voice,
                    "--speed", str(cfg["speed"]), "--exaggeration", str(cfg["exaggeration"]),
                    "--ref-clip", ref_path_str, "--user", "--json",
                ]
                rc, out, err = self._run_desktop_cli(
                    ctl_argv, uid=uid, gid=gid, home=home, use_setpriv=use_setpriv,
                )
                if rc is not None and rc != 0:
                    self._err(422 if rc == 1 else 409, err or out or "voice settings update failed")
                    return
                self._merge_write_voice_cfg(
                    home,
                    dict(cfg, ref_clip=ref_path_str),
                    uid,
                    gid,
                )
                self._json(200, {"ok": True, "section": "voice", "voice": cfg})
                return

            if section == "voice-test":
                text = str(body.get("text") or "Aither voice check ready.").strip()[:240]
                if not text:
                    self._err(422, "text cannot be empty")
                    return
                rc, out, err = self._run_desktop_cli(
                    ["awnix-voice", "say", text],
                    uid=uid, gid=gid, home=home, use_setpriv=use_setpriv, timeout=30,
                )
                if rc is None:
                    self._err(501, err or "awnix-voice is not installed", state="unavailable")
                    return
                if rc != 0:
                    self._err(409, err or out or "voice test failed")
                    return
                self._json(200, {"ok": True, "section": "voice-test", "text": text})
                return

            if section == "posture":
                posture = str(body.get("posture") or "").strip()
                if not POSTURE_RE.match(posture):
                    self._err(422, "invalid posture name")
                    return
                rc, out, err = self._run_desktop_cli(
                    ["awnix-posture", "apply", posture],
                    uid=uid, gid=gid, home=home, use_setpriv=use_setpriv, timeout=30,
                )
                if rc is None:
                    self._err(501, err or "awnix-posture is not installed", state="unavailable")
                    return
                if rc != 0:
                    self._err(409, err or out or "posture switch failed")
                    return
                self._json(200, {"ok": True, "section": "posture", "posture": posture})
                return

            if section == "display":
                mon = str(body.get("monitor") or "eDP-1").strip()
                mode = str(body.get("mode") or "preferred").strip()
                raw_scale = body.get("scale", 1.0)
                raw_tscale = body.get("text_scale", 1.0)
                if not mon or not DISPLAY_MONITOR_RE.match(mon):
                    self._err(422, "invalid display monitor name")
                    return
                if not mode or not DISPLAY_MODE_RE.match(mode):
                    self._err(422, "invalid display mode")
                    return
                if isinstance(raw_scale, bool) or isinstance(raw_tscale, bool):
                    self._err(422, "scale and text_scale must be numbers")
                    return
                try:
                    sc = float(raw_scale)
                    tsc = float(raw_tscale)
                except (TypeError, ValueError):
                    self._err(422, "scale and text_scale must be numbers")
                    return
                if not (math.isfinite(sc) and math.isfinite(tsc)):
                    self._err(422, "scale and text_scale must be finite numbers")
                    return
                if not (0.75 <= sc <= 3.0) or not (0.75 <= tsc <= 2.5):
                    self._err(422, "scale must be 0.75..3.0 and text_scale 0.75..2.5")
                    return
                argv = [
                    "awnix-display", "set", "--monitor", mon, "--mode", mode,
                    "--scale", str(round(sc, 2)), "--text-scale", str(round(tsc, 2)),
                    "--json",
                ]
                rc, out, err = self._run_desktop_cli(
                    argv, uid=uid, gid=gid, home=home, use_setpriv=use_setpriv, timeout=15,
                )
                if rc is None:
                    self._err(501, err or "awnix-display is not installed", state="unavailable")
                    return
                if rc != 0:
                    self._err(409, err or out or "display update failed")
                    return
                parsed_disp: Dict[str, Any] = {
                    "monitor": mon,
                    "mode": mode,
                    "scale": round(sc, 2),
                    "text_scale": round(tsc, 2),
                }
                if out:
                    try:
                        maybe = json.loads(out)
                        if isinstance(maybe, dict):
                            parsed_disp = maybe
                    except ValueError as exc:
                        parsed_disp["raw_warning"] = str(exc)
                self._json(200, {"ok": True, "section": "display", "display": parsed_disp})
                return

            if section == "motion":
                rm = body.get("reduce_motion")
                if not isinstance(rm, bool):
                    self._err(422, "reduce_motion must be a boolean")
                    return
                self._write_reduce_motion(home, rm, uid, gid, use_setpriv)
                self._json(200, {"ok": True, "section": "motion", "reduce_motion": rm})
                return

            if section == "calm":
                en = body.get("enabled")
                if not isinstance(en, bool):
                    self._err(422, "enabled must be a boolean")
                    return
                rc_c, out_c, err_c = self._run_desktop_cli(
                    ["awnix-calm", "enable" if en else "disable"],
                    uid=uid, gid=gid, home=home, use_setpriv=use_setpriv, timeout=10,
                )
                if rc_c is None:
                    self._err(501, err_c or "awnix-calm is not installed", state="unavailable")
                    return
                if rc_c != 0:
                    self._err(409, err_c or out_c or "calm mode update failed")
                    return
                self._json(200, {"ok": True, "section": "calm", "enabled": en})
                return

            self._err(422, "unknown desktop settings section")
            return

        self._err(404, "no such desktop route")

    # -- files --------------------------------------------------------------------

    def _file(self, path: str, *, missing_404: bool = False) -> None:
        try:
            with open(path, "rb") as fh:
                data = fh.read()
        except OSError:
            if missing_404:
                self._err(404, "not found")
                return
            raise
        ext = os.path.splitext(path)[1].lower()
        if self.server.settings.user_theme and os.path.basename(path) == "index.html":
            data = usertheme.inject(data)
        extra = {"Cache-Control": "no-cache" if ext == ".html" or ext == ".json"
                 else "public, max-age=3600"}
        self._headers(200, TYPES.get(ext, "application/octet-stream"), len(data), extra)
        if self.command != "HEAD":
            self.wfile.write(data)

    def _user_theme(self) -> None:
        """/awnix-theme.css: the connecting local user's theme tokens (usertheme.py).
        Open like the bundle's own CSS: colours only, and only the peer's own."""
        server_port = self.server.server_address[1]
        css = usertheme.css_for(self.client_address[0], self.client_address[1], server_port)
        data = css.encode("utf-8")
        self._headers(200, TYPES[".css"], len(data), {"Cache-Control": "no-cache"})
        if self.command != "HEAD":
            self.wfile.write(data)

    def _static(self, path: str) -> None:
        root = os.path.realpath(self.server.settings.static_dir)
        rel = unquote(path).lstrip("/")
        if "\x00" in rel or any(p == ".." for p in rel.replace("\\", "/").split("/")):
            self._err(404, "not found")
            return
        if not rel or rel.endswith("/"):
            rel += "index.html"
        full = os.path.realpath(os.path.join(root, rel))
        inside = full == root or full.startswith(root + os.sep)
        if inside and os.path.isfile(full):
            self._file(full)
            return
        index = os.path.join(root, "index.html")
        if "." not in os.path.basename(rel) or rel == "index.html":
            if os.path.isfile(index):
                self._file(index)
                return
            data = STUB_PAGE.encode("utf-8")
            self._headers(200, TYPES[".html"], len(data), {"Cache-Control": "no-cache"})
            if self.command != "HEAD":
                self.wfile.write(data)
            return
        self._err(404, "not found")


# --------------------------------------------------------------------------- startup

def prepare(settings: Settings) -> Dict[str, Any]:
    """Idempotent pre-start: codes, certificate, firewalld runtime port."""
    info: Dict[str, Any] = {"mode": settings.mode()}
    auth.ensure_code(settings.console_token)
    if info["mode"] == "setup":
        auth.ensure_code(settings.setup_code)
    if settings.tls:
        _, _, fp = tlsmod.ensure_cert(settings.tls_dir)
        info["fingerprint"] = fp
    bind = resolve_bind(settings)
    info["bind"] = bind
    if not (bind.startswith("127.") or bind == "::1"):
        fw = (
            subprocess.run(
                ["systemctl", "is-active", "--quiet", "firewalld"], check=False, capture_output=True
            )
            if _has("systemctl")
            else None
        )
        if fw is not None and fw.returncode == 0 and _has("firewall-cmd"):
            r = subprocess.run(["firewall-cmd", f"--add-port={settings.port}/tcp"],
                               check=False, capture_output=True, text=True,
                               encoding="utf-8", errors="replace")
            info["firewalld"] = "opened" if r.returncode == 0 else "failed"
        else:
            info["firewalld"] = "inactive"
    return info


def _has(exe: str) -> bool:
    from shutil import which
    return which(exe) is not None


def build_server(settings: Settings, *, bind: Optional[str] = None,
                 clock: Callable[[], float] = time.monotonic) -> ConsoleServer:
    host = bind if bind is not None else resolve_bind(settings)
    srv = ConsoleServer((host, settings.port), settings, clock=clock)
    if settings.tls:
        cert, key, _ = tlsmod.ensure_cert(settings.tls_dir)
        # NOT wrapped around the listening socket: SSLSocket.accept() would handshake
        # on the serve_forever thread with no timeout, and one client that connects
        # and never sends a ClientHello would freeze the console for everyone.
        srv.ssl_ctx = tlsmod.server_context(cert, key)
    return srv


def serve(settings: Settings) -> int:
    bind = resolve_bind(settings)
    if not settings.tls and not (bind.startswith("127.") or bind == "::1"):
        sys.stderr.write("awnix-console: refusing plain http on a non-loopback bind\n")
        return 2
    info = prepare(settings)
    srv = build_server(settings)
    sys.stderr.write(f"awnix-console {VERSION}: {info['mode']} mode on "
                     f"{srv.server_address[0]}:{srv.server_address[1]} "
                     f"({'https' if settings.tls else 'http'})\n")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        sys.stderr.write("awnix-console: interrupted, shutting down\n")
    finally:
        srv.server_close()
    return 0


__all__ = ["ConsoleServer", "Handler", "build_server", "prepare", "serve", "load_surfaces",
           "console_url", "HTTPStatus"]
