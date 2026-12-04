"""Brokers, each a plugin behind one interface (docs/ARCHITECTURE.md, "Trading").

A broker plugin gives its account (cash, equity, profit and loss), positions and orders, and places
and cancels orders. Paper (paper.py) is simulated here. Interactive Brokers' paper account comes
from its own plug-in (plugin-integrator-ibkr, D22 M1), found by the loader below; live trading stays
off (LIVE_TRADING, a constant no variable, page or file changes), and each order is the user's own,
placed in this app.

Gate A (design-final.md §7.4) runs first, before any broker is looked up: the account id must be a
paper account's, "paper-<n>" (the app's own book) or "ibkr-DU<digits>" (IBKR's paper account), and
the broker's own report (not live; the account verified as paper) is checked after it, never alone.
"""
from __future__ import annotations

import importlib
import logging
import re
import sys
from typing import Callable, Iterable, Protocol

log = logging.getLogger(__name__)

LIVE_TRADING = False
# gate A: the only account ids an order may name, matched whole (fullmatch: a "$" would let a trailing newline by)
ORDER_ACCOUNTS = re.compile(r"(paper-\d+|ibkr-DU\d+)")
REAL_ORDERS_OFF = "real orders are off: paper accounts only (LIVE_TRADING)"
BROKER_GROUP = "liminal.providers"  # the plug-ins' entry point group: a module there that defines BROKER(S) brings one
BROKER_NAMES = ("BROKER", "BROKERS")

SIDES = ("buy", "sell")
TYPES = ("market", "limit", "stop")
TIFS = ("day", "gtc")


class LiveTradingOff(PermissionError):
    """Live trading is off: no order goes to a real account (answered 403)."""


class Broker(Protocol):
    key: str
    label: str
    live: bool  # orders go to a real account

    def summary(self, now_ms: int | None = None) -> dict: ...  # account, positions, orders
    def place(self, ticker: str, source: str, side: str, qty: float, type: str, limit: float | None = None,
              stop: float | None = None, tif: str = "day", now_ms: int | None = None) -> dict: ...
    def cancel(self, order_id: int, now_ms: int | None = None) -> dict: ...


# Every broker the Trading view lists: built ones, and those planned (shown, not usable) while no plug-in brings them.
PLANNED = [
    {"key": "ibkr", "label": "Interactive Brokers", "live": True,
     "status": "planned: not connected (live trading is off)"},
]


def check_order(side: str, qty, type: str, limit, stop, tif: str) -> tuple[float, float | None, float | None]:
    """An order's fields, checked: (qty, limit, stop)."""
    if side not in SIDES:
        raise ValueError(f"side: {' or '.join(SIDES)}")
    if type not in TYPES:
        raise ValueError(f"type: one of {', '.join(TYPES)}")
    if tif not in TIFS:
        raise ValueError(f"time in force: {' or '.join(TIFS)}")
    qty = float(qty)
    if not 0 < qty < 1e12:
        raise ValueError("quantity: more than 0")
    limit = None if limit in (None, "") else float(limit)
    stop = None if stop in (None, "") else float(stop)
    if type == "limit" and not (limit and limit > 0):
        raise ValueError("a limit order needs a limit price above 0")
    if type == "stop" and not (stop and stop > 0):
        raise ValueError("a stop order needs a stop price above 0")
    return qty, limit if type == "limit" else None, stop if type == "stop" else None


def masked(account) -> str:
    """An account id as a log line or an error may show it: never in full ("ibkr-DU…67")."""
    m = re.match(r"^(ibkr-|paper-)?([A-Za-z]*)(\d*)$", account) if isinstance(account, str) else None
    if not m or not account:
        return "(an account id)"
    prefix, letters, digits = m.group(1) or "", m.group(2), m.group(3)
    if prefix == "paper-":
        return account  # the app's own book: nothing of a person's in it
    return f"{prefix}{letters}…{digits[-2:]}" if len(digits) > 2 else f"{prefix}{letters}…"


