"""Snímky reálné aplikace + kontrola: python3 test/shots.py <soubor s heslem> <e-mail správce> [base] [složka]
Před založením správce: python3 test/shots.py --first-run [base] [složka] (bez hesla, nic nemění).
Pro každou stránku 1440 a 375 px: snímek, chyby v konzoli, HTTP ≥ 400, vodorovné přetečení. Exit 1 při problému.
Veřejné stránky (PAGES) jdou bez přihlášení, pak přihlášení správce a stránky Správy (ADMIN)."""
import os, sys
from playwright.sync_api import sync_playwright
from playwright.sync_api import TimeoutError as PlaywrightTimeout
first = sys.argv[1] == "--first-run"
args = sys.argv[2 if first else 3:]
if not first:
    pw, email = open(sys.argv[1]).readline().strip(), sys.argv[2]
base = args[0] if args else "http://localhost:8098"
out = args[1] if len(args) > 1 else "/tmp"
PAGES = os.environ.get("PAGES", "index=/ konci=/?z=konci vec=/vec/3 doklady=/faktury faktura=/faktura/1 vec-udalosti=/vec/3?otevrit=reklamace#udalost-reklamace vyrazene=/?stav=vyrazene reklamace=/vec/3/reklamace").split()
ADMIN = os.environ.get("ADMIN", "ucet=/ucet admin=/admin provoz=/admin/provoz vec-spravce=/vec/3").split()
bad = []
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/chromium")
    for w, h in ((1440, 900), (375, 812)):
        pg = b.new_page(viewport={"width": w, "height": h})
        pg.on("console", lambda m: m.type == "error" and bad.append(f"{w} konzole: {m.text}"))
        intentional = False

        def page_error(exc):
            if not intentional or str(exc).splitlines()[0] not in ("f3-test", "Error: f3-test"):
                bad.append(f"{w} JavaScript: {exc}")

        pg.on("pageerror", page_error)

        def shoot(item):
            name, url = item.split("=", 1)
            r = pg.goto(base + url); pg.wait_for_timeout(300)
            if r and r.status >= 400:  # navigace jen na kotvu nemusí mít HTTP odpověď
                bad.append(f"{w} {url}: HTTP {r.status}")
            if name in ("prvni-spusteni", "foundry") and pg.url != base + url:
                bad.append(f"{w} {url}: nečekané přesměrování ({pg.url})")
            if name == "foundry" and not pg.locator("#foundry").is_visible():
                bad.append(f"{w} {url}: sekce Čtení dokladů chybí")
            if pg.evaluate("document.documentElement.scrollWidth") > w:
                bad.append(f"{w} {url}: přetéká do šířky")
            pg.screenshot(path=f"{out}/{name}-{w}.png", full_page=True)
        if first:
            shoot("prvni-spusteni=/prvni-spusteni")
            pg.close()
            continue
        for item in PAGES:
            shoot(item)
        pg.goto(base + "/?q=f3-query-marker")
        report_id = None
        intentional = True
        try:
            with pg.expect_response(lambda r: r.url == base + "/chyba-klienta" and r.request.method == "POST",
                                    timeout=2000) as response:
                pg.evaluate("setTimeout(() => { throw new Error('f3-test'); }, 0)")
            beacon = response.value
            report_id = beacon.headers.get("x-request-id")
            if beacon.status != 204 or not report_id:
                bad.append(f"{w} hlášení z prohlížeče: HTTP {beacon.status} nebo chybí X-Request-Id")
        except PlaywrightTimeout:
            bad.append(f"{w} hlášení z prohlížeče nedorazilo do 2 s")
        finally:
            intentional = False
        pg.goto(base + "/prihlasit"); pg.screenshot(path=f"{out}/prihlaseni-{w}.png", full_page=True)
        pg.fill("input[name=email]", email); pg.fill("input[name=pw]", pw); pg.click("button")
        if "/admin" not in pg.url:
            bad.append(f"{w} přihlášení správce selhalo ({pg.url})")
        for item in [*ADMIN, "foundry=/admin#foundry"]:
            shoot(item)
        if report_id:
            shoot(f"provoz-filtr=/admin/provoz?jen=chyby&text={report_id}")
            rows = pg.locator(".log > div").all_text_contents()
            if len(rows) != 1 or f"[{report_id}] prohlížeč: Uncaught Error: f3-test" not in rows[0] or "f3-query-marker" in rows[0]:
                bad.append(f"{w} Provoz: filtr nenašel právě jedno očištěné hlášení pro {report_id}")
        pg.close()
    b.close()
print("\n".join(bad) or "OK: bez chyb konzole a bez přetečení")
sys.exit(1 if bad else 0)
