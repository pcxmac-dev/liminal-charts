"""A watched B3 listing runs B3 for it at once (0.2.28), end to end through the routes the page uses.

The live app, 2026-12-04: PETR4.SA watched from the switcher's Listings tab (POST /api/watch) and opened stayed empty:
the chart kept the symbol before it, the status bar said "no data stored for *:PETR4.SA", and B3's run did not come.
Watching asked nothing of the fetcher (its next standing pass would have held B3's run, up to LIMINAL_SYNC_HOURS
later), and opening asked nothing either: the page asks the open symbol's feeds for it (/api/priority) only once
/api/meta has answered, which for a symbol with nothing stored is a 404.

Here every request goes through the page's own routes, answered by the real handler in memory (no port, no server),
the integrator's fetcher takes the requests (its feeds' runs stand-ins that record what is held), and B3's run is the
one that fetcher would start (`--source b3 sync --only --fetch-only`), in process: nothing is sent or started."""
from __future__ import annotations

import io
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from liminal_libs.config import load_settings
from liminal_libs.storage import Store

from liminal_charts.gui.server import ChartApp, make_handler

from .test_manual_downloads import _cotahist, downloads_here, nothing_sent  # noqa: F401 - the fixtures

STATIC = Path(__file__).resolve().parents[1] / "src/liminal_charts/gui/static"


class _Connection:
    """A request in memory, as the handler's socket: it reads the request's bytes and writes its answer here."""

    def __init__(self, raw: bytes):
        self.raw, self.out = raw, io.BytesIO()

    def makefile(self, mode, *args, **kwargs):
        return io.BytesIO(self.raw) if "r" in mode else self.out

    def sendall(self, data: bytes) -> None:
        self.out.write(data)


