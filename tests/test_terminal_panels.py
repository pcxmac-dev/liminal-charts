"""0.2.35 (D23 T42; Desktop/planning/logs/2026-12-03/net-logging/design-v2-final.md, §1.2, §5.3 and N10 (a)): the
charts' processes and command lines as Terminals, their lines their emitters' (no Logger, no log_to), the failure lines
leveled, and the log panels read by source for the login's admin alone (which also mends the Linux suite's frozen
panels, the T37 review's L12). No process starts and no port opens: a request is handed to a handler object made
without a socket; every log folder is the test's own; each test fails with its change undone
(logs/2026-12-05/t42/undo.log)."""
from __future__ import annotations

import http.client
import io
import json
import signal
import sys
from argparse import Namespace
from pathlib import Path
from types import SimpleNamespace

import pytest

from liminal_libs import logbook, logs
from liminal_libs.config import ConfigError, load_settings
from liminal_libs.logbook import bridges, recent, records
from liminal_libs.storage import Store

from liminal_charts import cli, terminal
from liminal_charts.gui import activity, front as front_mod, logpanel, queue, server

from .test_stopping import K32, RealStopEvent, _until  # (imported as the suite is collected: the real StopEvent)

REAL_FETCH_GOV = cli._fetch_gov  # (taken before the conftest stands one in for every test: no agency is asked)


def _rows(where: Path) -> list[dict]:
    out = []
    for p in sorted(where.rglob("*.jsonl")):
        out += [json.loads(x) for x in p.read_text("utf-8").splitlines() if x.strip()]
    return out


def _recs(where: Path) -> list[dict]:
    logbook.flush(5.0)
    return [r for r in _rows(where) if "seq" in r and "level" in r]


def _said(where: Path) -> list[tuple[str, str]]:
    return [(r["level"], r["msg"]) for r in _recs(where)]


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "data" / "liminal.db"
    path.parent.mkdir()
    Store(path).close()
    return path


# -- the Terminals -----------------------------------------------------------------------------------------------------
def test_each_way_in_is_a_terminal_of_its_own():
    """D23's source table: the chart app (gui) app-charts; a host its own (the fetcher host-fetcher); every other
    command app-charts with the command in its fields; the integrator's own command lines are its own."""
    who = {c: terminal.identity(Namespace(command=c, name=n)) for c, n in (("gui", None), ("sync", None),
                                                                            ("history", None), ("fetcher", None),
                                                                            ("service", None))}
    assert (who["gui"].source, who["gui"].kind, who["gui"].fields) == ("app-charts", "app", {})
    assert (who["sync"].source, who["sync"].kind, who["sync"].fields) == ("app-charts", "command", {"command": "sync"})
    assert who["history"].fields == {"command": "history"}
    assert who["fetcher"] is None and who["service"] is None
    host = terminal.identity(Namespace(command="host", name="feed-massive"))
    assert (host.source, host.kind) == ("host-feed-massive", "host")
    assert terminal.identity(Namespace(command="host", name="fetcher")).source == "host-fetcher"


def test_a_line_is_its_terminals_record_named_by_its_source_and_printed_once(tmp_path, own_log, capsys):
    """`_log` is the process's Terminal's emitter (no Logger): one record of its source, at its level, printed once in
    logs.line's form, the old file beside the database named in the process file's header and never written."""
    log = cli._log(tmp_path / "liminal.db", "sync")
    assert isinstance(log, logbook.Emitter) and not isinstance(log, logs.Logger)
    log("sync massive: 3 rows saved")
    terminal.say(log, "warn", "sync massive: stopped")
    printed = capsys.readouterr().out.splitlines()
    assert [logs.parse(x).text for x in printed] == ["sync massive: 3 rows saved", "sync massive: stopped"]
    assert {logs.parse(x).source for x in printed} == {"app-charts"}
    assert _said(own_log) == [("info", "sync massive: 3 rows saved"), ("warn", "sync massive: stopped")]
    head = _rows(own_log)[0]
    assert recent.key_of(tmp_path / "logs" / "liminal.log") in head["legacy"]
    assert not (tmp_path / "logs").exists()  # nothing written beside the database


def test_say_hands_a_plain_callable_the_text_alone():
    got = []
    terminal.say(got.append, "error", "a line")
    assert got == ["a line"]


class _Tty(io.StringIO):
    """A person's console (the Terminal echoes its records to a stdout that is a terminal when it starts)."""

    def isatty(self) -> bool:
        return True


