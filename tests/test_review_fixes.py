"""From a review of the whole system: a backlog bounded while writes fail, a message's total
size limited, every database compacted, one build of a series at a time, and retention for the
logs and the backups."""
from __future__ import annotations

import os
import sqlite3

import pytest

from liminal_charts import cli
from liminal_libs import derive, live, wsclient
from liminal_libs.storage import Store
from liminal_libs.wsclient import OP_TEXT, WebSocketClosed

from .test_live import _client, _server_frame


@pytest.fixture
def store(tmp_path):
    with Store(tmp_path / "m.db") as s:
        yield s


def _trade(ms: int, seq: int) -> dict:
    return {"sip_timestamp": ms * 1_000_000, "sequence_number": seq, "price": 1.0, "size": 1.0}


def test_a_backlog_kept_while_writes_fail_is_bounded_and_not_claimed(tmp_path, monkeypatch):
    monkeypatch.setattr(live, "MAX_BUFFERED_BYTES", 10 * live.TRADE_BYTES)  # ten trades
    logged = []
    rec = live.Recorder(tmp_path / "m.db", coins=("BTC",), sources=("coinbase",), log=logged.append)
    rec._since["coinbase"] = 1_000
    rec._buffer[("coinbase", "BTCUSD")] = [_trade(2_000 + i, i) for i in range(12)]
    rec._buffer[("coinbase", "ETHUSD")] = [_trade(2_000 + i, 100 + i) for i in range(6)]

    class Refusing:
        def upsert_trades(self, *a, **k):
            raise sqlite3.OperationalError("database is locked")

    with pytest.raises(sqlite3.OperationalError):
        rec.flush(Refusing(), now_ms=10_000)
    kept = rec._buffer[("coinbase", "BTCUSD")] + rec._buffer[("coinbase", "ETHUSD")]
    assert len(kept) <= 10  # the oldest went, from each pair
    assert rec._buffer[("coinbase", "BTCUSD")][-1]["sequence_number"] == 11  # the newest stay
    dropped_to = max(t["sip_timestamp"] for t in [_trade(2_000 + i, i) for i in range(12)]
                     if t not in rec._buffer[("coinbase", "BTCUSD")]) // 1_000_000
    assert rec._since["coinbase"] > dropped_to  # the ledger claims none of the dropped time
    assert "trades dropped" in logged[-1]


def test_a_message_in_fragments_has_a_total_size_limit(monkeypatch):
    monkeypatch.setattr(wsclient, "MAX_MESSAGE", 250)
    data = _server_frame(OP_TEXT, b"x" * 100, fin=False) + _server_frame(0x0, b"x" * 100, fin=False) \
        + _server_frame(0x0, b"x" * 100)
    with pytest.raises(WebSocketClosed, match="in fragments"):
        _client(data).recv()


def test_vacuum_compacts_every_file(tmp_path):
    with Store(tmp_path / "m.db") as s:
        s.upsert_bars("massive", "SPCX", "minute", 1, [{"t": 1, "o": 1, "h": 1, "l": 1, "c": 1, "v": 1}])
        s.upsert_trades("massive", "SPCX", [{"sip_timestamp": 1, "sequence_number": 1, "price": 1.0, "size": 1}])
        (tmp_path / "datasets").mkdir(exist_ok=True)
        sqlite3.connect(tmp_path / "datasets" / "french.db").close()
        done = s.vacuum(log=lambda *_: None)
    names = {os.path.basename(f) for f in done}
    assert {"m.db", "massive.db", "massive-ticks.db", "french.db"} <= names


def test_backups_keep_the_newest_and_never_touch_other_files(tmp_path):
    folder = tmp_path / "backups"
    folder.mkdir()
    for d in range(1, 10):
        (folder / f"massive-202610{d:02d}-120000.db").write_bytes(b"x")
        (folder / f"massive-202610{d:02d}-120000-feeds").mkdir()
    (folder / "pre-split-20261023-215938.db").write_bytes(b"x")
    removed = cli.prune_backups(folder, 7)
    assert removed == ["massive-20261001-120000.db", "massive-20261002-120000.db"]
    assert not (folder / "massive-20261001-120000-feeds").exists() and (folder / "massive-20261009-120000-feeds").exists()
    assert (folder / "pre-split-20261023-215938.db").exists()
    assert cli.prune_backups(folder, 0) == []  # 0 keeps all


@pytest.fixture
def own_log(tmp_path, monkeypatch):
    """liminal-libs 1.116.0 (D23, T37): the process's Terminal writes its records under `tmp_path/log`, started anew
    for the test and ended after it. Pinned (LIMINAL_LOG_PINNED=1): from liminal-libs 1.116.1 an unpinned test process
    never writes the folder its environment names (Windows copies a saved one into every process)."""
    from liminal_libs import logbook

    logbook.terminal_end()
    monkeypatch.setenv("LIMINAL_LOG_DIR", str(tmp_path / "log"))
    monkeypatch.setenv("LIMINAL_LOG_PINNED", "1")
    yield tmp_path / "log"
    logbook.terminal_end()


