"""The symbol list's states (0.2.16, on liminal-libs 1.112.0): ChartApp.symbols reads each symbol's state from
activity.symbol_states, one pass over every feed that reads what the list shows and no more, no longer from the
Fetcher's whole rows (activity.symbol_rows a feed at a time: 5.4 of the list's 6.9 s for 9,454 symbols on seven
feeds, 2026-11-30). The list is exactly what it was, at moments in and out of session, around Thanksgiving 2026 (a
holiday, an early close, a weekend, an end-of-day release), on a stand-in store of several feeds (an end-of-day
plan, a delayed one, Blue Ocean's nights, a closed archive's), continuous futures, listings abroad (a MIC), a crypto
pair and a currency, symbols opened in the chart, on a watchlist, held by an updates pause, retired, closed,
blocked, and series stored by a feed that does not watch them."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from liminal_libs import collector
from liminal_libs.collector import ET
from liminal_libs.config import load_settings
from liminal_libs.live import WATCHLISTS_KEY
from liminal_libs.storage import Store
from liminal_libs.symbols import resolve

from liminal_charts.gui import activity
from liminal_charts.gui.server import ChartApp

BASE = datetime(2026, 11, 25, 12, 0, tzinfo=ET)  # the Wednesday before Thanksgiving
MOMENTS = [
    BASE,  # in session
    datetime(2026, 11, 26, 12, 0, tzinfo=ET),  # Thanksgiving: closed
    datetime(2026, 11, 27, 14, 0, tzinfo=ET),  # the early close: after it
    datetime(2026, 11, 28, 12, 0, tzinfo=ET),  # a Saturday
    datetime(2026, 11, 29, 21, 0, tzinfo=ET),  # Sunday night: Blue Ocean and the futures open
    datetime(2026, 11, 30, 20, 50, tzinfo=ET),  # Monday, after hours
    datetime(2026, 12, 1, 3, 59, tzinfo=ET),  # a minute before Monday's end-of-day release ...
    datetime(2026, 12, 1, 4, 1, tzinfo=ET),  # ... and a minute after
]
FEEDS = ("massive", "alpaca", "boats", "tiingo")


def _ms(t: datetime) -> int:
    return int(t.timestamp() * 1000)


def _standin(path, n: int = 90) -> Store:
    """A store of `n` varied stand-in symbols on several feeds (no real data)."""
    s = Store(path, check_same_thread=False)
    day0 = BASE - timedelta(days=400)
    own: dict[str, list] = {f: [] for f in FEEDS}
    built: dict[str, list] = {f: [] for f in FEEDS}
    patterns = [("massive",), ("alpaca",), ("massive", "alpaca"), ("massive", "alpaca", "boats"), ("tiingo", "massive"),
                ("alpaca", "boats")]
    for i in range(n):
        t = f"S{i:05d}"
        feeds = patterns[i % len(patterns)]
        exchange = "XLON" if i % 13 == 0 else "XTKS" if i % 17 == 0 else "XNAS" if i % 3 else None
        for f in feeds:
            s.watch(f, [t], "minute", exchange=exchange)
        first = day0 + timedelta(days=i % 300, minutes=i % 97)
        last = BASE - timedelta(days=i % 9, hours=i % 5, minutes=7 * (i % 11))
        if i % 11 not in (3, 9):  # the others have nothing stored yet
            for f in feeds:
                rows = built if (i + len(f)) % 7 == 0 else own
                rows[f] += [(t, "minute", 1, _ms(first)), (t, "minute", 1, _ms(last))]
                if i % 4 == 0:  # bars built here beside the feed's own, reaching further back
                    built[f].append((t, "minute", 1, _ms(first - timedelta(days=3))))
                own[f] += [(t, "day", 1, _ms(last - timedelta(days=1))), (t, "day", 1, _ms(last))]
        if i % 11 == 7:  # another feed holds newer bars (the newest in any feed)
            own["alpaca"].append((t, "minute", 1, _ms(BASE - timedelta(hours=1))))
        if i % 7 == 0:  # a feed stores the series without watching it (its newest is asked of it alone)
            own["tiingo"] += [(t, "minute", 1, _ms(day0)), (t, "minute", 1, _ms(BASE + timedelta(days=5, hours=i % 3)))]
        for k, f in enumerate(feeds):
            if (i + k) % 5 == 0:
                s.set_backfilled(f, t, date(2010, 1, 1))
            elif (i + k) % 5 == 1:
                s.set_backfilled(f, t, (day0 + timedelta(days=i % 200)).date())
            if (i + k) % 3 == 0:  # synced at moments around the sessions, the holiday and the weekend
                s.set_synced(f, t, BASE - timedelta(days=i % 4, hours=(i * 5) % 23, minutes=i % 60) + timedelta(days=k))
            if i % 6 == 0:
                s.set_probe(f, t, BASE - timedelta(hours=i % 30), _ms(last + timedelta(minutes=i % 3)) if i % 12 else None)
        if i % 19 == 0:
            s.set_listing(feeds[0], t, (day0 + timedelta(days=50)).date(), None, BASE.date(), name=f"Company {i}")
        if i % 29 == 0:  # history in, no longer listed
            for f in feeds:
                s.set_backfilled(f, t, date(2010, 1, 1))
            s.set_retired(t, (BASE - timedelta(days=20)).date())
        if i % 31 == 0:
            s.set_closed(feeds[-1], t, BASE - timedelta(days=2))
    for i in range(max(1, n // 10)):  # stored, not watched
        own["alpaca"] += [(f"U{i:04d}", "minute", 1, _ms(day0)), (f"U{i:04d}", "minute", 1, _ms(BASE))]
    for f in ("massive", "alpaca"):
        s.watch_spec(f, resolve("BTCUSD"), "minute")
        own[f] += [("BTCUSD", "minute", 1, _ms(day0)), ("BTCUSD", "minute", 1, _ms(BASE - timedelta(hours=2)))]
        s.watch_spec(f, resolve("EURUSD"), "minute")  # Alpaca has no currencies: blocked there
    s.watch_spec("alpaca", resolve("GBPUSD"), "minute")  # ... and on no other feed: blocked in the list
    own["massive"] += [("EURUSD", "minute", 1, _ms(day0)), ("EURUSD", "minute", 1, _ms(BASE - timedelta(days=1)))]
    s.set_synced("massive", "EURUSD", BASE - timedelta(days=1))
    for spec, product, contracts in (("NQ1!", "NQ", ("NQU6", "NQZ6")), ("ES1!", "ES", ("ESU6", "ESZ6"))):
        s.watch_spec("massive", resolve(spec), "minute")
        s.set_rolls("massive", product, 1, [((BASE - timedelta(days=90)).date(), contracts[0]),
                                            ((BASE - timedelta(days=20)).date(), contracts[1])])
        own["massive"] += [(contracts[0], "minute", 1, _ms(BASE - timedelta(days=100))),
                           (contracts[0], "minute", 1, _ms(BASE - timedelta(days=20))),
                           (contracts[1], "minute", 1, _ms(BASE - timedelta(days=40))),
                           (contracts[1], "minute", 1, _ms(BASE - timedelta(hours=3)))]
    s.set_synced("massive", "NQ1!", BASE - timedelta(hours=5))
    for f in FEEDS:
        conn = s._feed(f, create=True).conn
        with conn:
            conn.executemany("INSERT OR REPLACE INTO bars (ticker, timespan, multiplier, ts, open, high, low, close, volume) "
                             "VALUES (?, ?, ?, ?, 10, 11, 9, 10.5, 100)", own[f])
            conn.executemany("INSERT OR REPLACE INTO built_bars (ticker, timespan, multiplier, ts, open, high, low, close, "
                             "volume, derivation) VALUES (?, ?, ?, ?, 10, 11, 9, 10.5, 100, 1)", built[f])
        s._wrote()
    collector.request_priority(s, "S00002", MOMENTS[-1] - timedelta(hours=1))  # opened in the chart: next
    collector.request_priority(s, "S00008", MOMENTS[-1] - timedelta(hours=2))
    s.kv_set(WATCHLISTS_KEY, json.dumps([{"name": "Mine", "tickers": ["S00004", "S00010"]}]))
    collector.set_updates_pause(s, 30, BASE - timedelta(days=1))  # the unpicked symbols' updates held
    return s


@pytest.fixture
def settings():
    return load_settings(env={"MASSIVE_API_KEY": "x", "ALPACA_API_KEY_ID": "a", "ALPACA_API_SECRET_KEY": "s",
                              "TIINGO_API_KEY": "t"}, env_file=None)


def _through_the_fetcher_rows(store, settings, now, watch=None):
    """What ChartApp.symbols read before 0.2.16: every feed's Fetcher rows, the feeds one at a time."""
    by_feed: dict[str, dict[str, dict]] = {}
    for src in sorted({w["source"] for w in store.watchlist()}):
        for r in activity.symbol_rows(store, settings, src, now, detail=0):
            by_feed.setdefault(r["ticker"], {})[src] = r
    return by_feed


