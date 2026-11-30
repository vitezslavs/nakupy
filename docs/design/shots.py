"""Snímky prototypu: python3 docs/design/shots.py [stránka…] → docs/design/screens/<stránka>-<šířka>.png"""
import pathlib, sys
from playwright.sync_api import sync_playwright
here = pathlib.Path(__file__).resolve().parent
pages = sys.argv[1:] or [p.stem for p in sorted((here / "prototyp").glob("*.html"))]
(here / "screens").mkdir(exist_ok=True)
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/chromium")
    for w, h in ((1440, 900), (375, 812)):
        pg = b.new_page(viewport={"width": w, "height": h}, device_scale_factor=1)
        for name in pages:
            pg.goto((here / "prototyp" / f"{name}.html").as_uri()); pg.wait_for_timeout(400)
            pg.screenshot(path=str(here / "screens" / f"{name}-{w}.png"), full_page=True)
    b.close()
