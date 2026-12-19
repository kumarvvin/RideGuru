# SPDX-License-Identifier: AGPL-3.0-only
"""Copy web/i18n/*.json into web/app.html, then into the phone app's data file.

    python scripts/embed_i18n.py          # rewrite web/app.html and mobile/src/data/app-data.json
    python scripts/embed_i18n.py --check  # exit 1 if either copy is stale
"""
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "web" / "app.html"
LANGS = ("es",)


def block(lang):
    data = json.loads((ROOT / "web" / "i18n" / f"{lang}.json").read_text())
    data.pop("_note", None)
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    return f'<script type="application/json" id="{lang}-data">\n{text}\n</script>'


def render(page):
    for lang in LANGS:
        pattern = re.compile(rf'<script type="application/json" id="{lang}-data">\n.*?\n</script>', re.S)
        if pattern.search(page):
            page = pattern.sub(lambda _: block(lang), page)
        else:
            page = page.replace('<script type="application/json" id="routes-data">', block(lang) + '\n<script type="application/json" id="routes-data">', 1)
    return page


def main():
    page = APP.read_text()
    fresh = render(page)
    if "--check" in sys.argv:
        stale = fresh != page
        stale |= subprocess.run([sys.executable, str(ROOT / "scripts" / "export_app_data.py"), "--check"]).returncode != 0
        print("Translations are stale. Run python scripts/embed_i18n.py" if stale else "Translations are up to date.")
        return 1 if stale else 0
    APP.write_text(fresh)
    return subprocess.run([sys.executable, str(ROOT / "scripts" / "export_app_data.py")]).returncode


if __name__ == "__main__":
    sys.exit(main())
