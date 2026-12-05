"""What the fetchers are doing: the live run, plan usage, each symbol's backfill and the log tail.

Everything here is read from the local database and log file; nothing calls the API.
"""
from __future__ import annotations

import calendar
import math
import time as _time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from liminal_libs.models import is_foreign
from liminal_libs import collector
from liminal_libs.collector import ET, history_floor
from liminal_libs import freshness
from liminal_libs.config import Settings, Tier
from liminal_libs import killswitch
from liminal_libs.live import RECORDER_KEY, STATUS_KEY
from liminal_libs.storage import Store

LOG_TAIL_BYTES = 64 * 1024
# a plugin's status lines: a window that holds the 1,500 lines it looks through. 0.2.33 (the T37b review's m5):
# 384 KiB, as liminal-libs 1.116.3 writes `at` on every line (a real record grew from about 207 to 247 bytes, and
# 256 KiB held about 1,060 of them): 1,500 lines of up to 262 bytes
STATUS_TAIL_BYTES = 384 * 1024
# Rough request cost of backfilling minute bars: Massive returns up to 50,000 bars per request and
# a stock trades ~960 minutes a day including extended hours. Futures and FX trade around the clock.
BARS_PER_REQUEST = 50_000
MINUTES_PER_DAY = {"stock": 960, "index": 390, "fx": 1440, "crypto": 1440, "future": 1380}


def log_path(db_path: Path) -> Path:
    return db_path.parent / "logs" / "liminal.log"


# 0.2.35 (D23 T42, N10 (a)): the panels' lines are the records of the processes that wrote logs/liminal.log before
# D23 (liminal-libs 1.116.0), read from this system's own log folder by their sources: the charts' (its page, its
# command lines), the integrator's (its page, its command lines) and every host's (the fetcher, a feed's run, live,
# history, mongo). Read by source, never by the name of an old file: the Linux suite's panels looked for the records
# of Windows' liminal.log while its own processes named liminal-linux.log, and froze (the T37 review's L12)
PANEL_SOURCES = ("app-charts", "app-integrator", "host-*")


def panel_lines(db_path: Path, lines: int = 200, most_bytes: int = LOG_TAIL_BYTES, keep=None, mentions=None,
                window: int | None = None) -> list[str]:
    """The newest `lines` lines of the panels, the oldest first: the old text log's last lines (this system's own:
    logs/liminal.log, or logs/liminal-linux.log beside another system's data; frozen since D23) and the records of
    PANEL_SOURCES, by time (liminal-libs 1.117.0: logbook.recent.lines_of; logs.tail(follow=False); logs.own_file),
    of the processes of this database alone (those naming an old file in its logs/ folder: the T42 review's m3).
    `keep` (a record -> bool) and `mentions` (a line -> bool) pick a plugin's own; the old file's last `window` lines
    are looked through for them (all its last `lines` when None). Read only; who may see them is the caller's to say
    (the admin alone: logpanel). Beside a liminal-libs before 1.117.0, the old reading (log_tail of liminal.log)."""
    try:
        from liminal_libs.logbook.recent import lines_of, merged
        from liminal_libs.logs import own_file, tail
    except ImportError:  # a liminal-libs before 1.117.0
        got = log_tail(log_path(db_path), window or lines, most_bytes)
        return [x for x in got if mentions is None or mentions(x)][-lines:]
    old = tail(own_file(log_path(db_path)), window or lines, most_bytes, follow=False)
    old = [x for x in old if mentions is None or mentions(x)]
    # (one database's processes alone: several integrators on their own databases share the log folder; m3)
    return merged(old, lines_of(PANEL_SOURCES, lines, most_bytes, keep=keep, legacy_dir=log_path(db_path).parent),
                  lines)