def _main_failures():
    from liminal_libs.storage.common import Behind
    from liminal_libs.storage.feeds import TicksBlocked
    from liminal_libs.storage.link import LinkError

    return [(ConfigError("LIMINAL_DB is not a path"), "config error: LIMINAL_DB is not a path"),
            (TicksBlocked("bars-only: this process opens no tick file"), "bars-only: this process opens no tick file"),
            (Behind("the database is behind this software: brought up to date on its own system"),
             "the database is behind this software: brought up to date on its own system"),
            (LinkError("the link to the data's system is down"), "the link to the data's system is down")]


@pytest.mark.parametrize("raised,said", _main_failures(), ids=["config", "ticks", "behind", "link"])
def test_the_command_line_starts_its_terminal_before_its_settings(own_log, monkeypatch, raised, said):
    """A failure before or at the settings (each of main's: the configuration, bars-only ticks, a database behind, the
    link) is a record too: printed once on stderr for the person, kept as one error record, and never echoed again to
    a person's console (the T42 review's m1 and m2)."""
    tty, err = _Tty(), io.StringIO()
    monkeypatch.setattr(sys, "stdout", tty)
    monkeypatch.setattr(sys, "stderr", err)
    monkeypatch.setattr(cli, "load_settings", lambda: (_ for _ in ()).throw(raised))
    assert cli.main(["status"]) == 2
    rec = [r for r in _recs(own_log) if said in r.get("msg", "")]
    logbook.terminal_end()
    assert err.getvalue().count(said) == 1 and said not in tty.getvalue()
    assert [(r["source"], r["level"], r["msg"], r.get("fields")) for r in rec] == [
        ("app-charts", "error", said, {"command": "status"})]


def test_a_windowless_command_lines_failure_is_one_record(own_log, monkeypatch):
    """A host the fetcher starts has no stdout or stderr (pythonw): the Terminal's bridge takes what it prints as
    records, so main's own print of its failure is left out there and its one record is the error (m1: two before,
    an info and an error)."""
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    monkeypatch.setattr(cli, "load_settings", lambda: (_ for _ in ()).throw(ConfigError("LIMINAL_DB is not a path")))
    assert cli.main(["host", "feed-massive"]) == 2
    rec = [r for r in _recs(own_log) if "LIMINAL_DB" in r.get("msg", "")]
    logbook.terminal_end()
    assert [(r["source"], r["level"], r["msg"]) for r in rec] == [
        ("host-feed-massive", "error", "config error: LIMINAL_DB is not a path")]


def test_a_feeds_plugin_writes_its_own_records_in_its_run(db, own_log, monkeypatch):
    """D23 §7's T42 check (the T42 review's m4): in a feed's run what its plugin writes through the current emitter
    is plugin-<feed>'s, its app the host's; the host's own lines stay the host's, and after the run the current
    emitter is the process's own again."""
    from liminal_libs import killswitch
    from liminal_libs.storage import link

    settings = load_settings(env={"LIMINAL_DB": str(db), "MASSIVE_API_KEY": "k"}, env_file=None)
    monkeypatch.setattr(link, "clock_off", lambda path: None)
    monkeypatch.setattr(killswitch, "killed", lambda store, source, what: None)
    monkeypatch.setattr(cli, "_PROCESS", ["host-feed-massive"])
    fetched = SimpleNamespace(requests_made=0, fetch=lambda: logbook.CURRENT("massive: 3 bars fetched"))
    monkeypatch.setattr(cli, "build_source", lambda name, s, request_budget: fetched)
    with cli.api_run(Namespace(source="massive"), settings, "sync") as (source, _, log):
        source.fetch()
        log("sync massive: 3 rows saved")
    logbook.CURRENT("after the run")
    said = {r["msg"]: r for r in _recs(own_log)}
    assert (said["massive: 3 bars fetched"]["source"], said["massive: 3 bars fetched"].get("app")) == (
        "plugin-massive", "host-feed-massive")
    assert said["sync massive: 3 rows saved"]["source"] == "host-feed-massive"
    assert said["after the run"]["source"] == "host-feed-massive"


def test_the_old_file_named_is_this_systems_own_beside_another_systems_data(tmp_path, own_log, monkeypatch):
    """Inside WSL on Windows' data a process's header names logs/liminal-linux.log (the file its panels read after
    the records), never Windows' liminal.log (the T42 review's n10)."""
    monkeypatch.setattr(logs, "_another_systems", lambda path: True)
    monkeypatch.setattr(logs, "_system", lambda: "linux")
    terminal.log_for(tmp_path / "liminal.db", "sync")("a line")
    logbook.flush(5.0)
    named = {p for r in _rows(own_log) for p in (r.get("legacy") or [])}
    assert named == {recent.key_of(tmp_path / "logs" / "liminal-linux.log")}


