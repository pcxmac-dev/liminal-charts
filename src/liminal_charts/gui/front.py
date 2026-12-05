"""The chart app's front: the chart page, every request of its pages funnelled to the integrator it
links, and the login it inherits (an object it holds) served under /login/.

The user, 2026-11-01: "the concept is to be able to use the app, which connects to the fetcher for
database access"; "so the app needs to funnel requests through the fetcher to the databases"; "i can
look at the fetcher to see what the data looks like, i can use the 'app' to see what i want to do".
2026-11-03: "for the webserver / ports, i just integrator, and charts": two listeners on this
machine, the integrator's page and data API (liminal-integrator, LIMINAL_FETCHER_PORT: 8785) and this
front (8765); the fetcher host itself has no HTTP of its own. 2026-11-04: "objects that I can bind
together, like the login app and the integrator app ... I can still link to an existing integrator
and get its functions tied into the chart app ... seamlessly like it is local". 2026-11-14: "i only
want ports for liminal-login ; liminal-platform ; liminal-charts ; liminal-integrator"; "never provide
ports for anything else"; "don't start any of the applications in the background"; "the platform and
integrator inherit the login function, they are separate login instances, class vs object"; "the idea
is for an app like charts to be able to 'link' to an app like platform or an app like integrator or
both"; "linking vs including the objects, is so that parts of the code can be executed remotely, and
connected through the icon bridge": the integrator is linked, reached at its port and never started
from here (one that does not answer is not running, and the page is told so); so is the platform, at
its address on this machine or another (LIMINAL_PLATFORM_URL), its tray on the far right of the rail
and its pages under /platform/, only its own cookies passed on to it; the login is included,
an object of the login class held here for the charts app (its superclass, liminal_libs.apps
App.login_object), answered at this front's own port: no login process, no port of its own.

`liminal-charts gui` runs this: a local server (127.0.0.1) serving the chart page and its scripts, with
every /api/ request of its pages passed on to the integrator's data API at its port (liminal_libs.apps
.binding: the answers and the cookies back) and every /login/ request answered by the login held here.
No database is opened here, and no pipe: the integrator holds the fetcher while a page is in touch.
"""
from __future__ import annotations

import io
import json
import os
import signal
import threading
import urllib.error
import urllib.request
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from liminal_libs import config
from liminal_libs.apps import PAIRS_PATH, SESSION_HEADER, Binding, PortTaken, forward, pairs_wanted, serve_object
from liminal_libs.apps.app import APIS_PATH
from liminal_libs.apps import databases as db_section
from liminal_libs.apps.platform import ELSEWHERE
from .. import terminal
from ..frame import ChartsApp
from . import logpanel, web
from .web import WRITE_HEADER

INTEGRATOR_PORT = 8785  # the integrator's page and data API (LIMINAL_FETCHER_PORT; none: no page)
LOGIN_PREFIX = "/login"  # where the login the charts app inherits answers, at this front's port
# the platform this front links (the user, 2026-11-14: "the idea is for an app like charts to be able to 'link' to an
# app like platform or an app like integrator or both"; "connected through the icon bridge (far right side)"): at its
# address, on this machine or another (LIMINAL_PLATFORM_URL; "none" or "off": no link), its tray at the rail's foot, its
# pages under /platform/; never started from here
PLATFORM_URL = "http://127.0.0.1:8775"
PLATFORM_URL_VAR = "LIMINAL_PLATFORM_URL"
PLATFORM_PREFIX = "/platform"
PLATFORM_COOKIES = ("liminal_login_platform",)  # the cookies of the platform's own (its login's): the only ones it gets


def integrator_port() -> int | None:
    """The port of the integrator's page and data API (LIMINAL_FETCHER_PORT, 8785). None: no page at
    all (none, off), or a free one (0) this front cannot know."""
    raw = (config.setting("LIMINAL_FETCHER_PORT") or "").strip().lower()
    if raw in ("none", "off"):
        return None
    try:
        port = int(raw) if raw else INTEGRATOR_PORT
    except ValueError:
        return INTEGRATOR_PORT
    return port or None


