"""Research datasets: parsers, one file per provider, closed files, refresh cadence."""
from __future__ import annotations

import io
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
import requests

from liminal_libs import datasets
from liminal_libs.datasets import DATASETS, due_files, fetch, status
from liminal_libs.sources import dataset as sdk
from liminal_libs.storage import Store

import plugin_integrator_federal.cftc as cftc  # the CFTC's URL and publication rule: its package's
import plugin_integrator_french as french  # the library's URL: its package's

TODAY = date(2026, 10, 23)


@pytest.fixture(autouse=True)
def fetched_on_today(monkeypatch):
    """Files are recorded as fetched on TODAY, the day the tests schedule from, not on the real
    date: refresh cadences compare the two (on a later real date files looked fetched since)."""
    from liminal_libs.storage import datasets as stored

    monkeypatch.setattr(stored, "_now", lambda: f"{TODAY.isoformat()}T16:00:00+00:00")


@pytest.fixture(autouse=True)
def no_submodules(tmp_path, monkeypatch):
    """Tests never touch the repository's own dataset submodules."""
    monkeypatch.setattr(datasets, "REPOS", tmp_path / "no-repos")

FRENCH_DAILY = """This file was created by CMPT_ME_BEME_RETS_DAILY using the 202608 CRSP database.
The Tbill return is the simple daily rate.

,Mkt-RF,SMB,HML,RF
19260701,    0.10,   -0.25,   -0.27,    0.01
19260702,    0.45,   -0.33,   -0.06,    0.01
19260706,  -99.99,    0.12,   -0.11,    0.01

Copyright 2026 Kenneth R. French
"""

COT_HEADER = ("Market and Exchange Names,As of Date in Form YYMMDD,As of Date in Form YYYY-MM-DD,"
              "CFTC Contract Market Code,Open Interest (All),Noncommercial Positions-Long (All),"
              "Noncommercial Positions-Short (All),Noncommercial Positions-Spreading (All),"
              "Commercial Positions-Long (All),Commercial Positions-Short (All),"
              "Nonreportable Positions-Long (All),Nonreportable Positions-Short (All)\n")


def _cot(day: str) -> str:
    return COT_HEADER + (f'"WHEAT-SRW - CHICAGO BOARD OF TRADE",{day[2:].replace("-", "")},{day},001602,'
                         "400000,100000,90000,20000,150000,200000,30000,20000\n")


