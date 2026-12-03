"""Snímky aplikace do README: python3 docs/snimky/snimky.py → docs/snimky/*.png

Spustí izolovaný náhled jen na 127.0.0.1 s vymyšlenými daty v dočasné složce, bez klíčů a bez volání modelu.
Potřebuje Playwright a Chromium v /usr/bin/chromium. Ikony jsou emoji: bez písma s barevnými emoji
(Debian: fonts-noto-color-emoji) budou na snímcích prázdné čtverečky.
"""
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from urllib.request import urlopen

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
PORT = 8191
TODAY = date.today()


def day(offset):
    return (TODAY + timedelta(days=offset)).isoformat()


# doklad: id, osoba, obchod, číslo, koupeno (dny od dneška), přípona
INVOICES = [
    (1, 2, "Elektro U Nádraží s.r.o.", "FA-2026-0412", -24, "pdf"),
    (2, 1, "Domácí spotřebiče Novák", "2024/1187", -700, "pdf"),
    (3, 3, "Kola a koloběžky", "P-88231", -75, "png"),
    (4, 2, "Hobby centrum", "U-552190", -400, "png"),
    (5, 1, "Knihkupectví Na Rohu", "K-30017", -12, "png"),
    (6, 2, "Elektro U Nádraží s.r.o.", "FA-2026-0587", -3, "pdf"),
]
# věc: doklad, název, výrobce, model, cena, záruka (měsíce), kategorie, popis, parametry
ITEMS = [
    (1, "Notebook Lenovo IdeaPad Slim 5", "Lenovo", "IdeaPad Slim 5 14", 18490, 24, "Elektronika",
     "Lehký 14palcový notebook pro práci i školu.", "14″ OLED · 16 GB RAM · 512 GB SSD · 1,4 kg"),
    (1, "Bezdrátová sluchátka Sony WH-1000XM5", "Sony", "WH-1000XM5", 7990, 24, "Elektronika",
     "Sluchátka přes hlavu s potlačením hluku.", "ANC · až 30 h výdrže · USB-C"),
    (2, "Pračka Bosch Serie 6", "Bosch", "WGG244A0BY", 14990, 24, "Domácí spotřebiče",
     "Předem plněná pračka s parním programem.", "9 kg · 1400 ot./min · třída A"),
    (2, "Mixér Philips HR3760", "Philips", "HR3760/00", 2790, 24, "Domácí spotřebiče",
     "Stolní mixér na smoothie a polévky.", "1500 W · 2 l · 6 rychlostí"),
    (3, "Koloběžka Micro Maxi Deluxe", "Micro", "Maxi Deluxe", 3199, 24, "Sport a outdoor",
     "Tříkolová koloběžka pro děti od 5 let.", "Nosnost 50 kg · naklápěcí řízení"),
    (4, "Aku vrtačka Makita DDF485", "Makita", "DDF485Z", 4290, 24, "Nářadí a dílna",
     "Bezuhlíková vrtačka na 18V baterie.", "18 V · 50 Nm · 1,5 kg"),
    (5, "Kniha Sapiens: Stručné dějiny lidstva", None, None, 449, None, "Knihy a média", None, None),
    (6, "Robotický vysavač Roborock Q7", "Roborock", "Q7 Max", 7990, 24, "Domácí spotřebiče",
     "Vysavač s mopem a mapováním bytu.", "4200 Pa · lidar · 180 min"),
]
# snímek: název, cesta, šířka, výška, prvek pod záhlavím (na mobilu je záhlaví přilepené)
SHOTS = [
    ("veci-pocitac", "/", 1440, 1400, None),
    ("veci-mobil", "/", 390, 844, None),
    ("vec-mobil", "/vec/1", 390, 844, ".detail-obsah"),
    ("doklad-mobil", "/faktura/1", 390, 844, None),
]


