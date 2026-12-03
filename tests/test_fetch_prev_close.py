"""The key check in GitHub Actions (fetch_prev_close.py, .github/workflows/fetch.yml) says only
whether the fetch succeeded, never a bar's values: the Actions logs are public, and printing
Massive's prices or volumes there would redistribute Massive's data (decision D21). The
workflow is run by hand only. No request leaves this machine: urlopen is a stand-in."""
from __future__ import annotations

import http.client
import importlib.util
import io
import json
import re
import urllib.error
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

# values no status or count could be: a print of any of them is a print of the bar
BAR = {"T": "AAPL", "o": 187.4321, "h": 191.9876, "l": 183.1357, "c": 189.2468,
       "v": 53917531.0, "vw": 188.7531, "n": 612347, "t": 1764633600000}


def _script():
    spec = importlib.util.spec_from_file_location("fetch_prev_close", ROOT / "fetch_prev_close.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Answer(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def _run(monkeypatch, capsys, answer) -> tuple[int, str]:
    mod = _script()
    seen = []

    def urlopen(req, timeout=None):
        seen.append(req.full_url)
        if isinstance(answer, BaseException):
            raise answer
        return _Answer(json.dumps(answer).encode())

    monkeypatch.setenv("MASSIVE_API_KEY", "test-key-not-real")
    monkeypatch.setattr(mod.urllib.request, "urlopen", urlopen)
    code = mod.main(["AAPL"])
    out = capsys.readouterr()
    assert seen == ["https://api.massive.com/v2/aggs/ticker/AAPL/prev"]
    return code, out.out + out.err


def _values_in(text: str, bar: dict) -> list[str]:
    """Every value of the bar (but its ticker, the caller's own input) the text shows, in any of
    the forms a print would take (187.4321, 53917531.0, 53917531, 612347)."""
    found = []
    for key, value in bar.items():
        if key == "T":
            continue
        forms = {str(value), repr(value)}
        if isinstance(value, float) and value.is_integer():
            forms.add(str(int(value)))
        found += [f"{key}={f}" for f in forms if f in text]
    return found


def test_a_success_prints_the_status_and_the_count_never_a_value(monkeypatch, capsys):
    code, text = _run(monkeypatch, capsys, {"status": "OK", "resultsCount": 1, "results": [BAR]})
    assert code == 0
    assert _values_in(text, BAR) == []
    assert text.strip() == "AAPL: HTTP 200: 1 bar received"


def test_several_bars_still_print_only_the_count(monkeypatch, capsys):
    other = {**BAR, "o": 201.1111, "h": 202.2222, "l": 199.3333, "c": 200.4444, "v": 7777777.0}
    code, text = _run(monkeypatch, capsys, {"results": [BAR, other]})
    assert code == 0
    assert _values_in(text, BAR) == [] and _values_in(text, other) == []
    assert text.strip() == "AAPL: HTTP 200: 2 bars received"


def test_no_bars_is_said_as_none(monkeypatch, capsys):
    code, text = _run(monkeypatch, capsys, {"status": "OK", "resultsCount": 0})
    assert code == 0
    assert text.strip() == "AAPL: HTTP 200: 0 bars received"


def test_an_error_answer_prints_its_status_not_its_body(monkeypatch, capsys):
    # an error body could quote the data; only the status is printed
    body = io.BytesIO(json.dumps({"error": "x", "results": [BAR]}).encode())
    err = urllib.error.HTTPError("https://api.massive.com/", 403, "Forbidden", {}, body)
    code, text = _run(monkeypatch, capsys, err)
    assert code == 1
    assert _values_in(text, BAR) == []
    assert "HTTP 403" in text and "results" not in text and "\"error\"" not in text


def test_a_network_failure_prints_no_detail(monkeypatch, capsys):
    code, text = _run(monkeypatch, capsys, urllib.error.URLError("open=187.4321"))
    assert code == 1
    assert "187.4321" not in text and "the fetch failed (URLError)" in text


def test_a_broken_answer_prints_no_detail(monkeypatch, capsys):
    # a non-HTTP answer: http.client's error holds the server's first line, which could be data
    code, text = _run(monkeypatch, capsys, http.client.BadStatusLine("open=187.4321"))
    assert code == 1
    assert "187.4321" not in text and "the fetch failed (BadStatusLine)" in text


def test_the_script_has_no_print_of_a_bar_field():
    """A print that reads a bar's field (bar['c'], bar.get("v"), ...) is caught in the source too."""
    src = (ROOT / "fetch_prev_close.py").read_text(encoding="utf-8")
    assert not re.search(r"""\[\s*['"][ohlcvnt]w?['"]\s*\]""", src)
    assert not re.search(r"""\.get\(\s*['"][ohlcvnt]w?['"]""", src)


def _workflow() -> str:
    return (ROOT / ".github" / "workflows" / "fetch.yml").read_text(encoding="utf-8").replace("\r\n", "\n")


def _triggers(wf: str) -> set[str]:
    """The keys of the workflow's top-level `on:` (also written "on", 'on' or true), in its block or
    inline form (`on: push`, `on: [push, schedule]`, `on: {push: ...}`)."""
    lines = wf.split("\n")
    heads = [i for i, line in enumerate(lines) if re.match(r"""^(on|"on"|'on'|true)\s*:""", line)]
    assert len(heads) == 1, f"fetch.yml needs exactly one top-level on:, found {len(heads)}"
    i = heads[0]
    inline = lines[i].split(":", 1)[1].split("#", 1)[0].strip()
    if inline:  # on: push / on: [a, b] / on: {a: ..., b: ...}
        inner = inline.strip("[]{}")
        return {part.split(":", 1)[0].strip().strip("'\"") for part in inner.split(",") if part.strip()}
    keys, level = set(), None
    for line in lines[i + 1:]:
        if line.strip() == "" or line.lstrip().startswith("#"):
            continue
        if not line.startswith((" ", "\t")):  # the next top-level key: the block ended
            break
        indent = len(line) - len(line.lstrip(" "))
        level = indent if level is None else level  # the trigger names' level: the first key's
        m = re.match(r"^ +([^\s#:][^:]*):", line)
        if indent == level:
            assert m, f"fetch.yml: an on: entry that is not a key: {line.strip()!r}"
            keys.add(m.group(1).strip().strip("'\""))
    return keys


def test_the_workflow_runs_by_hand_only():
    """Its only trigger is workflow_dispatch: any automatic one (schedule, push, workflow_run,
    pull_request_target, repository_dispatch, ...) would print to the public log unasked."""
    wf = _workflow()
    assert _triggers(wf) == {"workflow_dispatch"}
    assert "python fetch_prev_close.py" in wf


@pytest.mark.parametrize("on", [
    "on:\n  workflow_dispatch:\n  schedule:\n    - cron: '30 21 * * 1-5'\n",
    "on:\n  workflow_dispatch:\n  workflow_run:\n    workflows: [CI]\n",
    "on:\n  pull_request_target:\n  workflow_dispatch:\n",
    "\"on\":\n  repository_dispatch:\n  workflow_dispatch:\n",
    "on: [workflow_dispatch, push]\n",
    "on: push\n",
    "true:\n  workflow_dispatch:\n  push:\n"])
def test_the_trigger_check_catches_any_other_trigger(on):
    wf = _workflow()
    head = re.search(r"(?ms)^on:\n.*?(?=^jobs:)", wf)
    assert head, "fetch.yml's on: block moved: update this test"
    changed = wf[:head.start()] + on + "\n" + wf[head.end():]
    assert _triggers(changed) != {"workflow_dispatch"}


def test_the_workflow_puts_no_input_into_the_shell_command():
    """`${{ ... }}` in a run: line is pasted into the script before the shell reads it: an input
    there could inject a command (one that prints data). Inputs go through env: instead."""
    lines = _workflow().split("\n")
    for n, line in enumerate(lines):
        m = re.match(r"^(\s*)(-\s+)?run:\s*(.*)$", line)
        if not m:
            continue
        body = [m.group(3)]
        indent = len(m.group(1)) + len(m.group(2) or "")
        if m.group(3).strip().startswith(("|", ">")):  # a block: the lines indented under it
            for more in lines[n + 1:]:
                if more.strip() and len(more) - len(more.lstrip()) <= indent:
                    break
                body.append(more)
        assert not any("${{" in b for b in body), f"fetch.yml line {n + 1}: an expression in run:"


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__]))
