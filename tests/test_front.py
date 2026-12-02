"""The chart app's front (gui/front.py): the chart page here, every request of its pages funnelled
to the integrator's data API at its port (the user, 2026-11-01: "the app needs to funnel requests
through the fetcher to the databases"; 2026-11-03: "for the webserver / ports, i just integrator, and
charts"), the integrator linked and never started from here, the login the charts app inherits held
here as an object (2026-11-14: "don't start any of the applications in the background"; "the platform
and integrator inherit the login function, they are separate login instances, class vs object"). The
integrator stands in as a small server and the login class as a small App; no process starts."""
from __future__ import annotations

import json
import threading
import time
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from liminal_libs.apps import App
from liminal_charts.frame import ChartsApp
from liminal_charts.gui import front as front_mod, web
from liminal_charts.gui.front import Front, make_front_handler


class Upstream(BaseHTTPRequestHandler):
    """The integrator's data API, as far as the front needs one: it echoes what it got."""

    def log_message(self, *a):
        pass

    def _json(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Set-Cookie", "mc_profile=7; Path=/")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/api/stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for i in range(2):
                self.wfile.write(f"data: {i}\n\n".encode())
                self.wfile.flush()
                time.sleep(0.05)
            return
        self._json(200, {"path": self.path, "origin": self.headers.get("Origin"), "site": self.headers.get("Sec-Fetch-Site"),
                         "cookie": self.headers.get("Cookie"), "host": self.headers.get("Host"),
                         "profile": self.headers.get("X-Liminal-Profile")})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        data = self.rfile.read(n)
        self._json(202, {"got": json.loads(data or b"{}"), "write": self.headers.get("X-Liminal-Charts")})


class StandInLogin(App):
    """The login class as far as the front needs it: made with the charts app as its superclass, a session by its
    cookie, its page, a sign-in that sets its cookie."""

    NAME, ICON = "login", "lambda"

    def __init__(self, log=print, superclass=None):
        super().__init__(log)
        self.superclass, self.TITLE = superclass, f"Login: {superclass.TITLE}"

    def session(self, handler):
        return "a session" if "liminal_login_charts=tok" in (handler.headers.get("Cookie") or "") else None

    def api(self, handler, method, path, query, body):
        if method == "GET" and path == "/api/status":
            return 200, {"signedIn": self.session(handler) is not None, "path": path, "query": query,
                         "cookie": handler.headers.get("Cookie"), "for": self.superclass.NAME}
        if method == "POST" and path == "/api/sign-in":
            return 202, {"got": body, "write": handler.headers.get("X-Liminal-Charts")}, \
                [("Set-Cookie", "liminal_login_charts=tok; Path=/; HttpOnly")]
        return super().api(handler, method, path, query, body)


@pytest.fixture
def upstream():
    up = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    threading.Thread(target=up.serve_forever, daemon=True).start()
    yield up
    up.shutdown()
    up.server_close()


def _get(port, path, headers=None):
    conn = HTTPConnection("127.0.0.1", port)
    conn.request("GET", path, headers=headers or {})
    r = conn.getresponse()
    return r.status, r.read(), r


def _req(cookie: str):
    """A request as far as the front's sign-in check reads one: its cookies."""
    return SimpleNamespace(headers={"Cookie": cookie})


def _free_port() -> int:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    port = srv.server_address[1]
    srv.server_close()
    return port


def _serve(front):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_front_handler(front))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, srv.server_address[1]


