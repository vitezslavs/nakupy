"""Vytvoří fiktivní vzorek pro shots.py --sample do existující prázdné složky mimo repo.

python3 test/vzorek.py <prázdná složka> --password-file <testovací soubor>
Správce: ukazkovy-spravce-dlouhe-testovaci-adresy@example.test
Druhý správce: druhy-spravce@example.test (stejné fiktivní heslo).
Doklad 5 je pending: pro snímky ho obsluž přes app.H bez obnovy fronty v app.main().
Přepínač --bez-fronty vynechá doklad 5, takže se po startu náhledu nic nečte.
"""
import argparse
from contextlib import closing
from datetime import date, timedelta
import hashlib
import os
from pathlib import Path
import runpy
import shutil
import sqlite3
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
EMAIL = "ukazkovy-spravce-dlouhe-testovaci-adresy@example.test"
SECOND_EMAIL = "druhy-spravce@example.test"
NAMES = (
    "Správce Zkušebního Šuplíku",
    "Papírová Figurka z Krabice",
    "Kartonová Figurka ze Skříně",
    "Pěnová Figurka z Kufru",
    "Dřevěná Figurka z Police",
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--password-file", required=True, type=Path)
    parser.add_argument("--bez-fronty", action="store_true")
    args = parser.parse_args()
    target, pw_file = args.directory.resolve(), args.password_file.resolve()
    if target == ROOT or target.is_relative_to(ROOT) or ROOT.is_relative_to(target):
        parser.error("Vzorek musí být mimo repozitář.")
    if not target.is_dir() or any(target.iterdir()):
        parser.error("Složka vzorku musí existovat a být opravdu prázdná.")
    if pw_file.is_relative_to(ROOT) or not pw_file.is_file():
        parser.error("Použij samostatný soubor s fiktivním heslem mimo repozitář.")
    with pw_file.open(encoding="utf-8") as file:
        password = file.readline().strip()
    if len(password) < 8:
        parser.error("Testovací heslo musí mít aspoň 8 znaků.")

    env = {"NAKUPY_DATA": str(target), "FOUNDRY_ENV_FILE": os.devnull, "NAKUPY_DAILY_USD": "0"}
    subprocess.run([sys.executable, str(ROOT / "app.py"), "--migrate"], env=env, check=True)
    hash_pw = runpy.run_path(str(ROOT / "app.py"))["hash_pw"]
    # Pevná sůl pouze pro reprodukovatelný vzorek, nikdy pro skutečný účet.
    hashed = hash_pw(password, b"nakupy-fixture01")

    today = date.today()

    def day(offset):
        return (today + timedelta(days=offset)).isoformat()

    def timestamp(offset):
        return day(offset) + " 12:00:00"

    merchant = "Fiktivní obchod U Papírového Měsíce a Kartonových Hvězd"
    with closing(sqlite3.connect(target / "nakupy.db")) as db, db:
        db.execute("pragma foreign_keys=on")
        db.executemany("insert into users(id, name, created) values(?,?,?)",
                       [(i, name, timestamp(-30)) for i, name in enumerate(NAMES, 1)])
        db.executemany("update users set email=?, pw=?, is_admin=1 where id=?",
                       [(email, hashed, uid) for uid, email in enumerate((EMAIL, SECOND_EMAIL), 1)])
        db.execute("update users set active=0 where id=5")
        db.execute("insert into categories(id, name) values(101, ?)",
                   ("Modelářství, papírové stavebnice a sběratelské doplňky",))
        electronics = db.execute("select id from categories where name='Elektronika'").fetchone()[0]
        toiletries = db.execute("select id from categories where name='Drogerie a kosmetika'").fetchone()[0]

        # id, osoba, typ souboru, stav, měna, číslo (1 a 2 tvoří PDF/foto duplicitu), součet
        invoices = [
            (1, 1, "pdf", "ok", "CZK", "VZ-001", 124990),
            (2, 2, "png", "ok", "CZK", "VZ-001", 124990),
            (3, 3, "pdf", "ok", "EUR", "VZ-003", 419.80),
            (4, 4, "png", "error", "CZK", None, None),
            (5, 5, "pdf", "pending", "CZK", None, None),
            (6, 4, "png", "ok", "CZK", "VZ-006", 1125000.26),
            (7, 5, "pdf", "ok", "CZK", "VZ-007", 0),
            (8, 3, "pdf", "ok", "CZK", "VZ-008", 2690),
        ]
        if args.bez_fronty:
            invoices = [row for row in invoices if row[0] != 5]
        for iid, uid, ext, state, currency, number, total in invoices:
            asset = ROOT / "test" / ("faktura.pdf" if ext == "pdf" else "uctenka.png")
            file = f"vzorek-{iid}.{ext}"
            shutil.copyfile(asset, target / "faktury" / file)
            mime = "application/pdf" if ext == "pdf" else "image/png"
            # Vzorkové doklady sdílejí totéž PDF; žádný nesmí blokovat jeho zkušební upload.
            digest = hashlib.sha256(asset.read_bytes() + (f"vzorek-{iid}".encode() if ext == "pdf" else b"")).hexdigest()
            db.execute("""insert into invoices
                (id,user_id,file,orig_name,mime,uploaded,state,error,merchant,number,
                 purchase_date,currency,total_vat,total_novat,model,usd,attempts,sha256)
                values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                       (iid, uid, file, file, mime, timestamp(-iid), state,
                        "LLM: Foundry není nastaveno." if iid == 4 else None,
                        merchant if state == "ok" else None, number,
                        day(-710 if iid == 1 else -30 - iid), currency,
                        total, round(total / 1.21, 2) if total is not None else None,
                        "gpt-6.2-sol" if state == "ok" else None, 0.07 if state == "ok" else None,
                        int(state != "pending"), digest))

        # id, doklad, osoba, název, cena, konec záruky (dny od dneška), kategorie
        items = [
            (1, 1, 1, "Zkušební světelný projektor", 124990, 20, electronics),
            (2, 1, 1, "Papírový ovladač", 0, -11, electronics),
            (3, 1, 1, "Kartonový přijímač", 0, 699, electronics),
            (4, 1, 1, "Pěnový reproduktor", 0, 699, electronics),
            (5, 1, 1, "Dřevěný vysílač", 0, 699, electronics),
            (6, 1, 1, "Skládací světlo", 0, 699, electronics),
            (7, 3, 3, "Zkušební sada v eurech", 219.90, None, 101),
            (8, 6, 4, "NezalomitelnyTestovaciNazevPapirKuKartonu" * 3, 1125000.26, 699, 101),
            (9, 7, 5, "Zkušební model pro opravu", 0, 699, electronics),
            (10, 2, 2, "Duplicitní projektor", None, None, electronics),
            (11, 3, 3, "Papírové pleny pro figurky", 199.90, None, toiletries),
            (12, 8, 3, "Papírové pleny pro figurky, velké balení po sto kusech", 1200, None, toiletries),
            (13, 8, 3, "Zkušební chytrá zásuvka", 290, 699, electronics),
            (14, 8, 3, "NezalomitelnyTestovaciNazevPapirKuKartonu" * 2, 1200, None, toiletries),
        ]
        shutil.copyfile(ROOT / "test" / "uctenka.png", target / "img" / "vzorek.png")
        for iid, inv, uid, name, price, ends, category in items:
            db.execute("""insert into items(id,invoice_id,user_id,name,category_id,quantity,price_vat,
                price_novat,vat_rate,warranty_months,warranty_end,image,created)
                values(?,?,?,?,?,1,?,?,21,?,?,?,?)""",
                       (iid, inv, uid, name, category, price, round(price / 1.21, 2) if price is not None else None,
                        24 if ends is not None else None, day(ends) if ends is not None else None,
                        "vzorek.png" if iid == 1 else None, timestamp(-inv)))
        db.execute("update invoices set vybrat=1 where id=8")  # čeká na výběr
        db.execute("update items set zarazeno=0 where id in (11,12,14)")  # vynechané / nepředvybrané
        db.executemany("insert into events(id,item_id,user_id,date,kind,note,created) values(?,?,1,?,?,?,?)",
                       [(eid, item, day(offset), kind, "Fiktivní záznam", timestamp(offset))
                        for eid, (item, offset, kind) in enumerate(
                            [(3, -3, "reklamace"), (4, -2, "rozbite"), (5, -1, "prodane"),
                             (6, 0, "vyrazene"), (9, -6, "reklamace"), (9, -5, "vyrizeno"),
                             (9, -4, "rozbite"), (9, -3, "opravene")], 1)])
    print(f"Vzorek připraven: {target} ({len(invoices)} dokladů, 14 věcí, 5 osob, 8 událostí)")


if __name__ == "__main__":
    main()