# -- the failure lines, leveled (D23 §5.3: no level guessed from the words) --------------------------------------------
def test_a_run_that_cannot_begin_or_is_stopped_says_so_by_its_level(db, own_log, monkeypatch):
    from liminal_libs import collector, killswitch
    from liminal_libs.errors import SourceError
    from liminal_libs.storage import link

    settings = load_settings(env={"LIMINAL_DB": str(db), "MASSIVE_API_KEY": "k"}, env_file=None)
    monkeypatch.setattr(link, "clock_off", lambda path: "the clocks disagree")
    with pytest.raises(cli.Busy):
        with cli.api_run(Namespace(source="massive"), settings, "sync"):
            pass
    monkeypatch.setattr(link, "clock_off", lambda path: None)
    monkeypatch.setattr(killswitch, "killed", lambda store, source, what: {"until": "2099-01-01T00:00", "why": "x"})
    with cli.api_run(Namespace(source="massive"), settings, "sync") as (source, _, _):
        assert source is None
    monkeypatch.setattr(killswitch, "killed", lambda store, source, what: None)
    monkeypatch.setattr(killswitch, "strike", lambda *a, **k: None)
    monkeypatch.setattr(cli, "build_source", lambda name, s, request_budget: SimpleNamespace(requests_made=0))
    with cli.api_run(Namespace(source="massive"), settings, "sync"):
        raise collector.StopRun("the plan's window is full")
    with cli.api_run(Namespace(source="massive"), settings, "sync"):
        raise SourceError(403, "the server said no")
    said = _said(own_log)
    assert ("warn", "massive: the clocks disagree") in said
    assert any(lv == "warn" and m.startswith("massive: killed until") for lv, m in said)
    assert ("warn", "stopped: the plan's window is full") in said
    assert any(lv == "error" and m.startswith("error: ") and "the server said no" in m for lv, m in said)


def test_the_syncs_extras_failing_are_errors_with_their_tracebacks(db, own_log, monkeypatch):
    from liminal_libs import publications

    settings = load_settings(env={"LIMINAL_DB": str(db)}, env_file=None)
    monkeypatch.setattr(cli, "Store", lambda path: (_ for _ in ()).throw(OSError("the disk is gone")))
    cli._stores_pass(settings, cli._log(db, "sync"))
    monkeypatch.setattr(publications, "run_due", lambda *a, **k: (_ for _ in ()).throw(ValueError("bad feed")))
    REAL_FETCH_GOV(settings, cli._log(db, "gov"))
    got = {r["msg"]: r for r in _recs(own_log)}
    for msg, raised in (("stores: failed (OSError: the disk is gone)", "OSError"),
                        ("publications: failed (ValueError: bad feed)", "ValueError")):
        assert got[msg]["level"] == "error" and raised in got[msg]["exc"]


def test_a_feeds_failed_run_and_no_fetcher_are_said_by_their_levels(db, own_log, monkeypatch):
    settings = load_settings(env={"LIMINAL_DB": str(db)}, env_file=None)
    monkeypatch.setattr(cli, "attach_fetcher", lambda path, log: None)
    assert cli.dispatch(settings) == 0
    monkeypatch.setattr(cli, "api_run", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("it broke")))
    monkeypatch.setattr(cli, "_note_tier", lambda *a: None)
    args = Namespace(tickers=None, all_sources=False, source="massive")
    with pytest.raises(ConfigError):
        cli._sync(args, settings)
    said = {m: r for r in _recs(own_log) for m in [r["msg"]]}
    assert said["sync: no fetcher answered (and none could be started); nothing fetched"]["level"] == "warn"
    failed = said["sync massive: failed (it broke); next feed"]
    assert failed["level"] == "error" and "RuntimeError: it broke" in failed["exc"]


def test_history_without_duckdb_and_a_scan_that_fails_say_so(db, own_log, monkeypatch):
    from liminal_libs.sources import providers
    from liminal_libs.storage import history

    settings = load_settings(env={"LIMINAL_DB": str(db)}, env_file=None)
    monkeypatch.setattr(history, "available", lambda: False)
    assert cli.cmd_history(Namespace(action="run", feed=None, budget=1), settings) == 0
    p = providers()["massive"]
    monkeypatch.setattr(type(p), "has_scan", property(lambda self: True), raising=False)
    monkeypatch.setattr(p, "run_scan", lambda source, s: (_ for _ in ()).throw(KeyError("plan")), raising=False)
    with Store(db) as store:
        cli._scan("massive", object(), store, cli._log(db, "sync"), settings=settings)
    said = {r["msg"]: r for r in _recs(own_log)}
    assert said["history: duckdb is not installed here: every month stays in SQLite alone"]["level"] == "warn"
    scan = said["massive: capability scan failed (KeyError: 'plan')"]
    assert scan["level"] == "error" and "KeyError" in scan["exc"]


