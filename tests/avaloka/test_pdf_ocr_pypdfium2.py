"""PDF OCR rasterisation goes through pypdfium2 (BSD-3/Apache-2.0), never PyMuPDF.

PyMuPDF is AGPL-3.0, which the product's licence policy does not accept. These
tests pin three things: the OCR path renders at the same 150 DPI as before and
fails with a clear message when the extra is absent; nothing imports the AGPL
module; and no dependency manifest names it or any package on a small
copyleft denylist.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import avaloka.io.complex as complex_module
from avaloka.io import (
    ComplexDataError,
    ComplexDataOptions,
    MissingCapabilityError,
    load_dataset,
)

REPO = Path(__file__).resolve().parents[2]
# Assembled so that this file does not contain the strings it forbids.
AGPL_PDF = "py" + "mupdf"
AGPL_PDF_ALIAS = "fi" + "tz"

# Packages whose licence is copyleft, or whose wheel needs a system build step.
# Deliberately small: it is a tripwire for the known offenders, not an audit.
COPYLEFT_DENYLIST = {
    AGPL_PDF, AGPL_PDF + "4llm", "mu" + "pdf", "ghostscript", "pyqt5", "pyqt6",
    "mysqlclient", "gnureadline", "psycopg2",
}


def _tracked_files() -> list[Path]:
    try:
        out = subprocess.run(
            ["git", "-C", str(REPO), "ls-files"], capture_output=True, text=True,
            check=True,
        ).stdout.splitlines()
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git checkout")
    return [REPO / name for name in out if (REPO / name).is_file()]


def _manifests() -> list[Path]:
    return [
        path for path in _tracked_files()
        if path.name == "pyproject.toml"
        or re.fullmatch(r"requirements[^/]*\.txt", path.name)
        or path.name.startswith("Dockerfile")
    ]


def _requirement_names(path: Path) -> set[str]:
    names: set[str] = set()
    for line in path.read_text(errors="replace").splitlines():
        for match in re.finditer(r"""["']?([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[[^\]]*\])?\s*(?:[<>=!~;]|["',]|$)""",
                                 line.split("#", 1)[0].strip()):
            names.add(re.sub(r"[-_.]+", "-", match.group(1)).lower())
    return names


def _fake_ocr_stack(monkeypatch, *, page_size=(612.0, 792.0)):
    """A fake pypdfium2 and a fake Tesseract; return what they were asked."""
    seen: dict = {"scales": [], "closed": [], "ocr_images": []}

    class FakeImage:
        size = (0, 0)

        def __init__(self, size):
            self.size = size

        def convert(self, mode):
            seen["mode"] = mode
            return self

    class FakeBitmap:
        def __init__(self, scale):
            self.size = (round(page_size[0] * scale), round(page_size[1] * scale))

        def to_pil(self):
            return FakeImage(self.size)

    class FakePage:
        def get_size(self):
            return page_size

        def render(self, scale=1):
            seen["scales"].append(scale)
            return FakeBitmap(scale)

        def close(self):
            seen["closed"].append("page")

    class FakeDocument:
        def __init__(self, path):
            seen["path"] = path

        def __getitem__(self, index):
            seen["page_index"] = index
            return FakePage()

        def close(self):
            seen["closed"].append("document")

    fake_pdfium = SimpleNamespace(PdfDocument=FakeDocument)
    fake_tesseract = SimpleNamespace(
        image_to_string=lambda image, timeout=None: (
            seen["ocr_images"].append(image.size) or "scanned words"
        )
    )
    original = complex_module._require

    def fake_require(module, **kwargs):
        if module == "pypdfium2":
            return fake_pdfium
        if module == "pytesseract":
            return fake_tesseract
        if module == "PIL.Image":
            return SimpleNamespace()
        return original(module, **kwargs)

    monkeypatch.setattr(complex_module, "_require", fake_require)
    monkeypatch.setattr(complex_module.shutil, "which", lambda _name: "/usr/bin/tesseract")
    monkeypatch.setattr(complex_module, "_module_available", lambda _name: True)
    return seen