def test_the_symbol_list_is_what_the_fetchers_rows_gave_without_building_them(tmp_path, settings, monkeypatch):
    store = _standin(tmp_path / "s.db")
    app = ChartApp(store, settings=settings,
                   fetcher=SimpleNamespace(wake_up=lambda: None, ask_pass=lambda: None, status=lambda: {}))
    states = set()
    for now in MOMENTS:
        with monkeypatch.context() as m:
            m.setattr(activity, "symbol_states", _through_the_fetcher_rows)
            before = app.symbols(now=now)
        built = []
        real = activity.symbol_rows
        with monkeypatch.context() as m:
            m.setattr(activity, "symbol_rows", lambda *a, **k: built.append(a[2]) or real(*a, **k))
            after = app.symbols(now=now)
        assert built == []  # no Fetcher rows were built for the list
        assert json.dumps(after) == json.dumps(before), now  # the same list, key for key, in the same order
        states |= {s["data"]["state"] for s in after if s["data"]}
    assert {"backfilling", "queued", "current", "new", "closed", "retired", "next", "blocked", "held"} <= states
    store.close()


def test_each_feeds_brief_rows_say_what_its_fetcher_rows_say(tmp_path, settings):
    store = _standin(tmp_path / "s.db")
    keys = ("ticker", "state", "progress", "last", "expectedThrough", "nextDue")
    for now in (MOMENTS[0], MOMENTS[4], MOMENTS[7]):
        brief = activity.symbol_states(store, settings, now)
        full = _through_the_fetcher_rows(store, settings, now)
        assert brief.keys() == full.keys()
        for ticker, rows in full.items():
            assert brief[ticker].keys() == rows.keys()
            for feed, row in rows.items():
                assert {k: brief[ticker][feed][k] for k in keys} == {k: row[k] for k in keys}, (ticker, feed, now)
    store.close()


def test_the_newest_bar_in_any_feed_is_what_newest_many_gives(tmp_path):
    store = _standin(tmp_path / "s.db")
    watch = store.watchlist()
    holders = store.series_holders()
    asked = {f: [w["ticker"] for w in watch if w["source"] == f and w["asset"] != "future"] for f in FEEDS}
    tickers = list(dict.fromkeys(t for ts in asked.values() for t in ts))
    # a feed holding a series it does not watch: its newest is asked of it alone
    assert any("tiingo" in holders.get((t, "minute"), ()) and t not in asked["tiingo"] for t in tickers)
    for brief in (False, True):
        edges = {f: activity._feed_edges(store, f, [w for w in watch if w["source"] == f], brief=brief)[1] for f in FEEDS}
        got = activity.newest_from_edges(store, holders, edges, asked)
        assert got == store.newest_many(tickers, "minute", holders)
        assert got.keys() == {t for t in tickers if store.newest_any(t, "minute") is not None}
    store.close()