def _records(where) -> list[dict]:
    """The records of the process files under `where` (their header and continuation lines left out)."""
    import json

    out = []
    for p in sorted(where.rglob("*.jsonl")):
        out += [json.loads(x) for x in p.read_text("utf-8").splitlines() if x.startswith('{"t"')]
    return out


def test_no_log_is_moved_or_removed_and_no_line_is_lost(tmp_path, capsys, own_log):
    """The user: "Keep all logs until an agent analyzes them". liminal-libs 1.115.1 (T47) moved a full log to a dated
    name instead of deleting the sixth file; 1.116.0 (D23, T37) writes each process's own file of records (its
    Logger a shim) and leaves the old files as they are. The activity panel's tail still shows the newest lines: the
    old file's own, then the records of the process files that name it, by time (0.2.32)."""
    from liminal_libs import logbook, logs  # the library's: every program of Liminal logs with it

    from liminal_charts.gui import activity

    (tmp_path / "logs").mkdir()
    path = tmp_path / "logs" / "liminal.log"
    old = tmp_path / "logs" / "liminal.log.1"
    old.write_bytes(b"a line from before the change\n")
    path.write_bytes(logs.as_bytes(logs.line("sync", "the last line before 1.116.0", now=None) + "\n"))
    before = path.read_bytes()
    log = cli.Logger(path)
    for i in range(60):
        log("x" * 40 + str(i))
    logbook.flush(5.0)
    capsys.readouterr()
    assert [r["msg"] for r in _records(own_log)] == ["x" * 40 + str(i) for i in range(60)]  # every line, in order
    assert old.read_bytes() == b"a line from before the change\n" and path.read_bytes() == before  # left as they were
    tail = [logs.parse(line).text for line in activity.log_tail(path, 5)]
    assert tail == ["x" * 40 + str(i) for i in range(55, 60)]
    tail = [logs.parse(line).text for line in activity.log_tail(path, 62)]
    assert tail == ["a line from before the change", "the last line before 1.116.0", *("x" * 40 + str(i) for i in range(60))]


def test_one_build_of_a_series_at_a_time(store):
    other = os.getppid()  # a live process that is not this one
    store.kv_set(derive.LEASE_KEY.format("massive", "SPCX"),
                 f'{{"pid": {other}, "start": 0, "until": 9999999999999}}')
    logged = []
    assert derive.build_symbol(store, "massive", "SPCX", log=logged.append) == 0
    assert "another process is building it" in logged[0]
    store.kv_set(derive.LEASE_KEY.format("massive", "SPCX"), '{"pid": 999999999, "start": 0, "until": 9999999999999}')
    assert derive.take_lease(store, "massive", "SPCX")  # an ended process's lease is taken over
    derive.drop_lease(store, "massive", "SPCX")
    assert store.kv_json(derive.LEASE_KEY.format("massive", "SPCX"), {}) == {}


def test_each_command_names_its_source_and_a_host_its_own(tmp_path, monkeypatch, own_log):
    """liminal-libs 1.115.0: every line carries its source. A command's lines name it (sync, derive, history); in a
    host's process every line names the host (a feed's run there is host-feed-NAME's), and the process's source is
    let go when the host ends. 1.116.0 (D23): a command's record is the app's (app-charts) with the command in
    fields.command, a host's its own; `.short` keeps 1.115.0's name (0.2.32)."""
    from types import SimpleNamespace

    from liminal_libs import logbook

    log = cli._log(tmp_path / "liminal.db", "sync")
    assert (log.short, log.source, log.path) == ("sync", "app-charts", tmp_path / "logs" / "liminal.log")
    log("sync massive: 3 rows saved")
    logbook.flush(5.0)
    (rec,) = _records(own_log)
    assert (rec["source"], rec["msg"], rec["fields"]) == ("app-charts", "sync massive: 3 rows saved", {"command": "sync"})
    assert isinstance(rec["t"], int) and rec["tz"][0] in "+-" and isinstance(rec["mono"], int)  # its three times
    assert not (tmp_path / "logs" / "liminal.log").exists()  # the old file is no longer written
    seen = []
    monkeypatch.setattr(cli, "_cmd_host", lambda args, settings: seen.append(cli._log(tmp_path / "x.db", "sync").source) or 0)
    assert cli.cmd_host(SimpleNamespace(name="feed-massive"), None) == 0 and seen == ["host-feed-massive"]
    assert cli.cmd_host(SimpleNamespace(name="fetcher"), None) == 0 and seen[-1] == "host-fetcher"
    assert cli._log(tmp_path / "x.db", "derive").short == "derive"  # let go after the host



# -- the log-timestamps review's fixes (2026-12-04) ----------------------------------------------------------------------
class _Installed(Exception):
    pass


def _stop_at_install(monkeypatch):
    """install_logs recorded, then the command stopped right there (the rest of it is not this test's)."""
    said = []

    def install(source, log=None):
        said.append((source, getattr(log, "short", None), getattr(log, "source", None)))
        raise _Installed

    monkeypatch.setattr(cli, "install_logs", install)
    return said


