"""The Plugins view's Manual download part (0.2.24; liminal-libs 1.114.0, plugin API 2.5): the routes' glue over
liminal_libs.sources.manual and liminal_libs.downloads.

The user, 2026-12-03: "in the case where downloading automatically is forbidden, allow for the plugin tab, to either
download them manually, or to proxy to a browser to allow manually downloading, and then searching the computer for
the recent download". A feed whose source's terms forbid automated collection (B3) declares it (FeedPlugin.manual);
its page then lists the files it wants as links the person opens in their own browser (nothing is fetched by this
server), finds them in the person's download folders, and imports the one they pick, or a file given by its path:
copied in and checked before the feed's run reads it.

  GET  /api/plugins/manual?name=      view: the part (the files wanted, held, imported, the folders looked in)
  POST /api/plugins/manual/find       {plugin, days}: its files in the download folders (one level, recent, names only)
  POST /api/plugins/manual/import     {plugin, folder, name, size, mtime} (a file found) or {plugin, path}
  POST /api/plugins/manual/folders    {add: path} or {remove: path}: the person's own folders, kept through the login

A plugin that does not exist, or is not manual, is LookupError (404); manual.Refused is answered with its own status.
Nothing here logs a path or the person's name for a file, and nothing is sent anywhere.

An import holds the app's lock (`app._lock`, its store's) only for the ledger's read and write (the library's `lock`),
never while the file is copied and checked: a year's check builds its index for minutes, and the app's other pages go
on meanwhile. One import at a time (`_IMPORTING`): another asked meanwhile is refused (409), never queued behind it.
"""
from __future__ import annotations

import threading
from datetime import datetime, timezone

from liminal_libs import downloads
from liminal_libs.sources import manual

Refused = manual.Refused
_IMPORTING = threading.Lock()  # one import at a time: each copies and checks a file (a year's builds its index)


def _plugin(name):
    from liminal_libs.sources import registry

    name = str(name or "").strip()
    p = registry.get(name) if name else None
    if p is None:
        raise LookupError(f"no plugin named {name or '(none)'}")
    if manual.declared(p) is None:
        raise LookupError(f"{name} downloads its own data: it takes no files by hand")
    return p


def _size(n: int) -> str:
    return f"{n / 1e6:,.1f} MB" if n >= 1e6 else f"{max(1, round(n / 1e3)):,} KB"


def view(app, name, login=None) -> dict:
    p = _plugin(name)
    with app._lock:
        return manual.view(p, app.settings, app.store, login)


def find(app, body: dict, login=None) -> dict:
    p = _plugin(body.get("plugin"))
    m = manual.declared(p)
    got = manual.find(p, login, body.get("days"))
    with app._lock:
        rows = manual.found_rows(m, got["found"], manual.held(m, app.settings), manual.ledger(app.store, p.name))
    said = got["said"]
    return {"found": rows, "more": said["more"],
            "looked": [{k: r[k] for k in ("folder", "where", "files", "matched", "error")} for r in said["looked"]],
            "skipped": said["skipped"], "days": got["days"],
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def _log(app):
    """The log an import's lines go to: the app's own (the frame's emitter: its process's Terminal, D23), never
    stdout, which the service or the keeper sends nowhere."""
    return getattr(getattr(app, "frame", None), "log", None) or print


def import_(app, body: dict, login=None) -> dict:
    p = _plugin(body.get("plugin"))
    if body.get("path") is not None:
        if not isinstance(body["path"], str):
            raise ValueError("path must be text")
        with _one_import():
            imp = manual.import_path(p, app.settings, app.store, body["path"], lock=app._lock, log=_log(app))
    else:
        for key in ("folder", "name"):
            if not isinstance(body.get(key), str) or not body[key]:
                raise ValueError(f"{key} is required (a found file's folder, name, size and mtime; or a path)")
        try:
            size, mtime = int(body.get("size")), int(str(body.get("mtime")))
        except (TypeError, ValueError):
            raise ValueError("size and mtime are a found file's numbers") from None
        where = downloads.folders(login)
        with _one_import():
            imp = manual.import_found(p, app.settings, app.store, where, folder=body["folder"], name=body["name"],
                                      size=size, mtime_ns=mtime, lock=app._lock, log=_log(app))
    covers = imp.first.isoformat() if imp.first == imp.last else f"{imp.first.isoformat()} to {imp.last.isoformat()}"
    asked = False
    if imp.same:
        said = f"{imp.name} is here already, the same: nothing changed."
    else:
        app._plugins_cache = None
        asked = bool(app.ask_pass())
        said = (f"{imp.name} imported ({_size(imp.bytes)}; {covers})" + (", replacing the one held" if imp.replaced else "")
                + (f": {p.title}'s run is asked now." if asked else f": {p.title}'s next run reads it."))
    return {"imported": {k: v for k, v in imp.as_dict().items() if k != "sha256"}, "said": said, "asked": asked}


class _one_import:
    """_IMPORTING taken without waiting: an import already going makes another a refusal (409)."""

    def __enter__(self):
        if not _IMPORTING.acquire(blocking=False):
            raise Refused("another file is being imported and checked now: import this one when it ends", 409)
        return self

    def __exit__(self, *exc) -> None:
        _IMPORTING.release()


def folders(app, body: dict, login=None) -> dict:
    if app.settings.offline:
        raise RuntimeError("offline (LIMINAL_OFFLINE): this copy of the app saves no settings")
    if app.settings.read_only:
        raise Refused("this copy of the app reads only (LIMINAL_READONLY): nothing is saved", 409)
    if isinstance(body.get("add"), str):
        found, kept = downloads.add_folder(login, body["add"])
    elif isinstance(body.get("remove"), str):
        found, kept = downloads.remove_folder(login, body["remove"])
    else:
        raise ValueError("add or remove a folder: {add: path} or {remove: path}")
    return {"folders": [f.as_dict() for f in found], "kept": kept}