def log_tail(path: Path, lines: int = 200, most_bytes: int = LOG_TAIL_BYTES) -> list[str]:
    """The last lines of the log, reading only its last `most_bytes` however large it grows; from the file it was
    moved to a moment ago too, when the log, read whole, holds fewer (liminal-libs 1.115.1: `logs.tail`, every moved
    file kept under a dated name; never an older file's end before a window that was cut). Beside an older library,
    the log's own end alone."""
    try:
        from liminal_libs.logs import tail
    except ImportError:  # a liminal-libs before 1.115.1
        tail = None
    if tail is not None:
        return tail(path, lines, most_bytes)
    try:
        with path.open("rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - most_bytes))
            data = f.read().decode("utf-8", errors="replace")
    except OSError:
        return []
    out = data.splitlines()
    if size > most_bytes:
        out = out[1:]  # first line is probably cut
    return out[-lines:]


def lock_owner(db_path: Path):
    """Who holds a run, if any is in progress (the first of fetching_feeds'), else None."""
    return next(iter(fetching_feeds(db_path).values()), None)


def fetching_feeds(db_path: Path) -> dict:
    """The feeds being fetched now: {feed: who}, None when the whole database is locked (the feeds
    run side by side, one run each). Every system's runs on this database (claims.feed_runs: the
    claims, and the lock files of processes from before claims), so a feed Linux is fetching is
    busy here too."""
    from liminal_libs.claims import feed_runs

    return feed_runs(db_path)


def _iso(v) -> str | None:
    if v is None:
        return None
    return v.isoformat() if isinstance(v, (date, datetime)) else str(v)


def _utc(text: str | None) -> datetime | None:
    if not text:
        return None
    t = datetime.fromisoformat(text)
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def symbol_status(item: dict, edges: tuple | None, floor: date, today: date, now: datetime,
                  tier: Tier, current: str | None, probe: tuple | None = None, newest_any: int | None = None,
                  bars_per_request: int | None = None, horizon: datetime | None = None) -> dict:
    """One watchlist row: how far back it is stored, whether backfill is done, whether newer
    data should exist (plan calendar), and what the last scan found at the source.
    `newest_any` is the newest bar any feed holds (each span is downloaded by one feed only)."""
    target, first, last, reached, done, progress, fresh, state = _status_facts(
        item, edges, floor, today, now, tier, current, newest_any, horizon)
    missing_days = 0 if done else (today - target).days if reached is None else max(0, (reached - target).days)
    # calendar days to trading days (crypto trades every day)
    per_day = MINUTES_PER_DAY.get(item["asset"], 960) * (1 if item["asset"] == "crypto" else 5 / 7)
    left = 0 if done else math.ceil(missing_days * per_day / (bars_per_request or BARS_PER_REQUEST)) + (
        2 if reached is None else 0)
    source_through = None
    if probe and probe[1] is not None:
        source_through = datetime.fromtimestamp(probe[1] / 1000, ET)
    return {
        "ticker": item["ticker"], "exchange": item.get("exchange"), "asset": item["asset"],
        "name": item.get("name"), "resolution": item["resolution"], "state": state,
        "first": _iso(first), "last": _iso(last), "target": _iso(target), "backfilledTo": _iso(item.get("backfilled_to")),
        "progress": round(progress, 4), "requestsLeft": left,
        "syncedAt": _iso(item.get("synced_at")),
        "expectedThrough": _iso(fresh["expectedThrough"]), "nextDue": _iso(fresh["nextDue"]), "rule": fresh["rule"],
        "probedAt": _iso(probe[0]) if probe else None, "sourceThrough": _iso(source_through),
        "confirmed": bool(source_through and last and source_through > last),
    }


def brief_status(item: dict, edges: tuple | None, floor: date, today: date, now: datetime, tier: Tier,
                 current: str | None, newest_any: int | None = None, horizon: datetime | None = None) -> dict:
    """symbol_status's row cut to what the symbol list reads of it (ChartApp.symbols: the state, the
    progress, the last bar, what the plan should have published and when next), each the same."""
    _, _, last, _, _, progress, fresh, state = _status_facts(item, edges, floor, today, now, tier, current,
                                                             newest_any, horizon)
    return {"ticker": item["ticker"], "state": state, "progress": round(progress, 4), "last": _iso(last),
            "expectedThrough": _iso(fresh["expectedThrough"]), "nextDue": _iso(fresh["nextDue"])}


def _status_facts(item: dict, edges: tuple | None, floor: date, today: date, now: datetime, tier: Tier,
                  current: str | None, newest_any: int | None, horizon: datetime | None) -> tuple:
    """What a row's state rests on (symbol_status, brief_status): (target, first, last, reached, done,
    progress, freshness.assess's answer, state). A first edge of None was not read (brief rows: a symbol
    other than a future whose backfill date says how far back it reached; its first bar says nothing more)."""
    target = max(floor, item["listed_from"]) if item.get("listed_from") else floor
    first = datetime.fromtimestamp(edges[0] / 1000, ET).date() if edges and edges[0] is not None else None
    last = datetime.fromtimestamp(edges[1] / 1000, ET) if edges else None
    reached = item.get("backfilled_to") or first
    span = max(1, (today - target).days)
    if item["asset"] == "future":
        done = first is not None and first <= target + timedelta(days=7)
    else:
        done = item.get("backfilled_to") is not None and item["backfilled_to"] <= target
    progress = 1.0 if done else (0.0 if reached is None else min(1.0, max(0.0, (today - reached).days / span)))
    newest = datetime.fromtimestamp(newest_any / 1000, ET) if newest_any else None
    hours = freshness.hours(item.get("source"), item["asset"])  # the feed's own (Blue Ocean: the nights)
    exchange = item.get("exchange") if item["asset"] == "stock" else None  # a listing abroad: its exchange's days
    fresh = freshness.assess(hours, tier, max(t for t in (last, newest) if t) if last or newest else None, now, exchange)
    if item["ticker"] == current:
        state = "fetching"
    elif not done:
        state = "backfilling" if reached else "queued"
    # Behind by its last bar is not enough: a stock nobody traded after 16:37 stays short of the
    # plan's last minute, yet it is complete once synced after the session was published. The
    # sync's own rule (collector._due) decides: newer data can exist only if published since.
    # (`horizon`: how far the run fetches it: freshness.history_horizon, completed sessions only,
    # unless it is opened in the chart or on a watchlist.) Asked only of a row that is behind: the
    # others' state does not rest on it (it was asked of every row, some 26,000 calendar workings
    # for the symbol list).
    elif fresh["state"] == "behind" and (
            item.get("synced_at") is None or collector._due(hours, tier, item["synced_at"], horizon or now, 0.0, exchange)):
        state = "new"  # the plan has published newer data than is stored
    else:
        state = "current"
    return target, first, last, reached, done, progress, fresh, state


# The Fetcher's table: the rows most worth seeing first (what is being fetched, then new data,
# backfills, the queue ...), the initializer's order (most traded) within each state.
STATE_RANK = {"fetching": 0, "next": 1, "new": 2, "backfilling": 3, "queued": 4, "held": 5, "blocked": 6,
              "current": 7, "retired": 8, "closed": 9}
DETAIL_ROWS = 300  # rows the Fetcher shows, each with what it still needs; the rest are counted


def symbol_rows(store: Store, settings: Settings, source: str, now: datetime, current: str | None = None,
                detail: int | None = None, focus: frozenset = frozenset(),
                order: dict[str, int] | None = None) -> list[dict]:
    """The Fetcher's rows for one feed. With several feeds, what a row still needs is the spans
    this feed should download (coverage.Planner, one for the pass: nobody holds them and no
    better-ranked feed serves them), not everything it lacks itself. A plan costs a few queries a
    symbol: with `detail`, only the first `detail` rows by relevance (`ranked`), and the `focus`
    tickers, get it (each marked `planned`); the others keep the estimate from what the feed holds
    itself."""
    from liminal_libs.sessions import calendar_pass
    from liminal_libs.sources import feed_profiles

    profiles = feed_profiles(settings)
    watch = store.watchlist(source)
    with calendar_pass():  # the same sessions for every symbol: worked out once for the feed's rows
        shared = _Pass(store, now)
        contracts_of, edges_of = _feed_edges(store, source, watch)
        shared.newest_of = store.newest_many([i["ticker"] for i in watch if i["asset"] != "future"], "minute",
                                             shared.holders)
        rows, items = _feed_rows(store, settings, source, now, current, watch, shared, profiles, contracts_of,
                                 edges_of)
        chosen = set(range(len(rows))) if detail is None else \
            {i for i, r in enumerate(rows) if r["ticker"] in focus} | (set(ranked(rows, order)[:detail]) if detail else set())
        if not chosen:  # nothing to plan: no planner to read for it
            return rows
        return _plan_rows(store, source, now, rows, items, chosen, profiles)


def symbol_states(store: Store, settings: Settings, now: datetime, watch: list[dict] | None = None) -> dict[str, dict[str, dict]]:
    """{ticker: {feed: its row}} for every feed's watched symbols: what the symbol list (ChartApp.symbols)
    reads of the Fetcher's rows (state, progress, last, expectedThrough, nextDue: brief_status), each
    the same as symbol_rows(detail=0) gives it, in one pass over every feed: what the feeds share is read
    once (the stored series, the priority requests and the pauses), the calendar's sessions are worked
    out once (sessions.calendar_pass), the newest bar of a symbol in any feed comes from the feeds' own
    edges where they are read anyway (newest_from_edges), and nothing only the Fetcher shows is read
    (each feed's probes, the download plan). `watch`: every feed's watchlist rows, when the caller has
    them already. Through the Fetcher's rows this took 5.4 of the list's 6.9 s for 9,454 symbols on
    seven feeds (2026-11-30)."""
    from liminal_libs.sessions import calendar_pass
    from liminal_libs.sources import feed_profiles

    watch = store.watchlist() if watch is None else watch
    profiles = feed_profiles(settings)
    by_feed: dict[str, list[dict]] = {}
    for w in watch:
        by_feed.setdefault(w["source"], []).append(w)
    out: dict[str, dict[str, dict]] = {}
    with calendar_pass():
        shared = _Pass(store, now)
        reads = {src: _feed_edges(store, src, by_feed[src], brief=True) for src in sorted(by_feed)}
        shared.newest_of = newest_from_edges(
            store, shared.holders, {src: edges for src, (_, edges) in reads.items()},
            {src: [i["ticker"] for i in by_feed[src] if i["asset"] != "future"] for src in by_feed})
        for src in sorted(by_feed):
            rows, _ = _feed_rows(store, settings, src, now, None, by_feed[src], shared, profiles, *reads[src],
                                 brief=True)
            for r in rows:
                out.setdefault(r["ticker"], {})[src] = r
    return out


def newest_from_edges(store: Store, holders: dict, edges: dict[str, dict[str, tuple]],
                      asked: dict[str, list[str]]) -> dict[str, tuple[str, int]]:
    """store.newest_many's answer for the tickers in `asked` ({feed: its tickers}), minute bars: {ticker:
    (feed, ms)}, the newest bar in any feed holding the series (`holders`: series_holders), a tie to the
    first in its holders' order. A feed whose edges were read for the ticker (`edges`: {feed:
    bar_edges_many's answer for its `asked` tickers}, the same index ends) gives its newest from them;
    only the holders not read that way are asked (newest_many on just those)."""
    read = {src: set(tickers) for src, tickers in asked.items()}
    known: dict[str, dict[str, int | None]] = {}
    rest: dict[tuple[str, str], list[str]] = {}
    for t in dict.fromkeys(t for tickers in asked.values() for t in tickers):
        key = t.upper()
        mine = known[t] = {}
        for src in holders.get((key, "minute"), ()):
            if t in read.get(src, ()):
                e = edges.get(src, {}).get(t)
                mine[src] = e[1] if e else None
            else:
                rest.setdefault((key, "minute"), []).append(src)
    others = store.newest_many([t for t in known if (t.upper(), "minute") in rest], "minute", rest) if rest else {}
    out = {}
    for t, mine in known.items():
        other = others.get(t)
        best = None
        for src in holders.get((t.upper(), "minute"), ()):
            m = mine[src] if src in mine else (other[1] if other and other[0] == src else None)
            if m is not None and (best is None or m > best[1]):
                best = (src, m)
        if best is not None:
            out[t] = best
    return out


class _Pass:
    """What every feed's rows read alike, read once for a pass over one feed's symbols or every feed's:
    the stored series, the symbols opened in the chart or on a watchlist, the updates pause; and the
    caller's `newest_of` (the newest bar of each symbol in any feed: each span is downloaded by one feed
    only)."""

    def __init__(self, store: Store, now: datetime):
        self.holders = store.series_holders()  # once, not once a symbol
        self.asked = collector.priority_requests(store, now)  # opened in the chart: taken before anything else
        self.live_too = set(self.asked) | set(collector.watchlist_tickers(store))  # fetched through the session
        self.paused = collector.updates_pause(store, now)
        self.picked = collector.picked_symbols(store, now) if self.paused else set()
        self.newest_of: dict[str, tuple[str, int]] = {}


def _feed_edges(store: Store, source: str, watch: list[dict], brief: bool = False) -> tuple[dict[str, set], dict[str, tuple]]:
    """A feed's continuous futures' contracts ({product: {contract}}) and the first and last minute bar of
    each of its symbols and contracts ({ticker: (first, last)}). `brief` (brief_status's rows): the first
    only where a row rests on it (a symbol without a backfill date, a future's contracts), None elsewhere:
    half the index seeks."""
    # Each kind of fact read once for all of the feed's symbols, a few statements whatever their number
    # (Monday list item 16, 2026-11-24): read a symbol at a time they were about seven statements each,
    # some 230,000 for 33,145 symbols, 11 s on Windows and two minutes from Linux, where each crosses the link.
    rolls = store.rolls_of(source) if any(i["asset"] == "future" for i in watch) else {}
    contracts_of = {i["source_ticker"]: {t for _, t in rolls.get(i["source_ticker"], ())}  # source_ticker = product
                    for i in watch if i["asset"] == "future"}
    plain = [i["ticker"] for i in watch if i["asset"] != "future"]
    contracts = sorted({t for c in contracts_of.values() for t in c})
    if not brief:
        return contracts_of, store.bar_edges_many(source, plain + contracts)
    firsts = {i["ticker"] for i in watch if i["asset"] != "future" and i.get("backfilled_to") is None} | set(contracts)
    edges = store.bar_edges_many(source, sorted(firsts))
    lasts = [t for t in plain if t not in firsts]  # each one's newest bar in this feed alone: newest_many's seeks
    for t, (_, ms) in store.newest_many(lasts, "minute", {(t.upper(), "minute"): [source] for t in lasts}).items():
        edges[t] = (None, ms)
    return contracts_of, edges


def _feed_rows(store: Store, settings: Settings, source: str, now: datetime, current: str | None,
               watch: list[dict], shared: _Pass, profiles: dict, contracts_of: dict, edges_of: dict,
               brief: bool = False) -> tuple[list[dict], list[tuple]]:
    """One feed's rows (symbol_status, then what holds a symbol back: closed, retired, blocked, next,
    held), each with its watch row and history floor. `brief`: brief_status's rows, and the last
    scans' findings are not read (the symbol list shows none of them)."""
    from liminal_libs.sources import providers

    today = now.date()
    plugin = providers().get(source)
    per_request = plugin.per_request.get("minute") if plugin else None  # None: BARS_PER_REQUEST
    keys_missing = bool(plugin and plugin.keys_set(settings) is False)
    settings = settings.for_source(source)
    me = profiles.get(source)
    asked, live_too, paused, picked, newest_of = shared.asked, shared.live_too, shared.paused, shared.picked, shared.newest_of
    rows, items = [], []
    probed = {} if brief else store.probes(source)
    # the same for every symbol of an asset class (and exchange abroad) at one moment: once each
    floors: dict[str, date] = {}
    horizons: dict[tuple, datetime] = {}
    for item in watch:
        asset = item["asset"]
        floor = floors.get(asset)
        if floor is None:
            floor = floors[asset] = history_floor(settings.tier, today, asset)
        if asset == "future":
            spans = [e for e in (edges_of.get(t) for t in contracts_of[item["source_ticker"]]) if e]
            edges = (min(e[0] for e in spans), max(e[1] for e in spans)) if spans else None
        else:
            edges = edges_of.get(item["ticker"])
        newest = newest_of.get(item["ticker"]) if asset != "future" else None
        if item["ticker"] in live_too:
            horizon = now
        else:
            key = (asset, item.get("exchange") if asset == "stock" else None)
            horizon = horizons.get(key)
            if horizon is None:
                horizon = horizons[key] = freshness.history_horizon(freshness.hours(source, asset), settings.tier,
                                                                    now, key[1])
        if brief:
            row = brief_status(item, edges, floor, today, now, settings.tier, current,
                               newest[1] if newest else None, horizon)
        else:
            row = symbol_status(item, edges, floor, today, now, settings.tier, current,
                                probed.get(item["ticker"].upper()), newest[1] if newest else None,
                                per_request, horizon=horizon)
        if item.get("closed_at"):
            row.update(state="closed", requestsLeft=0, progress=1.0, note="archive complete: not asked again")
        elif item.get("retired_on"):
            row.update(state="retired" if row["state"] in ("new", "current") else row["state"],
                       note=f"no longer listed since {item['retired_on']}: history only, no new data expected")
        elif me is not None and item["asset"] != "future" and item["resolution"] != "trades" \
                and item["asset"] not in me.assets:
            row.update(state="blocked", requestsLeft=0,
                       note="keys not set" if keys_missing else f"{source} has no {item['asset']} data here")
        elif row["state"] != "fetching" and item["ticker"] in asked and (
                item.get("synced_at") is None or item["synced_at"] < asked[item["ticker"]]["at"]) \
                and collector.feed_needs(item, settings.tier, now):  # asked of this feed only if it has something
            row.update(state="next", note="opened in the chart: taken before anything else")
        elif paused and row["state"] == "new" and item["ticker"] not in picked and item.get("synced_at") \
                and now - item["synced_at"] < timedelta(days=collector.UPDATES_GAP_DAYS):
            row.update(state="held", note=f"updates paused until {paused['until'][:10]}: not picked, not missing much")
        rows.append(row)
        items.append((item, floor))
    return rows, items


def _plan_rows(store: Store, source: str, now: datetime, rows: list[dict], items: list[tuple], chosen: set[int],
               profiles: dict) -> list[dict]:
    """The `chosen` rows' download plans (symbol_rows): the spans this feed should download, as requests."""
    from liminal_libs.coverage import Planner
    from liminal_libs.sources import providers

    plugin = providers().get(source)
    per_request = plugin.per_request.get("minute") if plugin else None  # None: BARS_PER_REQUEST
    me = profiles.get(source)
    planner = Planner(store, profiles, now)  # the scores, the scheme and the watch rows read once for the pass
    for i in sorted(chosen):
        row, (item, floor) = rows[i], items[i]
        row["planned"] = True
        if (me is None or len(profiles) < 2 or item["asset"] == "future" or item["resolution"] == "trades"
                or row["state"] in ("closed", "retired", "blocked")):
            continue
        item_floor = max(floor, item["listed_from"]) if item.get("listed_from") else floor
        gaps = planner.plan(me, item["ticker"], item["asset"], "minute", item_floor, item.get("listed_from"))
        missing_days = sum(b - a for a, b in gaps) / 86_400_000
        per_day = MINUTES_PER_DAY.get(item["asset"], 960) * (1 if item["asset"] == "crypto" else 5 / 7)
        row["requestsLeft"] = math.ceil(missing_days * per_day / (per_request or BARS_PER_REQUEST))
        row["gapDays"] = round(missing_days, 1)
        if row["state"] in ("queued", "backfilling") and missing_days < 1:
            row.update(state="current", progress=1.0)  # other feeds hold the rest
    return rows


def ranked(rows: list[dict], order: dict[str, int] | None = None) -> list[int]:
    """Row indexes, most worth seeing first: by state (STATE_RANK), then the initializer's order
    (collector.fetch_order: {ticker: rank})."""
    order = order or {}
    return sorted(range(len(rows)), key=lambda i: (STATE_RANK.get(rows[i]["state"], 9),
                                                   order.get(rows[i]["ticker"], len(order)), rows[i]["ticker"]))


def _ticks(store: Store, settings: Settings) -> dict:
    """The tick store: size, free disk, the backfill window and whether backfill is paused."""
    import shutil

    free = shutil.disk_usage(store.feeds_dir if store.feeds_dir and store.feeds_dir.is_dir() else Path.home()).free
    series = sum(1 for _, _, k in store.stored_series() if k == "trades")
    return {"bytes": store.ticks_bytes(), "freeBytes": free, "series": series,
            "days": getattr(settings, "tick_history_days", 365), "paused": store.kv_get("ticks:backfill-paused") or None}


def _directory(store: Store, source: str, settings: Settings, used_today: int) -> dict:
    from liminal_libs.collector import COMPANY_TYPES, DAILY_RESERVE

    s = store.directory_stats(source, COMPANY_TYPES)
    left = max(0, s["companies"] - s["iconsChecked"])
    per_day = max(0, settings.max_requests_per_day - DAILY_RESERVE)
    return {**s, "remaining": left, "requestsLeft": left * 2,
            "days": round(left * 2 / per_day, 1) if per_day else None,
            "updated": store.kv_get(f"directory:{source}")}


def live_feeds(store: Store, settings: Settings, source: str, now: datetime) -> dict:
    """Feeds of the current session (the fetcher only handles past sessions): for each asset
    class on the watchlist, how current its data can be on this plan and whether it is being
    recorded live right now."""
    beat = store.kv_get(RECORDER_KEY)
    recording = bool(beat and (now - datetime.fromisoformat(beat)).total_seconds() < 120)
    streams, live_tickers = _streams(store, now) if recording else ({}, [])
    settings = settings.for_source(source)
    by_asset: dict[str, list[str]] = {}
    for w in store.watchlist(source):
        by_asset.setdefault(w["asset"], []).append(w["ticker"])
    feeds = []
    for asset, tickers in sorted(by_asset.items()):
        d = freshness.plan_delay(settings.tier, asset)
        live = d.kind == "delay"
        feeds.append({
            "asset": asset, "symbols": sorted(tickers), "delay": d.describe(),
            "delayMinutes": int(d.lag.total_seconds() // 60) if live else None,
            "available": live, "realtime": live and d.lag.total_seconds() == 0,
            "recording": recording and live,
            "note": None if live else "your plan has end-of-day data only: no current-session feed",
        })
    abroad = sorted({w["ticker"] for w in store.watchlist() if w["asset"] == "stock" and is_foreign(w.get("exchange"))})
    if abroad:  # listings outside the US (2026-11-02): each day comes with its exchange's feed's run, no session feed
        feeds.append({"asset": "abroad", "symbols": abroad, "delay": "end of day (its exchange's feed)", "delayMinutes": None,
                      "available": False, "realtime": False, "recording": False,
                      "note": "listings outside the US: no current-session feed; each day comes with its feed's run"})
    return {"recording": recording and (any(f["recording"] for f in feeds) or bool(live_tickers)),
            "available": any(f["available"] for f in feeds) or bool(streams), "feeds": feeds,
            "streams": streams, "liveTickers": live_tickers, "recorder": recording,
            "checks": exchange_checks(store, source, now)}


LIVE_FRESH_SECONDS = 300  # a pair whose last trade is older than this is not shown as live


def _streams(store: Store, now: datetime) -> tuple[dict, list[str]]:
    """The live recorder's streams (live.py): per exchange whether it is connected and, per pair,
    trades recorded, the last price and when; and the tickers trading live right now."""
    streams = store.kv_json(STATUS_KEY, {}).get("streams", {})
    if not isinstance(streams, dict):
        return {}, []
    now_ms = now.timestamp() * 1000
    live = sorted({t for s in streams.values() if s.get("connected")
                   for t, p in s.get("pairs", {}).items() if p.get("last") and now_ms - p["last"] < LIVE_FRESH_SECONDS * 1000})
    return streams, live


def exchange_checks(store: Store, source: str, now: datetime) -> list[dict]:
    """The background checks that keep the Markets globe and the news current: when each last
    ran, what it found, when it runs next and what it costs."""
    from . import world
    from liminal_libs.collector import CALENDAR_REFRESH_DAYS, NEWS_REFRESH_MINUTES

    checks = []
    try:
        markets = world.world_markets(now)
        stocks = [m for m in markets if m.get("kind", "stock") == "stock"]
        centres = [m for m in markets if m.get("kind") == "fx"]
        crypto = [m for m in markets if m.get("kind") == "crypto"]
        open_now = sum(m.get("state") == "open" for m in stocks)
        lunch = sum(m.get("state") == "break" for m in stocks)
        checks.append({"name": "World exchange status", "last": now.isoformat(), "next": "continuous",
                       "found": f"{open_now} of {len(stocks)} exchanges open" + (f", {lunch} at lunch" if lunch else "")
                       + f"; FX centres {sum(m.get('state') == 'open' for m in centres)} of {len(centres)} in business hours"
                       + f"; {len(crypto)} crypto exchanges (24/7)",
                       "cost": "free (exchange calendars)"})
    except Exception as e:  # calendars still loading
        checks.append({"name": "World exchange status", "last": None, "next": "continuous", "found": str(e), "cost": "free"})
    days = store.proxy_days(source)
    moves = store.proxy_moves(source)
    checks.append({"name": "Market moves (proxy funds)",
                   "last": days[-1].isoformat() if days else None,
                   "next": "each sync, once the next session is published (overnight)",
                   "found": f"{len(moves)} markets, {days[-2].isoformat()} → {days[-1].isoformat()}" if len(days) >= 2
                   else "waiting for two published days",
                   "cost": "1 request per trading day"})
    cal = store.kv_get(f"calendar:{source}")
    holidays = len(store.market_holidays(source))
    checks.append({"name": "Exchange holidays & futures schedules", "last": cal,
                   "next": (date.fromisoformat(cal) + timedelta(days=CALENDAR_REFRESH_DAYS)).isoformat() if cal else "next sync",
                   "found": f"{holidays} upcoming US closures/early closes; CME session schedules",
                   "cost": "~5 requests per week"})
    news = store.kv_get(f"news:{source}")
    recent = len(store.news(source, since_ms=int((now - timedelta(hours=48)).timestamp() * 1000), limit=500))
    checks.append({"name": "Headlines", "last": news,
                   "next": (datetime.fromisoformat(news) + timedelta(minutes=NEWS_REFRESH_MINUTES)).isoformat() if news else "next sync",
                   "found": f"{recent} in the last 48 h", "cost": f"1 request, at most every {NEWS_REFRESH_MINUTES} min"})
    return checks


PACE_DAYS = 3  # the month's pace: the requests of the last whole days and today so far, on average


def month_allowance(by_day: dict[str, int], per_day: int, now: datetime) -> dict:
    """A feed's month (UTC days) against its daily cap, so every allowance can be seen being spent:
    the requests used, the month's allowance (the cap, every day), what past days left unspent (a
    day's cap does not carry over: lapsed), what is left, and what the pace of the last whole days
    (PACE_DAYS) and today so far spends by the month's end, no day past its cap (a feed that began
    yesterday paces on yesterday and today, not on the empty days before it). `by_day`: requests
    per UTC day (ISO dates) this month."""
    now = now.astimezone(timezone.utc)
    today = now.date()
    first = today.replace(day=1)
    days = calendar.monthrange(today.year, today.month)[1]
    used = sum(n for d, n in by_day.items() if first.isoformat() <= d <= today.isoformat())
    past = [by_day.get((first + timedelta(days=i)).isoformat(), 0) for i in range((today - first).days)]
    lapsed = sum(max(0, per_day - n) for n in past)
    allowance = per_day * days
    so_far = by_day.get(today.isoformat(), 0)
    day_gone = (now - datetime(today.year, today.month, today.day, tzinfo=timezone.utc)).total_seconds() / 86_400
    started = next((i for i, n in enumerate(past) if n), len(past))  # the days before a feed began: not its pace
    recent = past[max(started, len(past) - PACE_DAYS):]  # a month's first day has none: today's rate alone
    pace = (sum(recent) + so_far) / max(len(recent) + day_gone, 1 / 24)
    projected = round(used + min(max(0, per_day - so_far), pace * (1 - day_gone))
                      + min(pace, per_day) * (days - today.day))
    return {"used": used, "allowance": allowance, "lapsed": lapsed, "left": max(0, allowance - used - lapsed),
            "pace": round(pace), "projected": projected,
            "share": round(projected / allowance, 4) if allowance else None}


def limits(store: Store, settings: Settings, now: datetime) -> list[dict]:
    """Every server's limits beside what this machine keeps to and has used: the request window
    (and how full it is now, from the window runs share), the caps per run and per day, today's
    requests and the month's (month_allowance), and a wait in progress (a full window or a
    server's Retry-After) with its reason."""
    from liminal_libs.ratelimit import describe, load_times, wait_key, window_state
    from liminal_libs.sources import providers

    t = now.timestamp()
    rows = []
    for name, p in providers().items():
        feed = settings.for_source(name)
        calls, period = p.rate_window(settings)
        published = p.limits or (  # Massive's depends on the plan
            f"{feed.tier.name} plan: {describe(feed.tier.requests_per_minute, 60.0)}")
        wait = store.kv_json(wait_key(name))
        used = store.requests_today(name)
        today = now.astimezone(timezone.utc).date()
        month = store.requests_by_day(name, today.replace(day=1).isoformat())
        month[today.isoformat()] = max(used, month.get(today.isoformat(), 0))  # as the daily cap counts it
        rows.append({
            "source": name, "plan": feed.tier.name, "published": published, "keptTo": describe(calls, period),
            "window": window_state(load_times(store, name), calls, period, t),
            "perRun": feed.max_requests_per_run, "perDay": feed.max_requests_per_day,
            "today": used, "leftToday": max(0, feed.max_requests_per_day - used),
            "month": month_allowance(month, feed.max_requests_per_day, now),
            "wait": wait if wait and wait.get("until", 0) > t else None,
        })
    return rows


def health(store: Store, settings: Settings, now: datetime, limit_rows: list[dict], running: list[dict] | None) -> list[dict]:
    """Each source's state, for the Fetcher view and the status bar, with why:
    - fetching: a run of it is going now;
    - limited: today's requests are used up, the server rate-limited its last run, or it is
      waiting out a full request window now;
    - down: its last run failed (the server or the network);
    - off: not set up here (no key, or this copy of the app is offline);
    - done: a public archive with every symbol filled (not asked again);
    - ok: its last run went through (stopping at its per-run cap is how backfills go);
    - idle: it has not run yet."""
    from liminal_libs.sources import feed_profiles, providers

    profiles = feed_profiles(settings)
    limits_by = {r["source"]: r for r in limit_rows}
    last = store.last_runs()
    t = now.timestamp()
    out = []
    for name, plugin in providers().items():
        p, lim, run = profiles.get(name), limits_by.get(name, {}), last.get(name)
        msg = (run or {}).get("message") or ""
        if settings.offline:
            state, why = "off", "this copy of the app is offline (LIMINAL_OFFLINE): it fetches nothing"
        elif p is None or not p.assets:
            state, why = "off", f"key not set ({plugin.key_hint or 'key'})"
        elif kill := killswitch.killed(store, name, "fetch", now):
            state, why = "killed", (f"killed until {kill['until'][11:16]} UTC (strike {kill.get('strikes', 1)}): "
                                    f"{kill['why'][:140]}; `kills release {name}` lifts it")
        elif going := next((r for r in running or () if r.get("source") == name), None):  # the runs going now
            state, why = "fetching", f"running now: {going.get('requests') or 0:,} requests"
        elif lim.get("leftToday") == 0:
            state, why = "limited", f"today's {lim.get('perDay', 0):,} requests are used; resets at 00:00 UTC"
        elif run and run["status"] == "error":
            state, why = "down", f"last run failed: {msg[:160] or 'no message'}"
        elif run and "rate limited" in msg:
            state, why = "limited", f"the server rate-limited the last run: {msg[:160]}"
        elif lim.get("wait") and lim["wait"].get("until", 0) - t > 30:
            state, why = "limited", f"waiting {round(lim['wait']['until'] - t)} s: {lim['wait'].get('reason', '')}"
        elif plugin.archival and all(w.get("closed_at") for w in store.watchlist(name)) and store.watchlist(name):
            state, why = "done", "archive complete: every symbol filled, not asked again"
        elif run is None:
            state, why = "idle", "has not run yet"
        else:
            state = "ok"
            why = f"last run: {run.get('rows') or 0:,} rows, {run.get('requests') or 0:,} requests" + (
                " (stopped at its per-run cap: continues next run)" if "cap" in msg and "reached" in msg else "")
        out.append({"source": name, "state": state, "why": why, "lastRun": run and {
            k: run.get(k) for k in ("started_at", "finished_at", "status", "requests", "rows", "message")}})
    return out


ABLE_STATES = ("ok", "fetching", "idle", "done")


def can_fetch(rows: list[dict]) -> bool:
    """Whether any set-up source can fetch now (the status bar says so when none can)."""
    return any(r["state"] in ABLE_STATES for r in rows if r["state"] != "off")


DERIVE_FRESH_MS = 120_000  # a build not heard from for this long has ended (or died)


def _pause(store: Store, now: datetime) -> dict | None:
    from liminal_libs.collector import pause_state

    return pause_state(store, now)


def derive_progress(store: Store, now: datetime) -> dict | None:
    """What derive.py is building now (frames from finer bars, for the status bar), or None."""
    from liminal_libs.derive import PROGRESS_KEY

    p = store.kv_json(PROGRESS_KEY, {})
    if not p or now.timestamp() * 1000 - p.get("at", 0) > DERIVE_FRESH_MS:
        return None
    return p


def activity(store: Store, settings: Settings, db_path: Path, source: str = "massive",
             now: datetime | None = None, focus: str | None = None,
             rows_cache: dict | None = None, rows_ttl_s: float = 0.0) -> dict:
    """The Fetcher view and the status bar: runs, the feed's symbols (the DETAIL_ROWS most worth
    seeing, with `focus` (the open symbol) always among them; every symbol counted by state),
    limits, each source's state, live feeds (0.2.35: no log lines: they are the admin's, GET /api/log-lines,
    logpanel). With `rows_cache`, the symbols' rows (a few
    index seeks a symbol in every feed file) are kept `rows_ttl_s`, built again sooner when the
    symbol being fetched changes."""
    now = (now or datetime.now(timezone.utc)).astimezone(ET)
    today = now.date()
    settings = settings.for_source(source)  # the feed's own plan, rate and caps
    floor = history_floor(settings.tier, today)

    # The feeds run side by side: a long pass (Massive's takes hours) stays listed among the newest
    # runs, and a run is going while its feed's lock is held (the whole database's: every feed's).
    recent = store.runs(25)
    runs = [*recent, *(r for r in store.runs_going() if r["id"] not in {x["id"] for x in recent})]
    held = fetching_feeds(db_path)
    alive = [r for r in runs if r["status"] == "running" and (r["source"] in held or None in held)]
    going = {r["id"] for r in alive}
    mine = next((r for r in alive if r["source"] == source), None)
    live = mine or (alive[0] if alive else None)  # this feed's run, else the newest going
    current = mine["current"] if mine else None
    for r in runs:
        start, end = _utc(r["started_at"]), _utc(r["finished_at"])
        r["seconds"] = round(((end or now) - start).total_seconds()) if start else None
        if r["status"] == "running" and r["id"] not in going:
            r["status"] = "abandoned"  # the process died; the feed's next run marks it so in the database

    focus_set = frozenset({focus.upper()}) if focus else frozenset()
    key = (source, current, focus_set)
    hit = rows_cache.get(key) if rows_cache is not None else None
    if hit is not None and _time.monotonic() - hit[0] < rows_ttl_s:
        every, order = hit[1], hit[2]
    else:
        # the run's own order: watchlists, the last session's big movers, then the most traded
        order = collector.fetch_order(store, source, [w["ticker"] for w in store.watchlist(source) if w["asset"] == "stock"])
        every = symbol_rows(store, settings, source, now, current, detail=DETAIL_ROWS, focus=focus_set, order=order)
        if rows_cache is not None:
            rows_cache.clear()  # one feed, one fetching symbol at a time: only the newest is kept
            rows_cache[key] = (_time.monotonic(), every, order)
    symbols = [every[i] for i in ranked(every, order) if every[i].get("planned")]
    counts: dict[str, int] = {}
    for s in every:
        counts[s["state"]] = counts.get(s["state"], 0) + 1

    used = store.requests_today(source)
    left = sum(s["requestsLeft"] for s in every)
    per_day = settings.max_requests_per_day
    limit_rows = limits(store, settings.origin or settings, now)
    sources_health = health(store, settings.origin or settings, now, limit_rows, alive)
    rpm = settings.tier.requests_per_minute
    return {
        "now": now.isoformat(), "source": source,
        "plan": {
            "tier": settings.tier.name, "requestsPerMinute": rpm, "historyFloor": floor.isoformat(),
            "maxPerRun": settings.max_requests_per_run, "maxPerDay": per_day, "refreshHours": settings.refresh_hours,
        },
        "today": {"requests": used, "remaining": max(0, per_day - used)},
        "running": live is not None,
        "live": live,  # this feed's run, else the newest going
        "fetching": [{k: r[k] for k in ("source", "command", "current", "requests", "seconds")} for r in alive],
        "scanning": bool(live and live["command"].startswith("scan")),
        "newData": counts.get("new", 0),
        "backfill": {
            "done": sum(s["progress"] >= 1 for s in every), "total": len(every), "requestsLeft": left,
            "runs": math.ceil(left / settings.max_requests_per_run) if settings.max_requests_per_run else None,
            "days": round(left / per_day, 1) if per_day else None,
        },
        "symbols": symbols,
        "symbolCounts": counts,
        "symbolTotal": len(every),
        "directory": _directory(store, source, settings, used),
        "ticks": _ticks(store, settings),
        "liveFeeds": live_feeds(store, settings, source, now),
        "derive": derive_progress(store, now),
        "paused": _pause(store, now),
        "updatesPause": collector.updates_pause(store, now),
        "limits": limit_rows,
        "health": sources_health,
        "canFetch": can_fetch(sources_health),
        "offline": bool(settings.offline),  # a copy that fetches nothing (LIMINAL_OFFLINE): said so, not "unable"
        "priority": {t: {"at": v["at"].isoformat(), "runs": v["runs"]}
                     for t, v in collector.priority_requests(store, now).items()},
        "runs": runs,
    }