def test_every_process_that_writes_the_log_stamps_its_own_records(tmp_path, monkeypatch):
    from types import SimpleNamespace

    import pytest

    settings = SimpleNamespace(db_path=tmp_path / "liminal.db")
    said = _stop_at_install(monkeypatch)
    for run, args in ((cli.cmd_sync, SimpleNamespace(extras_only=True)),
                      (cli.cmd_host, SimpleNamespace(name="live")),
                      (cli.cmd_gui, SimpleNamespace(alone=True))):
        with pytest.raises(_Installed):
            run(args, settings)
    # (liminal-libs 1.116.0, D23: the Logger's source the mapped one, its `.short` 1.115.0's name; 0.2.32)
    assert said == [("sync", "sync", "app-charts"), ("host-live", "host-live", "host-live"),
                    ("charts", "charts", "app-charts")]


def test_a_runs_source_is_its_commands_first_word(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    settings = SimpleNamespace(db_path=tmp_path / "liminal.db", offline=True)
    settings.for_source = lambda name: settings
    monkeypatch.setattr(cli, "Store", lambda path: nullcontext("store"))
    with cli.api_run(SimpleNamespace(source="massive"), settings, "download AAPL MSFT NVDA") as (_, _, log):
        assert (log.short, log.source) == ("download", "app-charts")  # (liminal-libs 1.116.0's mapped source; 0.2.32)


def test_the_recorders_lines_name_the_host(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from liminal_libs import live

    got = {}
    monkeypatch.setattr(live.Recorder, "for_settings",
                        classmethod(lambda cls, settings, locks, stop=None, log=None: got.setdefault("log", log)))
    host_log = cli._log(tmp_path / "liminal.db", "host-live")
    assert cli.make_recorder(SimpleNamespace(db_path=tmp_path / "liminal.db"), [], log=host_log) is host_log
    got.clear()
    cli.make_recorder(SimpleNamespace(db_path=tmp_path / "liminal.db"), [])
    assert got["log"].short == "live"  # never the file's bare name (`liminal`)


def test_the_chart_app_alone_logs_its_frames_lines(tmp_path, monkeypatch, capsys, own_log):
    """The frame's lines are the app's (liminal-libs 1.116.0, D23: its emitter app-charts), and the activity panel
    shows them through the old log's name (0.2.32)."""
    import pytest

    from liminal_libs import logbook, logs

    from liminal_charts.gui import activity, server

    class _Built(Exception):
        pass

    def made(store, priority, settings, reload_settings=None, frame=None):
        raise _Built(frame)

    monkeypatch.setattr(server, "Store", lambda *a, **k: None)
    monkeypatch.setattr(server, "ChartApp", made)
    with pytest.raises(_Built) as e:
        server.serve(tmp_path / "liminal.db", port=0, open_browser=False)
    frame = e.value.args[0]
    assert frame.log.source == "app-charts"
    frame.log("a line of the frame's")
    logbook.flush(5.0)
    capsys.readouterr()
    assert [logs.parse(x).text for x in activity.log_tail(tmp_path / "logs" / "liminal.log", 1)] == ["a line of the frame's"]


def test_an_import_from_the_page_is_logged_in_the_apps_log(monkeypatch):
    from types import SimpleNamespace

    import pytest

    from liminal_charts.gui import manual as page

    class _Asked(Exception):
        pass

    def imported(*a, log=None, **k):
        raise _Asked(log)

    app_log = lambda msg: None  # noqa: E731
    app = SimpleNamespace(frame=SimpleNamespace(log=app_log), settings=None, store=None, _lock=None)
    monkeypatch.setattr(page, "_plugin", lambda name: SimpleNamespace(name="b3"))
    monkeypatch.setattr(page.manual, "import_path", imported)
    monkeypatch.setattr(page.manual, "import_found", imported)
    monkeypatch.setattr(page.downloads, "folders", lambda login: [])
    for body in ({"plugin": "b3", "path": "C:/x.zip"},
                 {"plugin": "b3", "folder": "d", "name": "x.zip", "size": 1, "mtime": 1}):
        with pytest.raises(_Asked) as e:
            page.import_(app, body)
        assert e.value.args[0] is app_log  # never print: stdout goes nowhere under the service


def test_the_app_starts_with_a_library_before_its_log_helpers(monkeypatch):
    import builtins
    import importlib
    import sys

    from liminal_charts import stamped

    real = builtins.__import__

    def older(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "liminal_libs.logs" and fromlist and "timed" in fromlist:
            raise ImportError("cannot import name 'timed'")
        return real(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", older)
    try:
        fallback = importlib.reload(stamped)
        with fallback.timed(print, "x") as t:
            pass
        assert fallback.install_logs("charts") is None and t is None
    finally:
        monkeypatch.setattr(builtins, "__import__", real)
        importlib.reload(stamped)
    assert "liminal_charts.stamped" in sys.modules and stamped.timed.__module__ == "liminal_libs.logs"