def test_the_front_funnels_its_pages_requests_to_the_integrator(tmp_path, monkeypatch, upstream,
                                                                answered_after_its_body):
    monkeypatch.setenv("LIMINAL_FETCHER_PORT", str(upstream.server_address[1]))  # the integrator's port: answering
    monkeypatch.setenv("LIMINAL_LOGIN_URL", "none")  # no login on this page
    lines: list[str] = []
    front = Front(tmp_path / "liminal.db", log=lines.append)
    srv, port = _serve(front)
    try:
        assert not front.connected
        status, body, r = _get(port, "/api/echo?x=1", {"Cookie": "mc_profile=3", "Origin": f"http://127.0.0.1:{port}",
                                                         "Sec-Fetch-Site": "same-origin", "X-Liminal-Profile": "3"})
        j = json.loads(body)
        assert status == 200 and j["path"] == "/api/echo?x=1" and j["cookie"] == "mc_profile=3" and j["profile"] == "3"
        assert j["origin"] is None and j["site"] is None  # where it came from was checked here, not passed on
        # the login's session cookie stays here: the integrator never sees it
        j = json.loads(_get(port, "/api/echo", {"Cookie": "liminal_login_charts=tok; mc_profile=3"})[1])
        assert j["cookie"] == "mc_profile=3"
        assert json.loads(_get(port, "/api/echo", {"Cookie": "liminal_login_charts=tok"})[1])["cookie"] is None
        # nor a login's of its own (a login on its own, at another port of this machine: cookies ignore ports)
        assert json.loads(_get(port, "/api/echo", {"Cookie": "liminal_login=own; mc_profile=3"})[1])["cookie"] == "mc_profile=3"
        assert j["host"] == f"127.0.0.1:{upstream.server_address[1]}"
        assert r.getheader("Set-Cookie") == "mc_profile=7; Path=/"  # the integrator's cookie passed back
        assert front.connected and any("connected to the integrator" in m for m in lines)
        # another site's page is refused here, before the integrator sees it
        assert _get(port, "/api/echo", {"Origin": "http://evil.example"})[0] == 403
        assert _get(port, "/api/echo", {"Host": "evil.example"})[0] == 403
        # a write needs the app's own header, and goes through with its body
        conn = HTTPConnection("127.0.0.1", port)
        conn.request("POST", "/api/requests", body=json.dumps({"symbol": "AAPL"}),
                     headers={"Content-Type": "application/json", "X-Liminal-Charts": "1"})
        r = conn.getresponse()
        assert r.status == 202 and json.loads(r.read()) == {"got": {"symbol": "AAPL"}, "write": "1"}
        conn.request("POST", "/api/requests", body=b"{}", headers={"Content-Type": "application/json"})
        assert conn.getresponse().status == 403
        # ... and the front reads and drops its body before it refuses it (unread, the connection is reset on Windows
        # and the refusal never arrives: a ConnectionAbortedError where a 403 was sent). Sent in two parts, it is not
        # answered before all of it is there (no race in this: it fails every run where the body is left unread) ...
        assert answered_after_its_body(port, "/api/requests") == (True, 403)
        # ... and so no answer is lost, however many and however large (left unread, some are: most still arrive)
        pad = json.dumps({"pad": "x" * 600_000})
        for _ in range(40):
            c = HTTPConnection("127.0.0.1", port)
            c.request("POST", "/api/requests", body=pad, headers={"Content-Type": "application/json"})
            r = c.getresponse()
            assert (r.status, r.read()) == (403, b"missing request header")
            c.close()
        # the event stream comes through as it is sent
        status, body, r = _get(port, "/api/stream?since=1")
        assert status == 200 and body == b"data: 0\n\ndata: 1\n\n" and r.getheader("Content-Type").startswith("text/event-stream")
        # the pages: the login page without a profile, the chart page with one, nothing outside
        status, body, _ = _get(port, "/")
        assert status == 200 and b"<title>Liminal Charts" in body and b'id="rail"' not in body
        status, body, _ = _get(port, "/", {"Cookie": "mc_profile=1"})
        assert status == 200 and b'id="rail"' in body and b'data-mode="fetcher"' not in body
        assert _get(port, "/style.css")[0] == 200 and _get(port, "/../pyproject.toml")[0] == 404
        # no page at all (the port off): the page is told, nothing started
        monkeypatch.setenv("LIMINAL_FETCHER_PORT", "none")
        status, body, _ = _get(port, "/api/echo")
        assert status == 503 and b"the integrator is not running" in body and any("has no page" in m for m in lines)
        # no login on this page: no tray, its prefix is told, and the chart page opens on the profile alone
        assert json.loads(_get(port, "/api/trays")[1]) == {"trays": []}
        assert _get(port, "/login/api/status")[0] == 503 and front.signed_in(_req("mc_profile=1")) is None
        assert b'id="rail"' in _get(port, "/", {"Cookie": "mc_profile=1"})[1]
    finally:
        srv.shutdown()
        srv.server_close()


class Recording(Upstream):
    """The integrator's data API recording the headers of each request it was handed (names in lower case)."""

    seen: list[dict] = []

    def do_GET(self):
        Recording.seen.append({k.lower(): v for k, v in self.headers.items()})
        super().do_GET()

    def do_POST(self):
        Recording.seen.append({k.lower(): v for k, v in self.headers.items()})
        super().do_POST()


def test_the_front_keeps_a_logins_session_header_here(tmp_path, monkeypatch):
    """Item 14's review (A7): the login's session cookie stays at the front, but the same session sent as the header
    (X-Liminal-Session: a LoginClient program, the Desk's other clients) was handed on to the integrator as it came, a
    live session's token given to another process. It stays here too; what the integrator needs still goes: the
    profile, the write header, and a Trading Desk order's Idempotency-Key (A1)."""
    Recording.seen = []
    up = ThreadingHTTPServer(("127.0.0.1", 0), Recording)
    threading.Thread(target=up.serve_forever, daemon=True).start()
    monkeypatch.setenv("LIMINAL_FETCHER_PORT", str(up.server_address[1]))
    monkeypatch.setenv("LIMINAL_LOGIN_URL", "none")
    srv, port = _serve(Front(tmp_path / "liminal.db", log=lambda m: None))
    try:
        assert _get(port, "/api/echo", {"X-Liminal-Session": "a-live-token", "X-Liminal-Profile": "3"})[0] == 200
        conn = HTTPConnection("127.0.0.1", port)
        conn.request("POST", "/v1/orders", body=json.dumps({"account_id": "paper-01"}),
                     headers={"Content-Type": "application/json", "X-Liminal-Charts": "1",
                              "X-Liminal-Session": "a-live-token", "Idempotency-Key": "k1"})
        assert conn.getresponse().status == 202
        got, posted = Recording.seen
        assert "x-liminal-session" not in got and got["x-liminal-profile"] == "3"
        assert "x-liminal-session" not in posted and posted["x-liminal-charts"] == "1" and posted["idempotency-key"] == "k1"
    finally:
        srv.shutdown()
        srv.server_close()
        up.shutdown()
        up.server_close()


