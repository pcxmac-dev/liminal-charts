from __future__ import annotations

import os
import socket
import threading
import time
from datetime import date
from http.server import ThreadingHTTPServer
from typing import Iterator

import pytest

from liminal_libs import live, provenance
from liminal_libs import web as _libs_web
from liminal_libs.errors import NotEntitled
from liminal_libs.models import Exchange, Instrument, country
from liminal_libs.sources.base import DataSource
from liminal_libs.storage import Store

REAL_CODE_VERSION = provenance.code_version  # the real one, taken before any test (_no_git_for_provenance)


@pytest.fixture(autouse=True, scope="session")
def plugins_as_installed_packages():
    """The suite sees the plugins as installed packages (their entry points), which a test's fakes
    stand in for (test_plugins.py: `installed`), not through the workspace's plugin directory beside
    this checkout (liminal_libs.layout.plugins_dir: the real plugins would load next to the fakes).
    tests/test_workspace.py covers that loading on its own."""
    import os
    import tempfile
    from pathlib import Path

    from liminal_libs import layout
    from liminal_libs.sources import registry

    before = os.environ.get(layout.PLUGINS_VAR)
    os.environ[layout.PLUGINS_VAR] = str(Path(tempfile.gettempdir()) / "liminal-tests-no-plugin-directory")
    registry._providers = None
    yield
    if before is None:
        os.environ.pop(layout.PLUGINS_VAR, None)
    else:
        os.environ[layout.PLUGINS_VAR] = before
    registry._providers = None


@pytest.fixture(autouse=True)
def no_saved_keys(monkeypatch):
    """Tests never read the user's real API keys: neither the saved user environment variables nor
    the process's own (a shell started after the keys were saved has them), for every provider
    plugin's keys and plans. A test that wants one sets it."""
    from liminal_libs import config
    from liminal_libs.sources.registry import variables

    monkeypatch.setattr(config, "saved_user_keys", lambda: {})
    for name in variables():
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def _nothing_kept_in_this_users_environment(monkeypatch):
    """Every test (0.2.18, Monday list item 12; the platform's suite has had its own since 2026-11-26, when two
    stand-in plugins' grants were found in the user's real environment): the charts app given no login holds the
    user's environment (EnvironmentLogin), and the Plugins view saves a plan or a key as one of the user's environment
    variables (ChartApp.set_plan, set_key: config.save_user_variable); on Windows both keep it in this user's
    Environment key in the registry (liminal_libs.config.UserEnvironment.save), so a test that saved one there would
    write this user's real variables (the tests of set_plan stand in for _save_variable, each its own). In a test it
    is kept in this process's environment alone, and that is undone when the test ends. A stand-in registry a test
    hands the code is written as before, and off Windows nothing changes."""
    if os.name != "nt":
        return
    from liminal_libs import config

    save = config.UserEnvironment.save

    def kept_here(self, name, value):
        if not self.real:
            return save(self, name, value)  # a test's stand-in registry
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)

    monkeypatch.setattr(config.UserEnvironment, "save", kept_here)


@pytest.fixture(autouse=True)
def _no_git_for_provenance():
    """Every test (0.2.19, Monday list item 12's follow-up; the library's suite has had its own since 1.112.5): a
    derived result records the code that computed it (liminal_libs.provenance.code_version: `git rev-parse` and `git
    status` on the library's own checkout, asked once a process), so the first test of a run to record one
    (test_activity's sync, or test_open_findings' recorder, by the order) started git for real, twice. A test's code
    version is a stand-in's ("test"): no test starts git for it (tests/test_no_process.py). It is put in place apart
    from the test's own monkeypatch, which a test may undo half way (test_review_fetcher's failing build did, and its
    rebuild then asked git); a test reads the real one, git stood in for, as REAL_CODE_VERSION.__wrapped__ (unwrapped:
    its once-a-process memory left alone)."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(provenance, "code_version", lambda: "test")
        yield


@pytest.fixture(autouse=True)
def no_found_limits(monkeypatch):
    """A feed's limiter keeps inside the limits its servers' headers gave on its account's last
    scans, read from the database the settings name (registry.found_limits): tests never read the
    real one's; test_plugins.py tests the reading on its own."""
    from liminal_libs.sources import registry

    monkeypatch.setattr(registry, "found_limits", lambda name, settings: [])