def _zip(name: str, text: str) -> bytes:
    """A zip of one file, the same bytes each time it is made: the entry is dated 1980 (given a
    name alone, writestr dates it now, at 2-second resolution, so two downloads of "the same file"
    made across a tick differed and the second counted as a new version: CI on Windows, 3.12)."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0)), text)
    return buf.getvalue()


class _Resp:
    def __init__(self, status: int, content: bytes = b""):
        self.status_code, self.content = status, content

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}")


class _Session:
    """Answers each URL from `route(url)`: a response, or an exception to raise."""

    def __init__(self, route):
        self.route, self.calls = route, []

    def get(self, url, headers=None, timeout=None):
        self.calls.append(url)
        r = self.route(url)
        if isinstance(r, Exception):
            raise r
        return r


def _web(url: str):
    if "Factors_daily" in url:
        return _Resp(200, _zip("F-F_Research_Data_Factors_daily.CSV", FRENCH_DAILY))
    if "deacot2026" in url:
        return _Resp(404)  # this year's file not published yet
    if "deacot" in url:
        year = "2010" if "1986_2016" in url else url[-8:-4]
        return _Resp(200, _zip("annual.txt", _cot(f"{year}-03-02")))
    if "constituents" in url:
        return _Resp(200, b"Symbol,Security,GICS Sector,GICS Sub-Industry,Headquarters Location,Date added,CIK,Founded\n"
                          b"AAPL,Apple Inc.,Information Technology,Technology Hardware,Cupertino,1982-11-30,0000320193,1977\n"
                          b"JPM,JPMorgan Chase,Financials,Diversified Banks,New York,1975-06-30,0000019617,2000\n")
    return requests.ConnectionError("unreachable")


def test_fetch_keeps_each_provider_in_its_own_file(tmp_path):
    session = _Session(_web)
    lines = []
    with Store(tmp_path / "m.db") as store:
        done = fetch(store, ["french-3-factors-daily", "cftc-cot-legacy", "sp500-constituents"], today=TODAY,
                     session=session, log=lines.append)
        assert done == {"french-3-factors-daily": 1, "cftc-cot-legacy": 10, "sp500-constituents": 1}
        assert any("deacot2026.zip not published yet" in l for l in lines)
        files = store.dataset_files("cftc-cot-legacy")
        assert len(files) == 10 and all(f["closed"] for f in files.values())  # past years and the archive: final
        assert not store.dataset_files("french-3-factors-daily")[french.FRENCH + "F-F_Research_Data_Factors_daily_CSV.zip"]["closed"]
        series = {r["series"]: r for r in store.dataset_series("cftc", "cftc-cot-legacy")}
        assert series["001602:open_interest"]["n"] == 10  # one value per year file
        assert store.dataset_values("french", "french-3-factors-daily", "SMB")["value"].tolist() == [-0.25, -0.33, 0.12]
        assert store.constituents("sp500", "S&P 500")["AAPL"]["sector"] == "Technology"  # GICS mapped to the map's names
        assert store.quality("cftc-cot-legacy", "dataset")["score"] == 1.0  # official
        assert store.quality("french-3-factors-daily", "dataset")["score"] == 0.85  # the researcher's own library
        assert store.quality("sp500-constituents", "dataset")["score"] == 0.8  # a mirror
        rows = {d["name"]: d for d in status(store, TODAY)}
        assert rows["cftc-cot-legacy"]["closed"] == 10 and rows["sp500-constituents"]["members"] == 2
        assert rows["shiller-us-market-monthly"]["files"] == 0
    assert sorted(f.name for f in (tmp_path / "datasets").glob("*.db")) == ["cftc.db", "french.db", "sp500.db"]

    with Store(tmp_path / "m.db") as store:  # again: closed files never asked, the open ones not yet due
        again = _Session(_web)
        fetch(store, ["cftc-cot-legacy", "french-3-factors-daily"], today=TODAY + timedelta(days=3), session=again,
              log=lines.append)
        assert again.calls == [cftc.CFTC + "deacot2026.zip"]  # the one never fetched
        fetch(store, ["french-3-factors-daily"], today=TODAY + timedelta(days=31), session=again, log=lines.append)
        assert again.calls[-1].endswith("F-F_Research_Data_Factors_daily_CSV.zip")  # due after 30 days


def test_a_failing_file_leaves_the_others(store):
    lines = []
    done = fetch(store, ["shiller-us-market-monthly", "sp500-constituents"], today=TODAY, session=_Session(_web),
                 log=lines.append)
    assert done == {"shiller-us-market-monthly": 0, "sp500-constituents": 1}
    assert any("not fetched (unreachable); tried again next time" in l for l in lines)
    assert store.dataset_files("shiller-us-market-monthly") == {}  # not marked: asked again next time


def test_scheduled_refresh_never_starts_a_dataset(store):
    session = _Session(_web)
    fetch(store, today=TODAY, session=session, log=lambda *_: None, only_started=True)
    assert session.calls == []
    fetch(store, ["sp500-constituents"], today=TODAY, session=session, log=lambda *_: None)
    fetch(store, today=TODAY + timedelta(days=8), session=session, log=lambda *_: None, only_started=True)
    assert len(session.calls) == 2 and all("constituents" in c for c in session.calls)


def test_due_files_force_skips_closed(store):
    ds = DATASETS["cftc-cot-legacy"]
    fetch(store, ["cftc-cot-legacy"], today=TODAY, session=_Session(_web), log=lambda *_: None)
    assert due_files(store, ds, TODAY, force=True) == [(cftc.CFTC + "deacot2026.zip", False)]
    with pytest.raises(ValueError):
        store.save_dataset_version("../x", "x", datasets.Parsed(), 0, "test")


def test_shiller_zeros_are_missing_and_what_a_new_version_drops_is_withdrawn(store):
    first = (b"Date,SP500,Earnings,PE10\n1871-01-01,4.44,0.4,0\n2026-08-01,7711.32,0,0\n")
    second = (b"Date,SP500,Earnings,PE10\n1871-01-01,4.44,0.4,0\n2026-08-01,7711.32,0,0\n2026-09-01,7669.41,0,0\n")
    files = iter([first, second])
    session = _Session(lambda url: _Resp(200, next(files)))
    fetch(store, ["shiller-us-market-monthly"], today=TODAY, session=session, log=lambda *_: None)
    series = {r["series"]: r["n"] for r in store.dataset_series("shiller", "shiller-us-market-monthly")}
    assert series == {"SP500": 2, "Earnings": 1}  # PE10 had only zeros: no values, no series
    store.save_dataset_version("shiller", "shiller-us-market-monthly",
                               datasets.Parsed(values=[("Old", 0, 1.0)], series={"Old": ("Old", "", "month")}), 1, "t")
    fetch(store, ["shiller-us-market-monthly"], today=TODAY, session=session, log=lambda *_: None, force=True)
    series = {r["series"]: r["n"] for r in store.dataset_series("shiller", "shiller-us-market-monthly") if r["n"]}
    assert series == {"SP500": 3, "Earnings": 1}  # the series the new version dropped is withdrawn
    assert store.dataset_values("shiller", "shiller-us-market-monthly", "Old", as_of=10)["value"].tolist() == [1.0]


def test_chart_app_lists_datasets_and_maps_members_by_gics(tmp_path):
    import json

    from liminal_charts.gui.server import ChartApp

    s = Store(tmp_path / "m.db", check_same_thread=False)
    fetch(s, ["sp500-constituents"], today=TODAY, session=_Session(_web), log=lambda *_: None)
    s.watch("massive", ["JPM"], "minute")
    app = ChartApp(s)
    rows = {d["name"]: d for d in json.loads(json.dumps(app.datasets()))["datasets"]}
    assert rows["sp500-constituents"]["members"] == 2 and rows["cftc-cot-legacy"]["files"] == 0
    jpm = next(x for x in app.symbols() if x["ticker"] == "JPM")
    assert (jpm["sector"], jpm["sectorBasis"]) == ("Financial", "GICS (S&P 500 list)")
    s.close()


def test_viewer_endpoints(tmp_path):
    from liminal_charts.gui.server import ChartApp

    s = Store(tmp_path / "m.db", check_same_thread=False)
    fetch(s, ["cftc-cot-legacy", "french-3-factors-daily"], today=TODAY, session=_Session(_web), log=lambda *_: None)
    app = ChartApp(s)
    markets = app.dataset_series("cftc-cot-legacy")["markets"]
    assert [(m["code"], m["name"], m["openInterest"]) for m in markets] == [
        ("001602", "WHEAT-SRW - CHICAGO BOARD OF TRADE", 400000.0)]  # the name without the field
    assert [x["series"] for x in app.dataset_series("french-3-factors-daily")["series"]] == ["HML", "Mkt-RF", "RF", "SMB"]
    got = app.dataset_values("french-3-factors-daily", "Mkt-RF,SMB")["series"]
    assert got["SMB"]["v"] == [-0.25, -0.33, 0.12] and got["SMB"]["unit"] == "%" and len(got["SMB"]["t"]) == 3
    cot = app.dataset_values("cftc-cot-legacy", "001602:noncommercial_long")["series"]["001602:noncommercial_long"]
    assert cot["v"] == [100000.0] * 10 and cot["freq"] == "week"
    with pytest.raises(KeyError):
        app.dataset_values("french-3-factors-daily", "Nope")
    with pytest.raises(LookupError):
        app.dataset_series("no-such-dataset")
    s.close()



# -- point in time ------------------------------------------------------------------------------

def _version(store, values, version_ms, origin, **kw):
    parsed = datasets.Parsed(values=values, series={"X": ("X", "%", "day")})
    return store.save_dataset_version("p", "d", parsed, version_ms, origin, **kw)


def test_revisions_and_withdrawals_are_versions_read_as_of_a_time(store):
    assert _version(store, [("X", 100, 1.0), ("X", 200, 2.0)], 1_000, "v1")["new"] == 2
    counts = _version(store, [("X", 100, 1.5), ("X", 300, 3.0)], 2_000, "v2", withdraw=True)
    assert (counts["revised"], counts["new"], counts["withdrawn"]) == (1, 1, 1)
    latest = store.dataset_values("p", "d", "X")
    assert latest.values.tolist() == [[100, 1.5], [300, 3.0]]  # 200 withdrawn, 100 revised
    then = store.dataset_values("p", "d", "X", as_of=1_500)
    assert then.values.tolist() == [[100, 1.0], [200, 2.0]]  # what was public before the revision
    assert store.dataset_values("p", "d", "X", as_of=500).empty  # nothing was public yet
    assert [v["value"] for v in store.dataset_versions("p", "d", "X", 100)] == [1.0, 1.5]
    assert _version(store, [("X", 100, 1.5), ("X", 300, 3.0)], 3_000, "v3", withdraw=True)["unchanged"] == 2
    assert {r["series"]: r["n"] for r in store.dataset_series("p", "d")} == {"X": 2}


def test_a_first_import_is_dated_by_the_publication_rule_never_after_the_file(store):
    _version(store, [("X", 100, 1.0), ("X", 9_000, 2.0)], 5_000, "v1", first_rule=lambda ts: ts + 1_000)
    assert [v["available_at"] for v in store.dataset_versions("p", "d", "X", 100)] == [1_100]  # by the rule
    assert [v["available_at"] for v in store.dataset_versions("p", "d", "X", 9_000)] == [5_000]  # capped at the file
    assert store.dataset_values("p", "d", "X", as_of=2_000)["ts"].tolist() == [100]


def test_publication_rules():
    tue = sdk.at(date(2026, 10, 20))  # COT as of Tuesday 20 Oct
    assert datetime.fromtimestamp(cftc.cot_published(tue) / 1000, sdk.ET) == datetime(
        2026, 10, 23, 15, 30, tzinfo=sdk.ET)  # Friday 15:30 ET
    aug = sdk.at(date(2026, 8, 17))
    assert sdk.day_of(sdk.months_after(2, 15)(aug)) == date(2026, 10, 15)  # French: mid-month after next
    dec = sdk.at(date(2026, 12, 1))
    assert sdk.day_of(sdk.months_after(1, 2)(dec)) == date(2027, 1, 2)  # across the year


def test_index_members_join_and_leave_point_in_time(store):
    def members(*tickers):
        return datasets.Parsed(constituents=[{"index": "S&P 500", "ticker": t, "name": t, "sector": "Technology",
                                              "added": "2020-03-02" if t == "AAA" else None} for t in tickers])

    store.save_dataset_version("sp500", "sp", members("AAA", "BBB"), sdk.at(date(2026, 1, 5)), "c1")
    counts = store.save_dataset_version("sp500", "sp", members("AAA", "CCC"), sdk.at(date(2026, 6, 1)), "c2")
    assert (counts["joined"], counts["left"]) == (1, 1)
    assert set(store.constituents("sp500", "S&P 500")) == {"AAA", "CCC"}
    assert set(store.constituents("sp500", "S&P 500", as_of=sdk.at(date(2026, 3, 1)))) == {"AAA", "BBB"}
    assert set(store.constituents("sp500", "S&P 500", as_of=sdk.at(date(2021, 1, 1)))) == {"AAA"}  # date added


def test_downloads_are_kept_with_their_checksum_and_dated_by_last_modified(tmp_path):
    class Resp(_Resp):
        headers = {"Last-Modified": "Thu, 15 Oct 2026 14:00:00 GMT"}

    with Store(tmp_path / "m.db") as store:
        session = _Session(lambda url: Resp(200, _zip("F.CSV", FRENCH_DAILY)))
        fetch(store, ["french-3-factors-daily"], today=TODAY, session=session, log=lambda *_: None)
        f = next(iter(store.dataset_files("french-3-factors-daily").values()))
        assert f["version_at"] == datetime(2026, 10, 15, 14, tzinfo=timezone.utc) and len(f["sha256"]) == 64
        # recorded relative to the data folder (it can move), the file named by its checksum
        assert not Path(f["local_path"]).is_absolute() and f["local_path"].startswith("sources/datasets/french/") \
            and f["sha256"][:12] in f["local_path"]
        kept = datasets.local_file(store, next(iter(store.dataset_files("french-3-factors-daily"))), f["local_path"])
        assert kept.exists() and kept.parent == tmp_path / "sources" / "datasets" / "french"
        lines = []
        fetch(store, ["french-3-factors-daily"], today=TODAY, session=session, log=lines.append, force=True)
        assert any("unchanged" in l for l in lines)  # the same bytes: no new version


def test_kept_files_recorded_absolute_are_made_relative(tmp_path):
    """Before 2026-11-01 the ledger held absolute paths, and the rename moved the data folder and the
    repositories from under them: a download's is relinked by its place under sources/datasets/, a
    commit's by its dataset's repository and file; one already relative is left alone."""
    shiller = datasets.declared()["shiller-us-market-monthly"]
    old_data, old_repos = tmp_path / "MassiveData", tmp_path / "source" / "massive" / "data" / "github"
    with Store(tmp_path / "m.db") as store:
        store.set_dataset_file("french-3-factors-daily", "https://x/F.zip", 1, 1, sha256="a" * 64,
                               local_path=str(old_data / "sources" / "datasets" / "french" / "F.aaaaaaaaaaaa.CSV"))
        store.set_dataset_file("french-3-factors-daily", "https://x/G.zip", 1, 1, local_path="sources/datasets/french/G.csv")
        store.set_dataset_file(shiller.name, f"git:{shiller.git[0]}@abc", 1, 1, closed=True,
                               local_path=str(old_repos / shiller.git[0] / shiller.git[1]))
        assert datasets.relink_local_paths(store, log=lambda *_: None) == 2
        files = store.dataset_files("french-3-factors-daily")
        assert files["https://x/F.zip"]["local_path"] == "sources/datasets/french/F.aaaaaaaaaaaa.CSV"
        assert files["https://x/G.zip"]["local_path"] == "sources/datasets/french/G.csv"
        commit = store.dataset_files(shiller.name)[f"git:{shiller.git[0]}@abc"]["local_path"]
        assert commit == f"{shiller.git[0]}/{shiller.git[1]}"
        assert datasets.local_file(store, "git:x@abc", commit) == datasets.REPOS / commit
        assert datasets.local_file(store, "https://x/G.zip", "sources/datasets/french/G.csv") == \
            tmp_path / "sources" / "datasets" / "french" / "G.csv"
        assert datasets.relink_local_paths(store, log=lambda *_: None) == 0  # done once


class _StandInGit:
    """git, for the library's dataset reader (datasets._git), over repositories made here (0.2.19: the test made a
    real one with git, and the library read it with git; no test starts a process). A repository is a folder with a
    .git folder and its file's versions: [(iso date, text)], committed in that order, the file checked out at the
    newest. It answers what the reader asks, as git would: a fetch from an origin there is not, a ref by rev-parse
    (HEAD alone), the file's commits oldest first (`log --reverse --format=%H %cI <ref> -- <path>`), a version by
    `show <sha>:<path>`, and a checkout; anything else fails the test."""

    PATH = "data/data.csv"

    def __init__(self):
        self.repos: dict = {}
        self.asked: list[tuple] = []

    def make(self, root, commits):
        import hashlib

        (root / ".git").mkdir(parents=True)
        (root / "data").mkdir()
        (root / "data" / "data.csv").write_text(commits[-1][1])
        self.repos[root] = [(hashlib.sha1(f"{i} {when} {text}".encode()).hexdigest(), when, text)
                            for i, (when, text) in enumerate(commits)]

    def __call__(self, repo, *args, binary=False):
        self.asked.append(args)
        commits = self.repos[repo]
        if args == ("fetch", "--quiet", "origin"):
            raise datasets.GitError("'origin' does not appear to be a git repository")
        if args[:3] == ("rev-parse", "--verify", "--quiet"):
            if args[3] != "HEAD":
                raise datasets.GitError(f"git {args[0]} failed")
            out = commits[-1][0] + "\n"
        elif args == ("log", "--reverse", "--format=%H %cI", "HEAD", "--", self.PATH):
            out = "".join(f"{sha} {when}\n" for sha, when, _ in commits)
        elif args[0] == "show" and len(args) == 2:
            sha, path = args[1].split(":", 1)
            assert path == self.PATH
            out = next(text for s, _, text in commits if s == sha)
        elif args == ("checkout", "--quiet", "--detach", "HEAD"):
            out = ""
        else:
            raise AssertionError(f"git {args} is not what the reader asks")
        return out.encode() if binary else out


@pytest.mark.usefixtures("no_process")  # 0.2.19: no git started, by the test or by the library
def test_a_github_dataset_is_imported_commit_by_commit(tmp_path, monkeypatch):
    repos = tmp_path / "repos"
    git = _StandInGit()
    monkeypatch.setattr(datasets, "_git", git)
    git.make(repos / "datasets" / "s-and-p-500", [
        ("2024-02-01T04:00:00+00:00", "Date,SP500,PE10\n1990-01-01,339.97,17.05\n2024-01-01,4815.6,31.1\n"),
        ("2024-03-01T04:00:00+00:00", "Date,SP500,PE10\n1990-01-01,339.97,17.05\n2024-01-01,4815.6,31.1\n2024-02-01,5011.9,32.2\n"),
        ("2024-04-01T04:00:00+00:00", "Date,SP500,PE10\n1990-01-01,339.97,17.05\n2024-01-01,4815.6,31.3\n2024-02-01,5011.9,32.2\n"),
    ])
    monkeypatch.setattr(datasets, "REPOS", repos)
    ms = lambda iso: int(datetime.fromisoformat(iso).timestamp() * 1000)
    with Store(tmp_path / "m.db") as store:
        done = fetch(store, ["shiller-us-market-monthly"], today=TODAY, log=lambda *_: None)
        assert done == {"shiller-us-market-monthly": 3}
        name, jan24 = "shiller-us-market-monthly", sdk.at(date(2024, 1, 1))
        versions = store.dataset_versions("shiller", name, "PE10", jan24)
        assert [(v["value"], v["available_at"]) for v in versions] == [
            (31.1, sdk.at(date(2024, 2, 2)) if sdk.at(date(2024, 2, 2)) < ms("2024-02-01T04:00:00+00:00")
             else ms("2024-02-01T04:00:00+00:00")),  # the first commit: the rule, capped at the commit
            (31.3, ms("2024-04-01T04:00:00+00:00"))]  # revised by the third commit, at its time
        feb = store.dataset_versions("shiller", name, "SP500", sdk.at(date(2024, 2, 1)))
        assert [v["available_at"] for v in feb] == [ms("2024-03-01T04:00:00+00:00")]  # new in the second commit
        mid_march = store.dataset_values("shiller", name, "PE10", as_of=ms("2024-03-15T00:00:00+00:00"))
        assert mid_march["value"].tolist() == [17.05, 31.1, 32.2]  # February's value came on 1 March; 31.3 not yet
        assert len(store.dataset_files(name)) == 3 and all(f["origin"] for f in store.dataset_files(name).values())
        assert fetch(store, ["shiller-us-market-monthly"], today=TODAY, log=lambda *_: None, force=True) == {name: 0}
    assert [a for a in git.asked if a[0] == "show"] == [("show", f"{sha}:data/data.csv") for sha, _, _ in
                                                       git.repos[repos / "datasets" / "s-and-p-500"]]  # each once


def test_values_stored_before_versioning_are_carried_over(tmp_path):
    import sqlite3
    from contextlib import closing

    (tmp_path / "datasets").mkdir()
    with closing(sqlite3.connect(tmp_path / "datasets" / "cftc.db")) as c, c:
        c.execute("CREATE TABLE observations (dataset TEXT NOT NULL, series TEXT NOT NULL, ts INTEGER NOT NULL, "
                  "value REAL NOT NULL, PRIMARY KEY (dataset, series, ts)) WITHOUT ROWID")
        c.execute("INSERT INTO observations VALUES ('cftc-cot-legacy', '001602:open_interest', ?, 400000)",
                  (sdk.at(date(2026, 10, 20)),))
    with Store(tmp_path / "m.db") as store:
        datasets.upgrade_legacy(store, log=lambda *_: None)
        got = store.dataset_versions("cftc", "cftc-cot-legacy", "001602:open_interest", sdk.at(date(2026, 10, 20)))
        assert [v["value"] for v in got] == [400000.0]
        assert got[0]["available_at"] <= cftc.cot_published(sdk.at(date(2026, 10, 20)))
        assert store.dataset_legacy("cftc") == ([], [])


def test_cot_markets_still_reported_first_then_by_open_interest():
    week = 7 * 86_400_000
    newest = 1_790_000_000_000
    rows = [("A", newest, 100), ("B", newest - week, 900), ("C", newest - 5 * week, 5000)]  # C: no longer reported

    class Held:
        def dataset_last_values(self, provider, name):
            return {f"{c}:open_interest": oi for c, _, oi in rows}

        def dataset_series(self, provider, name):
            return [{"series": f"{c}:open_interest", "title": f"{c} MARKET: open interest", "first_ts": 0,
                     "last_ts": last} for c, last, _ in rows]

    # B missed the newest report (a week behind) yet is still reported: largest open interest first
    assert [m["code"] for m in datasets.cot_markets(Held())] == ["B", "A", "C"]
