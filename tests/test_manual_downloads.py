"""The Plugins view's Manual download part (0.2.24; liminal-libs 1.114.0, plugin API 2.5): B3's entry says it takes
files by hand, its part lists the files it wants, finds them in a tmp folder standing in for Downloads, imports the one
picked or one given by its path into a tmp data folder, and keeps a person's own folders through a stand-in login.
The app's methods are called as the routes call them: nothing is served, started, sent or read of the real profile."""
from __future__ import annotations

import io
import os
import socket
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from liminal_libs import downloads
from liminal_libs.config import load_settings
from liminal_libs.sources import manual as lib_manual
from liminal_libs.storage import Store

from liminal_charts.frame import ChartsApp
from liminal_charts.gui import manual, queue
from liminal_charts.gui.server import ChartApp

STATIC = Path(__file__).resolve().parents[1] / "src/liminal_charts/gui/static"


@pytest.fixture(autouse=True)
def nothing_sent(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("a test of the Manual download part sent something")

    monkeypatch.setattr(socket.socket, "connect", refuse)


def _record(code="PETR4", day="20261030") -> str:
    """A COTAHIST record (245 characters), PETR4 on 2026-10-30 by default."""
    s = [" "] * 245

    def put(a, b, text, number=False):
        width = b - a + 1
        s[a - 1:b] = list(str(text).zfill(width) if number else str(text).ljust(width)[:width])

    put(1, 2, "01"); put(3, 10, day); put(11, 12, "02"); put(13, 24, code); put(25, 27, "010")  # noqa: E702
    put(28, 39, "PETROBRAS"); put(40, 49, "PN      N2"); put(53, 56, "R$"); put(57, 69, 5245, True)  # noqa: E702
    put(70, 82, 5366, True); put(83, 95, 5236, True); put(96, 108, 5288, True); put(109, 121, 5271, True)  # noqa: E702
    put(122, 134, 5270, True); put(135, 147, 5271, True); put(148, 152, 77862, True)  # noqa: E702
    put(153, 170, 61743200, True); put(171, 188, 5288 * 61743200, True); put(189, 201, 0, True)  # noqa: E702
    put(202, 202, "0"); put(203, 210, "99991231"); put(211, 217, 1, True); put(218, 230, 0, True)  # noqa: E702
    put(231, 242, "BRPETRACNPR6"); put(243, 245, "230")  # noqa: E702
    return "".join(s)


def _daily(day="20261030") -> bytes:
    """A session's COTAHIST zip as B3 makes it: header, one record, trailer; CRLF, latin-1."""
    member = f"COTAHIST_D{day[6:8]}{day[4:6]}{day[:4]}.TXT"
    lines = [f"00COTAHIST.{day[:4]}BOVESPA {day}".ljust(245), _record(day=day),
             f"99COTAHIST.{day[:4]}BOVESPA {day}{'1'.zfill(11)}".ljust(245)]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(member, ("\r\n".join(lines) + "\r\n").encode("latin-1"))
    return buf.getvalue()


class Login:
    """A stand-in login that keeps the signed-in person's settings (the preference pairs)."""

    keeps_settings = True
    signed_in = True

    def __init__(self):
        self.kept: dict = {}

    def setting(self, name):
        return self.kept.get(name)

    def keep_setting(self, name, value, kind=None, label=""):
        self.kept[name] = value


@pytest.fixture
def downloads_here(tmp_path, monkeypatch):
    """A tmp folder standing in for the person's Downloads; their own folders read through the login given."""
    dl = tmp_path / "Downloads"
    dl.mkdir()

    def folders(login=None, **_):
        mine = [downloads.Folder(downloads.token_of(p), p.name, "you", p, p.is_dir()) for p in downloads.added(login)]
        return [downloads.Folder(downloads.token_of(dl), "Downloads", "windows", dl, True), *mine]

    monkeypatch.setattr(downloads, "folders", folders)
    return dl


@pytest.fixture
def app(tmp_path, downloads_here):
    data = tmp_path / "data"
    data.mkdir()
    with Store(data / "liminal.db", check_same_thread=False) as store:
        a = ChartApp(store, settings=load_settings(env={"LIMINAL_DB": str(data / "liminal.db")}, env_file=None))
        a.asked = []
        a.ask_pass = lambda: a.asked.append(1) or True  # the fetcher asked for a pass: recorded, nothing sent
        yield a


def test_b3s_entry_says_it_takes_files_by_hand_and_the_rest_do_not(app):
    out = app.plugins()
    by = {p["name"]: p for p in out["plugins"] if not p.get("ai") and not p.get("audit")}
    m = by["b3"]["manual"]
    assert "forbid automated collection" in m["reason"] and [t["url"][:8] for t in m["terms"]] == ["https://"] * 2
    assert m["page"]["url"].startswith("https://") and {k["name"] for k in m["kinds"]} == {"daily", "yearly"}
    assert set(by["b3"]["limits"]) == {"published"} and by["b3"]["limits"]["published"]  # its own words, nothing asked
    assert all(p["manual"] is None for n, p in by.items() if n != "b3")
    assert "wanted" in ChartsApp.CALLS["feed"] and "check_file" in ChartsApp.CALLS["feed"]
    assert "manual" in ChartsApp.ATTRIBUTES["feed"]
    st = queue.plugin_status(app._status_store, app.settings, app.store.path, "b3")
    assert st["state"] == "idle" and st["why"].startswith("manual downloads only: nothing is fetched")


def test_a_plugins_status_lines_are_the_logs_newest_never_a_moved_files_old_end(app):
    """T47 review M1 (0.2.31): a plugin's status looks through liminal.log's last 1,500 lines in a window that holds
    them (256 KiB; 64 KiB held about 700): its mention 1,400 lines back is found, and the file the log was moved to
    days ago is not read, the live log holding the 1,500 lines (before, the 64 KiB window was cut and the moved file's
    end, days old, came right before it as the latest)."""
    from datetime import datetime, timezone

    from liminal_libs import logs

    folder = app.store.path.parent / "logs"
    folder.mkdir(exist_ok=True)
    live = folder / "liminal.log"
    logs.moved_name(live, datetime(2026, 11, 30, tzinfo=timezone.utc)).write_bytes(
        b"2026-11-30T09:00:00.000000-08:00 [pid 1 integrator] b3: days old, never the latest\n")

    def filler(n):
        return b"".join(b"2026-12-04T09:%02d:%02d.000000-08:00 [pid 2 integrator] fetcher: a pass of another plugin "
                        b"%s\n" % (i // 60 % 60, i % 60, b"." * 20) for i in range(n))

    after = filler(1399)
    live.write_bytes(filler(600) + b"2026-12-04T08:59:59.000000-08:00 [pid 2 integrator] b3: the latest mention\n"
                     + after)
    assert 64 * 1024 < len(after) and live.stat().st_size < 256 * 1024
    st = queue.plugin_status(app._status_store, app.settings, app.store.path, "b3")
    said = " ".join(st["log"])
    assert "b3: the latest mention" in said and "days old" not in said


def test_the_part_lists_what_it_wants_and_where_it_looks(app, downloads_here):
    v = app.manual_view("b3")
    assert v["plugin"] == "b3" and v["canImport"] is True and v["why"] in (None, "")
    assert v["wanted"] and all(w["url"].startswith("https://") and w["name"].startswith("COTAHIST_") for w in v["wanted"])
    assert v["held"] == {"files": 0, "bytes": 0, "kinds": []} and v["imports"] == []
    assert [f["path"] for f in v["folders"]] == [str(downloads_here)] and v["folders"][0]["removable"] is False
    assert v["recentChoices"] == [7, 30, 90] and v["recentDays"] == 7
    with pytest.raises(LookupError, match="takes no files by hand"):
        app.manual_view("massive")
    with pytest.raises(LookupError, match="no plugin named"):
        app.manual_view("nobody")


def test_a_file_found_in_your_downloads_is_imported_and_yours_stays(app, downloads_here):
    mine = downloads_here / "COTAHIST_D30102026 (1).ZIP"
    mine.write_bytes(_daily())
    (downloads_here / "COTAHIST_D30102026.ZIP.crdownload").write_bytes(b"x")
    (downloads_here / "notes.txt").write_text("not its")
    got = app.manual_find({"plugin": "b3", "days": 30})
    assert got["days"] == 30 and [r["name"] for r in got["found"]] == ["COTAHIST_D30102026 (1).ZIP"]
    row = got["found"][0]
    assert (row["canonical"], row["first"], row["last"], row["held"]) == ("COTAHIST_D30102026.ZIP", "2026-10-30",
                                                                          "2026-10-30", None)
    assert isinstance(row["mtime"], str) and "path" not in row and str(downloads_here) not in str(got["found"])
    assert got["looked"][0]["matched"] == 1 and got["skipped"]["partial"] == 1
    assert app.manual_find({"plugin": "b3", "days": 12})["days"] == 7  # not a choice: the default
    out = app.manual_import({"plugin": "b3", **{k: row[k] for k in ("folder", "name", "size", "mtime")}})
    assert out["imported"]["name"] == "COTAHIST_D30102026.ZIP" and "sha256" not in out["imported"]
    assert out["asked"] is True and app.asked == [1] and out["said"].endswith("B3's run is asked now.")
    held = Path(app.settings.db_path).parent / "sources" / "b3" / "daily" / "COTAHIST_D30102026.ZIP"
    assert held.read_bytes() == _daily() and mine.read_bytes() == _daily()  # yours stays where it is
    # the same file again: nothing changed, nothing asked
    again = app.manual_find({"plugin": "b3", "days": 30})["found"][0]
    assert again["held"]["last"] == "2026-10-30"
    same = app.manual_import({"plugin": "b3", **{k: again[k] for k in ("folder", "name", "size", "mtime")}})
    assert same["imported"]["same"] is True and same["asked"] is False and app.asked == [1]
    v = app.manual_view("b3")
    assert v["held"]["files"] == 1 and v["imports"][0]["name"] == "COTAHIST_D30102026.ZIP"


def test_an_import_holds_the_apps_lock_for_the_ledger_alone_and_one_runs_at_a_time(app, downloads_here, monkeypatch):
    """The copy and the check (a year's builds its index for minutes) run without the app's lock, so its other pages
    go on; another import asked meanwhile is refused, never queued (review, 0.2.24)."""
    import threading

    from liminal_libs.sources import registry

    b3 = registry.get("b3")
    check, seen = b3.check_file, {}

    def watched(*a, **k):
        got = []

        def probe():  # another request's thread: the app's lock is free while the file is checked
            got.append(app._lock.acquire(timeout=0))
            if got[0]:
                app._lock.release()

        t = threading.Thread(target=probe)
        t.start()
        t.join()
        seen["free"] = got[0]
        with pytest.raises(lib_manual.Refused, match="another file is being imported") as e:
            app.manual_import({"plugin": "b3", "path": str(mine)})
        seen["second"] = e.value.status
        return check(*a, **k)

    monkeypatch.setattr(b3, "check_file", watched)
    mine = downloads_here / "COTAHIST_D30102026.ZIP"
    mine.write_bytes(_daily())
    out = app.manual_import({"plugin": "b3", "path": str(mine)})
    assert out["imported"]["name"] == "COTAHIST_D30102026.ZIP" and seen == {"free": True, "second": 409}
    assert app.manual_view("b3")["imports"][0]["name"] == "COTAHIST_D30102026.ZIP"  # the ledger noted
    assert manual._IMPORTING.acquire(blocking=False)  # let go after it
    manual._IMPORTING.release()


def test_a_manual_feeds_waiting_symbols_wait_for_your_files_not_a_run(app):
    app.store.queue_put("b3", "b3", "bars", [{"key": "PETR4.SA"}, {"key": "VALE3.SA"}])
    st = queue.plugin_status(app._status_store, app.settings, app.store.path, "b3")
    assert st["state"] == "waiting" and st["why"].startswith("2 waiting for files you import")
    assert "Manual download" in st["why"] and "next run" not in st["why"]


def test_a_file_changed_since_it_was_found_or_gone_is_refused(app, downloads_here):
    mine = downloads_here / "COTAHIST_D30102026.ZIP"
    mine.write_bytes(_daily())
    row = app.manual_find({"plugin": "b3"})["found"][0]
    later = time.time() + 60
    os.utime(mine, (later, later))
    with pytest.raises(lib_manual.Refused) as e:
        app.manual_import({"plugin": "b3", **{k: row[k] for k in ("folder", "name", "size", "mtime")}})
    assert e.value.status == 409
    mine.unlink()
    with pytest.raises(lib_manual.Refused) as e:
        app.manual_import({"plugin": "b3", **{k: row[k] for k in ("folder", "name", "size", "mtime")}})
    assert e.value.status == 404
    for bad in ({"plugin": "b3"}, {"plugin": "b3", "folder": "x", "name": "y", "size": "big", "mtime": "1"},
                {"plugin": "b3", "path": 5}):
        with pytest.raises(ValueError):
            app.manual_import(bad)


def test_a_file_by_its_path_from_anywhere_is_checked_first(app, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    good = elsewhere / "cotahist_d29102026.zip"
    good.write_bytes(_daily("20261029"))
    out = app.manual_import({"plugin": "b3", "path": str(good)})
    assert out["imported"]["name"] == "COTAHIST_D29102026.ZIP" and good.exists()
    bad = elsewhere / "COTAHIST_D28102026.ZIP"
    bad.write_bytes(b"not a zip at all")
    with pytest.raises(lib_manual.Refused) as e:
        app.manual_import({"plugin": "b3", "path": str(bad)})
    assert e.value.status == 422
    with pytest.raises(lib_manual.Refused) as e:
        app.manual_import({"plugin": "b3", "path": "relative/COTAHIST_D28102026.ZIP"})
    assert e.value.status == 400


def test_your_own_folders_are_kept_through_your_login(app, tmp_path, monkeypatch):
    login = Login()
    monkeypatch.setattr(app, "login", login)
    mine = tmp_path / "mine"
    mine.mkdir()
    got = app.manual_folders({"add": str(mine)})
    assert [f["path"] for f in got["folders"]][-1] == str(mine) and got["folders"][-1]["removable"] is True
    assert login.kept[downloads.PAIR] == [str(mine)] and "sign-in" in got["kept"]
    with pytest.raises(lib_manual.Refused) as e:
        app.manual_folders({"add": str(mine)})
    assert e.value.status == 409  # looked in already
    with pytest.raises(lib_manual.Refused) as e:
        app.manual_folders({"add": str(tmp_path / "not-there")})
    assert e.value.status == 404
    assert app.manual_folders({"remove": str(mine)})["folders"][-1]["origin"] == "windows"
    assert login.kept[downloads.PAIR] == [] and mine.is_dir()  # nothing in it touched
    with pytest.raises(ValueError):
        app.manual_folders({})


def test_offline_and_read_only_copies(tmp_path, downloads_here, monkeypatch):
    data = tmp_path / "ro"
    data.mkdir()
    with Store(data / "liminal.db", check_same_thread=False) as store:
        off = ChartApp(store, settings=load_settings(env={"LIMINAL_DB": str(data / "liminal.db"), "LIMINAL_OFFLINE": "1"},
                                                     env_file=None))
        with pytest.raises(RuntimeError, match="offline"):
            off.manual_folders({"add": str(tmp_path)})
        assert off.manual_find({"plugin": "b3"})["found"] == []  # finding sends nothing: it works offline
        ro = ChartApp(store, settings=load_settings(env={"LIMINAL_DB": str(data / "liminal.db"), "LIMINAL_READONLY": "1"},
                                                    env_file=None))
        v = ro.manual_view("b3")
        assert v["canImport"] is False and "reads only" in v["why"]
        assert ro.manual_find({"plugin": "b3"})["found"] == []  # it may look
        (tmp_path / "COTAHIST_D30102026.ZIP").write_bytes(_daily())
        with pytest.raises(lib_manual.Refused) as e:
            ro.manual_import({"plugin": "b3", "path": str(tmp_path / "COTAHIST_D30102026.ZIP")})
        assert e.value.status == 409
        with pytest.raises(RuntimeError, match="offline"):  # a read-only copy is offline too (config.load_settings)
            ro.manual_folders({"add": str(tmp_path)})


def test_the_routes_answer_a_refusal_with_its_own_status():
    import inspect

    from liminal_charts.gui import server

    src = inspect.getsource(server.make_handler)
    assert 'parts[:4] == ["", "api", "plugins", "manual"]' in src and '["find"], ["import"], ["folders"]' in src
    assert src.count("except Refused as e:") >= 2 and 'return self._json({"error": e.words}, e.status)' in src
    assert 'if url.path == "/api/plugins/manual":' in src
    assert manual.Refused is lib_manual.Refused is downloads.Refused


def test_the_page_draws_the_part_after_setup_and_writes_with_the_header():
    js = (STATIC / "plugins.js").read_text(encoding="utf-8")
    assert "${setupHtml(p.name, p.keys)}${p.manual ? manualHtml(p) : ''}${fetchingHtml(p.name)}" in js
    part = js.split("function manualHtml(p) {", 1)[1].split("\n  }\n", 1)[0]
    for h in ("Manual download", "Files it wants", "A file by its path", "Folders looked in", "Held here"):
        assert f"<h4>{h}</h4>" in part, h
    assert '<span>Your downloads</span>' in part and "Find my downloads" in part and "Looking…" in part
    assert 'target="_blank" rel="noopener noreferrer"' in js.split("const fileLink", 1)[1].split("\n", 1)[0]
    assert "etDay(" not in part  # days as the server sent them
    for action in ("manualFind", "manualImport", "manualFolders"):
        body = js.split(f"async function {action}(", 1)[1].split("\n  }\n", 1)[0]
        assert "method: 'POST', headers: WRITE_HEADERS" in body, action
    assert "window.confirm(ask)" in js.split("async function manualImport(", 1)[1].split("\n  }\n", 1)[0]
    assert "Stop looking in ${change.remove}? Nothing in it is touched." in js
    for sel in ("[data-manual-find]", "[data-manual-import]", "[data-manual-path]", "[data-manual-folder-add]",
                "[data-manual-folder-remove]"):
        assert sel in js, sel
    for kept in ("'input.pl-manual-path'", "'input.pl-manual-folder'", "'select.pl-manual-days'"):
        assert kept in js.split("function paint(", 1)[1].split("\n  }\n", 1)[0], kept
    assert "input.pl-manual-path, input.pl-manual-folder" in js  # Enter presses its row's button
    assert "' · manual downloads only'" in js
    for css in ("style.css", "views-touch.css"):
        assert ".pl-setup input.pl-manual-path, .pl-setup input.pl-manual-folder, .pl-setup input.pl-key {" in (
            STATIC / css).read_text(encoding="utf-8"), css


def _cotahist(member: str, year: str, days: tuple, codes=("PETR4", "VALE3"), more: int = 0) -> bytes:
    """A COTAHIST zip as B3 makes it: the header naming `year`, a record of each code each day, the trailer counting
    them, plus `more` (2: the header and the trailer too, as the real COTAHIST_A2024.ZIP counts, which B3's layout
    describes; its 2025 and 2026 files count the quotes alone)."""
    records = [_record(code=c, day=d) for d in days for c in codes]
    lines = [f"00COTAHIST.{year}BOVESPA {days[-1]}".ljust(245), *records,
             f"99COTAHIST.{year}BOVESPA {days[-1]}{str(len(records) + more).zfill(11)}".ljust(245)]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(member, ("\r\n".join(lines) + "\r\n").encode("latin-1"))
    return buf.getvalue()


def _pass_holds(store, feed: str) -> bool:
    """The integrator's standing pass's own gate for a manual feed (Fetcher._import_waiting) where the integrator is
    installed beside the app; the library's answer it reads (manual.awaiting_load) where it is not."""
    try:
        from liminal_integrator.fetcher import Fetcher
    except ImportError:
        return lib_manual.awaiting_load(store, feed)
    return Fetcher._import_waiting(store, feed)


def test_a_manual_feeds_own_run_lists_what_you_imported_and_stores_its_bars(tmp_path, downloads_here, monkeypatch,
                                                                               capsys):
    """B3 end to end, as on the live app with its yearly files imported: the files you import are listed in the
    directory (PETR4.SA, MIC BVMF: the symbol search finds Petrobras), a listing watched from it goes on B3, and B3's
    own run (as the fetcher starts it) stores its days, with nothing sent.

    0.2.25: B3's run failed at its start ("'ManualClient' object has no attribute '_limiter'": the run shared a
    request window its client never has). Then (liminal-libs 1.114.1) its listings never reached the directory (they
    waited for requests left over from its daily cap, and B3's 400 a day were all reserve), so searching PETR4 found
    only the US ADRs; and its run said "0 rows saved" for the bars its daily-bars-first sweep stored. And (the review's
    finding) the fetcher's pass held B3's run only after an import: a listing watched from the directory stayed empty
    until the next one; now one watched since B3's last run makes it due (manual.watch_due)."""
    from liminal_charts import cli

    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.chdir(tmp_path)
    env = {"LIMINAL_DB": str(data / "liminal.db"), "B3_HISTORY_YEARS": "10"}  # the 2026 files kept for years to come
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    yearly, daily = downloads_here / "COTAHIST_A2026.ZIP", downloads_here / "COTAHIST_D03112026.ZIP"
    yearly.write_bytes(_cotahist("COTAHIST_A2026.TXT", "2026", ("20261029", "20261030"), more=2))
    daily.write_bytes(_cotahist("COTAHIST_D03112026.TXT", "2026", ("20261103",)))

    def run() -> str:
        capsys.readouterr()
        assert cli.main(["--source", "b3", "sync", "--only"]) == 0
        out = capsys.readouterr().out
        assert "_limiter" not in out and "failed" not in out, out
        return out

    def imported(path) -> dict:
        with Store(data / "liminal.db", check_same_thread=False) as store:
            app = ChartApp(store, settings=load_settings(env=env, env_file=None))
            app.ask_pass = lambda: True  # the fetcher asked for a pass: nothing sent
            got = app.manual_import({"plugin": "b3", "path": str(path)})["imported"]
        # a run is stamped to the second, an import to the microsecond: a run begun in the import's second may not
        # have read it, so it is held once more after; the run here begins after it, as the pass's would
        time.sleep(1.01 - time.time() % 1)
        return got

    # the year's file alone, as on the live app: its trailer's count is 2 more than its quotes, and it is taken
    got = imported(yearly)
    assert (got["name"], got["first"], got["last"], got["kept"]) == ("COTAHIST_A2026.ZIP", "2026-01-01", "2026-10-30", 4)
    out = run()
    assert "directory: 2 listings on BVMF" in out, out
    with Store(data / "liminal.db", check_same_thread=False) as store:
        listed = {r["ticker"]: r for r in store.directory() if r["exchange"] == "BVMF"}
        assert set(listed) == {"PETR4.SA", "VALE3.SA"}
        assert (listed["PETR4.SA"]["name"], listed["PETR4.SA"]["kind"]) == ("PETROBRAS PN N2", "stock")
        assert lib_manual.directory_due(store, "b3") is None  # listed after the latest import: not held again for it
        # watched from the directory, as the symbol search's pick is: on B3, the only feed carrying BVMF listings
        app = ChartApp(store, settings=load_settings(env=env, env_file=None))
        got = app.watch("PETR4.SA")  # 0.2.28: on a manual feed it is asked of the fetcher at once too (its request)
        assert (got["watched"], got["manual"], got["request"]) == ("PETR4.SA", ["b3"], 1), got
        assert [(w["source"], w["exchange"]) for w in store.watchlist(ticker="PETR4.SA")] == [("b3", "BVMF")]
        # nothing new imported, its chart not opened: the fetcher's pass holds B3's run for it all the same
        assert lib_manual.awaiting_load(store, "b3") and _pass_holds(store, "b3")

    # B3's run as the pass starts it: the watched listing's days from the year's file
    out = run()
    assert "sync b3: 2 rows saved" in out, out
    with Store(data / "liminal.db", check_same_thread=False) as store:
        assert store.count_bars("b3", "PETR4.SA", "day") == 2
        assert not lib_manual.awaiting_load(store, "b3") and not _pass_holds(store, "b3")  # read: nothing waits

    # a session's file after it: its run lists from it, and stores the watched listing's own day
    assert imported(daily)["name"] == "COTAHIST_D03112026.ZIP"
    with Store(data / "liminal.db", check_same_thread=False) as store:
        assert lib_manual.awaiting_load(store, "b3")  # its run is held to read it
    out = run()
    assert "directory: 2 listings on BVMF" in out and "sync b3: 1 rows saved" in out, out
    with Store(data / "liminal.db", check_same_thread=False) as store:
        assert {r["ticker"] for r in store.directory() if r["exchange"] == "BVMF"} == {"PETR4.SA", "VALE3.SA"}
        assert store.count_bars("b3", "PETR4.SA", "day") == 3
        bars = store.load_bars(["PETR4.SA"], "day", source="b3")
        by_day = {str(t)[:10]: c for t, c in zip(bars["time"], bars["close"])}
        assert by_day == {"2026-10-29": 52.71, "2026-10-30": 52.71, "2026-11-03": 52.71}, by_day
        assert store.count_bars("b3", "VALE3.SA", "day") == 0  # listed, not watched: nothing stored for it