def test_a_host_that_cannot_run_says_so_as_an_error(db, own_log, monkeypatch):
    import builtins

    from liminal_libs import mongo

    settings = load_settings(env={"LIMINAL_DB": str(db)}, env_file=None)
    real = builtins.__import__

    def no_integrator(name, *a, **k):
        if name.startswith("liminal_integrator"):
            raise ImportError("not installed")
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", no_integrator)
    assert cli.cmd_host(Namespace(name="fetcher"), settings) == 2
    monkeypatch.setattr(builtins, "__import__", real)
    monkeypatch.setattr(mongo, "startable", lambda: (_ for _ in ()).throw(RuntimeError("no mongod here")))
    assert cli.cmd_host(Namespace(name="mongo"), settings) == 0
    said = dict((m, lv) for lv, m in _said(own_log))
    assert said[f"host fetcher: {cli.NO_INTEGRATOR}"] == "error"
    assert said["host mongo: no mongod here; not run"] == "error"


def test_a_host_asked_to_stop_before_it_served_says_so_as_a_warning(own_log, monkeypatch):
    from liminal_libs import lifecycle

    monkeypatch.setattr(lifecycle, "StopEvent", RealStopEvent)
    monkeypatch.setattr(cli, "STOP_LOOK_S", 0.01)
    k32, raised = K32(), []
    log = cli._log(None, "host-feed-massive")
    cli._host_answers_its_stop_event("feed-massive", "integrator", log, k32=k32, every=0.01,
                                     raise_signal=raised.append, getsignal=lambda s: signal.SIG_DFL, wait_s=0.05)
    k32.set = True
    want = (f"host feed-massive: asked to stop ({lifecycle.stop_event_name('integrator')}) before it served: left to "
            "its clients")
    assert _until(lambda: ("warn", want) in _said(own_log)) and raised == []


def test_the_fronts_own_log_is_its_terminals_when_it_is_given_none(db, own_log, monkeypatch):
    """serve_front without a `log` writes the charts' Terminal's records (the T42 review's n10)."""
    from liminal_libs.apps import PortTaken

    monkeypatch.setattr(front_mod.web, "listening", lambda port: True)
    with pytest.raises(PortTaken):
        front_mod.serve_front(db, port=1, open_browser=False)
    rec = [r for r in _recs(own_log) if r["msg"].startswith("front: port 1 is taken")]
    assert [(r["source"], r["level"]) for r in rec] == [("app-charts", "error")]


def test_a_broker_that_does_not_end_cleanly_is_a_warning(db, own_log):
    """A failure line (D23 §5.3): a warning in the frame's log (the T42 review's n7)."""
    with Store(db, check_same_thread=False) as store:
        app = server.ChartApp(store, settings=load_settings(env={"LIMINAL_DB": str(db)}, env_file=None))
        app.frame = SimpleNamespace(log=terminal.log_for(db, "charts"))
        app._brokers = {"paper": SimpleNamespace(close=lambda: 1 / 0)}
        app._close_stores()
    said = [(lv, m) for lv, m in _said(own_log) if "broker" in m]
    assert said == [("warn", "a broker plug-in did not end cleanly: ZeroDivisionError: division by zero")]


def test_the_fronts_and_the_pages_failures_have_their_levels(db, own_log, monkeypatch):
    from liminal_libs import publications
    from liminal_libs.apps import PortTaken
    from liminal_libs.sources import publishers

    log = terminal.log_for(db, "charts")
    f = front_mod.Front(db, log)
    monkeypatch.setattr(front_mod, "integrator_port", lambda: None)
    assert f.integrator_port() is None
    monkeypatch.setattr(front_mod, "integrator_port", lambda: 1)
    monkeypatch.setattr(front_mod.web, "listening", lambda port: False)
    assert f.integrator_port() is None
    monkeypatch.setattr(front_mod, "platform_url", lambda: "http://127.0.0.1:1")
    monkeypatch.setattr(front_mod, "Binding", lambda name, url: SimpleNamespace(reachable=lambda: False))
    assert f.platform() is None
    monkeypatch.setattr(front_mod.web, "listening", lambda port: True)
    with pytest.raises(PortTaken):
        front_mod.serve_front(db, port=1, open_browser=False, log=log)
    monkeypatch.setattr(front_mod.web, "listening", lambda port: False)
    monkeypatch.setattr(front_mod, "ThreadingHTTPServer", lambda *a: (_ for _ in ()).throw(OSError("in use")))
    with pytest.raises(PortTaken):
        front_mod.serve_front(db, port=1, open_browser=False, log=log)
    monkeypatch.setattr(server, "_SOURCE", ["charts"])
    with Store(db, check_same_thread=False) as store:
        app = server.ChartApp(store, settings=load_settings(env={"LIMINAL_DB": str(db)}, env_file=None))
        monkeypatch.setattr(server.ChartApp, "monitor", property(lambda self: SimpleNamespace(start=lambda: None)))
        app.on_wake(lambda: (_ for _ in ()).throw(LookupError("no calendar")))
        app._first_wake()
        name = next(iter(publishers()))
        for result in (lambda *a: None, lambda *a: (_ for _ in ()).throw(TimeoutError("slow"))):
            monkeypatch.setattr(publications, "recheck_now", result)
            app.start_recheck(name)
            app._recheck[0].join(5)
    said = {r["msg"]: r for r in _recs(own_log)}
    levels = {m: r["level"] for m, r in said.items()}
    assert levels["the integrator has no page (LIMINAL_FETCHER_PORT): the app cannot reach its data"] == "warn"
    assert [lv for m, lv in levels.items() if m.startswith("the integrator is not running")] == ["warn"]
    assert [lv for m, lv in levels.items() if m.startswith("the platform is not running")] == ["warn"]
    assert [lv for m, lv in levels.items() if m.startswith("front: port 1 is taken")] == ["error"]
    assert [lv for m, lv in levels.items() if m.startswith("front: port 1 could not be had")] == ["error"]
    first = said["on the first page: LookupError: no calendar"]
    assert first["level"] == "error" and "LookupError" in first["exc"]
    assert [lv for m, lv in levels.items() if m.startswith(f"publications: {name}: not rechecked")] == ["warn"]
    failed = said[f"publications: {name}: recheck failed (TimeoutError: slow)"]
    assert failed["level"] == "error" and "TimeoutError" in failed["exc"]


