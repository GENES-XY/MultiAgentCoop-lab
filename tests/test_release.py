"""Keep the uploadable examples and the advertised version aligned."""
from pathlib import Path

import pytest

from coop_lab import __version__
from coop_lab.workbench import studio


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("domain,example", [
    ("shop", "shop_shortest.py"),
    ("rts", "rts_wins.py"),
    ("cli", "cli_match.py"),
    ("selector", "select_largest.py"),
    ("selector", "select_disagreement.py"),
])
def test_upload_sample(domain, example):
    source = (ROOT / "examples" / example).read_text(encoding="utf-8")
    assert studio.preview(dict(domain=domain, kind="python", source=source))["passed"]


def test_release_version():
    assert "v" + __version__ in (ROOT / "README.md").read_text(encoding="utf-8")
    assert "v" + __version__ in (ROOT / "coop_lab/workbench/static/index.html").read_text(encoding="utf-8")
