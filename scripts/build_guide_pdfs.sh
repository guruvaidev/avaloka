#!/usr/bin/env bash
# Build the two guide PDFs from their Markdown sources:
#   docs/USER_GUIDE.md           -> docs/Avaloka-AI-2.0-User-Guide.pdf
#   docs/TECHNICAL_USER_GUIDE.md -> docs/Avaloka-AI-2.0-Technical-User-Guide.pdf
#
# Tools: pandoc (Markdown -> standalone HTML) and Google Chrome or Chromium in
# headless mode (HTML -> PDF). Nothing is installed or downloaded. Chrome is
# found on PATH or at the macOS default location; set CHROME to use another.
# Output is deterministic apart from the PDF's creation time.
set -euo pipefail
cd "$(dirname "$0")/.."

CHROME="${CHROME:-}"
if [ -z "$CHROME" ]; then
  for c in google-chrome chromium chromium-browser chrome \
           "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"; do
    if command -v "$c" >/dev/null 2>&1 || [ -x "$c" ]; then CHROME="$c"; break; fi
  done
fi
[ -n "$CHROME" ] || { echo "No Chrome or Chromium found; set CHROME." >&2; exit 1; }
command -v pandoc >/dev/null || { echo "pandoc is required." >&2; exit 1; }

work="$(mktemp -d)"; trap 'rm -rf "$work"' EXIT
build() {  # <source.md> <output.pdf> <title>
  local src="$1" out="$2" title="$3" html="$work/$(basename "$1" .md).html"
  # Links to other docs stay as text: a PDF has no sibling files to open.
  pandoc "$src" --from gfm --to html5 --standalone --metadata pagetitle="$title" --css "$PWD/docs/guide-pdf.css" --embed-resources \
    --lua-filter=scripts/guide_pdf_links.lua -o "$html"
  rm -f "$out"
  # Chrome's exit status is not reliable in headless mode; the file is the test.
  "$CHROME" --headless=new --disable-gpu --no-sandbox --no-pdf-header-footer \
    --print-to-pdf="$PWD/$out" "file://$html" >/dev/null 2>&1 || true
  [ -s "$out" ] || { echo "Chrome produced no $out" >&2; exit 1; }
  echo "wrote $out"
}
build docs/USER_GUIDE.md docs/Avaloka-AI-2.0-User-Guide.pdf "Avaloka AI 2.0 — User Guide"
build docs/TECHNICAL_USER_GUIDE.md docs/Avaloka-AI-2.0-Technical-User-Guide.pdf "Avaloka AI 2.0 — Technical User Guide"
