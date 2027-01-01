#!/usr/bin/env python3
"""Generate builtin captcha images for local visual inspection.

Run from anywhere:
    python3 tests/captcha_preview.py
    python3 tests/captcha_preview.py --code 7K2D --count 1 --theme light --open
"""

import argparse
import html
import secrets
import sys
import webbrowser
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from webserver.base.captcha import builtin  # noqa: E402


def build_html(items):
    sections = []
    for theme in ("light", "dark"):
        theme_items = [item for item in items if item["theme"] == theme]
        if not theme_items:
            continue
        background = "#f5f5f5" if theme == "light" else "#1a1a1a"
        foreground = "#111" if theme == "light" else "#eee"
        cards = []
        for item in theme_items:
            code = html.escape(item["code"])
            name = html.escape(item["path"].name)
            cards.append(
                f"""
        <div class="card">
          <div class="captcha-box" style="background:{background}">
            <img src="{name}" alt="captcha {code}" />
          </div>
          <div class="meta">
            <span>code: {code}</span>
            <span>{name}</span>
          </div>
        </div>"""
            )
        sections.append(
            f"""
    <section style="background:{background};color:{foreground}">
      <h2>{theme}</h2>
      <div class="grid">{''.join(cards)}</div>
    </section>"""
        )
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<title>MyBooks captcha preview</title>
<style>
  body {{ margin: 0; font: 14px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; }}
  section {{ padding: 20px; }}
  h2 {{ margin: 0 0 12px; font-size: 16px; }}
  .grid {{ display: flex; flex-wrap: wrap; gap: 16px; }}
  .card {{ border: 1px solid rgba(128,128,128,.35); border-radius: 8px; padding: 10px; }}
  .captcha-box {{
    width: 128px; height: 48px; display: flex; align-items: center; justify-content: center;
    border: 1px solid rgba(128,128,128,.35); border-radius: 8px; overflow: hidden;
  }}
  .captcha-box img {{ width: 128px; height: 48px; object-fit: contain; display: block; }}
  .meta {{ display: flex; justify-content: space-between; gap: 10px; margin-top: 6px; font-size: 12px; opacity: .85; }}
</style>
</head>
<body>{''.join(sections)}
</body>
</html>
"""


def main():
    parser = argparse.ArgumentParser(description="Generate builtin captcha images for local inspection.")
    parser.add_argument("--out", type=Path, default=Path("/tmp/captcha_preview"), help="output directory")
    parser.add_argument("--code", default="", help="fixed 4-char code; omit for random codes")
    parser.add_argument("--count", type=int, default=3, help="samples per theme")
    parser.add_argument("--theme", choices=("light", "dark", "both"), default="both")
    parser.add_argument("--open", action="store_true", help="open the preview HTML in a browser")
    args = parser.parse_args()

    if args.count < 1:
        parser.error("--count must be >= 1")
    code = args.code.strip().upper()
    if code and len(code) != builtin.CODE_LENGTH:
        parser.error(f"--code must be {builtin.CODE_LENGTH} characters")

    themes = ("light", "dark") if args.theme == "both" else (args.theme,)
    args.out.mkdir(parents=True, exist_ok=True)
    items = []
    for index in range(1, args.count + 1):
        sample_code = code or "".join(secrets.choice(builtin.CHARSET) for _ in range(builtin.CODE_LENGTH))
        for theme in themes:
            png = builtin.render_png(sample_code, theme)
            path = args.out / f"captcha-{theme}-{index}.png"
            path.write_bytes(png)
            items.append({"theme": theme, "code": sample_code, "path": path})
            print(f"{theme:5s} #{index}: code={sample_code} -> {path}")

    index_path = args.out / "index.html"
    index_path.write_text(build_html(items), encoding="utf-8")
    print(f"preview: {index_path}")
    if args.open:
        webbrowser.open(index_path.resolve().as_uri())


if __name__ == "__main__":
    main()
