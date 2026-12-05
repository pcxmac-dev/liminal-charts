"""The charts' processes and command lines as Terminals (D23 §1.2, T42; Desktop/planning/logs/2026-12-03/net-logging/
design-v2-final.md): every line the charts write goes to the Terminal of its process (liminal-libs' logbook): the
process file log/<source>/<source>.<start>-<pid>.jsonl, each record with its level and its three times. 0.2.35 makes
no Logger and no `log_to` any more (liminal-libs' shims of logs/liminal.log, which no process writes since 1.116.0):
each line is its Terminal's emitter's.

Who each is, by D23's source table:

- `gui` (the front, or the app alone): app-charts, kind app; the integrator's page served in its process, by
  liminal-integrator: app-integrator;
- `host NAME`: host-NAME (host-live, host-mongo, host-feed-massive, host-history), host-fetcher for the fetcher; every
  line of that process names the host, whatever step writes it;
- every other command line (sync, scan, derive, history, gov, ...): app-charts, kind command, the command in the
  records' `command` field, and a step that names itself (`gov`, `datasets`, `live`, as 0.2.34's lines did) by its own;
  so `fields.command` may hold a step's word (`gov`, `pruned`: liminal-libs' source_of) while the process file's
  header names the command line (`sync`): the step's own, kept as 0.2.34's lines named it (the T42 review's n8);
- `fetcher` and `service` are liminal-integrator's command lines, which name themselves (its Terminals).

The process's Terminal is started as soon as the arguments are read (`start`), before the settings, so a failure there
is a record too; the first emitter asked for starts it where nothing did (a test, a library calling the charts).

What a person reads: each line is printed wherever the process's stdout goes, as 0.2.34's Logger printed it (a
console, a pipe, a keeper's file: logs.console's copy, masked as the record is when it is not a person's console), the
record marked as echoed so the log thread never prints it twice. Levels: a line that reports a failure says so (warn,
error, error with its traceback); every other line stays info, as `log("text")` writes it (D23 Q16: no level is
guessed from the words)."""
from __future__ import annotations

import sys
from pathlib import Path

from liminal_libs import logbook, logs

APP = "charts"  # the charts' own name in D23's table: app-charts
SOURCE = "app-charts"
INTEGRATORS = ("fetcher", "service")  # liminal-integrator's command lines, called from here: its Terminals name them


def source_of(name: str | None) -> tuple[str, str, dict]:
    """1.115.0's short name (charts, sync, gov, host-live, fetcher, ...) as D23's (source, kind, fields), the charts'
    commands placed under app-charts."""
    return logbook.source_of(name or APP, APP)


def old_file(db_path) -> Path:
    """logs/liminal.log beside the database, by this system's own name (on another system's drive, the WSL suite's
    logs/liminal-linux.log: liminal-libs' logs.own_file from 1.117.0): the old text log these records stand for, named
    in the process file's header."""
    path = Path(db_path).parent / "logs" / "liminal.log"
    own = getattr(logs, "own_file", None)  # (a liminal-libs before 1.117.0: the name as it is)
    return own(path) if callable(own) else path


def log_for(db_path, name: str | None = None):
    """The emitter of `name` (1.115.0's short name) in this process: its records in the process file (the process's
    Terminal started here when no frame did), each line also printed as 0.2.34's Logger printed it. `db_path`: the
    database it works on, whose old log the process file names (None: none named)."""
    src, kind, fields = source_of(name)
    made = logbook.frame(src, kind, None, fields=fields or None)
    if db_path is not None:
        logbook.register_legacy(old_file(db_path))
    return made.with_extras(logs.console(src), echoed=True)


def identity(args) -> "logbook.Identity | None":
    """Who a run of the command line is (the list above); None for the integrator's own command lines."""
    command = getattr(args, "command", None) or ""
    if command in INTEGRATORS:
        return None
    if command == "host":
        from liminal_libs import host

        name = getattr(args, "name", None) or ""
        short = "fetcher" if name == host.FETCHER else f"host-{name}"
    else:
        short = APP if command in ("", "gui") else command
    src, kind, fields = source_of(short)
    return logbook.Identity(src, kind, None, fields)


def start(args):
    """The process's Terminal started for the command `args` run (the first frame: later ones register their
    sources with it), its bridges installed (logging's records, warnings, an uncaught traceback); its emitter, None
    for the integrator's own command lines. Never raises."""
    ident = identity(args)
    if ident is None:
        return None
    return logbook.frame(ident.source, ident.kind, None, fields=ident.fields or None)


def failed(log, text: str) -> None:
    """A failure of the command line's own (its settings, bars-only ticks, a link: `main`) said once: printed on stderr
    for the person, and kept as one `error` record of `log` (the command's Terminal's emitter) that the log thread
    never prints again (the T42 review's m1: the print and the record each reached a console, and a windowless
    process, whose stderr the Terminal's bridge takes as records, kept two). The print is the emitter's own copy
    (`echoing`: the bridge leaves it out); the record is marked as echoed. When `log` is no emitter (the integrator's
    own command lines start no Terminal here), the text is printed alone, as before 0.2.35."""
    if not getattr(log, "liminal_emitter", False):
        print(text, file=sys.stderr)
        return
    from liminal_libs.logbook.emitter import echoing

    with echoing():
        print(text, file=sys.stderr)
    log.with_extras(echoed=True).record("error", text)


def say(log, level: str, text: str, **fields) -> None:
    """`text` at `level` (warn, error; `exception`: error with the exception being handled, its traceback kept) when
    `log` is an emitter (liminal-libs' logbook); any other callable (print, a test's list, a caller's own log) is
    called with the text alone, as before 0.2.35."""
    if getattr(log, "liminal_emitter", False):
        getattr(log, level)(text, **fields)
    else:
        log(text)