def test_the_front_holds_the_login_it_inherits_and_draws_its_tray(tmp_path, monkeypatch):
    """The login the charts app inherits: an object of the login class the front holds (its superclass the charts
    app, the one thing it points to), answered under /login/ at the front's own port with its cookies, its tray in
    /api/trays, the main page the sign-in until the browser is signed in there. No login process, no port of its own."""
    pages = tmp_path / "login-pages"
    pages.mkdir()
    (pages / "index.html").write_text("<html>the login page</html>", encoding="utf-8")
    StandInLogin.STATIC = pages
    monkeypatch.setattr(ChartsApp, "LOGIN_CLASS", StandInLogin)
    for var in ("LIMINAL_CHARTS_LOGIN", "LIMINAL_LOGIN_URL"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("LIMINAL_FETCHER_PORT", "none")
    front = Front(tmp_path / "liminal.db", log=lambda m: None)
    srv, port = _serve(front)
    try:
        trays = json.loads(_get(port, "/api/trays")[1])["trays"]
        assert [t["app"] for t in trays] == ["login"] and trays[0]["icon"] == "lambda" and trays[0]["title"] == "Login: Liminal Charts"
        st = json.loads(_get(port, "/login/api/status?x=1", {"Cookie": "liminal_login_charts=tok"})[1])
        assert st == {"signedIn": True, "path": "/api/status", "query": {"x": "1"}, "cookie": "liminal_login_charts=tok",
                      "for": "charts"}
        # the main page is the sign-in: without the login's session the chart page is not served, with it and a
        # profile it is; signed in without a profile yet, the sign-in page makes the profile
        assert front.signed_in(_req("mc_profile=1")) is False and front.signed_in(_req("liminal_login_charts=tok")) is True
        status, body, _ = _get(port, "/", {"Cookie": "mc_profile=1"})
        assert status == 200 and b'id="rail"' not in body and b'id="loginApp"' in body and b"Choose your profile" in body
        assert b'id="rail"' in _get(port, "/", {"Cookie": "mc_profile=1; liminal_login_charts=tok"})[1]
        assert b'id="loginApp"' in _get(port, "/", {"Cookie": "liminal_login_charts=tok"})[1]
        login_js = (front_mod.web.STATIC / "login.js").read_text(encoding="utf-8")
        # the login's page held there in this page's theme (test_ui_preferences.py)
        assert "fetch('/login/api/status')" in login_js and "`/login/?embedded=1${theme ?" in login_js and "e.data.liminal !== 'login'" in login_js
        assert "post('/api/profiles', { name })" in login_js  # the profile under the account name
        assert "/login/api/sign-out" in (front_mod.web.STATIC / "panels.js").read_text(encoding="utf-8")
        assert _get(port, "/login/")[1] == b"<html>the login page</html>" == _get(port, "/login?embedded=1")[1]
        assert _get(port, "/login/api/status", {"Origin": "http://evil.example"})[0] == 403
        conn = HTTPConnection("127.0.0.1", port)
        conn.request("POST", "/login/api/sign-in", body=json.dumps({"name": "ada"}), headers={"Content-Type": "application/json"})
        assert conn.getresponse().status == 403  # a write needs the app's own header
        conn.request("POST", "/login/api/sign-in", body=json.dumps({"name": "ada"}),
                     headers={"Content-Type": "application/json", "X-Liminal-Charts": "1"})
        r = conn.getresponse()
        assert r.status == 202 and json.loads(r.read()) == {"got": {"name": "ada"}, "write": "1"}
        assert r.getheader("Set-Cookie") == "liminal_login_charts=tok; Path=/; HttpOnly"  # at /: the main page sends it
        # the chart page draws the trays from /api/trays, after the profile's foot
        panels = (front_mod.web.STATIC / "panels.js").read_text(encoding="utf-8")
        assert "fetch('/api/trays')" in panels and "bound-${t.app}" in panels and "/login/api/status" in panels
        assert 'id="viewBound"' in (front_mod.web.STATIC / "index.html").read_text(encoding="utf-8")
        # one object, its superclass the charts app the front holds
        assert front.login_object() is front.login_object() and front.login_object().superclass is front.charts
        assert not hasattr(front_mod, "start_login") and not hasattr(front_mod, "start_integrator")
    finally:
        srv.shutdown()
        srv.server_close()
        front.close()
    # turned off: no login, the profile alone; an address given is not reached (the login is held here)
    monkeypatch.setenv("LIMINAL_LOGIN_URL", "off")
    assert Front(tmp_path / "liminal.db", log=lambda m: None).login_object() is None
    monkeypatch.setenv("LIMINAL_LOGIN_URL", "http://127.0.0.1:8795")
    assert Front(tmp_path / "liminal.db", log=lambda m: None).login_object() is not None
    monkeypatch.delenv("LIMINAL_LOGIN_URL")
    monkeypatch.setenv("LIMINAL_CHARTS_LOGIN", "none")
    assert Front(tmp_path / "liminal.db", log=lambda m: None).login_object() is None


def test_the_front_never_starts_the_integrator_it_links(tmp_path, monkeypatch):
    """The integrator is linked, reached at its port (the user, 2026-11-14: "don't start any of the applications in
    the background"; "the idea is for an app like charts to be able to 'link' to an app like platform or an app like
    integrator or both"): nothing answering there, the page is told it is not running (said once in the log) and
    nothing is started; once it answers (the user started it), the front is connected."""
    free = _free_port()
    monkeypatch.setenv("LIMINAL_FETCHER_PORT", str(free))
    monkeypatch.setenv("LIMINAL_LOGIN_URL", "none")
    lines: list[str] = []
    front = Front(tmp_path / "liminal.db", log=lines.append)
    srv, port = _serve(front)
    try:
        for _ in range(2):
            status, body, _ = _get(port, "/api/echo")
            assert status == 503 and b"the integrator is not running" in body and b"nothing is started from here" in body
        assert sum("the integrator is not running" in m for m in lines) == 1 and not front.connected
        assert not web.listening(free)  # nothing came up at its port
        up = ThreadingHTTPServer(("127.0.0.1", free), Upstream)  # the user starts it
        threading.Thread(target=up.serve_forever, daemon=True).start()
        try:
            status, body, _ = _get(port, "/api/echo")
            assert status == 200 and json.loads(body)["host"] == f"127.0.0.1:{free}" and front.connected
            assert any("connected to the integrator" in m for m in lines)
        finally:
            up.shutdown()
            up.server_close()
    finally:
        srv.shutdown()
        srv.server_close()
    assert front_mod.integrator_port() == free
    monkeypatch.setenv("LIMINAL_FETCHER_PORT", "0")
    assert front_mod.integrator_port() is None  # a free one: this front cannot know it
    monkeypatch.delenv("LIMINAL_FETCHER_PORT")
    assert front_mod.integrator_port() == 8785


def test_serve_front_refuses_a_taken_port_and_stops_when_told(tmp_path, upstream, monkeypatch, said):
    """The library's 1.52.0 (the user, 2026-11-14: "i only want ports for liminal-login ; liminal-platform ;
    liminal-charts ; liminal-integrator"; "never provide ports for anything else"): a front whose port something else
    answers on is not started, nor on another port; on a port of its own it serves until told to stop."""
    from liminal_libs.apps import PortTaken

    monkeypatch.setenv("LIMINAL_LOGIN_URL", "none")
    taken = upstream.server_address[1]
    assert web.listening(taken)
    lines: list[str] = []
    with pytest.raises(PortTaken) as e:
        front_mod.serve_front(tmp_path / "liminal.db", port=taken, open_browser=False, log=lines.append)
    assert e.value.port == taken and any(f"port {taken} is taken" in m for m in lines)
    assert not any(m.startswith("front: the chart's page at") for m in lines)
    stop = threading.Event()
    done = threading.Event()
    log = said("front: the chart's page at")  # its ready line waited for, not a 5 s deadline (CI windows-3.14)

    def run():
        try:
            front_mod.serve_front(tmp_path / "liminal.db", port=0, open_browser=False, log=log, stop=stop)
        finally:
            log.ended()
            done.set()
    threading.Thread(target=run, daemon=True).start()
    served = log.port()
    assert served != taken and b"<title>Liminal Charts" in _get(served, "/")[1]
    stop.set()
    assert done.wait(log.BOUND_S), "the front did not end once told"
    assert not web.listening(served)


def test_the_gui_command_runs_the_front_unless_alone(tmp_path, monkeypatch):
    from liminal_libs.apps import PortTaken

    from liminal_charts import cli
    from liminal_charts.gui import front, server

    ran: list = []
    monkeypatch.setattr(front, "serve_front", lambda db_path, port=8765, open_browser=True, log=None: ran.append(("front", port, open_browser)))
    monkeypatch.setattr(server, "serve", lambda *a, **kw: ran.append(("alone", kw.get("port"))))
    settings = cli.load_settings(env={}, env_file=None)
    monkeypatch.delenv("LIMINAL_NO_RESCAN", raising=False)
    args = cli.build_parser().parse_args(["gui", "--no-browser", "--port", "8770", "--no-rescan"])
    assert cli.cmd_gui(args, settings) == 0 and ran == [("front", 8770, False)]
    assert front_mod.config.setting("LIMINAL_NO_RESCAN") or __import__("os").environ.get("LIMINAL_NO_RESCAN") == "1"
    args = cli.build_parser().parse_args(["gui", "--alone", "--no-browser"])
    assert cli.cmd_gui(args, settings) == 0 and ran[-1] == ("alone", 8765)

    def taken(db_path, port=8765, open_browser=True, log=None):  # its port held by something else: said, 1
        raise PortTaken(ChartsApp(log=lambda m: None), port)
    monkeypatch.setattr(front, "serve_front", taken)
    assert cli.cmd_gui(cli.build_parser().parse_args(["gui", "--no-browser", "--port", "8770"]), settings) == 1


def test_the_front_tells_the_login_it_inherits_the_pairs_its_plugins_ask_for(tmp_path, monkeypatch):
    """The login knows no plugin (the user, 2026-11-10: "the log-in app should not point to platform, integrator or
    charts"; "when its inherited it can point to it's superclass"): the charts app the front holds answers the login
    with the pairs the charts app's plugins ask for, named by their variables (the library's pairs_wanted), and so does
    GET /api/login/pairs (a login run on its own asks it there); nothing of it goes to the integrator."""
    from liminal_libs.sources import registry
    from liminal_libs.sources.keys import KeyVar

    acme = SimpleNamespace(name="acme", title="Acme", part_of=None, SYSTEM="integrator", keys=(KeyVar("ACME_API_KEY"),))
    sage = SimpleNamespace(name="sage", title="Sage", part_of=None, SYSTEM="platform",
                           keys=(KeyVar("SAGE_API_KEY"), KeyVar("SAGE_ACCOUNT", "account (email or name)", secret=False)))
    monkeypatch.setattr(registry, "providers", lambda: {"acme": acme})
    monkeypatch.setattr(registry, "publishers", lambda: {})
    monkeypatch.setattr(registry, "assistants", lambda: {"sage": sage})
    monkeypatch.setenv("LIMINAL_FETCHER_PORT", "none")  # nothing passed on: the front answers it itself
    monkeypatch.setenv("LIMINAL_LOGIN_URL", "none")
    front = Front(tmp_path / "liminal.db", log=lambda m: None)
    srv, port = _serve(front)
    try:
        status, body, _ = _get(port, "/api/login/pairs")
        pairs = json.loads(body)["pairs"]
        assert status == 200 and [p["name"] for p in pairs] == ["acme-api-key", "sage-account", "sage-api-key"]
        assert pairs[1] == {"name": "sage-account", "variable": "SAGE_ACCOUNT", "plugin": "sage", "title": "Sage",
                            "label": "account (email or name)", "secret": False, "kind": "detail", "system": "platform"}
        assert front.charts.login_pairs() == pairs  # what the login held here asks of the charts app, directly
        assert _get(port, "/api/login/pairs", {"Origin": "http://evil.example"})[0] == 403
    finally:
        srv.shutdown()
        srv.server_close()


class PlatformStandIn(BaseHTTPRequestHandler):
    """The platform as far as the front's link needs it: its tray, its page and API echoing what they got, its login's
    cookie set on a write."""

    def log_message(self, *a):
        pass

    def _json(self, status, data, cookie=None):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/api/tray":
            return self._json(200, {"app": "platform", "icon": "chip", "title": "Liminal Platform", "items": [
                {"id": "platform", "icon": "chip", "title": "Liminal Platform", "kind": "app", "app": "platform"},
                {"id": "hw-stats", "icon": "gauge", "title": "Hardware stats", "kind": "plugin", "app": "platform"}]})
        self._json(200, {"path": self.path, "cookie": self.headers.get("Cookie"), "origin": self.headers.get("Origin")})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        self._json(200, {"got": json.loads(self.rfile.read(n) or b"{}"), "write": self.headers.get("X-Liminal-Charts")},
                   cookie="liminal_login_platform=p; Path=/; HttpOnly")


def test_the_front_links_the_platform_through_the_icon_bridge(tmp_path, monkeypatch):
    """The platform linked (the user, 2026-11-14: "the idea is for an app like charts to be able to 'link' to an app like
    platform or an app like integrator or both"; "linking vs including the objects, is so that parts of the code can be
    executed remotely, and connected through the icon bridge (far right side)"): at its address (LIMINAL_PLATFORM_URL),
    its tray at the rail's foot, its pages under /platform/ with only its own cookies passed on and its cookies' path
    narrowed there; not running, the page is told and nothing is started."""
    up = ThreadingHTTPServer(("127.0.0.1", 0), PlatformStandIn)
    threading.Thread(target=up.serve_forever, daemon=True).start()
    monkeypatch.setenv("LIMINAL_PLATFORM_URL", f"http://127.0.0.1:{up.server_address[1]}")
    monkeypatch.setenv("LIMINAL_FETCHER_PORT", "none")
    lines: list[str] = []
    front = Front(tmp_path / "liminal.db", log=lines.append)
    srv, port = _serve(front)
    try:
        try:
            trays = json.loads(_get(port, "/api/trays")[1])["trays"]
            assert [t["app"] for t in trays] == ["platform"] and [i["id"] for i in trays[0]["items"]] == ["platform", "hw-stats"]
            assert any("links the platform" in m for m in lines)
            j = json.loads(_get(port, "/platform/api/echo?x=1", {"Cookie": "liminal_login_charts=c; mc_profile=3; "
                                                                           "liminal_login=own; liminal_login_platform=p"})[1])
            assert j == {"path": "/api/echo?x=1", "cookie": "liminal_login_platform=p", "origin": None}  # its own alone
            assert json.loads(_get(port, "/platform/")[1])["path"] == "/"
            assert json.loads(_get(port, "/platform?embedded=1")[1])["path"] == "/?embedded=1"
            assert _get(port, "/platform/api/echo", {"Origin": "http://evil.example"})[0] == 403
            conn = HTTPConnection("127.0.0.1", port)
            conn.request("POST", "/platform/api/x", body=json.dumps({"a": 1}), headers={"Content-Type": "application/json"})
            assert conn.getresponse().status == 403  # a write needs the app's own header
            conn.request("POST", "/platform/api/x", body=json.dumps({"a": 1}),
                         headers={"Content-Type": "application/json", "X-Liminal-Charts": "1"})
            r = conn.getresponse()
            assert r.status == 200 and json.loads(r.read()) == {"got": {"a": 1}, "write": "1"}
            assert r.getheader("Set-Cookie") == "liminal_login_platform=p; Path=/platform; HttpOnly"  # narrowed to its prefix
            panels = (front_mod.web.STATIC / "panels.js").read_text(encoding="utf-8")
            assert "BOUND_ITEM[t.app] = item.kind === 'app' ? '' : String(item.id || '');" in panels  # a plugin's icon: its view
            assert "f.contentWindow.location.hash = hash || '#';" in panels and "drawBoundTrays();  // the chart page" in panels
        finally:
            up.shutdown()
            up.server_close()
        # not running: no tray, the page told once in the log, nothing started
        status, body, _ = _get(port, "/platform/api/echo")
        assert status == 503 and b"the platform is not running" in body and b"nothing is started from here" in body
        assert json.loads(_get(port, "/api/trays")[1]) == {"trays": []}
        assert sum("the platform is not running" in m for m in lines) == 1
    finally:
        srv.shutdown()
        srv.server_close()
    monkeypatch.setenv("LIMINAL_PLATFORM_URL", "none")  # no link
    assert front_mod.platform_url() is None and Front(tmp_path / "liminal.db", log=lambda m: None).platform() is None
    monkeypatch.delenv("LIMINAL_PLATFORM_URL")
    assert front_mod.platform_url() == "http://127.0.0.1:8775"


class PlatformRecording(PlatformStandIn):
    """The platform recording the headers of each request it was handed (names in lower case)."""

    seen: list[dict] = []

    def do_GET(self):
        PlatformRecording.seen.append({k.lower(): v for k, v in self.headers.items()})
        super().do_GET()

    def do_POST(self):
        PlatformRecording.seen.append({k.lower(): v for k, v in self.headers.items()})
        super().do_POST()


def test_the_front_keeps_a_logins_session_header_from_the_platform(tmp_path, monkeypatch):
    """0.2.14 (item 14): a login's session sent as the header (X-Liminal-Session: a LoginClient program, the Desk's
    other clients) stayed at the front for the integrator (A7), but went on through the platform's link: a live
    session's token handed to another process, perhaps on another machine. Of the browser's cookies only the
    platform's own travel, told by their names; the header has one name whichever login's session it carries, and
    nothing sends the platform's own so (its pages sign in by its cookie), so it stays here too. The rest goes as
    before: the platform's cookie, the write header, the body."""
    PlatformRecording.seen = []
    up = ThreadingHTTPServer(("127.0.0.1", 0), PlatformRecording)
    threading.Thread(target=up.serve_forever, daemon=True).start()
    monkeypatch.setenv("LIMINAL_PLATFORM_URL", f"http://127.0.0.1:{up.server_address[1]}")
    monkeypatch.setenv("LIMINAL_FETCHER_PORT", "none")
    monkeypatch.setenv("LIMINAL_LOGIN_URL", "none")
    srv, port = _serve(Front(tmp_path / "liminal.db", log=lambda m: None))
    try:
        assert _get(port, "/platform/api/echo", {"X-Liminal-Session": "a-live-token",
                                                 "Cookie": "liminal_login_platform=p"})[0] == 200
        conn = HTTPConnection("127.0.0.1", port)
        conn.request("POST", "/platform/api/x", body=json.dumps({"a": 1}),
                     headers={"Content-Type": "application/json", "X-Liminal-Charts": "1",
                              "X-Liminal-Session": "a-live-token"})
        r = conn.getresponse()
        assert r.status == 200 and json.loads(r.read()) == {"got": {"a": 1}, "write": "1"}
        got, posted = PlatformRecording.seen
        assert "x-liminal-session" not in got and got["cookie"] == "liminal_login_platform=p"
        assert "x-liminal-session" not in posted and posted["x-liminal-charts"] == "1"
    finally:
        srv.shutdown()
        srv.server_close()
        up.shutdown()
        up.server_close()


class Profiles(BaseHTTPRequestHandler):
    """The integrator's data API as far as the front's profile check needs it: the charts' profiles."""

    def log_message(self, *a):
        pass

    def do_GET(self):
        body = json.dumps({"profiles": [{"id": 1, "name": "ada"}, {"id": 2, "name": "Bob"}], "current": None}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class NamedLogin(StandInLogin):
    """A login whose session says who is signed in (liminal-login's Session: its user's name)."""

    def session(self, handler):
        return SimpleNamespace(user=SimpleNamespace(name="bob")) if "liminal_login_charts=tok" in (
            handler.headers.get("Cookie") or "") else None


def test_the_profile_cookie_opens_the_app_only_as_who_is_signed_in(tmp_path, monkeypatch):
    """The review of 2026-11-21, item 26: after A signed out inside the login's page and B signed in, the charts opened
    as A's profile (its cookie still A's). A profile cookie not of who is signed in is as none: the sign-in page,
    which opens the right one. Without a login, or with no integrator to ask, the profile alone as before."""
    up = ThreadingHTTPServer(("127.0.0.1", 0), Profiles)
    threading.Thread(target=up.serve_forever, daemon=True).start()
    NamedLogin.STATIC = tmp_path
    monkeypatch.setattr(ChartsApp, "LOGIN_CLASS", NamedLogin)
    for var in ("LIMINAL_CHARTS_LOGIN", "LIMINAL_LOGIN_URL"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("LIMINAL_FETCHER_PORT", str(up.server_address[1]))
    front = Front(tmp_path / "liminal.db", log=lambda m: None)
    srv, port = _serve(front)
    try:
        page = lambda cookie: _get(port, "/", {"Cookie": cookie})[1]  # noqa: E731
        assert b'id="rail"' in page("mc_profile=2; liminal_login_charts=tok")  # bob's own profile (any case)
        assert b'id="loginApp"' in page("mc_profile=1; liminal_login_charts=tok")  # ada's: the sign-in page
        assert b'id="loginApp"' in page("mc_profile=9; liminal_login_charts=tok")  # a profile no longer there
        assert b'id="loginApp"' in page("mc_profile=2")  # not signed in
        assert front.profile_is_theirs(_req("mc_profile=1"), 1) is None  # nobody's name: cannot say
        monkeypatch.setenv("LIMINAL_FETCHER_PORT", "none")  # no integrator to ask: the profile alone
        assert b'id="rail"' in page("mc_profile=1; liminal_login_charts=tok")
    finally:
        srv.shutdown()
        srv.server_close()
        front.close()
        up.shutdown()
        up.server_close()
    monkeypatch.setenv("LIMINAL_CHARTS_LOGIN", "none")  # no login here: the profile alone, as before
    front = Front(tmp_path / "liminal.db", log=lambda m: None)
    srv, port = _serve(front)
    try:
        assert b'id="rail"' in _get(port, "/", {"Cookie": "mc_profile=1"})[1]
    finally:
        srv.shutdown()
        srv.server_close()
        front.close()


WRITE = {"X-Liminal-Charts": "1"}


@pytest.mark.parametrize("case, method, path, headers, status", [
    ("integrator", "POST", "/api/requests", WRITE, 411),
    ("platform", "POST", "/platform/api/x", WRITE, 411),
    ("login", "POST", "/login/api/sign-in", WRITE, 411),
    ("ui", "POST", "/api/ui", WRITE, 411),
    ("ui-put", "PUT", "/api/ui", WRITE, 405),
    ("no-header", "POST", "/api/requests", {}, 403),
    ("no-integrator", "POST", "/api/requests", WRITE, 503),
    ("no-login", "POST", "/login/api/sign-in", WRITE, 503)])
def test_a_body_by_chunks_through_the_front_is_refused_and_read_after_the_answer(tmp_path, monkeypatch, upstream,
                                                                                unread_after_the_answer, case, method,
                                                                                path, headers, status):
    """A body sent by chunks (a Transfer-Encoding, no length) through the front (0.2.17, on liminal-libs 1.112.2).
    Passed on to the integrator or the platform (the library's forward), it went as a request with no body and its
    chunks were left unread on the connection; the login held here (the library's frame) and the UI's preferences
    answered it as one with no body. Each refuses it now, 411, and reads it after the answer. The front's own refusals
    (the 403 of a write without its header, the UI's 405, the 503s with no integrator or no login) read a body by its
    length alone (its _drain) and left one by chunks unread: they are the library's refusals now (web.refuse,
    web.refuse_json), which read it after the answer. In order, with no race (conftest's unread_after_the_answer): the
    head alone, its answer read, then the chunks and the client's end; the front's handler, about to close, finds
    nothing unread there."""
    monkeypatch.setenv("LIMINAL_FETCHER_PORT", "none" if case == "no-integrator" else str(upstream.server_address[1]))
    platform = None
    if case == "platform":
        platform = ThreadingHTTPServer(("127.0.0.1", 0), PlatformStandIn)
        threading.Thread(target=platform.serve_forever, daemon=True).start()
        monkeypatch.setenv("LIMINAL_PLATFORM_URL", f"http://127.0.0.1:{platform.server_address[1]}")
    if case == "login":
        monkeypatch.setattr(ChartsApp, "LOGIN_CLASS", StandInLogin)
        for var in ("LIMINAL_CHARTS_LOGIN", "LIMINAL_LOGIN_URL"):
            monkeypatch.delenv(var, raising=False)
    front = Front(tmp_path / "liminal.db", log=lambda m: None)
    try:
        got, body, left = unread_after_the_answer(make_front_handler(front), path, method, headers=headers)
    finally:
        front.close()
        if platform is not None:
            platform.shutdown()
            platform.server_close()
    assert got == status and left == [b""], (case, got, body, left)
    if status == 403:
        assert body == b"missing request header"
    elif status == 411:
        assert json.loads(body) == {"error": "Content-Length required"}
    elif status == 405:
        assert "set with POST" in json.loads(body)["error"]
    else:
        said = "the integrator is not running" if case == "no-integrator" else "has no login here"
        assert said in json.loads(body)["error"]


@pytest.mark.parametrize("path", ["/api/ui", "/api/databases/instances", "/api/requests"],
                         ids=["ui", "instances", "passed-on"])
def test_a_body_that_comes_too_slowly_through_the_front_is_refused_408(tmp_path, monkeypatch, upstream, too_slow,
                                                                        path):
    """0.2.22: the bodies the front reads itself (the UI's preferences, a database plugin's form) and the ones it
    passes on (the library's forward) were read with no time limit, so a client that said 10 bytes and sent 3, then
    nothing, held the front's thread for as long as it kept its connection open. Each comes whole within the library's
    time (web.LINGER_SECONDS, 0.3 s here: web.read_body) or is refused, 408, the connection closed, nothing passed
    on."""
    monkeypatch.setenv("LIMINAL_FETCHER_PORT", str(upstream.server_address[1]))
    front = Front(tmp_path / "liminal.db", log=lambda m: None)
    try:
        got, body, took = too_slow(make_front_handler(front), path, WRITE)
    finally:
        front.close()
    assert (got, json.loads(body)) == (408, {"error": "the body did not come within 0.3 s"}) and took < 5


def test_the_fronts_own_send_helper_is_gone():
    """0.2.22: the front's handler had a `_send` that nothing called (the integrator's server keeps its own, used)."""
    front = SimpleNamespace(name="charts")
    assert not hasattr(make_front_handler(front), "_send")


@pytest.mark.parametrize("head, status", [("Content-Length: " + "0" * 4301 + "5", 200),
                                          ("Content-Length: " + "9" * 5000, 400)], ids=["zeros", "nines"])
def test_the_ui_preferences_take_a_length_of_thousands_of_digits_and_answer(tmp_path, unread_after_the_answer, head,
                                                                           status):
    """0.2.22: the UI's preferences read a Content-Length with int(), which raises for more than 4,300 digits: the
    handler ended with no answer. web.content_length counts the digits first: leading zeros aside it is its value (a
    GET's 5, answered), and 5,000 nines are refused as too large, 400, the body read after the answer."""
    front = Front(tmp_path / "liminal.db", log=lambda m: None)
    try:
        got, body, left = unread_after_the_answer(make_front_handler(front), "/api/ui", "GET", head=head, late=b"hello",
                                                  headers=WRITE)
    finally:
        front.close()
    assert got == status, body
    if status == 400:
        assert "set with POST" in json.loads(body)["error"] and left == [b""]


@pytest.mark.parametrize("which", ["front", "data-api"])
def test_a_request_whose_head_stalls_is_closed_within_its_time(tmp_path, monkeypatch, which):
    """0.2.22: the front's handler and the data API's read a request's line and headers with no time limit, so a
    client that sent part of them, then nothing, held a thread for as long as it kept its connection open. Both are
    the library's HeadTimeout now (web.HEAD_SECONDS, 10 s; 0.3 s here): the connection is closed, nothing answered."""
    import socket

    from liminal_libs.storage import Store
    from liminal_charts.gui import server as server_mod

    monkeypatch.setattr(web.HeadTimeout, "timeout", 0.3)
    store = front = None
    if which == "front":
        front = Front(tmp_path / "liminal.db", log=lambda m: None)
        handler = make_front_handler(front)
    else:
        store = Store(tmp_path / "m.db", check_same_thread=False)
        handler = server_mod.make_handler(server_mod.ChartApp(store), [0])
    assert issubclass(handler, web.HeadTimeout)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        with socket.create_connection(("127.0.0.1", httpd.server_address[1]), timeout=10) as client:
            began = time.monotonic()
            client.sendall(b"GET /api/ui HTTP/1.1\r\nHost: 127.0.0.1\r\n")  # no blank line: the head never ends
            try:
                got = client.recv(65536)
            except (ConnectionResetError, ConnectionAbortedError):
                got = b""
            took = time.monotonic() - began
    finally:
        httpd.shutdown()
        httpd.server_close()
        if front is not None:
            front.close()
        if store is not None:
            store.close()
    assert got == b"" and took < 5, (got, took)