@pytest.fixture(autouse=True)
def installed_plugins_seen_fakes_forgotten():
    """The suite runs with the plugin packages released on their own installed beside the app
    (pyproject.toml's `plugins` extra; CI installs `.[dev,plugins]`), as the user's app does: with
    every plugin leaving sources/plugins/ (2026-11-01), their records are the fixtures where a test
    names a feed. A plugin's own tests are in its repository. A test's fake entry points
    (test_plugins.py: `installed`) are forgotten before the next test: the plugins are found again."""
    from liminal_libs.sources import registry

    if registry._providers is not None and any(
            not p.origin.startswith(("built in", "package: plugin-", "plugins/plugin-"))
            for p in (*registry._providers.values(), *registry._publishers.values())):
        registry._providers = None


@pytest.fixture(autouse=True)
def no_agency_requests(monkeypatch):
    """Tests never read the publishers' real feeds: the hourly sync without a recorder reads them
    (cli._fetch_gov, publications.run_due), and the Plugins view's Recheck (recheck_now);
    test_publications.py drives publications.Reader with fake answers instead."""
    from liminal_charts import cli
    from liminal_libs import publications

    monkeypatch.setattr(cli, "_fetch_gov", lambda settings, log, force=False: None)
    monkeypatch.setattr(publications, "run_due", lambda settings, log, force=False, now=None: None)
    monkeypatch.setattr(publications, "recheck_now", lambda settings, name, log, wait_s=30.0: None)


@pytest.fixture(autouse=True)
def ui_preferences_apart(monkeypatch, tmp_path):
    """Tests never read or write the machine's UI preferences (the data folder's ui.json, which every app's page
    follows: the user's theme): each test has its own file (LIMINAL_UI_FILE), none until it saves one."""
    from liminal_libs import ui

    monkeypatch.setenv(ui.UI_VAR, str(tmp_path / "ui.json"))


@pytest.fixture(autouse=True)
def no_cached_movers():
    """The big movers are cached per process for a few minutes (collector.big_movers): each test
    starts without another test's."""
    from liminal_libs import collector

    collector._movers_cache.clear()


@pytest.fixture(autouse=True)
def read_only_restored():
    """cli.main sets the process's read-only mode from LIMINAL_READONLY: never left on for the next test."""
    from liminal_libs.storage import read_only, set_read_only

    was = read_only()
    yield
    set_read_only(was)


@pytest.fixture(autouse=True)
def tick_access_restored():
    """cli.main sets the process's tick access from BARS_ONLY (off by default): a test that runs a
    command must not leave the stores of the tests after it unable to open tick files."""
    from liminal_libs.storage import set_tick_access, tick_access

    was = tick_access()
    yield
    set_tick_access(was)


@pytest.fixture(autouse=True)
def no_stop_events_or_signals(monkeypatch, tmp_path):
    """0.2.5 (Monday list item 38): tests never open, set or wait on a real stop event (the apps' named events on
    Windows), never end a process through the lifecycle (its table, killer and ledger are stand-ins: a stand-in Popen's
    made-up id may be a real process's), and never leave a test's SIGTERM handler behind. A test that wants the real
    StopEvent class gives it a stand-in kernel32."""
    import signal

    from liminal_libs import lifecycle

    class Never:
        def __init__(self, name, k32=None):
            self.name = name

        def is_set(self):
            return False

        def close(self):
            pass

    monkeypatch.setattr(lifecycle, "StopEvent", Never)
    monkeypatch.setattr(lifecycle, "set_stop_event", lambda name, k32=None: False)
    monkeypatch.setenv(lifecycle.LEDGER_VAR, str(tmp_path / "processes.json"))
    old = {n: signal.getsignal(getattr(signal, n)) for n in ("SIGTERM", "SIGBREAK") if hasattr(signal, n)}
    table = lifecycle.FakeTable()
    with lifecycle.standins(table=table, killer=table, ledger=lifecycle.MemoryLedger()):
        yield
    for n, was in old.items():
        signal.signal(getattr(signal, n), was)
    with lifecycle._MINE_LOCK:
        lifecycle._MINE.clear()


