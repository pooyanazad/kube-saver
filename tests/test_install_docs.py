"""Keep the PyPI description and Pages installation examples in sync."""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("filename", ["README.md", "docs/README.md", "docs/getting-started.md"])
def test_first_install_uses_pypi_and_checks_version(filename):
    text = (ROOT / filename).read_text(encoding="utf-8")
    commands = [line.strip() for line in text.splitlines()]
    first_install = next(i for i, line in enumerate(commands) if line.startswith("python -m pip install "))
    assert commands[first_install:first_install + 2] == [
        "python -m pip install kube-saver",
        "kube-saver version",
    ]