# -- the panels: read by source, the admin's alone (N10 (a)) -----------------------------------------------------------
T0 = 1_764_900_000_000_000_000


def _process(where: Path, source: str, pid: int, recs: list[tuple[str, int, str]], legacy=None) -> None:
    """A process file of `source` under `where`, its records (source, seconds after T0, text), naming the old files
    `legacy` (by default the test's database's, the `db` fixture's beside `own_log`: its process)."""
    path = where / source / f"{source}.20251205T000000Z-{pid}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    named = [where.parent / "data" / "logs" / "liminal.log"] if legacy is None else legacy
    out = [json.dumps({"v": 1, "format": 1, "proc": {"pid": pid}, "sources": [source],
                       "legacy": [recent.key_of(p) for p in named]})]
    for n, (src, s, msg) in enumerate(recs, 1):
        rec = records.make(src, "info", msg, times={"t": T0 + s * 10**9, "tz": "+00:00", "mono": s})
        out.append(records.dumps({**rec, "seq": n}))
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


def test_the_linux_suites_panels_read_their_own_records_not_windows_old_file(db, own_log, monkeypatch):
    """The T37 review's L12: inside WSL on Windows' data, the panels read Windows' liminal.log (frozen since T37) and
    looked for the records of the processes naming it, while Linux's named liminal-linux.log: they froze. Now they read
    this system's own records by their sources (the charts', the integrator's, every host's: never another app's),
    after this system's own old file."""
    monkeypatch.setattr(logs, "_another_systems", lambda path: True)
    monkeypatch.setattr(logs, "_system", lambda: "linux")
    old = db.parent / "logs"
    old.mkdir()
    (old / "liminal.log").write_text("2025-12-04T00:00:00.000000+00:00 [pid 1 charts] windows' own line\n", "utf-8")
    (old / "liminal-linux.log").write_text("2025-12-04T00:00:00.000000+00:00 [pid 2 charts] linux's old line\n",
                                           "utf-8")
    _process(own_log, "host-feed-massive", 21, [("host-feed-massive", 1, "sync massive: 3 rows saved")],
             legacy=[str(old / "liminal-linux.log")])
    _process(own_log, "app-integrator", 22, [("app-integrator", 2, "fetcher: a pass")],
             legacy=[old / "liminal-linux.log"])
    _process(own_log, "app-platform", 23, [("app-platform", 3, "the platform's, not the panel's")])
    logbook.terminal_end()
    shown = [logs.parse(x).text for x in activity.panel_lines(db, 10)]
    assert shown == ["linux's old line", "sync massive: 3 rows saved", "fetcher: a pass"]


def test_a_plugins_lines_are_its_own_records_and_the_lines_naming_it(db, own_log):
    _process(own_log, "app-charts", 31, [("plugin-massive", 1, "attached"), ("app-charts", 2, "quiet: a page is back"),
                                         ("app-charts", 3, "sync massive: 3 rows saved"),
                                         ("plugin-b3", 4, "b3: imported")])
    _process(own_log, "host-feed-massive", 32, [("host-feed-massive", 5, "a pass begins")])
    logbook.terminal_end()
    shown = [logs.parse(x).text for x in queue.plugin_lines(db, "massive")]
    assert shown == ["attached", "sync massive: 3 rows saved", "a pass begins"]
    with pytest.raises(LookupError):
        queue.plugin_lines(db, "no-such-plugin")