@pytest.fixture(autouse=True)
def no_recorders(monkeypatch, tmp_path):
    """Tests never start the live recorder: `sync` would start a real detached process (with real
    exchange connections) pointed at the test's temporary folder."""
    monkeypatch.setenv("LIVE_CRYPTO", "off")
    monkeypatch.setenv("LIVE_STOCKS", "off")
    monkeypatch.setenv("LIMINAL_LIVE_LOCK", str(tmp_path / "machine-live.lock"))  # never the real machine's
    monkeypatch.setattr(live, "attach", lambda db_path, log=print: None)  # nor attach to (and so start) one
    # Nor see or end the machine's processes: a test recorder holding its locks reaps "other"
    # recorders (live.reap_strays), and once ended the user's real one.
    from liminal_libs import proc

    monkeypatch.setattr(proc, "processes", lambda: [])

    def no_terminate(pid):
        raise AssertionError(f"a test tried to end process {pid}")

    monkeypatch.setattr(proc, "terminate", no_terminate)
    # Nor start one from the chart app (resuming fetching starts a sync, a scan, a build): a test
    # that resumed once started a real sync on the user's database. A test that wants to see what
    # would start replaces Popen on this stand-in.
    import subprocess
    from types import SimpleNamespace

    from liminal_charts.gui import server

    def no_spawn(args, **kw):
        raise AssertionError(f"a test tried to start a process: {args}")

    monkeypatch.setattr(server, "subprocess", SimpleNamespace(
        Popen=no_spawn, DEVNULL=subprocess.DEVNULL, PIPE=subprocess.PIPE, CREATE_NO_WINDOW=0))
    # Nor from the command line: the hourly sync starts each feed's run in a process of its own
    # (cli.start_feed), and a test's `sync` once started five, which sent Alpaca two requests on the
    # user's keys. A test that wants to see which would start replaces start_feed.
    from liminal_charts import cli

    monkeypatch.setattr(cli, "start_feed", lambda name, db_path: no_spawn(["host", f"feed-{name}"]))
    monkeypatch.setattr(cli, "start_history", lambda db_path: no_spawn(["host", "history"]))
    # Nor start, see or write to a MongoDB server: one may run on this machine with the user's
    # documents. Mongo is "not installed" unless a test installs its stand-in (tests/test_stores.py).
    from liminal_libs import mongo

    monkeypatch.setattr(mongo, "_spawn", no_spawn)
    monkeypatch.setattr(mongo, "binary", lambda: None)
    monkeypatch.setattr(mongo, "running", lambda timeout_ms=500: False)
    monkeypatch.setattr(mongo, "_alive", [0.0, False])  # a ping's answer kept a few seconds: never a test's before

    def no_server(*a, **k):
        raise AssertionError("a test tried to reach the MongoDB server")

    monkeypatch.setattr(mongo, "client", no_server)
    monkeypatch.setattr(mongo, "database", no_server)
    # Nor start a resident host (host.py: the recorder, Mongo's keeper, a feed's run as its own
    # process), nor attach to the user's: the pipes' key and sockets live in the test's own folder.
    from liminal_libs import host

    monkeypatch.setenv("LIMINAL_IPC_DIR", str(tmp_path / "ipc"))
    monkeypatch.setattr(host, "start_host", lambda name, db_path: no_spawn(["host", name]))
    monkeypatch.setattr(host, "attach_or_start", lambda name, db_path, log=print: None)  # no host answers a test


class FakeResponse:
    def __init__(self, status: int = 200, body: dict | None = None, headers: dict | None = None):
        self.status_code = status
        self._body = body or {}
        self.headers = headers or {}
        self.text = str(body)

    def json(self) -> dict:
        return self._body


class FakeSession:
    """Returns queued responses and records every request."""

    def __init__(self, responses: list[FakeResponse]):
        self.responses = list(responses)
        self.calls: list[tuple[str, dict | None, dict]] = []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append((url, params, headers))
        return self.responses.pop(0)