def gate_a(account, broker=None) -> None:
    """Gate A: the account id first, against ORDER_ACCOUNTS, before any broker is looked up; then, with `broker`, its
    own report (not live, the account verified as paper), which is never the only check. LiveTradingOff otherwise."""
    if not isinstance(account, str) or not ORDER_ACCOUNTS.fullmatch(account):
        raise LiveTradingOff(f"{REAL_ORDERS_OFF}: {masked(account)} is not a paper account")
    if LIVE_TRADING is not False:  # this release has no live path
        raise LiveTradingOff(REAL_ORDERS_OFF)
    if broker is None:
        return
    if getattr(broker, "live_capable", True) is not False or getattr(broker, "live", True) is not False:
        raise LiveTradingOff(f"{REAL_ORDERS_OFF}: the broker says it can trade live")
    mine = [a for a in broker.accounts() if a.get("id") == account]
    if not mine or mine[0].get("kind") != "paper" or mine[0].get("verified") is not True:
        why = getattr(broker, "status", lambda: {})().get("status") or "not verified"
        raise LiveTradingOff(f"{REAL_ORDERS_OFF}: {masked(account)} is not verified as a paper account ({why})")


def _entry_points() -> Iterable[tuple[str, Callable[[], object]]]:
    from importlib.metadata import entry_points

    try:
        eps = entry_points(group=BROKER_GROUP)
    except Exception:  # noqa: BLE001 - a broken installed distribution must not stop the app
        return []
    return [(f"{ep.name} ({ep.value})", ep.load) for ep in eps]


def _checkouts() -> Iterable[tuple[str, Callable[[], object]]]:
    """The plugin directory's checkouts (registry.plugin_checkouts), each imported from its own folder."""
    from liminal_libs import layout
    from liminal_libs.sources.registry import plugin_checkouts

    folder = layout.plugins_dir()
    out = []
    for name, src, value, _version in plugin_checkouts(folder) if folder is not None else ():
        module_name, _, attr = value.partition(":")

        def load(src=src, module_name=module_name, attr=attr):
            if str(src) not in sys.path:
                sys.path.append(str(src))
            module = importlib.import_module(module_name)
            return getattr(module, attr) if attr else module
        out.append((f"{name} ({value})", load))
    return out


def _selected(b) -> bool:
    """Whether LIMINAL_PLUGINS_LOADED keeps it: by its name or its plugin's (a part keeps its whole plugin)."""
    import os

    from liminal_libs.sources.registry import SELECTION_VAR, Selection

    names = Selection.parse(os.environ.get(SELECTION_VAR)).names
    return names is None or getattr(b, "name", None) in names or getattr(b, "part_of", None) in names


def load_brokers(login=None, found: Iterable[tuple[str, Callable[[], object]]] | None = None
                 ) -> tuple[dict[str, object], list[tuple[str, str]]]:
    """The broker plug-ins: each module of the entry point group (and the plugin directory) that defines BROKER or
    BROKERS, an instance (a class is made here), given the app's login for its pairs (`use_login`). A broker that says
    it can trade live, or is not of the kind "broker", is refused, and so is a second of one key. Returns (brokers by
    key, [(where, why)] for those left out)."""
    sources = list(found) if found is not None else [*_checkouts(), *_entry_points()]
    brokers: dict[str, object] = {}
    errors: list[tuple[str, str]] = []
    seen: set[int] = set()
    for where, load in sources:
        try:
            module = load()
        except Exception as e:  # noqa: BLE001 - one plug-in's failure leaves it out, said
            errors.append((where, f"{type(e).__name__}: {e}"))
            continue
        objs = [*getattr(module, "BROKERS", ()), *([module.BROKER] if getattr(module, "BROKER", None) else [])]
        for obj in objs:
            if id(obj) in seen:
                continue  # the same plug-in from the plugin directory and as a package: once
            seen.add(id(obj))
            try:
                b = obj() if isinstance(obj, type) else obj
            except Exception as e:  # noqa: BLE001
                errors.append((where, f"{type(e).__name__}: {e}"))
                continue
            key = getattr(b, "key", None)
            if getattr(b, "KIND", None) != "broker":
                errors.append((where, f"{key!r} is not a broker"))
            elif getattr(b, "live_capable", True) is not False or getattr(b, "live", True) is not False:
                errors.append((where, f"broker {key!r} says it can trade live: refused (LIVE_TRADING)"))
            elif not isinstance(key, str) or not key or key == "paper" or key in brokers:
                errors.append((where, f"broker key {key!r} is taken or empty"))
            elif not _selected(b):
                continue  # left out by LIMINAL_PLUGINS_LOADED, as its plugin is
            else:
                if login is not None and hasattr(b, "use_login"):
                    b.use_login(login)
                brokers[key] = b
    for where, why in errors:
        log.warning("broker plug-in %s left out: %s", where, why)
    return brokers, errors