def platform_url() -> str | None:
    """Where the platform this front links is (LIMINAL_PLATFORM_URL, http://127.0.0.1:8775; another machine's
    address links one there). None: no link (none, off)."""
    raw = (config.setting(PLATFORM_URL_VAR) or "").strip()
    if raw.lower() in ("none", "off"):
        return None
    return (raw or PLATFORM_URL).rstrip("/")


def _is_login(path: str) -> bool:
    return path == LOGIN_PREFIX or path.startswith(LOGIN_PREFIX + "/")


def _is_platform(path: str) -> bool:
    return path == PLATFORM_PREFIX or path.startswith(PLATFORM_PREFIX + "/")


# The charts app's own code base (Monday list item 15: "Codebase in the login's, the integrator's and the charts'
# pages"; the user, 2026-11-16: "this class will be added to all the 'apps' just like connections"): the library's
# Codebase every App holds, answered here by the charts app this front holds (GET /api/codebase, POST
# /api/codebase/fetch), never passed on: the integrator would answer with its own code base, not the charts'
CODEBASE_PREFIX = "/api/codebase"


def _is_codebase(path: str) -> bool:
    return path == CODEBASE_PREFIX or path.startswith(CODEBASE_PREFIX + "/")


# the charts' own External and Internal API (0.2.10, Monday list item 17): GET /api/app/apis answered by the charts app
# held here; with ?plugin=NAME, one entry of the Plugins view, whose plugins the integrator holds: passed on to it
def _asks_a_plugin(raw: str) -> bool:
    return bool(parse_qs(urlsplit(raw).query).get("plugin", [""])[-1])


# The database plugins' forms (0.2.8, Monday list item 30, step 5; the user, 2026-11-25: the instance forms move to the
# platform's Databases section, the platform the only writer of instance settings): a test, a read, is passed on to the
# integrator as before; a change is refused here and never passed on, whichever integrator answers (one from before
# step 4 still takes changes), with where it is made: the platform's page for that plugin, under /platform/
INSTANCES_PATH = "/api/databases/instances"


def platform_page(plugin: str = "", tab: str = "") -> str:
    """The platform's page for a database plugin as this front links it: /platform/#sqlite, #sqlite/external,
    #sqlite/internal (liminal-platform 0.36.0's Databases section and its tabs); /platform/ for no plugin."""
    from urllib.parse import quote

    name = quote(str(plugin or "").strip(), safe="")
    return f"{PLATFORM_PREFIX}/" + (f"#{name}" + (f"/{tab}" if tab else "") if name else "")