def _route(app: ChartApp, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    """What the page's request gets: the data API's handler (make_handler) answering `method path` in memory, with the
    headers the page sends (its host, the write header)."""
    data = json.dumps(body).encode() if body is not None else b""
    head = [f"{method} {path} HTTP/1.1", "Host: 127.0.0.1:8765", "X-Liminal-Charts: 1", "Connection: close",
            f"Content-Length: {len(data)}"]
    conn = _Connection(("\r\n".join(head) + "\r\n\r\n").encode() + data)
    make_handler(app, [8765])(conn, ("127.0.0.1", 50000), SimpleNamespace(server_address=("127.0.0.1", 8765)))
    raw = conn.out.getvalue()
    return int(raw.split(b" ", 2)[1]), json.loads(raw.split(b"\r\n\r\n", 1)[1] or b"null")


@pytest.fixture
def b3_live(tmp_path, downloads_here, monkeypatch, capsys):  # noqa: F811
    """The live app's B3 before the watch: B3's year 2024 imported through the page, its run (held by that import)
    has listed PETR4.SA and VALE3.SA on BVMF and stored nothing ("0 rows saved": nothing watched)."""
    pytest.importorskip("liminal_integrator.fetcher")
    from liminal_charts import cli

    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.chdir(tmp_path)
    env = {"LIMINAL_DB": str(data / "liminal.db"), "B3_HISTORY_YEARS": "10"}  # 2024 kept
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    yearly = downloads_here / "COTAHIST_A2024.ZIP"
    yearly.write_bytes(_cotahist("COTAHIST_A2024.TXT", "2024", ("20240102", "20240103"), more=2))
    settings = load_settings(env=env, env_file=None)

    def page():
        store = Store(data / "liminal.db", check_same_thread=False)
        app = ChartApp(store, settings=settings)
        app.ask_pass = lambda: True  # the fetcher asked for a pass (an import): recorded nowhere, nothing sent
        return store, app

    def b3_run() -> str:
        """B3's run as the fetcher holds it (liminal_libs.host.feed_run: the host feed-b3's command), in process."""
        capsys.readouterr()
        assert cli.main(["--source", "b3", "sync", "--only", "--fetch-only"]) == 0
        out = capsys.readouterr().out
        assert "failed" not in out, out
        return out

    store, app = page()
    with store:
        status, got = _route(app, "POST", "/api/plugins/manual/import", {"plugin": "b3", "path": str(yearly)})
        assert status == 200 and got["imported"]["name"] == "COTAHIST_A2024.ZIP", got
    time.sleep(1.01 - time.time() % 1)  # an import is stamped to the microsecond, a run to the second
    out = b3_run()
    assert "directory: 2 listings on BVMF" in out and "sync b3: 0 rows saved" in out, out
    return SimpleNamespace(data=data, env=env, settings=settings, page=page, b3_run=b3_run)


def _fetcher(b3, monkeypatch):
    """The integrator's fetcher on the same database, its feeds' runs stand-ins recording each feed held."""
    from liminal_integrator import fetcher, lib

    held: list[str] = []

    def feed_run(name, db_path, log=print):
        held.append(name)
        return SimpleNamespace(alive=lambda: True, detach=lambda: None, host_pid=0)

    monkeypatch.setattr(lib, "feed_run", feed_run)
    log: list[str] = []
    f = fetcher.Fetcher(load_settings(env=b3.env, env_file=None), log.append)
    f.last_pass, f.next_due = time.monotonic(), None  # its standing pass ran a moment ago: not due again for hours
    return f, lib, held, log


def _opens_on_its_days(app) -> None:
    """The chart opens it (/api/meta) on its daily bars from 2024-01-02, and draws them (/api/bars)."""
    status, meta = _route(app, "GET", "/api/meta?source=*&ticker=PETR4.SA&adjust=none&auto=1")
    assert status == 200 and meta["ticker"] == "PETR4.SA" and meta["base"] == "day" and meta["feeds"] == ["b3"], meta
    day = next(lv for lv in meta["levels"] if lv["type"] == "day")
    first = datetime.fromtimestamp(day["first"] / 1000, timezone.utc)
    assert first.date().isoformat() == "2024-01-02", first
    status, bars = _route(app, "GET", "/api/bars?source=*&ticker=PETR4.SA&period=day&span=1&auto=1&limit=100")
    assert status == 200, bars
    assert [b["close"] for b in bars["bars"]] == [52.71, 52.71] and bars["bars"][0]["timestamp"] == day["first"], bars


def test_watching_a_b3_listing_runs_b3_for_it_at_once_and_its_chart_opens_on_its_days(b3_live, monkeypatch):
    """+ Watch (POST /api/watch) on a listing only a manual feed carries asks the fetcher for it at once: the
    fetcher holds B3's run with no pass due, that run reads the year's file (no request), and the chart opens on its
    days. Fails with 0.2.26's watch (it asked nothing: the fetcher held no run until its next pass)."""
    store, app = b3_live.page()
    with store:
        status, got = _route(app, "POST", "/api/watch?ticker=PETR4.SA")
        assert status == 201 and got["watched"] == "PETR4.SA" and got["manual"] == ["b3"], got
        assert [(w["source"], w["exchange"]) for w in store.watchlist(ticker="PETR4.SA")] == [("b3", "BVMF")]
        status, meta = _route(app, "GET", "/api/meta?source=*&ticker=PETR4.SA&adjust=none&auto=1")
        assert status == 404 and meta["error"] == "no data stored for *:PETR4.SA"  # nothing stored yet
    f, lib, held, log = _fetcher(b3_live, monkeypatch)
    with lib.Store(b3_live.data / "liminal.db", check_same_thread=False) as s:
        now = datetime.now(timezone.utc)
        assert not f.pass_due(s, now)  # no standing pass: the request alone holds B3's run
        f.tick(s, now)
        assert held == ["b3"], (held, log)
        row = s.request_get(got["request"])
        assert row["state"] == "collecting" and row["plan"]["feeds"] == ["b3"] and row["by"] == "page"
        assert row["detail"] == "waiting for b3"
        assert any("fetcher: PETR4.SA (page): b3 asked for it first" in m for m in log), log
    out = b3_live.b3_run()
    assert "PETR4.SA day: 2 rows (0 requests)" in out and "sync b3: 2 rows saved" in out, out
    with lib.Store(b3_live.data / "liminal.db", check_same_thread=False) as s:
        f.check_active(s, datetime.now(timezone.utc))
        assert s.request_get(got["request"])["state"] == "done"
        assert s.request_get(got["request"])["detail"] == "served by b3"
    store, app = b3_live.page()
    with store:
        _opens_on_its_days(app)


def test_opening_a_watched_b3_listing_with_nothing_stored_asks_its_feeds_and_opens_once_stored(b3_live, monkeypatch):
    """The page's open path for a watched symbol with nothing stored (app.js openWhenStored): /api/meta's 404, then
    its feeds asked as for an open symbol (activity.js on liminal:symbol-wanted: POST /api/priority?visit=1), then
    /api/meta again once B3's run stored its days. Here the listing went on B3 before the watch asked anything (as on
    0.2.26, or an earlier watch whose run never came), so the open alone must start B3's run."""
    store, app = b3_live.page()
    with store:
        from liminal_libs.symbols import resolve

        store.watch_spec("b3", resolve("PETR4.SA::BVMF"))  # watched, nothing asked
        status, meta = _route(app, "GET", "/api/meta?source=*&ticker=PETR4.SA&adjust=none&auto=1")
        assert status == 404 and meta["error"] == "no data stored for *:PETR4.SA"
        status, symbols = _route(app, "GET", "/api/symbols")  # the page waits only for a symbol on a watchlist
        assert status == 200 and any(s["ticker"] == "PETR4.SA" for s in symbols)
        status, asked = _route(app, "POST", "/api/priority?ticker=PETR4.SA&visit=1")
        assert status == 202 and asked["need"] == ["b3"] and asked["state"] in ("started", "queued"), asked
    f, lib, held, log = _fetcher(b3_live, monkeypatch)
    with lib.Store(b3_live.data / "liminal.db", check_same_thread=False) as s:
        f.tick(s, datetime.now(timezone.utc))
        assert held == ["b3"], (held, log)
        assert any("fetcher: PETR4.SA (chart): b3 asked for it first" in m for m in log), log
    out = b3_live.b3_run()
    assert "stopped for PETR4.SA (opened in the chart" in out and "sync b3: 2 rows saved" in out, out
    with lib.Store(b3_live.data / "liminal.db", check_same_thread=False) as s:
        f.check_active(s, datetime.now(timezone.utc))
        assert s.request_get(asked["request"])["state"] == "done"
    store, app = b3_live.page()
    with store:
        _opens_on_its_days(app)


def test_the_page_waits_for_a_watched_symbols_first_bars_and_asks_its_feeds_for_them():
    """The page's side of the open path (its script is also run in headless Edge on stand-ins, outside these tests):
    a pick whose /api/meta says "no data stored" is not dropped (0.2.26 showed the error and kept the symbol before
    it): its feeds are asked for it and it opens once stored; the status bar shows the awaited symbol's fetch. The
    wait is not awaited by whoever picked (0.2.28 review: applyLayout held applyingLayout, and with it the layout's
    autosave, for up to ten minutes), and it ends once its feeds are done with it with none stored (activity.js
    liminal:symbol-settled) rather than after ten minutes."""
    app = (STATIC / "app.js").read_text(encoding="utf-8")
    activity = (STATIC / "activity.js").read_text(encoding="utf-8")
    assert "throw Object.assign(new Error(body.error || res.statusText), { status: res.status });" in app
    select = app.split("async function selectSymbol(", 1)[1].split("\n}\n", 1)[0]
    assert "if (!noneStored(err)) throw err;" in select
    assert "if (!state.symbols.some((s) => s.ticker === t)) throw err;" in select  # on no watchlist: its error
    # the wait goes on by itself: the pick returns at once (an awaited wait held a layout's apply for ten minutes)
    assert "openWhenStored(t, source, pick).catch((e) => { if (pick === state.selectToken) showError(e); });" in select
    assert "await openWhenStored(" not in select and "return openWhenStored(" not in select
    assert "const noneStored = (err) => err?.status === 404 && /^no data stored for /.test(String(err.message));" in app
    wait = app.split("async function openWhenStored(", 1)[1].split("\n}\n", 1)[0]
    for words in ("window.dispatchEvent(new CustomEvent('liminal:symbol-wanted', { detail: t }));",
                  "if (pick !== state.selectToken) return;",  # another pick ends the wait
                  "window.addEventListener('liminal:symbol-settled', onSettled);",  # its feeds done with it
                  "if (done && noneStored(e)) {",  # ... and none stored: the wait ends
                  "window.removeEventListener('liminal:symbol-settled', onSettled);",
                  "await api('/api/meta', { source, ticker: t, adjust: state.adjust, auto: 1 });",
                  "return selectSymbol(t, source);"):
        assert words in wait, words
    assert "window.addEventListener('liminal:symbol-wanted', (e) => checkSymbol(e.detail));" in activity
    assert "if (job && (job.ticker === state.ticker || job.ticker === state.awaiting)) {" in activity
    settled = activity.split("function settledFor(j) {", 1)[1].split("\n  }\n", 1)[0]
    assert "j.ticker !== state.awaiting" in settled and "['done', 'error', 'current']" in settled
    assert "window.dispatchEvent(new CustomEvent('liminal:symbol-settled'" in settled
    assert activity.count("settledFor(") == 3  # defined, after each priority answer, after the run's end (finishJob)
