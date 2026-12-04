"""The broker plug-ins behind the Trading view (D22 M1, design-final.md §3.4, §7.4, §10 "In the charts").

Gate A checks the account id first, against ORDER_ACCOUNTS, before any broker is looked up, and the broker's own report
only after it: a stand-in broker that says "paper" for "ibkr-U1234567" still gets 403, and its place is never called.
A broker's socket work runs outside _paper_lock: shown by order (a thread that tries the lock while the broker is
placing), never by timing. Every request goes through the page's own routes, answered by the real handler in memory
(no port, no server)."""
from __future__ import annotations

import io
import json
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from liminal_libs.storage import Store
from liminal_charts.gui.server import ChartApp, make_handler
from liminal_charts.trading import brokers
from liminal_charts.trading.brokers import LIVE_TRADING, ORDER_ACCOUNTS, LiveTradingOff, gate_a, load_brokers, masked

DU = "ibkr-DU1234567"
NOW = 1_796_396_400_000


class _Connection:
    """A request in memory, as the handler's socket."""

    def __init__(self, raw: bytes):
        self.raw, self.out = raw, io.BytesIO()

    def makefile(self, mode, *args, **kwargs):
        return io.BytesIO(self.raw) if "r" in mode else self.out

    def sendall(self, data: bytes) -> None:
        self.out.write(data)