def test_a_databases_panels_show_its_own_processes_alone(db, own_log, tmp_path):
    """Several integrators, each on its own database, write one log folder: a database's panels show the processes
    that name its old file, never another database's (the T42 review's m3; 0.2.34 kept them apart by the old file)."""
    other = tmp_path / "other" / "liminal.db"
    theirs = [other.parent / "logs" / "liminal.log"]
    _process(own_log, "app-integrator", 71, [("app-integrator", 1, "fetcher: this database's pass")])
    _process(own_log, "app-integrator", 72, [("app-integrator", 2, "fetcher: the other's pass")], legacy=theirs)
    _process(own_log, "host-feed-massive", 73, [("host-feed-massive", 3, "sync massive: 9 rows saved")], legacy=theirs)
    logbook.terminal_end()
    assert [logs.parse(x).text for x in activity.panel_lines(db, 10)] == ["fetcher: this database's pass"]
    assert queue.plugin_lines(db, "massive") == []
    assert [logs.parse(x).text for x in queue.plugin_lines(other, "massive")] == ["sync massive: 9 rows saved"]


def test_the_activity_and_a_plugins_status_answer_no_log_lines(db):
    with Store(db, check_same_thread=False) as store:
        settings = load_settings(env={"LIMINAL_DB": str(db)}, env_file=None)
        out = server.ChartApp(store, settings=settings).activity({})
        st = queue.plugin_status(store, settings, db, "massive")
    assert "log" not in out and "log" not in st


class _Login:
    """A login object as liminal-login's: user_login(handler) gives the person's (a SessionLogin, its `session`),
    is_admin(session) says whether that session is its secret user's; session() would keep a session alive."""

    def __init__(self, who):
        self.who = who

    def user_login(self, handler):
        return SimpleNamespace(session=self.who) if self.who is not None else SimpleNamespace()

    def is_admin(self, session):
        return session == "secret"

    def session(self, handler):
        raise AssertionError("a panel's poll never keeps a session alive")


def _frame(who):
    return SimpleNamespace(login_object=lambda: _Login(who))


def test_only_the_logins_admin_is_the_admin():
    assert logpanel.is_admin(_frame("secret"), object()) is True
    assert logpanel.is_admin(_frame("default"), object()) is False
    assert logpanel.is_admin(_frame(None), object()) is False
    assert logpanel.is_admin(None, object()) is False
    assert logpanel.is_admin(SimpleNamespace(login_object=lambda: None), object()) is False
    assert logpanel.is_admin(SimpleNamespace(login_object=lambda: 1 / 0), object()) is False


def test_the_lines_are_answered_to_the_admin_alone(db, own_log):
    _process(own_log, "app-charts", 41, [("plugin-massive", 1, "attached")])
    logbook.terminal_end()
    status, body = logpanel.answer(db, {"for": "plugin", "name": "massive"}, admin=False)
    assert status == 403 and body["admin"] is False and "lines" not in body
    status, body = logpanel.answer(db, {"for": "plugin", "name": "massive"}, admin=True)
    assert status == 200 and [logs.parse(x).text for x in body["lines"]] == ["attached"]
    status, body = logpanel.answer(db, {"for": "activity", "lines": "1"}, admin=True)
    assert status == 200 and len(body["lines"]) == 1
    assert logpanel.answer(db, {"for": "plugin", "name": "nope"}, admin=True)[0] == 404
    assert logpanel.answer(db, {"for": "everything"}, admin=True)[0] == 400
    assert logpanel.answer(db, {"for": "activity", "lines": "x"}, admin=True)[0] == 400
    assert logpanel.PATH == "/api/log-lines"


def _ask(handler_cls, path: str) -> tuple[int, dict]:
    """GET `path` handed to a handler object made without a socket (no port opens): its status and JSON body."""
    h = handler_cls.__new__(handler_cls)
    h.headers = http.client.parse_headers(io.BytesIO(b"Host: 127.0.0.1:8765\r\n\r\n"))
    h.path, h.command, h.request_version = path, "GET", "HTTP/1.1"
    h.requestline, h.client_address, h.close_connection = f"GET {path} HTTP/1.1", ("127.0.0.1", 50000), True
    h.rfile, h.wfile = io.BytesIO(), io.BytesIO()
    h.do_GET()
    head, _, body = h.wfile.getvalue().partition(b"\r\n\r\n")
    return int(head.split(b" ", 2)[1]), json.loads(body)