class Front:
    """The front's way to the integrator it links (at its port; never started from here) and to the login
    it holds (an object of the login class, the charts app its superclass)."""

    def __init__(self, db_path: Path, log=print, name: str = "the app"):
        self.db_path = Path(db_path)
        self.log = log
        self.name = name
        self._port: int | None = None  # the integrator's port answered at last
        self._absent: int | None = None  # the integrator's port found not answering, said once until it answers
        self._platform: str | None = None  # the platform's address answered at last
        self._platform_absent: str | None = None  # the platform's address found not answering, said once
        # the charts app as the login it inherits sees it (its superclass, the one thing that login points to): its
        # name and title, where it is served (set once served), the pairs its plugins ask for (read here)
        self.charts = ChartsApp(log=log)
        self.charts.login_pairs = self.login_pairs
        self.charts.fronting = True  # its routes the front's (frame.py ChartsApp.routes: gui/routes.py)
        self.url = ""  # this front's own address once served

    @property
    def connected(self) -> bool:
        return self._port is not None and web.listening(self._port)

    def integrator_port(self) -> int | None:
        """The integrator's port when it answers there. None: no page (LIMINAL_FETCHER_PORT), or nothing
        answers (the integrator is not running: said once; it is the user's to start, never started here)."""
        port = integrator_port()
        if port is None:
            terminal.say(self.log, "warn", f"the integrator has no page (LIMINAL_FETCHER_PORT): {self.name} cannot "
                                           "reach its data")
            return None
        if web.listening(port):
            if self._port != port:
                self._port, self._absent = port, None
                self.log(f"{self.name} is connected to the integrator at http://127.0.0.1:{port}/")
            return port
        self._port = None
        if self._absent != port:
            self._absent = port
            terminal.say(self.log, "warn", "the integrator is not running (nothing answers at "
                                           f"http://127.0.0.1:{port}/): {self.name} has no data until it is started "
                                           "(liminal-integrator serve, or its service); nothing is started from here")
        return None

    def login_object(self):
        """The login the charts app inherits, held here; None when it is turned off (LIMINAL_CHARTS_LOGIN or
        LIMINAL_LOGIN_URL "none"/"off") or the login class is not installed (liminal-login: the app's `login`
        extra): the page then opens as before, on its profile alone."""
        return self.charts.login_object()

    def login_pairs(self) -> list[dict]:
        """The pairs the charts app's plugins ask for (the stock-data plugins and the assistants installed beside it),
        what the login this front holds asks of the charts app (liminal_libs.apps.pairs_wanted): the login knows no
        plugin itself."""
        try:
            from liminal_libs.sources.registry import assistants, providers, publishers
        except Exception:  # noqa: BLE001 - no registry here: none to say
            return []
        return pairs_wanted([*providers().values(), *publishers().values(), *assistants().values()])

    def signed_in(self, handler) -> bool | None:
        """Whether the browser of `handler` (a request: its cookies) is signed in to the login held here; None
        when there is none: the page then opens as before, on its profile alone."""
        return self.charts.signed_in(handler)

    def signed_in_as(self, handler) -> str | None:
        """The account name the browser of `handler` is signed in as to the login held here (its session's user); None
        when there is no login, no session, or the login does not say."""
        login = self.login_object()
        if login is None:
            return None
        try:
            name = getattr(getattr(login.session(handler), "user", None), "name", None)
        except Exception:  # noqa: BLE001 - a login that cannot say: as if it said nothing
            return None
        return name if isinstance(name, str) and name else None

    def profiles(self) -> list[dict] | None:
        """The charts' profiles, asked of the integrator (they are in its store: this front opens no database); None
        when it does not answer."""
        port = self.integrator_port()
        if port is None:
            return None
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(urllib.request.Request(f"http://127.0.0.1:{port}/api/profiles",
                                                    headers={"Accept": "application/json"}), timeout=5) as resp:
                found = json.loads(resp.read()).get("profiles")
        except (urllib.error.URLError, OSError, ValueError, TimeoutError, AttributeError):
            return None
        return found if isinstance(found, list) else None

    def profile_is_theirs(self, handler, profile_id: int) -> bool | None:
        """Whether the profile `profile_id` (the browser's profile cookie) is the one of who is signed in to the login
        held here: the profile under their account name, as the sign-in page finds or makes it (login.js, openAs). None
        when it cannot be told: no login, nobody's name, or no integrator answering (the page then has no data of anyone's
        to show). A profile no longer there is no one's."""
        name = self.signed_in_as(handler)
        if name is None:
            return None
        found = self.profiles()
        if found is None:
            return None
        for p in found:
            if isinstance(p, dict) and p.get("id") == profile_id:
                return str(p.get("name") or "").lower() == name.lower()
        return False

    def platform(self) -> Binding | None:
        """The platform this front links, when something answers at its address; None: no link (LIMINAL_PLATFORM_URL
        none), or it is not running (said once; it is the user's to start, never started here)."""
        url = platform_url()
        if url is None:
            return None
        linked = Binding("platform", url)
        if linked.reachable():
            if self._platform != url:
                self._platform, self._platform_absent = url, None
                self.log(f"{self.name} links the platform at {url}/")
            return linked
        self._platform = None
        if self._platform_absent != url:
            self._platform_absent = url
            terminal.say(self.log, "warn", f"the platform is not running (nothing answers at {url}/): its icons are "
                                           f"not on {self.name}'s rail until it is started; nothing is started from "
                                           "here")
        return None

    def trays(self) -> list[dict]:
        """The trays drawn at the foot of the rail, after a divider each (the user, 2026-11-04: "Each divider
        represents a separate tray. From a separate object like the login"; 2026-11-14: "connected through the icon
        bridge (far right side)"): the platform's when it is linked and answers, then the login held here."""
        out = []
        linked = self.platform()
        tray = linked.tray() if linked is not None else None
        if tray:
            out.append(tray)
        return out + self.charts.trays()

    def close(self) -> None:
        """The login held here closed (its sessions)."""
        self.charts.stop()


