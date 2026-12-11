"""The quickstart's default local model is granite4:3b (2.1 GB), not gemma4:e4b (9.6 GB).

The script, the compose file and every doc that names the quickstart's model must
agree, and no doc may still claim the 9.6 GB download for the quickstart.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODEL = "granite4:3b"
DOCS = ("README.md", "oss/overlay/README.quickstart.md", "docs/INSTALL.md", "docs/DEMO_GUIDE.md")


def _read(rel: str) -> str:
    return (ROOT / rel).read_text("utf-8")


def test_script_and_compose_default_to_granite():
    script = _read("scripts/quickstart.sh")
    assert set(re.findall(r"INFERENCE_LOCAL_MODEL=([\w.:/-]+)", script)) == {MODEL}
    assert set(re.findall(r"model:-([\w.:/-]+)\}", script)) == {MODEL}
    compose = re.search(r"INFERENCE_LOCAL_MODEL:\s*\$\{INFERENCE_LOCAL_MODEL:-([^}]+)\}",
                        _read("docker-compose.quickstart.yml")).group(1)
    assert compose == MODEL
    assert "gemma4" not in script


def test_docs_pull_granite_for_the_quickstart():
    for rel in DOCS[:3]:
        assert f"ollama pull {MODEL}" in _read(rel), rel


def test_no_doc_claims_the_9_6_gb_download():
    for rel in DOCS:
        assert "9.6 GB" not in _read(rel), rel
        assert "ollama pull gemma4" not in _read(rel), rel


def test_docs_flag_the_unchecked_demo_questions():
    for rel in ("README.md", "oss/overlay/README.quickstart.md", "docs/DEMO_GUIDE.md"):
        # re-flow: the sentences wrap, and are quoted or indented, differently per file
        text = " ".join(_read(rel).replace("\n>", "\n").split())
        assert "other phrasings can still be misrouted" in text, rel
        assert "Before that override existed" in text, rel  # the 30% is a pre-veto figure
        assert re.search(r"have not been run on `granite4:3b` since", text), rel