def _route(app: ChartApp, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode() if body is not None else b""
    head = [f"{method} {path} HTTP/1.1", "Host: 127.0.0.1:8765", "X-Liminal-Charts: 1", "Connection: close",
            f"Content-Length: {len(data)}"]
    conn = _Connection(("\r\n".join(head) + "\r\n\r\n").encode() + data)
    make_handler(app, [8765])(conn, ("127.0.0.1", 50000), SimpleNamespace(server_address=("127.0.0.1", 8765)))
    raw = conn.out.getvalue()
    return int(raw.split(b" ", 2)[1]), json.loads(raw.split(b"\r\n\r\n", 1)[1] or b"null")


class StandInBroker:
    """A broker plug-in's shape (the plug-in's IbkrBroker), recording every call; `accounts` is what it reports."""
    KIND, key, label, name, part_of = "broker", "ibkr", "Interactive Brokers", "ibkrbroker", "ibkr"
    live, live_capable = False, False

    def __init__(self, accounts=None, app=None):
        self._accounts = accounts if accounts is not None else [{"id": DU, "kind": "paper", "verified": True,
                                                                  "label": "Interactive Brokers (paper DU…67)"}]
        self.app, self.calls, self.login, self.closed = app, [], None, 0
        self.fail: Exception | None = None
        self.lock_free_while_placing: bool | None = None

    def use_login(self, login):
        self.login = login

    def accounts(self):
        return self._accounts

    def status(self):
        return {"status": "ready", "limits": {"maxQty": 100}, "today": {"orders": 0, "notional": 0.0}}

    def summary(self, account, now_ms=None):
        self.calls.append(("summary", account))
        if self.fail:
            raise self.fail
        return {"account": {"id": account, "cash": 990_000.0, "equity": 1_000_000.0, "realized": 7.0,
                            "unrealized": -3.25, "fees": 0.0}, "positions": [], "orders": [], "alerts": []}

    def place(self, account, order, ref):
        self.calls.append(("place", account, order, ref))
        if self.app is not None:  # by order: another thread tries the paper lock while this broker "waits on IBKR"
            got = []

            def try_lock():
                ok = self.app._paper_lock.acquire(blocking=False)
                got.append(ok)
                if ok:
                    self.app._paper_lock.release()
            t = threading.Thread(target=try_lock)
            t.start()
            t.join()
            self.lock_free_while_placing = got[0]
        if self.fail:
            raise self.fail
        return {"id": 900001, "orderId": 1, "ref": ref, "ticker": order["ticker"], "side": order["side"],
                "qty": order["qty"], "status": "working"}

    def cancel(self, account, order_id):
        self.calls.append(("cancel", account, order_id))
        return {"id": order_id, "status": "cancelled"}

    def close(self):
        self.closed += 1


@pytest.fixture
def app(tmp_path):
    with Store(tmp_path / "m.db", check_same_thread=False) as s:
        a = ChartApp(s)
        a._reference = lambda source, ticker: (100.0, NOW - 60_000)  # the chart's newest minute close
        yield a


def _with(app, broker) -> StandInBroker:
    app._brokers = {broker.key: broker}
    return broker


TICKET = {"broker": "ibkr", "account": DU, "ticker": "acme", "side": "buy", "qty": 10, "type": "market",
          "tif": "day", "clientId": "page-1"}


def test_the_constants():
    assert LIVE_TRADING is False and issubclass(LiveTradingOff, PermissionError)
    for ok in ("paper-1", "paper-42", "ibkr-DU1", "ibkr-DU1234567"):
        assert ORDER_ACCOUNTS.fullmatch(ok)
    for bad in ("ibkr-U1234567", "ibkr-DU", "DU1234567", "ibkr-du123", "ibkr-DU123x", "paper-", "ibkr-DF123",
                "ibkr-DU123\n", "", "live-1"):
        assert not ORDER_ACCOUNTS.fullmatch(bad), bad
        with pytest.raises(LiveTradingOff):
            gate_a(bad)
    assert masked(DU) == "ibkr-DU…67" and masked("ibkr-U7654321") == "ibkr-U…21" and masked(None) == "(an account id)"


def test_gate_a_checks_the_account_id_before_the_brokers_report(app):
    b = _with(app, StandInBroker([{"id": "ibkr-U1234567", "kind": "paper", "verified": True}], app))
    status, err = _route(app, "POST", "/api/trading/orders", {**TICKET, "account": "ibkr-U1234567"})
    assert status == 403 and err["error"].startswith("real orders are off")
    assert "U1234567" not in err["error"]  # never in full
    assert b.calls == []  # nothing reached the broker
    with pytest.raises(LiveTradingOff):
        app.trade_place({**TICKET, "account": "ibkr-U1234567"})
    with pytest.raises(LiveTradingOff):
        gate_a("ibkr-U1234567", b)


@pytest.mark.parametrize("accounts,why", [
    ([], "not verified"), ([{"id": DU, "kind": "paper", "verified": False}], "not verified"),
    ([{"id": DU, "kind": "live", "verified": True}], "not verified")])
def test_gate_a_then_takes_the_brokers_report_and_never_alone(app, accounts, why):
    b = _with(app, StandInBroker(accounts, app))
    status, err = _route(app, "POST", "/api/trading/orders", TICKET)
    assert status == 403 and why in err["error"] and b.calls == []


def test_a_broker_that_says_it_can_trade_live_gets_nothing(app):
    b = StandInBroker(app=app)
    b.live_capable = True
    _with(app, b)
    status, _ = _route(app, "POST", "/api/trading/orders", TICKET)
    assert status == 403 and b.calls == []


def test_the_ticket_goes_to_the_broker_under_its_name_with_the_charts_price(app):
    b = _with(app, StandInBroker(app=app))
    status, order = _route(app, "POST", "/api/trading/orders", TICKET)
    assert status == 201 and order["status"] == "working" and order["ref"] == "ui:page-1"
    (_, account, sent, ref), = b.calls
    assert account == DU and ref == "ui:page-1"
    assert sent["ticker"] == "ACME" and sent["reference_price"] == 100.0 and sent["reference_ms"] == NOW - 60_000
    assert b.lock_free_while_placing is True  # the broker waited with _paper_lock free


def test_the_desks_names_and_a_missing_name_are_refused(app):
    b = _with(app, StandInBroker(app=app))
    assert _route(app, "POST", "/api/trading/orders", {**TICKET, "clientId": "v1:k"})[0] == 400
    assert _route(app, "POST", "/api/trading/orders", {**TICKET, "clientId": ""})[0] == 400
    assert b.calls == []


def test_a_broker_that_cannot_now_says_why(app):
    b = _with(app, StandInBroker(app=app))
    b.fail = RuntimeError("IB Gateway is not answering on 127.0.0.1:4002: start it and log in")
    status, err = _route(app, "POST", "/api/trading/orders", TICKET)
    assert status == 409 and "not answering" in err["error"]
    b.fail = PermissionError("real orders are off: IBKR paper accounts only (LIVE_TRADING)")
    assert _route(app, "POST", "/api/trading/orders", TICKET)[0] == 403
    b.fail = ValueError("10 shares is over your limit")
    assert _route(app, "POST", "/api/trading/orders", TICKET)[0] == 400


def test_an_unknown_broker_is_not_found(app):
    _with(app, StandInBroker(app=app))
    assert _route(app, "POST", "/api/trading/orders", {**TICKET, "broker": "nobody"})[0] == 404


def test_the_cancel_route_goes_to_the_broker_by_its_account(app):
    b = _with(app, StandInBroker(app=app))
    status, out = _route(app, "POST", "/api/trading/cancel", {"broker": "ibkr", "account": DU, "id": 900001})
    assert status == 200 and out["status"] == "cancelled" and b.calls == [("cancel", DU, 900001)]
    status, _ = _route(app, "POST", "/api/trading/cancel", {"broker": "ibkr", "account": "ibkr-U1", "id": 1})
    assert status == 403 and len(b.calls) == 1


def test_the_view_lists_the_attached_broker_and_reads_its_account(app):
    b = _with(app, StandInBroker(app=app))
    status, view = _route(app, "GET", "/api/trading")
    assert status == 200 and view["broker"] == "paper"
    keys = [x["key"] for x in view["brokers"]]
    assert keys == ["paper", "ibkr"]  # the planned row gives way to the plug-in's
    ib = view["brokers"][1]
    assert ib["attached"] and ib["status"] == "ready" and ib["live"] is False and ib["accounts"][0]["id"] == DU
    status, view = _route(app, "GET", "/api/trading?broker=ibkr")
    assert status == 200 and view["broker"] == "ibkr" and view["account"]["equity"] == 1_000_000.0
    assert ("summary", DU) in b.calls and view["liveTrading"] is False


def test_the_view_says_why_a_broker_cannot_answer(app):
    b = _with(app, StandInBroker(app=app))
    b.fail = RuntimeError("IB Gateway is not answering on 127.0.0.1:4002: start it and log in")
    status, view = _route(app, "GET", "/api/trading?broker=ibkr")
    assert status == 200 and "not answering" in view["status"] and view["orders"] == []


def test_with_no_plug_in_ibkr_stays_planned(app):
    app._brokers = {}
    status, view = _route(app, "GET", "/api/trading")
    assert [x["key"] for x in view["brokers"]] == ["paper", "ibkr"] and view["brokers"][1]["live"]
    assert "planned" in view["brokers"][1]["status"]


def test_the_paper_route_keeps_its_own_accounts(app):
    b = _with(app, StandInBroker(app=app))
    with pytest.raises(LiveTradingOff):
        app.trade_place({"account": "ibkr-U1", "ticker": "X", "side": "buy", "qty": 1})
    with pytest.raises(LiveTradingOff):  # a paper order naming anything but a paper account
        app.trade_place({"broker": "paper", "account": "live-1", "ticker": "X", "side": "buy", "qty": 1})
    assert b.calls == []


def test_the_brokers_end_with_the_apps_use(app):
    b = _with(app, StandInBroker(app=app))
    app._close_stores()
    assert b.closed == 1
    app._open_stores(app.store)


# -- the loader ------------------------------------------------------------------------------------------------------
class _Live(StandInBroker):
    key = "live1"
    live_capable = True


class _NotBroker(StandInBroker):
    KIND = "provider"
    key = "nb"


def test_the_loader_takes_brokers_and_refuses_the_rest(monkeypatch):
    monkeypatch.delenv("LIMINAL_PLUGINS_LOADED", raising=False)
    login = object()
    good = SimpleNamespace(BROKER=StandInBroker)
    found = [("ibkr (plugin_integrator_ibkr)", lambda: good),
             ("a feed (no broker)", lambda: SimpleNamespace(PLUGIN=object())),
             ("live (x)", lambda: SimpleNamespace(BROKER=_Live)),
             ("nb (x)", lambda: SimpleNamespace(BROKERS=(_NotBroker,))),
             ("broken (x)", lambda: (_ for _ in ()).throw(ImportError("no module"))),
             ("again (x)", lambda: SimpleNamespace(BROKER=StandInBroker())),
             ("same module twice", lambda: good)]
    got, errors = load_brokers(login, found)
    assert list(got) == ["ibkr"] and got["ibkr"].login is login
    whys = dict(errors)
    assert "can trade live" in whys["live (x)"] and "not a broker" in whys["nb (x)"]
    assert "ImportError" in whys["broken (x)"] and "taken" in whys["again (x)"]
    assert "a feed (no broker)" not in whys and "same module twice" not in whys


def test_the_loader_keeps_the_plugin_selection(monkeypatch):
    found = [("ibkr", lambda: SimpleNamespace(BROKER=StandInBroker))]
    monkeypatch.setenv("LIMINAL_PLUGINS_LOADED", "massive,alpaca")
    assert load_brokers(None, found)[0] == {}
    monkeypatch.setenv("LIMINAL_PLUGINS_LOADED", "massive,ibkr")  # its plugin's name keeps its part
    assert list(load_brokers(None, found)[0]) == ["ibkr"]


# -- with the plug-in itself, where its checkout is beside these tests (skipped elsewhere) ---------------------------
def _plugin_rig():
    ibkr = pytest.importorskip("plugin_integrator_ibkr")
    import importlib
    import importlib.util

    tests = Path(ibkr.__file__).resolve().parents[2] / "tests"
    if not (tests / "standin.py").is_file():
        pytest.skip("the plug-in's stand-in Gateway is not beside it")
    if "ibkr_plugin_tests" not in sys.modules:  # its tests folder as a package of its own name (ours is `tests`)
        spec = importlib.util.spec_from_file_location("ibkr_plugin_tests", tests / "__init__.py",
                                                      submodule_search_locations=[str(tests)])
        pkg = importlib.util.module_from_spec(spec)
        sys.modules["ibkr_plugin_tests"] = pkg
        spec.loader.exec_module(pkg)
    rig = importlib.import_module("ibkr_plugin_tests.conftest").Rig  # its rig: stand-in Gateway, fake clock, login
    return rig()


def test_the_ticket_through_the_real_plug_in_on_its_stand_in_gateway(app, caplog):
    import logging

    caplog.set_level(logging.DEBUG)
    rig = _plugin_rig()
    app._brokers = {"ibkr": rig.broker}
    app._reference = lambda source, ticker: (100.0, rig.clock.now_ms() - 60_000)
    status, err = _route(app, "POST", "/api/trading/orders", TICKET)
    assert status == 403 and "not verified" in err["error"]  # no session yet: gate A takes the broker's report
    status, view = _route(app, "GET", "/api/trading?broker=ibkr")  # the view asks: a session in the background
    assert status == 200 and view["status"]
    rig.spawned.pop()()
    status, view = _route(app, "GET", "/api/trading?broker=ibkr")
    assert status == 200 and view["account"]["id"] == DU and view["account"]["equity"] == 1_000_000.0
    status, order = _route(app, "POST", "/api/trading/orders", TICKET)
    assert status == 201 and order["status"] == "working" and order["ref"] == "ui:page-1"
    status, again = _route(app, "POST", "/api/trading/orders", TICKET)  # a press again under the same name
    assert status == 201 and again["id"] == order["id"] and len(rig.placed()) == 1
    status, gone = _route(app, "POST", "/api/trading/cancel", {"broker": "ibkr", "account": DU, "id": order["id"]})
    assert status == 200 and gone["status"] == "cancelled"
    status, err = _route(app, "POST", "/api/trading/orders", {**TICKET, "clientId": "page-2", "qty": 500})
    assert status == 400 and "over your limit of 100" in err["error"]
    status, err = _route(app, "POST", "/api/trading/orders", {**TICKET, "clientId": "page-3",
                                                              "account": "ibkr-DU7654321"})
    assert status == 403 and "7654321" not in err["error"]
    assert "1234567" not in caplog.text
