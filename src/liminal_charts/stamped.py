"""The library's log helpers of 1.115.0 (stamped lines, timed steps, the process's records), with stand-ins when the
liminal-libs loaded is older: the app then starts and logs as before, its steps untimed, rather than failing at import
(the floor in pyproject.toml says which library it wants)."""
from __future__ import annotations

from contextlib import nullcontext

try:
    from liminal_libs.logs import console, install as install_logs, timed
except ImportError:  # a liminal-libs before 1.115.0
    def install_logs(source, log=None):  # noqa: D103 - nothing installed
        return None

    def timed(log, label, clock=None):  # noqa: D103 - nothing measured
        return nullcontext()

    def console(source):  # noqa: D103 - printed as before
        return lambda msg: print(msg, flush=True)

__all__ = ["console", "install_logs", "timed"]