class FakeSource(DataSource):
    """In-memory source: entitlements and data are configured per test."""

    name = "fake"

    def __init__(self, entitled=("trades", "second", "minute"), trades=None, bars=None, budget=None,
                 listing: Instrument | None = None):
        self.entitled = set(entitled)
        self.listing = listing
        self.instrument_calls = 0
        self.trades = sorted(trades or [], key=lambda t: t["sip_timestamp"])
        self.bars = bars or {}
        self.budget = budget
        self._requests = 0
        self.trade_calls: list[dict] = []

    def _spend(self):
        from liminal_libs.errors import BudgetExhausted

        if self.budget is not None and self._requests >= self.budget:
            raise BudgetExhausted("fake cap")
        self._requests += 1

    @property
    def requests_made(self) -> int:
        return self._requests

    def is_entitled(self, resolution, ticker, asset="stock"):
        self._spend()
        self.probed = getattr(self, "probed", []) + [(resolution, ticker, asset)]
        return resolution in self.entitled

    def trade_pages(self, ticker, gte_ns=None, lt_ns=None, descending=False, page_size=2) -> Iterator[list[dict]]:
        if "trades" not in self.entitled:
            self._spend()
            raise NotEntitled(403, "no trades")
        self.trade_calls.append({"gte": gte_ns, "lt": lt_ns, "desc": descending})
        rows = [
            t for t in self.trades
            if (gte_ns is None or t["sip_timestamp"] >= gte_ns) and (lt_ns is None or t["sip_timestamp"] < lt_ns)
        ]
        if descending:
            rows = rows[::-1]
        for i in range(0, max(len(rows), 1), page_size):
            self._spend()
            yield rows[i:i + page_size]

    def bar_pages(self, ticker, start, end, timespan, multiplier=1, descending=False, asset="stock"):
        self._spend()
        self.bar_calls = getattr(self, "bar_calls", []) + [(ticker, start, end, timespan, asset)]
        if timespan not in self.entitled and timespan not in ("day", "hour"):
            raise NotEntitled(403, "no " + timespan)
        key = timespan if multiplier == 1 else f"{timespan}:{multiplier}"
        src = self.bars.get((ticker, key), self.bars.get(key, []))
        yield list(src)

    frames: tuple = ()  # the time frames above a minute it sends (native_frames)

    def native_frames(self, asset):
        return self.frames

    def exchanges(self):
        self._spend()
        return [Exchange("fake", 4, "Nasdaq", country("US"), mic="XNAS"), Exchange("fake", 12, "NYSE Arca", country("US"))]

    def instrument(self, ticker, resolve_exchange=True):
        self._spend()
        self.instrument_calls += 1
        return self.listing or Instrument(ticker)

    def market_daily(self, day: date):
        self._spend()
        return []


@pytest.fixture
def store():
    s = Store(":memory:")
    yield s
    s.close()


@pytest.fixture
def answered_after_its_body():
    """ask(port, path, headers=None) -> (waited, status): a write sent to a server of a test's in two parts, the second
    held back a moment: whether nothing at all came back before the whole of it was sent, and the status that came
    then. A server that refuses a write reads its body first: answered and closed with the body unread, a connection is
    reset on Windows and the answer lost (liminal-libs 1.61.1). Many large writes sent in the hope that one is lost
    say so most runs; this says so every run, on every system."""
    def ask(port: int, path: str, headers: dict | None = None, wait: float = 0.3) -> tuple[bool, int]:
        body = b'{"pad": "' + b"x" * 4000 + b'"}'
        lines = {"Host": f"127.0.0.1:{port}", "Content-Type": "application/json", "Content-Length": str(len(body)),
                 **(headers or {})}
        head = f"POST {path} HTTP/1.1\r\n" + "".join(f"{name}: {value}\r\n" for name, value in lines.items()) + "\r\n"
        with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
            s.sendall(head.encode() + body[:100])
            s.settimeout(wait)
            try:
                s.recv(1)
                return False, 0  # an answer, or its end, with most of the body still to come
            except TimeoutError:
                pass  # nothing yet: the server is reading
            except OSError:
                return False, 0  # reset: answered and closed with the body unread
            s.settimeout(5)
            s.sendall(body[100:])
            answer = b""
            while b"\r\n" not in answer:
                chunk = s.recv(4096)
                if not chunk:
                    break
                answer += chunk
        return True, int(answer.split()[1]) if answer else 0
    return ask


CHUNKED = b"2\r\n{}\r\n0\r\n\r\n"  # a body by chunks: {} in one chunk, then the last (an empty one)