def test_the_front_answers_the_lines_itself_by_its_logins_admin(db, own_log):
    """Never passed on to the integrator (its data API cannot tell who is at the front's page): the front reads them,
    for the charts' login's admin."""
    _process(own_log, "app-charts", 51, [("plugin-massive", 1, "attached")])
    logbook.terminal_end()
    for who, want in (("secret", 200), ("default", 403)):
        fake = SimpleNamespace(db_path=db, charts=_frame(who))  # (no integrator_port: a request passed on would fail)
        status, body = _ask(front_mod.make_front_handler(fake), "/api/log-lines?for=plugin&name=massive")
        assert status == want
        assert (body.get("lines") and logs.parse(body["lines"][0]).text) == ("attached" if want == 200 else None)


def test_the_data_api_answers_the_lines_to_its_own_pages_admin_alone(db, own_log, monkeypatch):
    """The integrator's own page (its login) answers its admin; the chart app alone, and a request the front passed on
    (whose session stays at the front), get none."""
    _process(own_log, "app-charts", 61, [("plugin-massive", 1, "attached")])
    logbook.terminal_end()
    with Store(db, check_same_thread=False) as store:
        app = server.ChartApp(store, settings=load_settings(env={"LIMINAL_DB": str(db)}, env_file=None))
        app._woken = True  # (no first wake: nothing started)
        alone = server.make_handler(app, [0])
        assert _ask(alone, "/api/log-lines?for=plugin&name=massive")[0] == 403
        app.mode = "fetcher"
        app.frame = SimpleNamespace(NAME="integrator", inherits_login=lambda: True,
                                    login_object=lambda: _Login("secret"))
        status, body = _ask(server.make_handler(app, [0]), "/api/log-lines?for=plugin&name=massive")
        assert status == 200 and [logs.parse(x).text for x in body["lines"]] == ["attached"]
        app.frame = SimpleNamespace(NAME="integrator", inherits_login=lambda: True,
                                    login_object=lambda: _Login(None))
        assert _ask(server.make_handler(app, [0]), "/api/log-lines?for=plugin&name=massive")[0] == 403


def test_the_page_asks_the_lines_apart_and_says_when_they_are_the_admins():
    js = (Path(server.__file__).parent / "static" / "plugins.js").read_text(encoding="utf-8")
    assert "getJson(`/api/log-lines?for=plugin&name=${encodeURIComponent(name)}`)" in js
    assert "got.logAdminOnly = true" in js and "f.logAdminOnly ? LOG_ADMIN_ONLY" in js


# -- where a said line comes from (0.2.36, O17: the T42 verify's not-blocking 1; D23 §3.1) -----------------------------
def _line_of(path: Path, text: str) -> int:
    lines = path.read_text(encoding="utf-8").splitlines()
    found = [i for i, x in enumerate(lines, 1) if text in x]
    assert len(found) == 1, found
    return found[0]


def test_a_said_line_names_its_callers_place_not_the_helpers(tmp_path, own_log, capsys):
    """D23 §3.1: `src` is the file:line that said it, on debug and on warn and up; before 0.2.36 every line said
    through terminal.say named terminal.py's own line. Each is still printed once, and info carries no src."""
    log = cli._log(tmp_path / "liminal.db", "sync")
    here = sys._getframe().f_lineno
    terminal.say(log, "warn", "said: a warning")  # here + 1
    try:
        raise OSError("the disk is gone")
    except OSError:
        terminal.say(log, "exception", "said: failed")  # here + 5
    terminal.say(log, "error", "said: an error", feed="massive")  # here + 6
    terminal.say(log, "info", "said: info")
    got = {r["msg"]: r for r in _recs(own_log)}
    mine = Path(__file__).name
    assert got["said: a warning"]["src"] == f"{mine}:{here + 1}"
    assert (got["said: failed"]["level"], got["said: failed"]["src"]) == ("error", f"{mine}:{here + 5}")
    assert "OSError: the disk is gone" in got["said: failed"]["exc"]
    assert got["said: an error"]["src"] == f"{mine}:{here + 6}"
    assert got["said: an error"]["fields"] == {"command": "sync", "feed": "massive"}
    assert "src" not in got["said: info"]
    printed = [logs.parse(x).text for x in capsys.readouterr().out.splitlines()]
    assert printed == ["said: a warning", "said: failed", "said: an error", "said: info"]


def test_a_line_said_in_the_charts_names_the_charts_place(db, own_log, monkeypatch):
    """A real call site: history without DuckDB says its warning from cli.py's own line."""
    from liminal_libs.storage import history

    settings = load_settings(env={"LIMINAL_DB": str(db)}, env_file=None)
    monkeypatch.setattr(history, "available", lambda: False)
    assert cli.cmd_history(Namespace(action="run", feed=None, budget=1), settings) == 0
    said = [r for r in _recs(own_log) if r["msg"].startswith("history: duckdb is not installed here")]
    line = _line_of(Path(cli.__file__), 'terminal.say(log, "warn", "history: duckdb is not installed here')
    assert [r["src"] for r in said] == [f"cli.py:{line}"]


