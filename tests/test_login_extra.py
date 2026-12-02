"""The `login` extra names the login app by its distribution: liminal-xiu since that app's 0.21.0 (it was
liminal-login; its module is still liminal_login). pip refuses a direct reference whose name is not the one the
package itself declares, so `pip install .[login]` would fail with the old name."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

tomllib = pytest.importorskip("tomllib")

ROOT = Path(__file__).resolve().parent.parent


def test_the_login_extra_is_liminal_xiu_from_its_repository():
    extras = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["optional-dependencies"]
    (login,) = extras["login"]
    name, _, url = (part.strip() for part in login.partition("@"))
    assert name == "liminal-xiu"
    assert url == "git+https://github.com/pcxmac-dev/liminal-xiu@main"
    names = {re.split(r"[\s<>=!~;@\[]", r.strip(), maxsplit=1)[0].lower() for rs in extras.values() for r in rs}
    assert "liminal-login" not in names
