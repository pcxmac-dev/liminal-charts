"""The log panels, for the admin only (D23 N10 (a), T42; Desktop/planning/logs/2026-12-03/net-logging/
design-v2-final.md): a plugin's status lines on its page in the Plugins view, and the activity's tail. Their lines are
read from the process files of the sources that wrote logs/liminal.log before D23 (activity.panel_lines: liminal-libs'
logbook.recent, read only), and shown only to the login's admin, its secret user signed in there (Q7: the admin alone
reads logs). Until 0.2.35 they came inside /api/activity and /api/plugin-fetching, to anyone signed in; now
`GET /api/log-lines` answers them, at the server whose login the page is signed in to: the front (the charts' login),
or the integrator's own page (its login). The data API behind the front cannot tell who is at the front's page (the
session stays at the front): it answers no lines for it. `?for=activity` has no page yet (activity.js never showed the
tail): kept for D24's log page (Q10: no web page for logs until then)."""
from __future__ import annotations

from http import HTTPStatus

PATH = "/api/log-lines"
FOR = ("plugin", "activity")
ADMIN_ONLY = ("the log's lines are shown to this login's admin only (its secret user, signed in here: D23 Q7); "
              "sign in as the admin to see them")
LINES = {"plugin": 40, "activity": 200}  # what each panel shows when the page asks for no number
MOST_LINES = 1000


def is_admin(frame, handler) -> bool:
    """Whether the browser of `handler` is signed in, to the login `frame` holds, as that login's admin (its secret
    user signed in there: liminal-login's is_admin; a user of another login never is); False when the frame holds no
    login, nobody is signed in there, or the login cannot say. The session is looked at, never kept alive (the
    login's user_login): a panel's polls do not hold open a session its user left. Never raises."""
    try:
        login = frame.login_object() if frame is not None else None
        if login is None:
            return False
        check, person = getattr(login, "is_admin", None), getattr(login, "user_login", None)
        if not callable(check) or not callable(person):
            return False
        session = getattr(person(handler), "session", None)
        return session is not None and check(session) is True
    except Exception:  # noqa: BLE001 - a login that cannot say: no admin
        return False


def answer(db_path, q: dict, admin: bool) -> tuple[int, dict]:
    """GET /api/log-lines?for=plugin&name=NAME (a plugin's status lines) or ?for=activity (the activity's tail), with
    `lines` (1 to 1000; by default 40 and 200): (status, body). Refused (403) unless `admin`; an unknown plugin 404."""
    what = (q.get("for") or "").strip()
    if what not in FOR:
        return HTTPStatus.BAD_REQUEST, {"error": f"for is one of {', '.join(FOR)}"}
    if not admin:
        return HTTPStatus.FORBIDDEN, {"error": ADMIN_ONLY, "admin": False}
    try:
        lines = max(1, min(int(q.get("lines") or LINES[what]), MOST_LINES))
    except ValueError:
        return HTTPStatus.BAD_REQUEST, {"error": "lines is a number"}
    from pathlib import Path

    if what == "activity":
        from .activity import panel_lines

        return HTTPStatus.OK, {"for": what, "admin": True, "lines": panel_lines(Path(db_path), lines)}
    from .queue import plugin_lines

    name = (q.get("name") or "").strip()
    try:
        got = plugin_lines(Path(db_path), name, lines)
    except LookupError as e:
        return HTTPStatus.NOT_FOUND, {"error": str(e)}
    return HTTPStatus.OK, {"for": what, "name": name, "admin": True, "lines": got}