def test_mains_failure_record_names_mains_place(own_log, monkeypatch):
    """terminal.failed's error record carries the place in main that said it (it had no src before 0.2.36)."""
    monkeypatch.setattr(sys, "stderr", io.StringIO())
    monkeypatch.setattr(cli, "load_settings", lambda: (_ for _ in ()).throw(ConfigError("LIMINAL_DB is not a path")))
    assert cli.main(["status"]) == 2
    rec = [r for r in _recs(own_log) if "LIMINAL_DB is not a path" in r.get("msg", "")]
    logbook.terminal_end()
    line = _line_of(Path(cli.__file__), 'terminal.failed(term, f"config error: {e}")')
    assert [r.get("src") for r in rec] == [f"cli.py:{line}"]


def test_a_said_line_below_its_threshold_is_neither_kept_nor_printed(tmp_path, own_log, monkeypatch, capsys):
    """As the emitter's leveled calls: below the source's threshold nothing is made, and nothing printed."""
    log = cli._log(tmp_path / "liminal.db", "sync")
    log("a line")  # (the Terminal started)
    st = logbook.emitter.state()
    monkeypatch.setattr(st, "threshold", lambda source: records.NUMBERS["error"])
    terminal.say(log, "warn", "said: too low")
    terminal.say(log, "error", "said: kept")
    said = [m for _, m in _said(own_log)]
    assert "said: too low" not in said and "said: kept" in said
    printed = [logs.parse(x).text for x in capsys.readouterr().out.splitlines()]
    assert "said: too low" not in printed and "said: kept" in printed


def test_an_emitter_said_to_before_any_terminal_prints_the_text(monkeypatch, capsys):
    """Before any frame starts the process's Terminal an emitter prints, as `print` does (liminal-libs' emitter):
    say keeps that for an emitter with no outputs of its own."""
    logbook.terminal_end()
    terminal.say(logbook.Emitter("app-charts"), "warn", "said: no terminal yet")
    assert capsys.readouterr().out == "said: no terminal yet\n"


# say's console copy, against the emitter's own leveled call (`em.warn`) it stands in for (O17 review M1)
def _terminal_started(console=None):
    return logbook.terminal_start(logbook.Identity("app-charts", "app", None, {}), console=console, bridges=False)


def test_a_given_output_makes_the_only_console_copy_of_a_said_line(own_log):
    """ChartsApp's frame log (libs' frame given `print`): a plain given output, the emitter not marked echoed. The
    output makes the copy, so the record goes in marked as echoed and the log thread's console (a person's) gets none,
    as with `em.warn`. Fails with the record's echoed mark undone (the line on the console twice)."""
    console = io.StringIO()
    _terminal_started(console)
    got = []
    em = logbook.emitter_for("app-charts", kind="app", extras=(got.append,))
    assert em.echoed is False and em.extras
    terminal.say(em, "warn", "said: once")
    em.warn("leveled: once")
    _recs(own_log)  # (flushed: the log thread has written, and echoed what it would)
    assert got == ["said: once", "leveled: once"]
    assert "leveled: once" not in console.getvalue()
    assert "said: once" not in console.getvalue()


def test_a_print_output_in_a_windowless_process_is_one_record_of_a_said_line(own_log, monkeypatch):
    """A windowless process (its stdout the bridge's line writer) and a given `print` output: the print is the
    emitter's echo, left out, so the line is one `warn` record, as `em.warn`'s. Fails with the outputs called outside
    `echoing` (a second, `info`, record of the same line)."""
    _terminal_started()
    monkeypatch.setattr(sys, "stdout", bridges.LineWriter("stdout", None))
    em = logbook.emitter_for("app-charts", kind="app", extras=(print,))
    terminal.say(em, "warn", "said: one record")
    em.warn("leveled: one record")
    recs = [(r["level"], r["msg"]) for r in _recs(own_log) if r["msg"].endswith("one record")]
    assert recs == [("warn", "said: one record"), ("warn", "leveled: one record")]


def test_an_emitter_without_outputs_prints_nothing_itself_while_a_terminal_runs(own_log, capsys):
    """While a Terminal runs, an emitter with no given output prints nothing itself (the log thread echoes to a
    person's console), as with `em.warn`. Fails with say printing whether or not a Terminal runs (on a console the
    line twice)."""
    _terminal_started()
    em = logbook.emitter_for("app-charts", kind="app")
    terminal.say(em, "warn", "said: not printed")
    em.warn("leveled: not printed")
    _recs(own_log)
    assert capsys.readouterr().out == ""
