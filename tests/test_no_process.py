"""0.2.19 (Monday list item 12's follow-up): the suite starts no process for real. A run of the whole suite under an
audit hook that refused every process start refused three git starts, of two kinds: a derived result's code version
(liminal_libs.provenance.code_version, `git rev-parse` on the library's own checkout), asked by the first test of a
run to record one (test_activity's sync, test_open_findings' recorder), and the repository test_datasets made with
git for the library to read. The first is a stand-in's in every test (conftest's _no_git_for_provenance), the second
a stand-in repository (test_datasets' _StandInGit)."""
from __future__ import annotations

import os
import subprocess

import pytest

from .conftest import Reached

NOWHERE = "liminal-no-such-program"  # a program that is nowhere: were the guard to let it by, nothing would start


def test_a_derivation_a_test_records_starts_no_git(no_process):
    """The code's version is a stand-in's in every test, so recording a derivation starts nothing; without conftest's
    _no_git_for_provenance git is started here (refused by no_process) or the real version is recorded: it fails."""
    from liminal_libs import provenance

    class Store:
        def record_derivation(self, kind, product, code, settings, inputs, span, rows):
            self.code = code
            return 7

    store = Store()
    assert provenance.record(store, "test", "x", {}, {}) == 7
    assert store.code == "test" and no_process == []


def test_a_process_started_for_real_is_refused_and_noted(no_process):
    """The guard itself: a start through subprocess, a class made of Popen, and what Popen starts with, each refused
    and noted; an `except OSError` in the code under test does not take the refusal for a missing program."""
    def code_under_test():
        try:
            return subprocess.run([NOWHERE], capture_output=True).returncode
        except (OSError, subprocess.SubprocessError):
            return "swallowed"

    class Late(subprocess.Popen):  # as asyncio makes one
        pass

    reaches = [code_under_test, lambda: Late([NOWHERE])]
    if os.name == "nt":
        import _winapi

        reaches.append(lambda: _winapi.CreateProcess(None, NOWHERE, None, None, False, 0, None, None, None))
    reaches.append(lambda: os.system(NOWHERE))
    for reach in reaches:
        with pytest.raises(Reached):
            reach()
    assert len(no_process) == len(reaches)
    no_process.clear()  # (started on purpose: the guard's own check at the end stays quiet)
