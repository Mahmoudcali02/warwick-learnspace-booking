"""Download the Plus Jakarta Sans font into booking-app/static/fonts, so the app serves it itself.

Run once from the repository folder, then commit the .woff2 file:
    python tools/fetch_fonts.py

The font is licensed under the SIL Open Font License 1.1, which allows it to be bundled with the app.
"""
import re
import sys
import urllib.request
from pathlib import Path

CSS_URL = "https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@300..700&display=swap"
TARGET = Path(__file__).resolve().parent.parent / "booking-app" / "static" / "fonts" / "PlusJakartaSans-latin.woff2"
BROWSER = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"


def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": BROWSER})   # Google sends woff2 to modern browsers
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()


def main() -> int:
    css = fetch(CSS_URL).decode("utf-8")
    block = re.search(r"/\* latin \*/\s*@font-face\s*\{(.*?)\}", css, re.S)      # the basic Latin character set
    url = re.search(r"url\((https://[^)]+\.woff2)\)", block.group(1) if block else css)
    if not url:
        print("Could not find the font file in Google's response.")
        return 1
    TARGET.write_bytes(fetch(url.group(1)))
    print(f"Saved {TARGET.name} ({TARGET.stat().st_size // 1024} KB). Commit it with git add.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