def sample(data, env):
    subprocess.run([sys.executable, str(ROOT / "app.py"), "--migrate"], env=env, check=True, cwd=data)
    with closing(sqlite3.connect(data / "nakupy.db")) as db, db:
        cat = dict(db.execute("select name, id from categories"))
        db.executemany("insert into users(id, name, created) values(?,?,?)",
                       [(1, "Jana", day(-800)), (2, "Petr", day(-800)), (3, "Tomáš", day(-400))])
        # Správce jen proto, aby se nezobrazilo První spuštění; „-“ není platný hash, přihlásit se nejde.
        db.execute("update users set email='jana@example.test', pw='-', is_admin=1 where id=1")
        for iid, uid, merchant, number, bought, ext in INVOICES:
            src = ROOT / "test" / ("faktura.pdf" if ext == "pdf" else "uctenka.png")
            shutil.copyfile(src, data / "faktury" / f"ukazka-{iid}.{ext}")
            lines = [i for i in ITEMS if i[0] == iid]
            total = sum(i[4] for i in lines)
            db.execute("""insert into invoices(id,user_id,file,orig_name,mime,uploaded,state,merchant,number,
                purchase_date,currency,total_vat,total_novat,attempts,sha256) values(?,?,?,?,?,?,'ok',?,?,?,'CZK',?,?,1,?)""",
                       (iid, uid, f"ukazka-{iid}.{ext}", f"{number}.{ext}",
                        "application/pdf" if ext == "pdf" else "image/png", day(bought + 1) + " 12:00:00",
                        merchant, number, day(bought), total, round(total / 1.21, 2), f"ukazka-{iid}"))
            for _, name, maker, model, price, months, category, desc, specs in lines:
                end = months and day(bought + months * 365 // 12)
                db.execute("""insert into items(invoice_id,user_id,name,manufacturer,model,category_id,quantity,
                    price_vat,price_novat,vat_rate,warranty_months,warranty_end,description,specs,created)
                    values(?,?,?,?,?,?,1,?,?,21,?,?,?,?,?)""",
                           (iid, uid, name, maker, model, cat[category], price, round(price / 1.21, 2), months,
                            end, desc, specs, day(bought + 1) + " 12:00:00"))
        db.execute("insert into events(item_id,user_id,date,kind,note,created) values(1,2,?,'reklamace',?,?)",
                   (day(-5), "Nejde nabíjet přes USB-C, předáno do servisu.", day(-5) + " 12:00:00"))


def main():
    with tempfile.TemporaryDirectory(prefix="nakupy-snimky-") as tmp:
        data = Path(tmp)
        # Prostředí od nuly: do náhledu se nedostane žádný klíč z okolí.
        env = {"PATH": os.environ["PATH"], "HOME": tmp, "NAKUPY_DATA": tmp, "FOUNDRY_ENV_FILE": os.devnull,
               "NAKUPY_DAILY_USD": "0", "PYTHONDONTWRITEBYTECODE": "1"}
        sample(data, env)
        serve = (f"import sys; sys.path.insert(0, {str(ROOT)!r}); import app; app.init(); "
                 f"app.ThreadingHTTPServer(('127.0.0.1', {PORT}), app.H).serve_forever()")
        server = subprocess.Popen([sys.executable, "-c", serve], env=env, cwd=tmp,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(50):
                try:
                    urlopen(f"http://127.0.0.1:{PORT}/health", timeout=1)
                    break
                except OSError:
                    time.sleep(0.2)
            with sync_playwright() as p:
                browser = p.chromium.launch(executable_path="/usr/bin/chromium", args=["--lang=cs"])
                for name, path, width, height, anchor in SHOTS:
                    page = browser.new_page(viewport={"width": width, "height": height},
                                            device_scale_factor=1 if width > 1000 else 2, locale="cs-CZ")
                    page.goto(f"http://127.0.0.1:{PORT}{path}", wait_until="networkidle")
                    if anchor:
                        page.locator(anchor).evaluate("e => window.scrollTo(0, e.getBoundingClientRect().top + scrollY - 100)")
                    page.screenshot(path=OUT / f"{name}.png")
                    page.close()
                    print(OUT / f"{name}.png")
                browser.close()
        finally:
            server.terminate()
            server.wait(5)


if __name__ == "__main__":
    main()
