"""Every local image and file the README links to exists, and the anchors it uses are headings."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text("utf-8")


def _slug(heading: str) -> str:
    text = re.sub(r"[^\w\s-]", "", heading.strip().lower())
    return re.sub(r"\s", "-", text)


def test_local_images_and_links_exist():
    targets = re.findall(r'src="([^"]+)"', README) + re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", README)
    local = [t for t in targets if not re.match(r"(https?:|mailto:)", t)]
    assert local, "the README links to nothing local"
    missing = sorted({t for t in local if not (ROOT / t).exists()})
    assert not missing, f"README links to files that do not exist: {missing}"


def test_in_page_anchors_are_headings():
    headings = {_slug(h) for h in re.findall(r"(?m)^#{1,6} (.+)$", README)}
    anchors = set(re.findall(r"\]\(#([^)]+)\)", README))
    assert anchors - headings == set(), f"anchors with no heading: {sorted(anchors - headings)}"