def make_front_handler(front: Front):
    """The front's requests: the page's files from here, /api/ passed on to the integrator, /login/ to the
    login held here. The page is the chart's (a profile's: the login page first without one)."""

    class Handler(web.HeadTimeout, BaseHTTPRequestHandler):  # its line and headers in 10 s (0.2.22)
        server_version = "liminal-front"

        def log_message(self, fmt, *args):  # keep the console quiet
            pass

        # what the integrator's server checks and sends the same way is shared (web.py)
        def _json(self, data, status: int = 200) -> None:
            web.send_json(self, data, status)

        def _local(self) -> bool:
            return web.local_only(self)

        def _from_this_app(self) -> bool:
            return web.from_this_app(self)  # another site's page never reaches the integrator through here

        def do_GET(self) -> None:
            if not self._local():
                return
            path = urlsplit(self.path).path
            if path == "/api/trays":
                if self._from_this_app():
                    self._json({"trays": front.trays()})
                return
            if path == web.UI_PATH:
                if self._from_this_app():
                    self._ui("GET")
                return
            if path == "/api/log-lines":  # (logpanel.PATH) the panels' lines, read here: its login's admin alone
                if self._from_this_app():
                    q = {k: v[-1] for k, v in parse_qs(urlsplit(self.path).query).items()}
                    status, body = logpanel.answer(front.db_path, q, logpanel.is_admin(front.charts, self))
                    self._json(body, status)
                return
            if path == PAIRS_PATH:  # the pairs the charts app's plugins ask for (a login run on its own asks it here)
                if self._from_this_app():
                    self._json({"pairs": front.login_pairs()})
                return
            if _is_codebase(path):  # the charts app's own, answered by the app held here (its own checks)
                return serve_object(self, front.charts, "GET", self.path)
            if path == APIS_PATH and not _asks_a_plugin(self.path):  # the charts' own two views (0.2.10), as Codebase
                return serve_object(self, front.charts, "GET", self.path)
            if path.startswith(("/api/", "/v1/")):  # /v1/: the Trading Desk's client API (Monday list item 37)
                if self._from_this_app():
                    self._proxy("GET")
                return
            if _is_login(path):
                if self._from_this_app():
                    self._login("GET")
                return
            if _is_platform(path) and platform_url() is not None:
                if self._from_this_app():
                    self._linked("GET")
                return
            self._static(path)

        def _write(self, method: str) -> None:
            if not self._local() or not self._from_this_app():
                return
            if self.headers.get(WRITE_HEADER) != "1":
                # its body read and dropped before the answer, or after it when it cannot be (web.refuse, 0.2.17): left
                # unread, Windows resets the connection and the 403 is lost
                return web.refuse(self, HTTPStatus.FORBIDDEN, b"missing request header")
            if urlsplit(self.path).path == web.UI_PATH:
                return self._ui(method)
            if _is_login(urlsplit(self.path).path):
                return self._login(method)
            if _is_codebase(urlsplit(self.path).path):  # its remotes asked, on the user's click: the charts app's own
                return serve_object(self, front.charts, method, self.path)
            if _is_platform(urlsplit(self.path).path) and platform_url() is not None:
                return self._linked(method)
            if urlsplit(self.path).path == INSTANCES_PATH:  # a database plugin's form: a test passed on, a change refused
                return self._instances(method)
            self._proxy(method)

        def _instances(self, method: str) -> None:
            """A database plugin's form (POST /api/databases/instances): its body read here; a change (new, connect,
            share, port, credentials, forget) refused, 409 "change this on the platform's Databases section" with the
            platform's page for it, nothing passed on; a test, or anything not a change, passed on to the integrator
            with the body as it came."""
            if method != "POST":
                return self._proxy(method)  # the integrator's to answer
            # by its length within its time, or refused as forward would (web.read_body, 0.2.22): by chunks 411, a bad
            # length 400, too large 413, read after the answer; too slow to come, 408, the connection closed
            data = web.read_body(self)
            if data is None:
                return
            try:
                body = json.loads(data or b"{}")
            except ValueError:
                body = None
            action = db_section.text_of(body, "action") if isinstance(body, dict) else ""
            if action in db_section.CHANGES:
                plugin = db_section.text_of(body, "plugin")
                return self._json({"error": f"{ELSEWHERE[0].upper()}{ELSEWHERE[1:]}: {front.name} changes no instance "
                                            "(the platform is the one writer of instance settings).",
                                   "platform": platform_page(plugin)}, HTTPStatus.CONFLICT)
            kept = self.rfile
            self.rfile = io.BytesIO(data)  # read again by forward, as it came; the connection's own after
            try:
                self._proxy(method)
            finally:
                self.rfile = kept

        def do_POST(self) -> None:
            self._write("POST")

        def do_PUT(self) -> None:
            self._write("PUT")

        def do_DELETE(self) -> None:
            self._write("DELETE")

        def _ui(self, method: str) -> None:
            """The UI's preferences (GET; POST {"theme": name}), answered here rather than by the integrator: they
            are this machine's file (one for every app's page), and the sign-in page asks for them before any
            integrator need run (web.ui_preferences, web.save_ui)."""
            import json

            raw = self.headers.get("Content-Length") or "0"
            length = web.content_length(raw)  # (0.2.22: a length of 4,301 digits no longer raises)
            if method not in ("GET", "POST") or length is None or length > web.MAX_BODY:
                # (refused as every refusal is: its body read before the answer, or after it, web.refuse_json, 0.2.17)
                status = HTTPStatus.BAD_REQUEST if method in ("GET", "POST") else HTTPStatus.METHOD_NOT_ALLOWED
                return web.refuse_json(self, {"error": "the UI's preferences are read with GET and set with POST "
                                                       "{\"theme\": name}"}, status)
            if method == "GET":
                if not web.by_length(self):  # a body by chunks: refused (411), read after the answer (0.2.17)
                    return
            else:  # by its length within its time (web.read_body, 0.2.22): too slow to come, 408, the connection closed
                data = web.read_body(self)
                if data is None:
                    return
            try:
                if method == "GET":
                    return self._json(web.ui_preferences())
                return self._json(web.save_ui(json.loads(data or b"{}")))
            except ValueError as e:  # not JSON, not a theme
                return self._json({"error": f"bad request: {e}"}, HTTPStatus.BAD_REQUEST)
            except Exception as e:  # noqa: BLE001 - answered, not dropped: the file unwritable, unreadable
                return self._json({"error": f"the UI's preferences: {type(e).__name__}: {e}"}, HTTPStatus.INTERNAL_SERVER_ERROR)

        def _proxy(self, method: str) -> None:
            """The request passed on to the integrator's data API, its answer passed back (an event
            stream as it comes)."""
            port = front.integrator_port()
            if port is None:  # (refused: its body read before the answer, or after it, web.refuse_json, 0.2.17)
                return web.refuse_json(self, {"error": f"the integrator is not running (nothing answers at its port): "
                                                       f"{front.name} has no data to show until it is started; nothing "
                                                       "is started from here"}, HTTPStatus.SERVICE_UNAVAILABLE)
            # a login's session stays here: its cookie (drop_cookies), and the same session sent as the header
            # (X-Liminal-Session: a LoginClient program, the Desk's other clients), which the library's forward passes
            # on with the headers it names (item 14's review, A7: a live session's token handed to another process)
            del self.headers[SESSION_HEADER]
            forward(self, method, f"http://127.0.0.1:{port}", self.path, drop_cookies=("liminal_login",),
                    unavailable="the integrator does not answer; ask again shortly")

        def _login(self, method: str) -> None:
            """The request answered by the login held here, as /<the rest> (liminal_libs.apps.serve_object): its
            answer and its cookies (at /, so the main page's request carries the session and the front can ask
            who is signed in)."""
            login = front.login_object()
            if login is None:  # (refused: its body read before the answer, or after it, web.refuse_json, 0.2.17)
                return web.refuse_json(self, {"error": f"{front.name} has no login here (turned off, or liminal-login "
                                                       "is not installed)"}, HTTPStatus.SERVICE_UNAVAILABLE)
            path = self.path[len(LOGIN_PREFIX):]
            if not path or path.startswith("?"):
                path = "/" + path
            serve_object(self, login, method, path)

        def _linked(self, method: str) -> None:
            """The request passed on to the platform this front links, as /<the rest> (liminal_libs.apps.forward): its
            answer and its cookies back, their path narrowed to /platform; of the browser's cookies only the platform's
            own travel (it may be on another machine), and no login's session header. Not running: the page is told;
            nothing is started from here. Passed on at once, no answer asked of it first (one reach of another machine
            per request, not two)."""
            path = self.path[len(PLATFORM_PREFIX):]
            if not path or path.startswith("?"):
                path = "/" + path
            # the session header stays here too (0.2.14, as for the integrator: _proxy). The cookies are told apart by
            # their names, the platform's own alone passed on; the header has one name whichever login's session it
            # carries (the charts' own, a LoginClient program's), and nothing sends the platform's own so through here
            # (its pages sign in by its cookie): passed on, a live session's token went to the platform, perhaps on
            # another machine
            del self.headers[SESSION_HEADER]
            forward(self, method, platform_url() or PLATFORM_URL, path, cookie_path=PLATFORM_PREFIX,
                    keep_cookies=PLATFORM_COOKIES,
                    unavailable="the platform is not running (nothing answers at its address): its pages show here once "
                                "it is started; nothing is started from here")

        def _static(self, path: str) -> None:
            rel = "index.html" if path in ("", "/") else path.lstrip("/")
            # the main page is the sign-in (the user, 2026-11-06: "i need a login or sign up on the main
            # page"): a browser not signed in to the login gets login.html, which holds the login's sign-in
            # and sign-up; so does one signed in as no profile yet (the page makes the profile for the user,
            # then opens the app). Without a login here, the profile alone, as before. A profile cookie that is not
            # the profile of who is signed in now (A signed out inside the login's page, B signed in: the cookie is
            # still A's) is as none: the sign-in page opens B's (the review of 2026-11-21, item 26).
            if rel == "index.html":
                profile = web.profile_cookie(self)
                if profile is None or front.signed_in(self) is False or front.profile_is_theirs(self, profile) is False:
                    rel = "login.html"
            web.static_file(self, rel)

    return Handler