@pytest.fixture
def unread_after_the_answer():
    """ask(handler_class, path, method="POST", head="Transfer-Encoding: chunked", late=CHUNKED, headers=None) ->
    (status, body, left): a write to a server of `handler_class` (in a thread, port 0), in order, with no race: its
    head goes alone (`head`: the line that says its body's length, or its Transfer-Encoding; `headers` beside it) and
    its answer is read by its length; then `late` (its body, still arriving after the answer) and the client's end;
    only then does the server's handler, about to close, look at what is unread there. Returns the answer's status and
    body (bytes), and what the handler found: [b""] when nothing was unread and the client had ended, else the bytes,
    or the error. Answered and closed with a body unread, or still arriving, a connection is reset on Windows and the
    answer may be lost (liminal-libs 1.112.1 reads such a body after a refusal's answer). The look is waited for: a
    ThreadingHTTPServer's handlers are daemon threads, which its server_close does not wait for."""
    def ask(handler_class, path: str, method: str = "POST", head: str = "Transfer-Encoding: chunked",
            late: bytes = CHUNKED, headers: dict | None = None) -> tuple[int, bytes, list]:
        sent, looked, left = threading.Event(), threading.Event(), []

        class Peeking(handler_class):
            def finish(self):
                try:
                    sent.wait(5)
                    self.connection.settimeout(2)
                    left.append(self.connection.recv(65536, socket.MSG_PEEK))
                except OSError as e:
                    left.append(e)
                finally:
                    looked.set()
                super().finish()

        server = ThreadingHTTPServer(("127.0.0.1", 0), Peeking)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        port = server.server_address[1]
        lines = {"Host": f"127.0.0.1:{port}", "Content-Type": "application/json", **(headers or {})}
        client = socket.create_connection(("127.0.0.1", port), timeout=5)
        answer = client.makefile("rb")
        try:
            client.sendall((f"{method} {path} HTTP/1.1\r\n" + "".join(f"{name}: {value}\r\n" for name, value in
                                                                       lines.items()) + f"{head}\r\n\r\n").encode())
            status, size = int(answer.readline().split()[1]), 0
            while line := answer.readline().strip():
                name, _, value = line.decode("latin-1").partition(":")
                size = int(value) if name.lower() == "content-length" else size
            body = answer.read(size)
            client.sendall(late)  # the body, still arriving after the answer
            client.shutdown(socket.SHUT_WR)  # and the client's end
        finally:
            sent.set()
            answer.close()
            client.close()
            looked.wait(10)
            server.shutdown()
            server.server_close()
        return status, body, left
    return ask


@pytest.fixture
def too_slow(monkeypatch):
    """ask(handler_class, path, headers=None) -> (status, body, seconds): a write to a server of `handler_class` (in a
    thread, port 0) that says 10 bytes and sends 3, then nothing, its connection kept open; the library's time for a
    body (web.LINGER_SECONDS) is 0.3 s here. Returns the answer's status and body (bytes), and how long it took to
    come (0.2.22: a body that is used comes whole within that time, or is refused 408, web.read_body)."""
    monkeypatch.setattr(_libs_web, "LINGER_SECONDS", 0.3)

    def ask(handler_class, path: str, headers: dict | None = None) -> tuple[int, bytes, float]:
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler_class)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        port = server.server_address[1]
        lines = {"Host": f"127.0.0.1:{port}", "Content-Type": "application/json", "Content-Length": "10",
                 **(headers or {})}
        client = socket.create_connection(("127.0.0.1", port), timeout=10)
        answer = client.makefile("rb")
        try:
            began = time.monotonic()
            client.sendall((f"POST {path} HTTP/1.1\r\n" + "".join(f"{name}: {value}\r\n" for name, value in
                                                                  lines.items()) + "\r\n").encode() + b"abc")
            status, size = int(answer.readline().split()[1]), 0
            while line := answer.readline().strip():
                name, _, value = line.decode("latin-1").partition(":")
                size = int(value) if name.lower() == "content-length" else size
            return status, answer.read(size), time.monotonic() - began
        finally:
            answer.close()
            client.close()
            server.shutdown()
            server.server_close()
    return ask


@pytest.fixture(autouse=True)
def logins_apart(monkeypatch, tmp_path):
    """Tests never open the machine's real logins nor reach its real apps: the logins the apps include (the charts',
    the integrator's) are off unless a test turns one on with a stand-in class, a login a test makes keeps its users in
    the test's own folder, and the platform the front links is none unless a test gives a stand-in's address (the
    user's own platform may answer at 8775)."""
    monkeypatch.setenv("LIMINAL_CHARTS_LOGIN", "none")
    monkeypatch.setenv("LIMINAL_INTEGRATOR_LOGIN", "none")
    monkeypatch.setenv("LIMINAL_LOGIN_DIR", str(tmp_path / "login"))
    monkeypatch.setenv("LIMINAL_PLATFORM_URL", "none")