def test_pdf_ocr_renders_at_150_dpi_and_hands_rgb_to_the_ocr_engine(
    tmp_path, monkeypatch
):
    seen = _fake_ocr_stack(monkeypatch)
    path = tmp_path / "scan.pdf"
    path.write_bytes(b"%PDF-1.4")

    text = complex_module._ocr_pdf_page(path, 2, ComplexDataOptions(ocr="always"))

    assert text == "scanned words"
    assert seen["page_index"] == 2
    assert seen["scales"] == [pytest.approx(150 / 72)]
    assert seen["mode"] == "RGB"
    # US Letter at 150 DPI.
    assert seen["ocr_images"] == [(1275, 1650)]
    assert seen["closed"] == ["page", "document"]


def test_pdf_ocr_refuses_an_oversized_page_before_rendering(tmp_path, monkeypatch):
    seen = _fake_ocr_stack(monkeypatch, page_size=(20000.0, 20000.0))
    path = tmp_path / "huge.pdf"
    path.write_bytes(b"%PDF-1.4")

    with pytest.raises(ComplexDataError, match="exceeds"):
        complex_module._ocr_pdf_page(path, 0, ComplexDataOptions(ocr="always"))

    assert seen["scales"] == []
    assert seen["closed"] == ["page", "document"]


def test_load_pdf_uses_ocr_for_pages_without_embedded_text(tmp_path, monkeypatch):
    _fake_ocr_stack(monkeypatch)
    path = tmp_path / "scan.pdf"
    path.write_bytes(b"%PDF-1.4")
    fake_pypdf = SimpleNamespace(PdfReader=lambda *_a, **_k: SimpleNamespace(
        pages=[SimpleNamespace(extract_text=lambda: "")]
    ))
    inner = complex_module._require

    def require(module, **kwargs):
        return fake_pypdf if module == "pypdf" else inner(module, **kwargs)

    monkeypatch.setattr(complex_module, "_require", require)

    dataset = load_dataset(str(path), complex_options=ComplexDataOptions(ocr="auto"))

    assert dataset.frame["extraction_method"].tolist() == ["ocr"]
    assert dataset.frame["text"].tolist() == ["scanned words"]


def test_missing_pypdfium2_names_the_library_and_the_extra(tmp_path, monkeypatch):
    path = tmp_path / "scan.pdf"
    path.write_bytes(b"%PDF-1.4")
    monkeypatch.setattr(complex_module.importlib, "import_module", _raise_import)

    with pytest.raises(MissingCapabilityError) as caught:
        complex_module._ocr_pdf_page(path, 0, ComplexDataOptions(ocr="always"))

    message = str(caught.value)
    assert "pypdfium2" in message and "avaloka[documents]" in message


def _raise_import(name, *args, **kwargs):
    raise ModuleNotFoundError(f"No module named {name!r}", name=name)


def test_ocr_capability_follows_pypdfium2_not_the_agpl_module(monkeypatch):
    asked: list[str] = []

    def available(name):
        asked.append(name)
        return name != "pypdfium2"

    monkeypatch.setattr(complex_module, "_module_available", available)
    monkeypatch.setattr(complex_module.shutil, "which", lambda _n: "/usr/bin/tesseract")

    caps = complex_module.complex_data_capabilities()

    assert caps["pdf_ocr"]["available"] is False
    assert "pypdfium2" in asked
    assert AGPL_PDF not in asked