STOP_LOOK_S = 0.5  # the charts' stop event is looked at this often (0.2.5)


def stop_event():
    """The charts app's stop event (0.2.5; liminal-libs 1.87.0's lifecycle.StopEvent, liminal-stop-charts, which
    liminal-signal sets before it ends anything): the front is made by hand, not served by App.serve, which looks at
    it for the apps it serves. None off Windows, where SIGTERM is heard."""
    from liminal_libs import lifecycle

    if os.name != "nt":
        return None
    return lifecycle.StopEvent(lifecycle.stop_event_name(ChartsApp.NAME))


def _watch(event, stop: threading.Event, log, every: float | None = None) -> None:
    """`stop` set once `event` is (a thread, until `stop`); the event given back at the end."""
    try:
        while not stop.wait(STOP_LOOK_S if every is None else every):
            if event.is_set():
                log("front: asked to stop (its stop event): the page goes down, its login closed")
                stop.set()
    finally:
        event.close()


def _on_sigterm(stop: threading.Event):
    """SIGTERM (SIGBREAK on Windows) sets `stop`, on the main thread only; returns what puts the old handlers back."""
    if threading.current_thread() is not threading.main_thread():
        return lambda: None
    old = {}
    for name in ("SIGTERM", "SIGBREAK"):
        number = getattr(signal, name, None)
        if number is None:
            continue
        try:
            old[number] = signal.signal(number, lambda signum, frame: stop.set())
        except (OSError, ValueError):
            continue

    def restore() -> None:
        for number, was in old.items():
            try:
                signal.signal(number, was)
            except (OSError, ValueError, TypeError):
                pass

    return restore