class Said:
    """A log stand-in that tells when a server's ready line comes (a line starting with `prefix`). A wait for it blocks
    on an event that line sets, or the server's end (`ended`), never on a deadline a slow runner can miss (CI
    windows-3.14, 2026-11-24: a 5 s poll for the URL line ran out and the test failed on an IndexError). Its bound is a
    last resort only, and it fails with what was said."""

    BOUND_S = 60.0

    def __init__(self, prefix: str):
        self.prefix, self.lines, self._came = prefix, [], threading.Event()

    def __call__(self, line: str) -> None:
        self.lines.append(line)
        if line.startswith(self.prefix):
            self._came.set()

    def ended(self) -> None:
        """The server returned (or failed): a wait for its line ends now, and says it never came."""
        self._came.set()

    def line(self, within: float = BOUND_S) -> str:
        if not self._came.wait(within):
            raise AssertionError(f"no line starting {self.prefix!r} within {within:g} s; said: {self.lines}")
        for m in self.lines:
            if m.startswith(self.prefix):
                return m
        raise AssertionError(f"the server ended before a line starting {self.prefix!r}; said: {self.lines}")

    def port(self, within: float = BOUND_S) -> int:
        """The port of the URL the ready line names (http://127.0.0.1:<port>/)."""
        return int(self.line(within).split("http://127.0.0.1:", 1)[1].split("/", 1)[0])


@pytest.fixture
def said():
    """Said, the log stand-in a test hands a server it serves in a thread, to wait for its ready line."""
    return Said


def joined(thread: threading.Thread, what: str, within: float = Said.BOUND_S) -> None:
    """A served thread waited for to its end (a bound only as a last resort), failing with what did not end."""
    thread.join(within)
    assert not thread.is_alive(), f"{what} did not end within {within:g} s"


@pytest.fixture
def join():
    """joined, for a test's served thread."""
    return joined


class Reached(AssertionError):
    """A process a test started for real (`no_process`): an assertion's failure, which no `except OSError` or
    `except SubprocessError` in the code under test takes for a program that is not there."""


@pytest.fixture
def no_process():
    """A test that asks for it fails if the code under test starts a process for real (0.2.19, Monday list item 12's
    follow-up; for processes what the library's `no_outside` is): subprocess.Popen (a class still, so a class made of
    it can be made) and what it starts with (_winapi.CreateProcess on Windows, the fork_exec elsewhere), os.system,
    os.startfile, os.spawn*, os.exec* and os.posix_spawn*, each refused with `Reached` and noted; and the test fails
    at its end if something caught the refusal all the same. It bites where the code looks the names up when it runs
    (`subprocess.run` does); yields the starts refused, so the guard's own test can clear what it started on purpose.
    Its stand-ins are its own, apart from the test's monkeypatch: a test's monkeypatch.undo() leaves them in place."""
    with pytest.MonkeyPatch.context() as monkeypatch:
        reached = yield from _refusing(monkeypatch)
    assert not reached, f"the test started a process for real: {reached}"


def _refusing(monkeypatch):
    import subprocess

    reached: list[str] = []

    def refuse(what):
        def stand_in(*args, **kwargs):
            reached.append(f"{what} {args[:1]!r}"[:300])
            raise Reached(f"the test started a process for real ({what}): give the code a stand-in")
        return stand_in

    class Refused(subprocess.Popen):
        def __init__(self, *args, **kwargs):  # refused before anything is started
            refuse("subprocess.Popen")(*args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", Refused)
    if os.name == "nt":
        import _winapi

        monkeypatch.setattr(_winapi, "CreateProcess", refuse("_winapi.CreateProcess"))
    else:
        import _posixsubprocess

        monkeypatch.setattr(_posixsubprocess, "fork_exec", refuse("_posixsubprocess.fork_exec"))
        if hasattr(subprocess, "_fork_exec"):
            monkeypatch.setattr(subprocess, "_fork_exec", refuse("subprocess._fork_exec"))
    for name in ("system", "startfile", "spawnv", "spawnve", "spawnvp", "spawnvpe", "execv", "execve", "posix_spawn",
                 "posix_spawnp"):
        if hasattr(os, name):
            monkeypatch.setattr(os, name, refuse(f"os.{name}"))
    yield reached
    return reached


@pytest.fixture
def own_log(tmp_path, monkeypatch):
    """The process's Terminal writes its records under `tmp_path/log`, started anew for the test and ended after it
    (liminal-libs 1.116.0, D23; pinned: an unpinned test process never writes the folder its environment names). The
    commands start their Terminals, and its bridges, themselves (0.2.35: no install_logs); the library's test guard
    ends it after every test."""
    from liminal_libs import logbook

    logbook.terminal_end()
    monkeypatch.setenv("LIMINAL_LOG_DIR", str(tmp_path / "log"))
    monkeypatch.setenv("LIMINAL_LOG_PINNED", "1")
    yield tmp_path / "log"
    logbook.terminal_end()
