"""Export the history section as self-contained static HTML.

Renders /history and every /history/<name> page through the Flask app,
rewrites links to be relative and inlines the stylesheet, so the result
opens from disk on any computer — no Python, no server.

Run:  python -m src.export_history   ->  export/history/  (+ export/history.zip)
"""
from __future__ import annotations

import re
import shutil
import zipfile
from pathlib import Path

from src.web.app import app, _BATCHES_DIR

_ROOT = Path(__file__).resolve().parents[1]
EXPORT_DIR = _ROOT / "export" / "history"
ZIP_PATH = _ROOT / "export" / "history.zip"


def _make_static(html: str, css: str) -> str:
    # Inline the stylesheet so each page is self-contained.
    html = re.sub(
        r'<link rel="stylesheet" href="[^"]*style\.css">',
        "<style>\n" + css + "</style>",
        html,
    )
    # The live "Desk" is meaningless in a static export — drop links to it.
    html = re.sub(r'\s*<a class="nav-link" href="/">[^<]*</a>', "", html)
    # /history/<name> -> <name>.html, /history -> index.html, logo -> index.html
    html = re.sub(r'href="/history/([^"]+)"', r'href="\1.html"', html)
    html = html.replace('href="/history"', 'href="index.html"')
    html = html.replace('href="/"', 'href="index.html"')
    return html


def main() -> None:
    css = (Path(app.static_folder) / "style.css").read_text(encoding="utf-8")

    pages: dict[str, str] = {}
    with app.test_client() as client:
        pages["index.html"] = client.get("/history").get_data(as_text=True)
        for f in sorted(_BATCHES_DIR.glob("*.json")):
            r = client.get(f"/history/{f.stem}")
            if r.status_code == 200:
                pages[f"{f.stem}.html"] = r.get_data(as_text=True)

    if EXPORT_DIR.exists():
        shutil.rmtree(EXPORT_DIR)
    (EXPORT_DIR / "data").mkdir(parents=True)

    for fname, html in pages.items():
        (EXPORT_DIR / fname).write_text(_make_static(html, css), encoding="utf-8")
    for f in sorted(_BATCHES_DIR.glob("*.json")):
        shutil.copy2(f, EXPORT_DIR / "data" / f.name)

    with zipfile.ZipFile(ZIP_PATH, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(EXPORT_DIR.rglob("*")):
            if f.is_file():
                z.write(f, f.relative_to(EXPORT_DIR.parent))

    n_batches = len(pages) - 1
    print(f"Exported {n_batches} batch pages + index to {EXPORT_DIR}")
    print(f"Zip ready: {ZIP_PATH}")
    print("Open index.html in any browser — no server needed.")


if __name__ == "__main__":
    main()