def test_always_ocr_without_the_runtime_says_pypdfium2(tmp_path, monkeypatch):
    path = tmp_path / "scan.pdf"
    path.write_bytes(b"%PDF-1.4")
    fake_pypdf = SimpleNamespace(PdfReader=lambda *_a, **_k: SimpleNamespace(
        pages=[SimpleNamespace(extract_text=lambda: "")]
    ))
    inner = complex_module._require
    monkeypatch.setattr(
        complex_module, "_require",
        lambda module, **kw: fake_pypdf if module == "pypdf" else inner(module, **kw),
    )
    monkeypatch.setattr(complex_module, "_ocr_ready", lambda pdf=False: False)

    with pytest.raises(MissingCapabilityError, match="pypdfium2"):
        load_dataset(str(path), complex_options=ComplexDataOptions(ocr="always"))


def test_importing_the_loader_never_imports_the_agpl_module():
    code = (
        "import sys; sys.path.insert(0, %r)\n"
        "import avaloka.io.complex as c\n"
        "c.complex_data_capabilities()\n"
        "bad = [m for m in sys.modules if m.split('.')[0] in (%r, %r)]\n"
        "assert not bad, bad\n"
    ) % (str(REPO), AGPL_PDF, AGPL_PDF_ALIAS)
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr[-800:]


def test_no_shipped_source_names_the_agpl_pdf_library():
    needle = re.compile(rf"\b({AGPL_PDF}|{AGPL_PDF_ALIAS})\b", re.IGNORECASE)
    skip_dirs = {"tests", "node_modules"}
    hits = []
    for path in _tracked_files():
        rel = path.relative_to(REPO)
        # Prose (docs, CHANGELOG, NOTICE) may say why the library was dropped.
        if rel.parts[0] in skip_dirs or path.suffix in {".lock", ".png", ".ico", ".md"}:
            continue
        if rel.name == "NOTICE":
            continue
        if rel.name == "package-lock.json":
            continue
        try:
            text = path.read_text()
        except (UnicodeDecodeError, OSError):
            continue
        if needle.search(text):
            hits.append(str(rel))
    assert hits == []


def test_dependency_manifests_do_not_list_the_agpl_library():
    hits = [
        str(path.relative_to(REPO)) for path in _manifests()
        if re.search(rf"{AGPL_PDF}", path.read_text(errors="replace"), re.IGNORECASE)
    ]
    assert hits == []


def test_requirement_files_avoid_the_copyleft_denylist():
    offenders = {}
    for path in _manifests():
        if path.name.startswith("Dockerfile"):
            continue
        found = _requirement_names(path) & COPYLEFT_DENYLIST
        if found:
            offenders[str(path.relative_to(REPO))] = sorted(found)
    assert offenders == {}


def test_pdf_extras_name_the_permissive_renderer():
    text = (REPO / "pyproject.toml").read_text()
    for extra in ("documents", "complex"):
        block = re.search(rf"^{extra} = \[(.*?)^\]", text, re.S | re.M).group(1)
        assert "pypdfium2" in block, extra


def _minimal_pdf(text: str) -> bytes:
    """A one-page US Letter PDF with a line of text, xref offsets exact."""
    stream = f"BT /F1 36 Tf 72 700 Td ({text}) Tj ET".encode()
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objs) + 1, xref)
    return bytes(out)


def test_real_pdfium_renders_a_generated_page_at_150_dpi(tmp_path, monkeypatch):
    pytest.importorskip("pypdfium2")
    pytest.importorskip("PIL")
    path = tmp_path / "doc.pdf"
    path.write_bytes(_minimal_pdf("Hello Avaloka"))
    sizes = []
    original = complex_module._require

    def fake_require(module, **kwargs):
        if module == "pytesseract":
            return SimpleNamespace(image_to_string=lambda image, timeout=None: (
                sizes.append((image.size, image.mode)) or "ocr text"))
        return original(module, **kwargs)

    monkeypatch.setattr(complex_module, "_require", fake_require)
    monkeypatch.setattr(complex_module.shutil, "which", lambda _n: "/usr/bin/tesseract")

    text = complex_module._ocr_pdf_page(path, 0, ComplexDataOptions(ocr="always"))

    assert text == "ocr text"
    assert sizes == [((1275, 1650), "RGB")]