def serve_front(db_path: Path, port: int = 8765, open_browser: bool = True, log=None,
                stop: threading.Event | None = None) -> None:
    """The chart app: its page here, its data through the integrator it links (never started from here), its
    login held here. On `port` (0, any free one, is a test's); a port something else answers on is refused
    (PortTaken), never traded for another (the user, 2026-11-14: "never provide ports for anything else").
    Until Ctrl+C or `stop` is set, or (0.2.5) SIGTERM or its stop event (Windows); then it ends in good order: the
    server shut down, the charts app it holds stopped (its login, what it started)."""
    from ..stamped import console, timed

    log = log or terminal.log_for(db_path, "charts")  # (0.2.35, D23 T42: until then log_to's shim)
    with timed(log, "front: its objects built"):  # the front and the login it holds made (liminal-libs 1.115.0)
        front = Front(db_path, log)
    stop = stop or threading.Event()
    if port and web.listening(port):  # a bind alone cannot tell on Windows (web.listening)
        terminal.say(log, "error", f"front: port {port} is taken (something else answers there): the chart app is not "
                                   "started, nor on another port")
        raise PortTaken(front.charts, port)
    try:
        httpd = ThreadingHTTPServer(("127.0.0.1", port), make_front_handler(front))
    except OSError as e:
        terminal.say(log, "error", f"front: port {port} could not be had ({e}): the chart app is not started, nor on "
                                   "another port")
        raise PortTaken(front.charts, port, e) from None
    url = f"http://127.0.0.1:{httpd.server_address[1]}/"
    front.url = url.rstrip("/")
    front.charts.served = url  # where the login it holds says it is (under /login/)
    log(f"front: the chart's page at {url}, its data through the integrator")
    console("charts")(f"chart app running at {url}, its data through the integrator  (Ctrl+C to stop)")
    if open_browser:
        threading.Timer(0.5, webbrowser.open, args=(url,)).start()

    def stopping() -> None:
        stop.wait()
        httpd.shutdown()

    threading.Thread(target=stopping, name="front-stop", daemon=True).start()
    event = stop_event()
    if event is not None:
        threading.Thread(target=_watch, args=(event, stop, log), name="front-stop-event", daemon=True).start()
    restore = _on_sigterm(stop)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        restore()
        httpd.server_close()
        front.close()
        log("front: ended")
