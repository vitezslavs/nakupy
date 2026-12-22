#!/usr/bin/env python3
"""Nákupy – rodinná evidence koupených věcí z nahraných faktur a účtenek.

  python3 app.py                         web na :8098 (NAKUPY_PORT)
  python3 app.py --admin EMAIL            obnoví heslo aktivního správce a odhlásí jeho relace
  python3 app.py --selftest
  python3 app.py --migrate                 připraví schéma bez spuštění webu
Přístup (v1.2): věci a doklady jsou společné a bez přihlášení (jen LAN + VPN); při nahrání se vybere osoba.
Přihlašuje se jen správce: Správa (osoby, kategorie, provoz) a mazání.
Data: $NAKUPY_DATA (výchozí ./data): nakupy.db, faktury/, img/, app.log.
Čtení dokladů (Azure AI Foundry nebo OpenAI): prostředí → $NAKUPY_DATA/foundry.env → volitelný $FOUNDRY_ENV_FILE.
"""
import base64
import contextlib
import datetime as dt
import getpass
import gzip
import hashlib
import hmac
import html
import http.client
import http.cookies
import json
import logging
import logging.handlers
import math
import os
import re
import secrets
import shutil
import socket
import sqlite3
import ssl
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from collections import deque
from email.parser import BytesParser
from email.policy import default as email_policy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

VERSION = "1.6.0"
HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("NAKUPY_DATA", os.path.join(HERE, "data"))
CODE = Path(os.environ["NAKUPY_CODE"]).absolute() if os.environ.get("NAKUPY_CODE") else None
GITHUB_API = "https://api.github.com"
OPENAI_BASE = "https://api.openai.com/v1"
UPDATE_API = os.environ.get("NAKUPY_UPDATE_API", GITHUB_API)
UPDATE_REPO = "/repos/vitezslavs/nakupy/releases/latest"
UPDATE_LOCK = threading.Lock()
UPDATE_RUNNING = threading.Event()
UPDATE_PAGE_SENT = threading.Event()
UPDATE_MAX = 50_000_000
UPDATE_UNPACK_MAX = 100_000_000
UPDATE_MEMBERS_MAX = 10_000
UPDATE_UNVERIFIED = ".nakupy-neovereno"
PORT = int(os.environ.get("NAKUPY_PORT", "8098"))
ENV_FILE = os.environ.get("FOUNDRY_ENV_FILE", "")
MODEL = "gpt-6.2-sol"
# Model přidává vlastník po měření; sem patří schválené nasazení i jeho cena.
# USD / 1M: vstup, z cache, zápis do cache, výstup.
PRICE = {
    # Azure Retail Prices API, swedencentral GlobalStandard, krátký kontext (story 0014, 2026-12-03).
    "foundry": {"gpt-6.2-sol": (2.0, 0.10, 2.5, 10.0)},
    # developers.openai.com/api/docs/pricing (story 0014, ověřeno 2026-12-03).
    "openai": {"gpt-6.2-sol": (2.0, 0.10, 2.5, 10.0)},
}
SEARCH_USD = {  # Za num_requests, ne za počet web_search_call.
    "foundry": 0.007,  # Azure Retail Prices, Microsoft Web IQ Web Transactions, vyúčtování 2026-11-29.
    "openai": 0.010,  # developers.openai.com/api/docs/pricing, ověřeno 2026-12-03.
}
MAX_ATTEMPTS = 3
UA = f"Nakupy/{VERSION} (soukroma rodinna evidence nakupu)"  # poctivě, žádné vydávání se za prohlížeč
MAX_FILE = 20_000_000
SESSION_DAYS = 1        # bez „zůstat přihlášen“: cookie do zavření prohlížeče, na serveru max 1 den
REMEMBER_DAYS = 365     # trvalé přihlášení
CATEGORIES = ["Elektronika", "Domácí spotřebiče", "Oblečení a obuv", "Nábytek a bydlení", "Nářadí a dílna",
              "Sport a outdoor", "Hračky a děti", "Zahrada", "Auto-moto", "Knihy a média",
              "Drogerie a kosmetika", "Potraviny", "Ostatní"]
CONSUMABLES = ("Drogerie a kosmetika", "Potraviny")  # ve výběru věcí z dokladu nejsou předem zaškrtnuté
SNIFF = [(b"%PDF", "application/pdf", "pdf"), (b"\xff\xd8\xff", "image/jpeg", "jpg"),
         (b"\x89PNG", "image/png", "png"), (b"RIFF", "image/webp", "webp")]
CAT_ICON = {"Elektronika": "💻", "Domácí spotřebiče": "🧺", "Oblečení a obuv": "👕", "Nábytek a bydlení": "🛋️",
            "Nářadí a dílna": "🔧", "Sport a outdoor": "⚽", "Hračky a děti": "🧸", "Zahrada": "🌱",
            "Auto-moto": "🚗", "Knihy a média": "📚", "Drogerie a kosmetika": "🧴", "Potraviny": "🥫"}
SEARCHING = set()  # id věcí, ke kterým právě běží dohledání fotky
SEARCHING_LOCK = threading.Lock()

log = logging.getLogger("nakupy")
REQUEST = threading.local()
LOG_FORMAT = "%(asctime)s %(levelname)s [%(rid)s] %(message)s"


def request_id(record):
    record.rid = getattr(REQUEST, "rid", "-")
    return True


def db_path():
    return os.path.join(DATA, "nakupy.db")


def now():
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def parse_version(v):
    if not isinstance(v, str) or len(v) > 40 or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", v):
        raise ValueError("verze musí být ve tvaru X.Y.Z")
    return tuple(int(x) for x in v.split("."))


STARTED = dt.datetime.now().astimezone().isoformat(timespec="seconds")

# ---------- DB ----------

def db(existing=False):
    path = db_path()
    if existing:
        path = Path(path).absolute().as_uri() + "?mode=rw"
    c = sqlite3.connect(path, uri=existing, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("pragma foreign_keys=on")
    return c


USERS = """(id integer primary key, email text unique, name text not null, pw text,
    is_admin integer not null default 0, active integer not null default 1, created text)"""  # e-mail + heslo jen správce
LAST_EVENT = "(select e.kind from events e where e.item_id=i.id order by e.date desc, e.id desc limit 1)"
IN_INVENTORY = f"coalesce({LAST_EVENT}, '') not in ('prodane','vyrazene')"
SELECTED = "v.vybrat=0 and i.zarazeno=1"  # výběr z dokladu je potvrzený a věc do šuplíku patří
SELECTION_GENERATION = """(select v.file || ':' || coalesce(max(created), '') || ':' || count(*)
    from items where invoice_id=v.id)"""
EVENTS = {"reklamace": "Reklamuji", "vyrizeno": "Reklamace vyřízena", "rozbite": "Rozbilo se",
          "prodane": "Prodáno", "vyrazene": "Vyřazeno", "opravene": "Opraveno"}
EVENT_STAMPS = {"reklamace": ("r-ceka", "V REKLAMACI"), "rozbite": ("r-chyba", "ROZBITÉ"),
                "prodane": ("z-po", "PRODÁNO"), "vyrazene": ("z-po", "VYŘAZENO")}


# Jen přidávat: sloupec s defaultem, tabulku nebo index. Nikdy drop, rename ani změna významu.
MIGRATIONS = [(1, "počet pokusů čtení dokladu", "alter table invoices add column attempts integer not null default 0"),
              (2, "doklad čeká na výběr věcí", "alter table invoices add column vybrat integer not null default 0"),
              (3, "věc patří do šuplíku", "alter table items add column zarazeno integer not null default 1")]


def init():
    for sub in ("faktury", "img"):
        os.makedirs(os.path.join(DATA, sub), exist_ok=True)
    with db() as c:
        if c.execute("pragma user_version").fetchone()[0] > MIGRATIONS[-1][0]:
            return migrate()  # novější DB nemění ani historický základ
        c.executescript(f"""
        pragma journal_mode=wal;
        create table if not exists users{USERS};
        create table if not exists sessions(token text primary key,
            user_id integer not null references users(id) on delete cascade, expires text not null);
        create table if not exists categories(id integer primary key, name text unique not null);
        create table if not exists invoices(id integer primary key, user_id integer not null references users(id),
            file text not null, orig_name text, mime text not null, uploaded text not null,
            state text not null default 'pending', error text, share_new integer not null default 0,
            merchant text, merchant_ico text, number text, purchase_date text, currency text,
            total_vat real, total_novat real, model text, usd real);
        create table if not exists items(id integer primary key,
            invoice_id integer not null references invoices(id) on delete cascade,
            user_id integer not null references users(id), shared integer not null default 0,
            name text not null, manufacturer text, model text, category_id integer references categories(id),
            quantity real, price_vat real, price_novat real, vat_rate real, warranty_months integer,
            warranty_end text, description text, specs text, product_url text, image text, note text,
            created text not null);
        create index if not exists items_user on items(user_id);
        create index if not exists items_invoice on items(invoice_id);
        create table if not exists events(id integer primary key,
            item_id integer not null references items(id) on delete cascade,
            user_id integer not null references users(id),
            date text not null,
            kind text not null check(kind in ('reklamace','vyrizeno','rozbite','prodane','vyrazene','opravene')),
            note text, created text not null);
        create index if not exists events_item on events(item_id, date, id);
        """)
        if not c.execute("select 1 from categories").fetchone():
            c.executemany("insert into categories(name) values(?)", [(n,) for n in CATEGORIES])
        if "sha256" not in [r[1] for r in c.execute("pragma table_info(invoices)")]:
            c.execute("alter table invoices add column sha256 text")  # 2026-11-29: stejný soubor podruhé
        for iid, f in c.execute("select id, file from invoices where sha256 is null").fetchall():
            p = os.path.join(DATA, "faktury", f)
            if os.path.isfile(p):
                c.execute("update invoices set sha256=? where id=?", (hashlib.sha256(open(p, "rb").read()).hexdigest(), iid))
    migrate_users()
    migrate()


def migrate_users():
    """v1.2 (2026-11-29): osoby bez přihlášení. E-mail a heslo smí chybět (mají je jen správci), ostatním se smažou
    i s přihlášeními. SQLite neumí zrušit NOT NULL → přestavba tabulky (postup z sqlite.org/lang_altertable.html)."""
    c = sqlite3.connect(db_path(), isolation_level=None)
    try:
        if not [r for r in c.execute("pragma table_info(users)") if r[1] == "email" and r[3]]:
            return  # už nové schéma
        c.execute("pragma foreign_keys=off")
        c.executescript(f"""begin;
            create table users_new{USERS};
            insert into users_new select id, email, name, pw, is_admin, active, created from users;
            drop table users;
            alter table users_new rename to users;
            update users set email=null, pw=null where is_admin=0;
            delete from sessions where user_id not in (select id from users where is_admin=1);
            commit;""")
        bad = c.execute("pragma foreign_key_check").fetchall()
        if bad:
            raise RuntimeError(f"migrace users: porušené cizí klíče {bad[:5]}")
        n = c.execute("select count(*) from users").fetchone()[0]
        log.warning("migrace users: e-mail a heslo jen pro správce, %s", pl(n, "osoba", "osoby", "osob"))
    finally:
        c.close()  # při chybě uprostřed se neuzavřená transakce zahodí

def migration_backup(c, version):
    folder = Path(DATA, "zalohy")
    folder.mkdir(mode=0o700, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    path = folder / f"nakupy-pred-schema{version}-{stamp}.db"
    # Existující ověřenou zálohu nepřepsat ani při novém pokusu v téže sekundě.
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    try:
        with contextlib.closing(sqlite3.connect(path)) as copy:
            c.backup(copy)
            result = [r[0] for r in copy.execute("pragma integrity_check")]
        log.info("záloha migrace: %s, %d B, integrity_check: %s", path, path.stat().st_size, result)
        if result != ["ok"]:
            raise RuntimeError(f"záloha neprošla kontrolou integrity: {path}")
    except Exception:
        path.unlink()
        raise
    backups = [(m[1], p) for p in folder.iterdir()
               if p.is_file() and (m := re.fullmatch(r"nakupy-pred-schema[0-9]+-([0-9]{8}-[0-9]{6})\.db", p.name))]
    for _, old in sorted(backups, reverse=True)[5:]:
        old.unlink()


def migrate():
    with contextlib.closing(db()) as c:
        version = c.execute("pragma user_version").fetchone()[0]
        known = MIGRATIONS[-1][0]
        if version > known:
            log.warning("migrace: schéma %d je novější než známé %d, ponechávám beze změny", version, known)
            return
        pending = [m for m in MIGRATIONS if m[0] > version]
        if not pending:
            return
        start = time.monotonic()
        log.info("migrace: start schéma %d → %d", version, known)
        number, description, _ = pending[0]
        step = "záloha"
        try:
            if c.execute("select exists(select 1 from users) or exists(select 1 from invoices)").fetchone()[0]:
                migration_backup(c, version)
            step = "transakce"
            c.execute("begin immediate")
            for number, description, sql in pending:
                log.info("migrace %d: %s", number, description)
                c.execute(sql)
                c.execute(f"pragma user_version={number}")
            c.commit()
        except Exception as exc:
            c.rollback()
            log.error("migrace %d (%s), krok %s: rollback po %.3f s, %s: %s",
                      number, description, step, time.monotonic() - start, type(exc).__name__, exc)
            raise
        log.info("migrace: schéma %d, hotovo za %.3f s", known, time.monotonic() - start)

# ---------- aktualizace ----------

def update_step(version, step, result, detail="", level=logging.INFO):
    log.log(level, "aktualizace %s → %s: krok %s, %s%s", VERSION, version, step, result,
            f" ({detail})" if detail else "")


def update_status(previous, version, result, step, reason=""):
    record = dict(time=now(), previous=previous or "–", version=version, result=result, step=step, reason=reason)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=CODE, delete=False) as f:
        path = Path(f.name)
        try:
            json.dump(record, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
            os.replace(path, CODE / "aktualizace.json")
        finally:
            path.unlink(missing_ok=True)


def read_update_status():
    try:
        with (CODE / "aktualizace.json").open(encoding="utf-8") as f:
            data = json.loads(f.read(8192))
        if isinstance(data, dict):
            return data
    except FileNotFoundError:
        pass
    except (ValueError, OSError, RecursionError) as exc:
        log.warning("aktualizace: stav nelze přečíst (%s)", type(exc).__name__)
    return {}


def release_version(path):
    app = path / "app.py"
    if not app.is_file() or app.is_symlink() or app.stat().st_size > 5_000_000:
        raise RuntimeError("chybí platný app.py")
    matches = re.findall(r'^VERSION = "([0-9.]+)"[ \t]*$', app.read_text(encoding="utf-8"), re.MULTILINE)
    if len(matches) != 1:
        raise RuntimeError("chybí jednoznačná VERSION v app.py")
    parse_version(matches[0])
    return matches[0]


def installed_releases(unverified=False):
    releases = CODE / "releases"
    if not releases.is_dir():
        return []
    return sorted((p.name for p in releases.iterdir()
                   if re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", p.name)
                   and len(p.name) <= 40 and p.is_dir() and not p.is_symlink()
                   and (p / UPDATE_UNVERIFIED).exists() == unverified),
                  key=parse_version, reverse=True)


def active_release():
    current = CODE / "current"
    if not current.is_symlink() and not current.exists():
        return None
    target = Path(os.readlink(current))
    if target != Path("releases", target.name) or target.name not in installed_releases():
        raise RuntimeError("neplatný odkaz current")
    if release_version(CODE / target) != target.name:
        raise RuntimeError("verze current neodpovídá adresáři")
    return target.name


def update_switch(version):
    tmp = CODE / "current.tmp"
    tmp.unlink(missing_ok=True)
    try:
        tmp.symlink_to(Path("releases", version))
        os.replace(tmp, CODE / "current")
    finally:
        tmp.unlink(missing_ok=True)
    update_step(version, "přepnutí", "ok")


def unpack_release(src, target, version):
    # Omez i dekomprimovaný tar (včetně PAX metadat), ne pouze velikosti souborů z hlaviček.
    prefix = f"nakupy-{version}"
    count = files = 0
    target.mkdir()
    with tempfile.TemporaryFile(dir=target.parent) as raw, gzip.open(src, "rb") as packed:
        size = 0
        while chunk := packed.read(65536):
            size += len(chunk)
            if size > UPDATE_UNPACK_MAX:
                raise RuntimeError("rozbalený archiv překročil limit")
            raw.write(chunk)
        raw.seek(0)
        with tarfile.open(fileobj=raw, mode="r:") as archive:
            for entry in archive:
                count += 1
                name = entry.name.split("/")
                if count > UPDATE_MEMBERS_MAX or name[0] != prefix or any(x in ("", ".", "..") for x in name) \
                        or "\\" in entry.name or not (entry.isdir() or entry.isreg()) or entry.sparse is not None \
                        or (len(name) == 1 and not entry.isdir()):
                    raise RuntimeError("neplatná položka archivu")
                if len(name) > 1:
                    archive.extract(entry.replace(name="/".join(name[1:])), target, filter="data")
                    files += entry.isreg()
    update_step(version, "rozbalení", "ok", f"{files} souborů, {count} položek")


def run_candidate(app, version, option):
    # Nespouští web ani proces obnovy dokladů. Výstup nejde přímo do sdíleného logu.
    env = {"NAKUPY_DATA": os.path.abspath(DATA), "FOUNDRY_ENV_FILE": os.devnull, "NAKUPY_UPDATE_CHILD": "1"}
    with tempfile.TemporaryFile() as stderr:
        try:
            run = subprocess.run([sys.executable, str(app), "--" + option], env=env, timeout=300,
                                 stdout=subprocess.DEVNULL, stderr=stderr)
        except subprocess.TimeoutExpired:
            update_step(version, option, "timeout", "bez EXIT po 300 s", logging.WARNING)
            raise
        finally:
            stderr.seek(max(0, stderr.tell() - 32768))
            for line in stderr.read().decode("utf-8", errors="replace").splitlines()[-20:]:
                # Volný text potomka může obsahovat osobní údaje nebo URL. Z diagnostiky
                # propouštěj jen známé zprávy bez libovolných parametrů.
                message = line.split(" [-] ", 1)[-1]
                if backup := re.fullmatch(r"záloha migrace: .*/(nakupy-pred-schema[0-9]+-[0-9]{8}-[0-9]{6}\.db), "
                                          r"([0-9]+) B, integrity_check: \['ok'\]", message):
                    message = f"záloha migrace: {backup[1]}, {backup[2]} B, integrity_check: ok"
                safe = backup or re.fullmatch(r"migrace: (?:start )?schéma [0-9]+(?: → [0-9]+|, hotovo za [0-9.]+ s"
                                    r"| je novější než známé [0-9]+, ponechávám beze změny)"
                                    r"|(?:AssertionError|RuntimeError|sqlite3\.OperationalError):?", message)
                update_step(version, option, "stderr", message if safe else "[skrytý detail]")
    update_step(version, option, "ok" if run.returncode == 0 else "selhalo", f"EXIT {run.returncode}",
                logging.INFO if run.returncode == 0 else logging.WARNING)
    if run.returncode:
        raise RuntimeError(f"{option} skončil s EXIT {run.returncode}")


def update_failure(exc, previous, version, step):
    # RuntimeError instances created by the updater contain only controlled text.
    reason = str(exc) if type(exc) is RuntimeError else {
        subprocess.TimeoutExpired: "kandidát překročil limit 300 s",
        TimeoutError: "vypršel časový limit",
        tarfile.ReadError: "archiv nelze přečíst",
        gzip.BadGzipFile: "neplatný gzip",
        json.JSONDecodeError: "neplatná odpověď o vydání",
    }.get(type(exc), "krok se nezdařil")
    update_step(version, step, "selhalo", f"{type(exc).__name__}: {reason}", logging.WARNING)
    try:
        update_status(previous, version, "chyba", step, reason)
    except OSError as write_error:
        update_step(version, "zápis výsledku", "selhalo", type(write_error).__name__, logging.ERROR)


def activate(src, version):
    """Instalace z image nebo z ověřeného archivu; společná brána před přepnutím."""
    parse_version(version)
    src = Path(src)
    releases = CODE / "releases"
    target, stage, saved = (releases / (version + ext) for ext in ("", ".tmp", ".old"))
    previous, step, installed = None, "příprava", False
    try:
        previous = active_release()
        if previous is not None and parse_version(version) <= parse_version(previous):
            raise RuntimeError("kandidát není novější než current")
        releases.mkdir(parents=True, exist_ok=True)
        if (target / UPDATE_UNVERIFIED).exists() and not target.is_symlink():
            shutil.rmtree(target)  # předchozí proces skončil před ověřením kandidáta
        if saved.exists() and not target.exists():
            saved.rename(target)  # případ po přerušení před přesunem kandidáta
        shutil.rmtree(stage, ignore_errors=True)
        step = "kopie z image" if src.is_dir() else "rozbalení"
        update_step(version, step, "start")
        if src.is_dir():
            shutil.copytree(src, stage)
        else:
            unpack_release(src, stage, version)
        step = "ověření kandidáta"
        if release_version(stage) != version:
            raise RuntimeError("VERSION neodpovídá požadované verzi")
        (stage / UPDATE_UNVERIFIED).touch(exist_ok=False)
        if target.exists():
            if saved.exists():
                shutil.rmtree(saved)
            target.rename(saved)
        stage.rename(target)
        installed = True
        update_step(version, step, "ok")
        for step in ("selftest", "migrate"):
            update_step(version, step, "start")
            run_candidate(target / "app.py", version, step)
        step = "přepnutí"
        (target / UPDATE_UNVERIFIED).unlink()
        update_switch(version)
    except Exception as exc:
        update_failure(exc, previous, version, step)
        shutil.rmtree(stage, ignore_errors=True)
        if installed:
            shutil.rmtree(target, ignore_errors=True)
        if saved.exists() and not target.exists():
            try:
                saved.rename(target)
            except OSError as cleanup_error:
                update_step(version, "úklid", "selhalo", type(cleanup_error).__name__, logging.WARNING)
        return False
    try:
        if saved.exists():
            shutil.rmtree(saved)
        versions = installed_releases()
        retain = {version, *[v for v in versions if parse_version(v) < parse_version(version)][:2]}
        for old in versions + installed_releases(unverified=True):
            if old not in retain:
                shutil.rmtree(releases / old)
        update_step(version, "retence", "ok")
    except OSError as exc:
        update_step(version, "retence", "selhalo", type(exc).__name__, logging.WARNING)
    return True


def exec_current():
    os.execv(sys.executable, [sys.executable, str(CODE / "current" / "app.py")])


def boot_update():
    previous = active_release()
    if previous is None or parse_version(VERSION) > parse_version(previous):
        update_step(VERSION, "boot", "instalace z image", previous or "current chybí")
        if activate(HERE, VERSION):
            update_status(previous, VERSION, "ok", "boot")
        elif previous is None:
            return 1
        else:
            update_step(previous, "boot", "start předchozí verze", "instalace selhala", logging.WARNING)
    elif parse_version(VERSION) < parse_version(previous):
        update_step(previous, "boot", "ponechávám current", "image má nižší verzi", logging.WARNING)
    else:
        update_step(previous, "boot", "ponechávám current", "stejná verze")
    exec_current()


def check_update_url_text(url):
    if not isinstance(url, str) or not url.isascii() or not url or len(url) > 8192 \
            or any(ord(c) <= 32 or ord(c) == 127 for c in url) or "\\" in url or "#" in url:
        raise RuntimeError("neplatná URL aktualizace")


def update_url(url):
    check_update_url_text(url)
    try:
        u = urllib.parse.urlsplit(url)
        if u.scheme not in ("https", "http") \
                or not re.fullmatch(r"(?:[a-zA-Z0-9.-]+|\[[0-9a-fA-F:]+\])(?::[0-9]{1,5})?", u.netloc) \
                or u.port == 0:
            raise ValueError
        return u, (u.scheme, u.hostname, u.port or (443 if u.scheme == "https" else 80))
    except ValueError:
        raise RuntimeError("neplatný původ URL aktualizace") from None


def update_get(url, version, step, limit, timeout, dest, asset=None):
    api, origin = update_url(UPDATE_API)
    if api.path not in ("", "/") or api.query or "?" in UPDATE_API:
        raise RuntimeError("testovací API musí být jen původ (schéma, host a port)")
    deadline = time.monotonic() + timeout
    digest, size = hashlib.sha256(), 0
    for hop in range(5):
        u, actual = update_url(url)
        if not asset or UPDATE_API != GITHUB_API:
            allowed = actual == origin
        elif not hop:
            allowed = (actual == ("https", "github.com", 443) and "?" not in url
                       and u.path == f"/vitezslavs/nakupy/releases/download/v{version}/{asset}")
        else:
            allowed = (actual[0] == "https" and actual[2] == 443
                       and actual[1].endswith(".githubusercontent.com"))
        if not allowed:
            raise RuntimeError("cizí host, původ nebo cesta aktualizace")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        connect = http.client.HTTPSConnection if actual[0] == "https" else http.client.HTTPConnection
        with contextlib.closing(connect(actual[1], actual[2], timeout=remaining)) as conn:
            path = u.path or "/"
            conn.request("GET", path + ("?" + u.query if u.query else ""), headers={"User-Agent": UA})
            sock = conn.sock
            with conn.getresponse() as response:
                status = response.status
                update_step(version, step, "HTTP", str(status))
                if status in (301, 302, 303, 307, 308):
                    location = response.getheader("Location")
                    check_update_url_text(location)
                    url = urllib.parse.urljoin(url, location)
                    continue
                if status != 200:
                    raise RuntimeError(f"zdroj odpověděl HTTP {status}")
                length = response.getheader("Content-Length")
                if length is not None and (not re.fullmatch(r"[0-9]{1,12}", length) or int(length) > limit):
                    raise RuntimeError("odpověď překročila limit nebo má neplatnou délku")
                # Poslední read1 může zavřít odpověď i její socket.
                while not response.isclosed():
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError
                    if sock is not None:
                        sock.settimeout(remaining)
                    chunk = response.read1(min(65536, limit - size + 1))
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > limit:
                        raise RuntimeError("odpověď překročila limit")
                    dest.write(chunk)
                    digest.update(chunk)
                if response.length not in (0, None):
                    raise RuntimeError("neúplná odpověď zdroje")
                return size, digest.hexdigest()
    raise RuntimeError("příliš mnoho přesměrování")


def latest_release():
    import io

    with io.BytesIO() as data:
        update_get(UPDATE_API.rstrip("/") + UPDATE_REPO, VERSION, "kontrola", 2_000_000, 15, data)
        release = json.loads(data.getvalue())
    if not isinstance(release, dict):
        raise RuntimeError("neplatná odpověď o vydání")
    tag = release.get("tag_name")
    if release.get("draft") or release.get("prerelease") or not isinstance(tag, str) or not tag.startswith("v"):
        raise RuntimeError("zdroj nevrátil publikované vydání")
    version = tag[1:]
    parse_version(version)
    older = parse_version(version) < parse_version(VERSION)
    update_step(version, "kontrola", "nalezená verze", "nižší verze se nenabízí" if older else "",
                logging.WARNING if older else logging.INFO)
    return version, release


def download_release(version, release, target):
    asset = f"nakupy-{version}.tar.gz"
    assets = release.get("assets")
    matches = [a for a in assets if isinstance(a, dict) and a.get("name") == asset] if isinstance(assets, list) else []
    if len(matches) != 1:
        raise RuntimeError("nenalezena jednoznačná příloha vydání")
    expected = matches[0].get("digest")
    if not isinstance(expected, str) or not re.fullmatch(r"sha256:[0-9a-fA-F]{64}", expected):
        raise RuntimeError("chybí platný digest sha256")
    with target.open("xb") as f:
        size, digest = update_get(matches[0].get("browser_download_url"), version, "stažení",
                                  UPDATE_MAX, 120, f, asset)
    ok = hmac.compare_digest(digest, expected[7:].lower())
    update_step(version, "stažení", "ok" if ok else "odmítnuto", f"{size} B, shoda sha256: {'ano' if ok else 'ne'}",
                logging.INFO if ok else logging.WARNING)
    if not ok:
        raise RuntimeError("kontrolní součet sha256 nesouhlasí")


def update_worker(version, rollback):
    step = "návrat" if rollback else "kontrola"
    try:
        update_step(version, step, "start")
        if rollback:
            if version not in installed_releases() or release_version(CODE / "releases" / version) != version:
                raise RuntimeError("předchozí verze není dostupná")
            update_switch(version)
        else:
            found, release = latest_release()
            if found != version or parse_version(version) <= parse_version(VERSION):
                raise RuntimeError("nabídka se změnila; zkontroluj verzi znovu")
            step = "stažení"
            releases = CODE / "releases"
            releases.mkdir(parents=True, exist_ok=True)
            archive = releases / f".stazeno-{version}.tgz"
            archive.unlink(missing_ok=True)
            try:
                download_release(version, release, archive)
                if not activate(archive, version):
                    return
            finally:
                archive.unlink(missing_ok=True)
        step = "zápis výsledku"
        update_status(VERSION, version, "ok", "návrat" if rollback else "aktivace")
        step = "exec"
        # Dej přesměrovanému prohlížeči šanci dostat stránku s čekáním na novou verzi
        # ještě ze starého procesu (u návratu nemusí před execv nic trvat).
        UPDATE_PAGE_SENT.wait(timeout=3)
        update_step(version, step, "start")
        exec_current()
    except Exception as exc:
        update_failure(exc, VERSION, version, step)
    finally:
        UPDATE_RUNNING.clear()
        UPDATE_LOCK.release()

# ---------- osoby a správci (osoby zakládá správce; přihlašuje se jen správce, e-mailem) ----------

def hash_pw(pw, salt=None):
    salt = salt or secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1)
    return f"scrypt${salt.hex()}${h.hex()}"


def check_pw(pw, stored):
    try:
        _, salt, _ = stored.split("$")
        return hmac.compare_digest(hash_pw(pw, bytes.fromhex(salt)), stored)
    except ValueError:
        return False


def tok_hash(t):
    return hashlib.sha256(t.encode()).hexdigest()


def new_session(c, uid, days=SESSION_DAYS):
    t = secrets.token_urlsafe(32)
    exp = (dt.datetime.now() + dt.timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    c.execute("delete from sessions where expires<?", (now(),))
    c.execute("insert into sessions values(?,?,?)", (tok_hash(t), uid, exp))
    return t


def session_user(c, token):
    if not token:
        return None
    return c.execute("select u.* from sessions s join users u on u.id=s.user_id "
                     "where s.token=? and s.expires>? and u.active=1 and u.is_admin=1", (tok_hash(token), now())).fetchone()


def people(c):
    """Osoby do výběru „kdo doklad nahrává“ (skryté ne)."""
    return c.execute("select id, name from users where active=1 order by name").fetchall()


def person_name(c, name, oid=None):
    """Jméno osoby: povinné, max 60 znaků, v seznamu jen jednou (jinak by při nahrání nešly rozlišit)."""
    name = (name or "").strip()[:60]
    if not name:
        raise ValueError("jméno nesmí být prázdné")
    if c.execute("select 1 from users where name=? and id<>?", (name, oid or 0)).fetchone():
        raise ValueError(f"„{name}“ už v seznamu je, zvol jiné jméno")
    return name


EMAIL_IN_USE = "Tenhle e-mail už používá jiný správce."


def admin_email(email):
    email = email.strip().lower() if isinstance(email, str) else ""
    if "@" not in email or len(email) > 254 or any(ch.isspace() for ch in email):
        raise ValueError("Zadej celou e-mailovou adresu, třeba jana@example.cz.")
    return email


def admin_creds(email, pw):
    """(e-mail, hash hesla) pro správce, jinak ValueError."""
    email = admin_email(email)
    if len(pw or "") < 8:
        raise ValueError("heslo musí mít aspoň 8 znaků")
    return email, hash_pw(pw)


FAILS = {}  # neúspěšná přihlášení v paměti, klíč = skutečná IP klienta (client_ip)
PROXY = os.environ.get("NAKUPY_PROXY", "")  # X-Forwarded-For se bere jen od nakonfigurované proxy
HAS_ADMIN = "select 1 from users where is_admin=1 and pw is not null limit 1"


def client_ip(peer, xff):
    """Za důvěryhodnou proxy první adresa z X-Forwarded-For (Caddy cizí XFF přepisuje), jinak přímý peer."""
    return (xff or "").split(",")[0].strip() or peer if peer == PROXY else peer


def login_blocked(ip):
    FAILS[ip] = [t for t in FAILS.get(ip, []) if t > time.time() - 900]
    return len(FAILS[ip]) >= 10


def set_admin(email, name, pw, connection=None):
    with contextlib.nullcontext(connection) if connection is not None else db() as c:
        email, hashed = admin_creds(email, pw)
        return c.execute("insert into users(email, name, pw, is_admin, created) values(?,?,?,1,?) "
                         "on conflict(email) do update set pw=excluded.pw, is_admin=1, active=1, name=excluded.name "
                         "returning id", (email, name.strip(), hashed, now())).fetchone()[0]


def reset_admin(email):
    email = email.strip().lower()
    eligible = "active=1 and is_admin=1 and pw is not null"
    with contextlib.closing(db(existing=True)) as c:
        row = c.execute(f"select id from users where email=? and {eligible}", (email,)).fetchone()
        if row:
            uid = row["id"]
            try:
                pw = getpass.getpass("Nové heslo: ")
                repeated = getpass.getpass("Znovu: ")
            except (EOFError, KeyboardInterrupt):
                log.warning("obnova hesla: zadání hesla přerušeno")
                return 1
            if pw != repeated:
                log.warning("obnova hesla: neshoda hesel")
                return 1
            if len(pw) < 8:
                log.warning("obnova hesla: krátké heslo, minimum je 8 znaků")
                return 1
            hashed = hash_pw(pw)
            # Nečekat na heslo se zámkem; stav účtu znovu ověřit při zápisu.
            with c:
                updated = c.execute(f"update users set pw=? where id=? and email=? and {eligible}",
                                    (hashed, uid, email)).rowcount
                if updated:
                    count = c.execute("delete from sessions where user_id=?", (uid,)).rowcount
            if updated:
                log.info("obnova hesla: správce %s příkazem, odhlášeno %s relací", uid, count)
                print(f"Heslo správce {email} změněno, odhlášeno {count} relací.")
                return 0
        log.warning("obnova hesla: neznámý nebo neaktivní e-mail")
        emails = ", ".join(r[0] for r in c.execute(
            f"select email from users where {eligible} and email is not null order by email"))
        print(f"Aktivní správce s tímto e-mailem neexistuje. Aktivní správci: {emails or '—'}", file=sys.stderr)
        return 1

# ---------- duplicity: stejný soubor / stejný doklad v jiném formátu ----------

def known_file(c, digest):
    """Id dokladu se stejným obsahem souboru (nahráno podruhé, kýmkoli z rodiny), jinak None."""
    r = c.execute("select id from invoices where sha256=?", (digest,)).fetchone()
    return r and r[0]


def duplicate_of(c, v):
    """Starší přečtený doklad se stejným obchodem a číslem = stejný doklad v jiném formátu (PDF / fotka).
    Napříč celou rodinou: od v1.2 jsou všechny doklady společné."""
    if not v["number"]:
        return None
    r = c.execute("select id from invoices where id<? and state='ok' and number=? "
                  "and coalesce(merchant,'')=coalesce(?,'') order by id", (v["id"], v["number"], v["merchant"])).fetchone()
    return r and r[0]

# ---------- věci a doklady: společné pro celou rodinu, owner = kdo doklad nahrál ----------

def get_item(c, item_id):
    return c.execute(f"""select i.*, {LAST_EVENT} event_kind, c.name category, v.merchant, v.merchant_ico, v.number, v.purchase_date,
        v.currency, v.orig_name, u.name owner from items i join invoices v on v.id=i.invoice_id
        join users u on u.id=v.user_id left join categories c on c.id=i.category_id where i.id=?""", (item_id,)).fetchone()


def get_invoice(c, inv_id, selection=False):
    generation = f", {SELECTION_GENERATION} generation" if selection else ""
    return c.execute(f"select v.*, u.name owner{generation} "
                     "from invoices v join users u on u.id=v.user_id where v.id=?",
                     (inv_id,)).fetchone()

# ---------- datum a záruka ----------

def add_months(d, months):
    y, m = divmod(d.month - 1 + months, 12)
    y, m = d.year + y, m + 1
    last = (dt.date(y + m // 12, m % 12 + 1, 1) - dt.timedelta(days=1)).day
    return dt.date(y, m, min(d.day, last))


def warranty_end(purchase_date, months):
    try:
        return add_months(dt.date.fromisoformat(purchase_date), int(months)).isoformat()
    except (TypeError, ValueError):
        return None

# ---------- LLM (Azure Foundry, Responses API) ----------

def env_file(path):
    out = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.strip().split("=", 1)
                out[k] = v.strip().strip('"').strip("'")
    return out


def settings(warn=True):
    defaults = {"AZURE_FOUNDRY_ENDPOINT": "", "AZURE_FOUNDRY_KEY": "", "NAKUPY_MODEL": MODEL,
                "NAKUPY_FOUNDRY_OK": "", "NAKUPY_PROVIDER": "foundry", "NAKUPY_OPENAI_KEY": ""}
    models = {"NAKUPY_FOUNDRY_MODELS": "", "NAKUPY_OPENAI_MODELS": ""}
    values, sources = {}, {}
    for source, path in (("env", None), ("gui", os.path.join(DATA, "foundry.env")), ("dev", ENV_FILE)):
        if source == "dev" and len(values) == len(defaults):
            break
        if path == "":
            continue
        try:
            entries = os.environ if path is None else env_file(path)
        except FileNotFoundError:
            continue
        except (OSError, UnicodeError):
            if warn:
                log.warning("nastavení Foundry: zdroj %s nejde přečíst", source)
            continue
        if source == "gui":
            models = {k: entries.get(k, "") for k in models}
        for k in defaults.keys() - values.keys():
            if entries.get(k, "").strip():
                values[k], sources[k] = entries[k].strip(), source
    return defaults | values | models, sources


def redact_keys(text, config, replacement="••••"):
    keys = sorted(filter(None, (config.get("AZURE_FOUNDRY_KEY"), config.get("NAKUPY_OPENAI_KEY"))),
                  key=len, reverse=True)
    return re.sub("|".join(map(re.escape, keys)), lambda _: replacement, text) if keys else text


def foundry(method, path, body=None, *, config=None, verify=False):
    e = settings()[0] if config is None else config
    provider = e.get("NAKUPY_PROVIDER", "foundry")
    if provider == "openai":
        service, base = "OpenAI", OPENAI_BASE
        key = e.get("NAKUPY_OPENAI_KEY")
        if not key:
            raise RuntimeError("Čtení dokladů není nastaveno.")
        headers = {"Authorization": f"Bearer {key}"}
    elif provider == "foundry":
        service = "Foundry"
        base = e["AZURE_FOUNDRY_ENDPOINT"].split("/chat/completions")[0].rstrip("/")
        key = e["AZURE_FOUNDRY_KEY"]
        if not base or not key:
            raise RuntimeError("Foundry není nastaveno.")
        headers = {"api-key": key}
    else:
        raise RuntimeError("Neznámý poskytovatel čtení.")
    req = urllib.request.Request(base + path, method=method, data=json.dumps(body).encode() if body else None,
                                 headers=headers | {"Content-Type": "application/json"})
    redirect = urllib.request.HTTPRedirectHandler()
    redirect.redirect_request = lambda *a, **k: None  # neposílat klíč na jinou adresu
    opener = urllib.request.build_opener(redirect)
    attempts = 1 if verify else 5
    for attempt in range(attempts):
        try:
            with opener.open(req, timeout=30 if verify else 120) as r:
                if path.startswith("/deployments?") and r.status != 200:
                    raise RuntimeError(r.status, "-", "-")
                return json.load(r)
        except (urllib.error.URLError, ConnectionError, TimeoutError) as exc:
            code = getattr(exc, "code", None)
            if isinstance(exc, urllib.error.HTTPError):
                with exc:
                    details = ["-", "-"]
                    terminal = attempt == attempts - 1 or (code != 429 and (method == "POST" or code < 500))
                    quota = False
                    if terminal or code == 429:
                        try:
                            data = json.loads(exc.read(4096))
                            err = data.get("error") if isinstance(data, dict) else None
                            if isinstance(err, dict):
                                quota = code == 429 and err.get("type") == "insufficient_quota"
                                for i, k in enumerate(("code", "type")):
                                    v = err.get(k)
                                    if isinstance(v, str) and re.fullmatch(r"[a-zA-Z0-9_.-]{1,64}", v) \
                                            and redact_keys(v, e) == v:
                                        details[i] = v
                        except (ValueError, OSError, http.client.HTTPException):
                            pass
                    if terminal or quota:
                        if verify:
                            raise RuntimeError(code, *details) from None
                        raise RuntimeError(f"{service} HTTP {code}: {' / '.join(details)}") from None
            else:
                # opakujeme jen nenavázané spojení (TLS handshake), POST se tedy neodeslal
                not_sent = isinstance(exc, urllib.error.URLError) and isinstance(
                    exc.reason, (ssl.SSLError, ConnectionRefusedError, socket.gaierror))
                if attempt == attempts - 1 or (method == "POST" and not not_sent):
                    raise RuntimeError(f"{service} se nepodařilo kontaktovat.") from None
            time.sleep(20 * (attempt + 1))


def schema(categories):
    s, n, i = {"type": ["string", "null"]}, {"type": ["number", "null"]}, {"type": ["integer", "null"]}
    item = {"name": {"type": "string"}, "manufacturer": s, "model": s,
            "category": {"type": "string", "enum": categories}, "quantity": n, "price_vat": n,
            "price_novat": n, "vat_rate": n, "warranty_months": i, "description": s, "specs": s,
            "product_url": s, "image_url": s, "image_pages": {"type": "array", "items": {"type": "string"}}}
    inv = {"merchant": s, "merchant_ico": s, "number": s, "purchase_date": s, "currency": s,
           "total_vat": n, "total_novat": n,
           "items": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                                "required": list(item), "properties": item}}}
    return {"type": "object", "additionalProperties": False, "required": list(inv), "properties": inv}


PROMPT = """Jsi asistent rodinné evidence koupených věcí v České republice. V příloze je faktura nebo účtenka.
1) Z dokladu přesně opiš: merchant = obchodník (název firmy/obchodu), merchant_ico = IČO, number = číslo dokladu,
   purchase_date = datum nákupu (datum zdanitelného plnění, jinak vystavení) ve tvaru RRRR-MM-DD,
   currency = měna (CZK, EUR…), total_vat / total_novat = celková částka s DPH / bez DPH.
2) items = každé koupené zboží jako samostatná položka. Vynech řádky, které nejsou zboží
   (doprava, dobírka, platba, poplatky, zálohy, zaokrouhlení, recyklační poplatek zahrň do ceny zboží).
   Sleva vztažená k položce se odečte od její ceny. quantity = počet kusů,
   price_vat / price_novat = cena ZA CELÝ ŘÁDEK s DPH / bez DPH; když doklad cenu bez DPH neuvádí, dopočítej ji
   ze sazby DPH (vat_rate v %). warranty_months = záruka uvedená na dokladu, jinak 24 (spotřebitelský nákup).
   Částky a údaje z dokladu si nevymýšlej; co na dokladu není a nejde dopočítat, nech null.
3) category = nejvhodnější kategorie ze seznamu.
4) Pro trvanlivé zboží (ne potraviny, drogerie, spotřební materiál) dohledej na internetu:
   name = krátký český název vč. výrobce a modelu, manufacturer, model,
   description = 2–3 věty česky co to je, specs = hlavní technické parametry na jednom řádku (oddělené „ · “),
   product_url = stránka produktu (přednostně výrobce), image_url = přímý odkaz na obrázek produktu
   (jpg/png/webp, přednostně z webu výrobce nebo Wikimedia; velké eshopy stahování blokují),
   image_pages = 2–4 odkazy na stránky s detailem právě tohoto produktu, kde je jeho fotka
   (menší české eshopy, web výrobce; ne Alza, ne Heureka, ne stránky podpory).
   U potravin a drogerie nehledej, name opiš z dokladu srozumitelně a ostatní nech null.
Do textových polí nepiš citace, odkazy ani poznámky o hledání. Když doklad není faktura ani účtenka, vrať prázdné items."""

LLM_LOCK = threading.Lock()  # kontrola stropu, volání a zápis ceny musí proběhnout společně
DAILY_LIMIT_ENV = "NAKUPY_DAILY_USD"
DAILY_LIMIT_LOCK = threading.RLock()
DAILY_LIMIT_WARNED = False


def parse_daily_limit(value):
    try:
        limit = float(value.strip().replace(",", ".")) if isinstance(value, str) else None
    except ValueError:
        limit = None
    if limit is None:
        raise ValueError("není číslo")
    if not math.isfinite(limit):
        raise ValueError("není konečné číslo")
    if not 0 <= limit <= 100:
        raise ValueError("mimo rozsah")
    return limit or 0.0


def daily_limit_setting():
    if DAILY_LIMIT_ENV in os.environ:
        try:
            return parse_daily_limit(os.environ[DAILY_LIMIT_ENV]), "env"
        except ValueError:
            raise ValueError("NAKUPY_DAILY_USD musí být konečné číslo od 0 do 100") from None
    try:
        with open(os.path.join(DATA, "strop.txt"), encoding="ascii") as f:
            value = f.read(128)
        if len(value) == 128 or "," in value:
            raise ValueError
        return parse_daily_limit(value), "gui"
    except FileNotFoundError:
        return 5.0, "default"
    except (OSError, ValueError):
        global DAILY_LIMIT_WARNED
        with DAILY_LIMIT_LOCK:
            if not DAILY_LIMIT_WARNED:
                log.warning("denní strop: strop.txt je neplatný nebo nejde přečíst, placená volání jsou zastavená")
                DAILY_LIMIT_WARNED = True
        raise ValueError("Neplatný denní strop v strop.txt") from None


def daily_limit():
    return daily_limit_setting()[0]


def daily_spend(c):
    today = dt.date.today()
    return round(c.execute("select coalesce(sum(usd),0) from invoices where uploaded>=? and uploaded<?",
                           (today.isoformat(), (today + dt.timedelta(days=1)).isoformat())).fetchone()[0], 9)


def limit_hit(c, iid, attempts, step):
    spent, limit = daily_spend(c), daily_limit()
    if spent >= limit:
        log.warning("LLM %s: denní strop, doklad %s, pokus %s, součet $%.3f, limit $%g",
                    step, iid, attempts, spent, limit)
        return f"Dnešní limit čtení ({limit:g} USD) je vyčerpaný"
    return None


def call(content, searches, fmt, name, model, iid):
    """Volat pod LLM_LOCK po kontrole stropu; účtovat i známou cenu nepoužitelné odpovědi."""
    config = settings()[0]
    provider = config["NAKUPY_PROVIDER"]
    known_provider = provider in PRICE
    if not known_provider or model not in PRICE[provider]:
        label = redact_keys(model if known_provider else provider, config)
        label = " ".join(label.splitlines())[:200]
        if not known_provider:
            log.warning("LLM %s: neznámý poskytovatel čtení %s, volání se neposílá, doklad %s", name, label, iid)
            raise RuntimeError(f"Neznámý poskytovatel čtení {label}.")
        log.warning("LLM %s: model %s není schválený, volání se neposílá, doklad %s", name, label, iid)
        raise RuntimeError(f"Model {label} není schválený pro Nákupy.")
    body = {"model": model, "input": [{"role": "user", "content": content}], "background": True,
            "tools": [{"type": "web_search"}], "max_tool_calls": searches, "reasoning": {"effort": "low"},
            "text": {"format": {"type": "json_schema", "name": name, "strict": True, "schema": fmt}}}
    total = 0
    for attempt in range(2):
        r = foundry("POST", "/responses", body, config=config)
        deadline = time.time() + 1800
        while r.get("status") in ("queued", "in_progress"):
            if time.time() > deadline:
                raise RuntimeError(f"timeout {r['id']}")
            time.sleep(10)
            r = foundry("GET", f"/responses/{r['id']}", config=config)
        u, output = r.get("usage") or {}, r.get("output") or []
        input_tokens, output_tokens = u.get("input_tokens", 0), u.get("output_tokens", 0)
        details = u.get("input_tokens_details") or {}
        cached, write = details.get("cached_tokens", 0), details.get("cache_write_tokens", 0)
        p_in, p_c, p_write, p_out = PRICE[provider][model]
        web = (r.get("tool_usage") or {}).get("web_search") or {}
        n = web["num_requests"] if "num_requests" in web else sum(o.get("type") == "web_search_call" for o in output)
        usd = ((input_tokens - cached - write) * p_in + cached * p_c + write * p_write + output_tokens * p_out) / 1e6 \
            + SEARCH_USD[provider] * n
        with db() as c:
            c.execute("update invoices set usd=coalesce(usd,0)+? where id=?", (usd, iid))
        total += usd
        log.info("LLM %s %s/%s: %d vstupních (%d z cache, %d zápis) a %d výstupních tokenů, %d dotazů hledání, $%.9f",
                 name, provider, redact_keys(model, config), input_tokens, cached, write, output_tokens, n, usd)
        status = r.get("status")
        if status == "completed":
            break
        code = (r.get("error") or {}).get("code") if status == "failed" else None
        if attempt == 0 and code in ("rate_limit_exceeded", "service_unavailable_error", "server_error"):
            log.warning("LLM %s: přechodná chyba %s, doklad %s, zopakuji za 30 s", name, redact_keys(code, config), iid)
            time.sleep(30)
            with db() as c:
                if limit := limit_hit(c, iid, "opakování", name):
                    raise RuntimeError(limit)
            continue
        # Nepropagovat volný text z odpovědi služby do logu ani na doklad.
        status = status if status in ("failed", "incomplete", "cancelled") else "neznámý stav"
        detail = code if isinstance(code, str) and re.fullmatch(r"[a-zA-Z0-9_.-]{1,64}", code) else "-"
        if redact_keys(detail, config) != detail:
            detail = "-"
        raise RuntimeError(f"{status}: {detail}")
    text = "".join(c.get("text", "") for o in output if o.get("type") == "message"
                   for c in o.get("content", []) if c.get("type") == "output_text")
    return json.loads(text), total


def file_part(path, mime, name):
    b64 = base64.b64encode(open(path, "rb").read()).decode()
    if mime == "application/pdf":
        return {"type": "input_file", "filename": name or "doklad.pdf", "file_data": f"data:{mime};base64,{b64}"}
    return {"type": "input_image", "image_url": f"data:{mime};base64,{b64}"}


def clean(s):
    return re.sub(r"\s*\(\[[^\]]*\]\([^)]*\)\)", "", s).strip() if s else None  # web_search citace


def url_or_none(u):
    return u if u and urllib.parse.urlsplit(u).scheme in ("http", "https") and len(u) < 2000 else None


def process(iid):
    """Faktura → položky v DB + obrázky. Chyba se uloží k faktuře (lze zopakovat) a zaloguje."""
    step = "načtení"
    try:
        with LLM_LOCK:
            with db() as c:
                inv = c.execute("update invoices set attempts=attempts+1 where id=? and state='pending' returning *",
                                (iid,)).fetchone()
                if inv is None:  # odstraněný doklad nebo už zpracovaný v jiném vlákně
                    return
                attempts = inv["attempts"]
                if attempts > MAX_ATTEMPTS:
                    log.warning("LLM: doklad %s, pokus %d, maximum %d, denní součet $%.3f, limit $%g",
                                iid, attempts, MAX_ATTEMPTS, daily_spend(c), daily_limit())
                    error = "Doklad se nepodařilo přečíst ani na 3 pokusy. Zkus Přečíst znovu."
                elif limit := limit_hit(c, iid, attempts, "čtení"):
                    error = f"{limit}, zkus to zítra přes Přečíst znovu."
                else:
                    error = None
                if error:
                    c.execute("update invoices set state='error', error=? where id=?", (error, iid))
                    return
                cats = {r["name"]: r["id"] for r in c.execute("select * from categories order by id")}
            step = "LLM"
            content = [{"type": "input_text", "text": PROMPT + "\nKategorie: " + ", ".join(cats)},
                       file_part(os.path.join(DATA, "faktury", inv["file"]), inv["mime"], inv["orig_name"])]
            t0 = time.time()
            model = settings()[0]["NAKUPY_MODEL"]
            res, usd = call(content, 12, schema(list(cats)), "doklad", model, iid)
        log.info("faktura %s: LLM %.0f s, $%.3f, %d položek", iid, time.time() - t0, usd, len(res["items"]))
        if not res["items"]:
            raise ValueError("Na dokladu jsem nenašel žádné zboží (je to faktura nebo účtenka?)")
        step = "uložení"
        date = res["purchase_date"] if warranty_end(res["purchase_date"], 0) else None
        new, ask = [], len(res["items"]) > 1  # jedna věc se zařadí rovnou, u více vybírá člověk
        # Čas vytvoření beze změny do mikrosekund; další číslice odliší i identická čtení ve stejnou sekundu.
        created = f"{now()}.000000{secrets.randbits(128):039d}"
        with db() as c:
            c.execute("begin immediate")
            old = c.execute("select id, image from items where invoice_id=?", (iid,)).fetchall()
            c.execute("""update invoices set state='ok', error=null, merchant=?, merchant_ico=?, number=?,
                purchase_date=?, currency=?, total_vat=?, total_novat=?, model=?, vybrat=? where id=?""",
                      (res["merchant"], res["merchant_ico"], res["number"], date, (res["currency"] or "CZK")[:3],
                       res["total_vat"], res["total_novat"], model, int(ask), iid))
            for it in res["items"]:
                selected = not ask or it["category"] not in CONSUMABLES
                novat = it["price_novat"]
                if novat is None and it["price_vat"] is not None and it["vat_rate"] is not None:
                    novat = round(it["price_vat"] / (1 + it["vat_rate"] / 100), 2)
                months = it["warranty_months"] if it["warranty_months"] is not None else 24
                item_id = c.execute("""insert into items(invoice_id, user_id, name, manufacturer, model,
                    category_id, quantity, price_vat, price_novat, vat_rate, warranty_months, warranty_end,
                    description, specs, product_url, created, zarazeno) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (iid, inv["user_id"], it["name"][:300], it["manufacturer"], it["model"],
                     cats.get(it["category"], cats.get("Ostatní")), it["quantity"], it["price_vat"], novat,
                     it["vat_rate"], months, warranty_end(date, months), clean(it["description"]),
                     clean(it["specs"]), url_or_none(it["product_url"]), created, int(selected))).lastrowid
                if selected:  # fotky k nepředvybraným věcem až podle výběru
                    new.append((item_id, url_or_none(it["image_url"]),
                                [u for u in map(url_or_none, [it["product_url"]] + it["image_pages"]) if u][:5]))
            # Nové řádky vlož dřív, než smažeš původní: SQLite by jinak mohlo znovu přidělit jejich id.
            c.executemany("delete from items where id=?", [(i["id"],) for i in old])
        for i in old:
            if i["image"]:
                rm("img", i["image"])
        if ask:
            log.info("faktura %s: čeká na výběr, předvybráno %d z %d věcí", iid, len(new), len(res["items"]))
        step = "obrázky"
        missing = sum(not fill_image(item_id, [img], pages) for item_id, img, pages in new if claim_image(item_id))
        log.info("faktura %s: hotovo, %d položek, %d bez fotky po hledání", iid, len(res["items"]), missing)
        with db() as c:
            dup = duplicate_of(c, c.execute("select * from invoices where id=?", (iid,)).fetchone())
        if dup:
            log.warning("faktura %s: stejný obchod a číslo jako faktura %s (nahráno podruhé?)", iid, dup)
    except Exception as exc:
        config, _ = settings(warn=False)
        log.error("faktura %s: chyba v kroku %s\n%s", iid, step, redact_keys(traceback.format_exc().rstrip(), config))
        with db() as c:
            c.execute("update invoices set state='error', error=? where id=?", (redact_keys(f"{step}: {exc}", config)[:500], iid))

# ---------- obrázky (robots.txt, og:image jako záloha) ----------

ROBOTS = {}


def allowed(url):
    parsed = urllib.parse.urlsplit(url)
    root = f"{parsed.scheme}://{parsed.netloc}"
    if root not in ROBOTS:
        rp = urllib.robotparser.RobotFileParser(root + "/robots.txt")
        try:
            body, _ = fetch(rp.url, 500_000, check=False)
            rp.parse(body.decode("utf-8", "replace").splitlines())
        except urllib.error.HTTPError as exc:
            rp.disallow_all = exc.code in (401, 403)
            rp.allow_all = not rp.disallow_all
        except Exception as exc:
            log.info("robots.txt: host %s, čtení selhalo (%s)", parsed.hostname, type(exc).__name__)
            rp.disallow_all = True
        ROBOTS[root] = rp
    return ROBOTS[root].can_fetch(UA, url)


def fetch(url, limit=5_000_000, check=True):
    if check and not allowed(url):
        raise PermissionError("robots.txt nepovoluje")
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "cs"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read(limit), r.headers.get_content_type()


GENERIC_IMG = re.compile(r"logo|og-image|og_image|default|placeholder|share|banner|favicon", re.I)


def page_images(page, base):
    """Obrázek produktu ze stránky: schema.org Product.image, pak og:image / twitter:image; bez log a výchozích."""
    found = []
    for block in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', page, re.S | re.I):
        try:
            data = json.loads(block.strip())
        except ValueError:
            continue
        stack = [data]
        while stack:
            o = stack.pop()
            if isinstance(o, list):
                stack += o
            elif isinstance(o, dict):
                if "Product" in str(o.get("@type")):
                    img = o.get("image")
                    img = img[0] if isinstance(img, list) and img else img
                    img = img.get("url") if isinstance(img, dict) else img
                    if isinstance(img, str):
                        found.append(img)
                stack += [v for v in o.values() if isinstance(v, (dict, list))]
    for prop in ("og:image", "twitter:image"):
        found += re.findall(rf'<meta[^>]+(?:property|name)=["\']{prop}["\'][^>]+content=["\']([^"\']+)', page) \
            + re.findall(rf'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\']{prop}["\']', page)
    out = [urllib.parse.urljoin(base, html.unescape(u)) for u in found]
    return [u for u in dict.fromkeys(out) if not GENERIC_IMG.search(urllib.parse.urlsplit(u).path)]


def host(u):
    return urllib.parse.urlsplit(u).netloc.lower().removeprefix("www.")


def save_image(item_id, image_urls, page_urls, failed):
    """Stáhne první použitelnou fotku. Hostitele, kteří odmítli (403/429/robots), přeskočí a přidá do `failed`."""
    def get(u, limit):
        if host(u) in failed:
            raise PermissionError("hostitel už dřív odmítl")
        try:
            return fetch(u, limit)
        except PermissionError:
            failed.add(host(u))
            raise
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403, 429):
                failed.add(host(u))
            raise

    candidates = list(filter(None, image_urls))
    for page_url in dict.fromkeys(filter(None, page_urls)):
        if len(candidates) > 4:
            break
        try:
            candidates += page_images(get(page_url, 3_000_000)[0].decode("utf-8", "replace"), page_url)[:1]
        except Exception as exc:
            log.info("obrázek %s stránka %s: %s", item_id, page_url, exc)
    seen = set()
    for u in candidates:  # seznam může během průchodu růst (stránka místo obrázku → její fotka)
        if u in seen or len(seen) >= 12:
            continue
        seen.add(u)
        try:
            data, ctype = get(u, 5_000_000)
            if ctype == "text/html":  # LLM často vrátí stránku produktu místo souboru obrázku
                candidates += page_images(data.decode("utf-8", "replace"), u)[:1]
                continue
            ext = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif",
                   "image/avif": "avif"}.get(ctype)
            if ext and len(data) > 1000:
                name = f"{item_id}.{ext}"
                open(os.path.join(DATA, "img", name), "wb").write(data)
                log.info("obrázek %s: uložen z %s", item_id, u)
                return name
            log.info("obrázek %s %s: %s, %d B", item_id, u, ctype, len(data))
        except Exception as exc:
            log.info("obrázek %s %s: %s", item_id, u, exc)
    return None


IMG_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["candidates"], "properties": {
    "candidates": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                              "required": ["image_url", "page_url"],
                                              "properties": {"image_url": {"type": "string"},
                                                             "page_url": {"type": "string"}}}}}}


def search_image(item_id, failed):
    """Jedno cílené hledání fotky s vynecháním hostitelů, kteří odmítli."""
    with db() as c:
        i = c.execute("select name, manufacturer, model, invoice_id from items where id=?", (item_id,)).fetchone()
    if i is None:
        return None
    if not any((i[key] or "").strip() for key in ("manufacturer", "model")):
        log.info("obrázek %s: bez výrobce a modelu, hledání se přeskočí", item_id)
        return None
    iid = i["invoice_id"]
    what = " ".join(filter(None, (i["name"], i["manufacturer"], i["model"])))
    blocked = (", ".join(sorted(failed)) or "–") + ", alza.cz, heureka.cz, apple.com"
    prompt = f"""Najdi stránky, na kterých je fotka tohoto produktu: {what}
Vrať 4–6 kandidátů z RŮZNÝCH webů. page_url = stránka s detailem přesně tohoto produktu (eshop, distributor, recenze,
web výrobce mimo zakázané), image_url = přímý odkaz na fotku z té stránky jen tehdy, když ho ve výsledcích skutečně vidíš,
jinak prázdný řetězec. Fotku si ze stránky stáhneme sami. Raději vrať víc stránek než žádnou.
Tyto weby stahování blokují, nepoužívej je: {blocked}."""
    model = settings()[0]["NAKUPY_MODEL"]
    step = f"fotka věci {item_id}"
    with LLM_LOCK:
        with db() as c:
            inv = c.execute("select attempts from invoices where id=?", (iid,)).fetchone()
            if inv is None:
                return None
            attempts = inv["attempts"]
            if attempts > MAX_ATTEMPTS:
                log.warning("LLM %s: doklad %s, pokus %d, maximum %d, denní součet $%.3f, limit $%g",
                            step, iid, attempts, MAX_ATTEMPTS, daily_spend(c), daily_limit())
                return None
            if limit_hit(c, iid, attempts, step):
                return None
        res, usd = call([{"type": "input_text", "text": prompt}], 6, IMG_SCHEMA, "fotka", model, iid)
    cands = [(url_or_none(x["image_url"]), url_or_none(x["page_url"])) for x in res["candidates"]]
    log.info("obrázek %s: hledání %s $%.3f, %d kandidátů", item_id, model, usd, len(cands))
    return save_image(item_id, [a for a, _ in cands], [b for _, b in cands], failed)


def claim_image(item_id):
    with SEARCHING_LOCK:
        if item_id in SEARCHING:
            return False
        SEARCHING.add(item_id)
        return True


def fill_image(item_id, image_urls, page_urls):
    """Fotka k věci: 1) návrhy z hlavního zpracování, 2) cílené hledání. Výsledek (i neúspěch) se zaloguje."""
    failed = set()
    try:
        name = save_image(item_id, image_urls, page_urls, failed)
        if not name:
            try:
                name = search_image(item_id, failed)
            except Exception:
                log.exception("obrázek %s: druhé hledání selhalo", item_id)
        if name:
            with db() as c:
                old = c.execute("select image from items where id=?", (item_id,)).fetchone()
                if old and old[0] and old[0] != name:
                    rm("img", old[0])
                c.execute("update items set image=? where id=?", (name, item_id))
        else:
            log.warning("obrázek %s: fotka nenalezena (odmítli: %s)", item_id, ", ".join(sorted(failed)) or "–")
        return name
    finally:
        with SEARCHING_LOCK:
            SEARCHING.discard(item_id)


def rm(sub, name):
    try:
        os.remove(os.path.join(DATA, sub, name))
    except FileNotFoundError:
        log.warning("mazání: soubor %s/%s už neexistuje", sub, name)


def bg(fn, *args):
    rid = getattr(REQUEST, "rid", "-")

    def run():
        REQUEST.rid = rid
        try:
            fn(*args)
        finally:
            del REQUEST.rid

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    return worker

# ---------- HTML ----------

E = html.escape

STATIC = os.path.join(HERE, "docs", "design")  # design „Rodinný šuplík“, pravidla v docs/design/DESIGN.md
STATIC_V = str(int(os.path.getmtime(os.path.join(STATIC, "nakupy.css"))))  # ?v= proti zastaralému CSS v cache
CAT_COLOR = {"Elektronika": "#DCE6EE", "Domácí spotřebiče": "#DDEBE4", "Oblečení a obuv": "#F2DFE4",
             "Nábytek a bydlení": "#EEE1CC", "Nářadí a dílna": "#E6E1D6", "Sport a outdoor": "#D9EDE6",
             "Hračky a děti": "#FBE6C2", "Zahrada": "#E1EDCF", "Auto-moto": "#DFE2E8", "Knihy a média": "#E9E0F0",
             "Drogerie a kosmetika": "#F5E0D6", "Potraviny": "#F3E9C4"}
EMPTY_SVG = """<svg viewBox="0 0 140 90" aria-hidden="true"><rect x="10" y="30" width="120" height="54" rx="12" fill="#1C5A61"/>
<rect x="18" y="38" width="104" height="38" rx="7" fill="none" stroke="#FFFCF6" stroke-opacity=".25" stroke-width="2"/>
<rect x="52" y="50" width="36" height="10" rx="5" fill="#E0A526"/><path d="M40 30c6-14 20-22 30-22s24 8 30 22" fill="none"
stroke="#DCCFB8" stroke-width="3" stroke-dasharray="4 6" stroke-linecap="round"/></svg>"""
CUR = ' aria-current="page"'
CLIENT_ERROR_JS = """<script>
(() => {
    let remaining = 5;
    const path = value => {
        try {
            const url = new URL(value, location.href);
            return url.origin === location.origin ? url.pathname.slice(0, 200) : '';
        } catch { return ''; }
    };
    const report = (message, file, line) => {
        if (!navigator.sendBeacon || remaining <= 0) return;
        remaining--;
        navigator.sendBeacon('/chyba-klienta', JSON.stringify({
            message: typeof message === 'string' ? message.replace(/[\\u0000-\\u001f]/g, ' ').slice(0, 300) : 'Chyba JavaScriptu',
            page: path(location.href), file: file ? path(file) : '', line: line || 0
        }));
    };
    addEventListener('error', e => report(e.message, e.filename, e.lineno));
    addEventListener('unhandledrejection', e => report(e.reason?.message ?? e.reason));
    const focusSearch = () => { if (location.hash === '#hledat') document.getElementById('hledat')?.focus({preventScroll:true}); };
    addEventListener('DOMContentLoaded', focusSearch);
    addEventListener('hashchange', focusSearch);
    addEventListener('click', e => { if (e.target.closest?.('.spodni a[href="/#hledat"]')) focusSearch(); });
})();
</script>"""


def kat(name):
    return f' style="--kat:{CAT_COLOR[name]}"' if name in CAT_COLOR else ""


def page(title, body, admin=None, refresh=False, active="", bare=False, head_extra=""):
    """Stránka s lištami pro každého; `admin` = přihlášený správce (jinak None), `bare` = jen přihlášení."""
    reload = f"; url={E(refresh)}" if isinstance(refresh, str) else ""
    meta = f'<meta http-equiv="refresh" content="15{reload}">' if refresh else ""
    head = f"""<!doctype html><html lang="cs"><head><meta charset="utf-8">{meta}{head_extra}
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{E(title)} · Nákupy</title>
<link rel="icon" href="/static/favicon.svg"><link rel="stylesheet" href="/static/nakupy.css?v={STATIC_V}">{CLIENT_ERROR_JS}</head>"""
    if bare:
        return f'{head}<body class="bez-spodni"><main>{body}</main></body></html>'

    def a(href, label, key, cls=""):
        return f'<a href="{href}"{cls}{CUR if key and key == active else ""}>{label}</a>'
    ja = f'<a class="ja" href="/ucet"><i>{E(admin["name"][:1].upper())}</i><span>{E(admin["name"])}</span></a>' if admin else ""
    return f"""{head}<body><header class="horni"><div class="horni-in">
<a class="logo" href="/"><img src="/static/logo.svg" alt=""><span><b>Nákupy</b><small>rodinný šuplík</small></span></a>
<nav aria-label="Hlavní">{a("/", "Věci", "veci")}{a("/faktury", "Doklady", "doklady")}{a("/admin", "Správa", "sprava")}</nav>
{ja}</div></header>
<main>{body}</main>
<nav class="spodni" aria-label="Hlavní">{a("/", "<span>🏠</span>Věci", "veci")}{a("/faktury", "<span>🧾</span>Doklady", "doklady")}
{a("/#nahrat", "<span>+</span>Nahrát", "", ' class="plus"')}{a("/#hledat", "<span>🔎</span>Hledat", "")}
{a("/admin", "<span>⚙️</span>Správa", "sprava")}</nav></body></html>"""


def money(v, cur="CZK", *, decimals=None):
    if v is None:
        return "–"
    s = f"{v:,.{2 if decimals is None else decimals}f}".replace(",", "\u00a0").replace(".", ",")
    if decimals is None:
        s = s.removesuffix(",00")
    return f"{s}\u00a0{'Kč' if (cur or 'CZK') == 'CZK' else E(cur)}"


def cz_date(d):
    try:
        return dt.date.fromisoformat(d[:10]).strftime("%-d.\u00a0%-m.\u00a0%Y")
    except (TypeError, ValueError):
        return "–"


def cz_time(value):
    try:
        when = dt.datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return "–"
    return f"{cz_date(when.date().isoformat())} v {when:%-H:%M}"


def facts(rows):
    return '<dl class="fakta">' + "".join(f"<div><dt>{E(label)}</dt><dd>{value}</dd></div>" for label, value in rows) + "</dl>"


def status_word(ok, word):
    return f'<span class="{"r-ok" if ok else "r-chyba"}">{"✓" if ok else "✗"} {E(word)}</span>'


def reading_status(configured, verified):
    if not configured:
        return status_word(False, "nezapnuté")
    when = cz_time(verified)
    return status_word(True, "zapnuté" + (f", ověřeno {when}" if when != "–" else ", zatím neověřené"))


def plw(n, one, few, many):
    return one if n == 1 else few if 2 <= n <= 4 else many


def pl(n, one, few, many):
    return f"{n:,}".replace(",", "\u00a0") + "\u00a0" + plw(n, one, few, many)


def span_text(days):
    y, m = divmod(round(days / 30.44), 12)
    return " a ".join(([pl(y, "rok", "roky", "let")] if y else []) + ([pl(m, "měsíc", "měsíce", "měsíců")] if m else []))


def warranty(end, bought=None):
    """(třída stavu, lidský text, zbývající podíl 0–1). Hranice „končí“ = 60 dní (DESIGN.md §5)."""
    if not end:
        return "z-nevim", "Záruku jsem na dokladu nenašel", 0
    end_d = dt.date.fromisoformat(end)
    days = (end_d - dt.date.today()).days
    if days < 0:
        return "z-po", f"Záruka skončila {cz_date(end)}", 0
    try:
        total = (end_d - dt.date.fromisoformat(bought[:10])).days
    except (TypeError, ValueError):
        total = 730
    share = min(1, days / total) if total > 0 else 0
    if days < 60:
        return "z-konci", "Záruka končí dnes" if days == 0 else f"Záruka končí za {pl(days, 'den', 'dny', 'dní')}", share
    return "z-plati", f"Záruka ještě {span_text(days)}", share


def warranty_bar(end, bought):
    cls, text, share = warranty(end, bought)
    return f'<div class="zaruka {cls}" style="--zbyva:{share:.2f}">{text}<span class="zaruka-osa"><i></i></span></div>'


def warranty_stamp(end, bought):
    cls, text, _ = warranty(end, bought)
    top, mid, bot = {"z-nevim": ("Záruka", "neznámá", "doplň ručně"), "z-po": ("Záruka", "skončila", cz_date(end))}.get(
        cls, ("Záruka do", cz_date(end), text.removeprefix("Záruka ")))
    return (f'<div class="razitko {cls}" role="img" aria-label="{E(text)}"><small>{top}</small><b>{mid}</b>'
            f'<span>{bot}</span></div>')


def event_stamp(kind):
    if kind not in EVENT_STAMPS:
        return ""
    cls, text = EVENT_STAMPS[kind]
    return f'<div class="razitko {cls}" role="img" aria-label="{text}"><b>{text}</b></div>'


def opt(value, label, selected):
    return f'<option value="{E(str(value))}"{" selected" if str(value) == str(selected) else ""}>{E(label)}</option>'


def field(name, label, val, typ="text", hint=""):
    return (f'<div class="pole"><label for="f-{name}">{label}</label><input id="f-{name}" type="{typ}" name="{name}" '
            f'value="{E("" if val is None else str(val))}"{" step=any" if typ == "number" else ""}>'
            f'{f"<small>{hint}</small>" if hint else ""}</div>')


def area(name, label, val, rows=2):
    return (f'<div class="pole"><label for="f-{name}">{label}</label>'
            f'<textarea id="f-{name}" name="{name}" rows="{rows}">{E(val or "")}</textarea></div>')


def empty(title, text, button=True):
    btn = '<div class="akce"><a class="btn btn-hlavni" href="/#nahrat">' \
          '+ Nahrát doklad</a></div>' if button else ""
    return f'<div class="karta prazdno">{EMPTY_SVG}<b>{title}</b>{text}{btn}</div>'


def person_seg(persons, checked, label_id):
    """Výběr osoby jako .segment (radio pilulky, DESIGN.md §5), pole `osoba`; první radio je required (bez JS)."""
    return f'<div class="segment" role="radiogroup" aria-labelledby="{label_id}">' + "".join(
        f'<label><input type="radio" name="osoba" value="{p["id"]}"{" checked" if str(p["id"]) == str(checked) else ""}'
        f'{"" if k else " required"}><span>{E(p["name"])}</span></label>' for k, p in enumerate(persons)) + "</div>"


def invoice_error(error):
    """Translate current and historic stored errors without displaying exceptions."""
    error = error or ""
    detail = error.removeprefix("LLM: ")
    if detail in ("Foundry není nastaveno.", "Čtení dokladů není nastaveno."):
        return "Čtení dokladů zatím není zapnuté. Doklad je uložený. Až ho správce zapne ve Správě, klikni na Přečíst znovu."
    if re.fullmatch(r"(?:Foundry|OpenAI) HTTP 429: [a-zA-Z0-9_.-]{1,64} / insufficient_quota", detail):
        return "Čtení dokladů teď nejde, účet služby nemá kredit. Řekni správci."
    if error.startswith("Dnešní limit čtení ("):
        return "Na dnešek je čtení dokladů vyčerpané. Zítra klikni na Přečíst znovu."
    if error.startswith("Doklad se nepodařilo přečíst ani na 3 pokusy."):
        return "Doklad se nepodařilo přečíst ani na 3 pokusy. Nahraj ostřejší fotku, nebo to zkus později tlačítkem Přečíst znovu."
    if error.startswith("LLM: Model ") and error.endswith(" není schválený pro Nákupy."):
        return "Čtení dokladů má nastavený model, který Nákupy nepodporují. Řekni správci, ať ho ve Správě změní."
    if error in ("LLM: Na dokladu jsem nenašel žádné zboží (je to faktura nebo účtenka?)",
                 "Na dokladu jsem nenašel žádné zboží (je to faktura nebo účtenka?)"):
        return ("Na dokladu jsem nenašel žádné zboží. Proforma, zálohová faktura ani potvrzení objednávky se nečtou, "
                "nahraj až fakturu nebo účtenku. Když to faktura je, zkus ji vyfotit znovu a ostřeji.")
    return "Doklad se nepodařilo přečíst. Zkus to za chvíli znovu. Když to nepomůže, řekni správci."


def queue(c):
    rows = c.execute(f"""select v.*, (select count(*) from items where invoice_id=v.id) n,
        {SELECTION_GENERATION} generation from invoices v
        where state<>'ok' or vybrat=1 order by id desc""").fetchall()
    out = ""
    for r in rows:
        name = r["orig_name"] or f"doklad {r['id']}"
        if r["state"] == "pending":
            out += (f'<div class="tiskarna"><div class="tiskarna-stroj" aria-hidden="true"></div><div><b>{E(name)}</b>'
                    '<p>Čtu doklad a hledám k věcem fotky. Obvykle 1–\u20603\u00a0minuty, stránka se sama obnoví.</p></div></div>')
        elif r["state"] == "ok":
            out += (f'<div class="tiskarna vyber"><div class="tiskarna-stroj" aria-hidden="true"></div><div>'
                    f'<b>{E(r["merchant"] or name)}</b><p>Přečteno: {pl(r["n"], "věc", "věci", "věcí")}. Co z toho patří do šuplíku?</p></div>'
                    f'<div class="akce"><a class="btn btn-mala" href="/faktura/{r["id"]}">Vybrat věci</a>'
                    f'<form method="post" action="/faktura/{r["id"]}/vyber"><input type="hidden" name="vse" value="1">'
                    f'<input type="hidden" name="generace" value="{E(r["generation"])}">'
                    f'<button class="btn btn-tichy btn-mala">Zařadit všechny</button></form></div></div>')
        else:
            out += (f'<div class="tiskarna chyba"><div class="tiskarna-stroj" aria-hidden="true"></div><div>'
                    f'<b>{E(name)}</b><p>{E(invoice_error(r["error"]))}</p></div><div class="akce">'
                    f'<form method="post" action="/faktura/{r["id"]}/znovu"><button class="btn btn-mala">Přečíst znovu</button></form>'
                    f'<a class="btn btn-tichy btn-mala" href="/faktura/{r["id"]}">Otevřít doklad</a></div></div>')
    return (f'<div class="fronta" aria-live="polite">{out}</div>' if out else ""), any(r["state"] == "pending" for r in rows)


UPLOAD_JS = """<script>
const s=document.querySelector('.supl');
function go(i){if(!i.files.length)return;const t=s.querySelector('.supl-vybrano');
if(!s.querySelector('input[name=osoba]:checked')){t.textContent='Nejdřív vyber, kdo doklad nahrává, a pak soubor vyber znovu.';i.value='';return}
t.textContent='Nahrávám '+[...i.files].map(f=>f.name).join(', ')+'…';s.submit()}
['dragenter','dragover'].forEach(e=>s.addEventListener(e,v=>{v.preventDefault();s.classList.add('nad')}));
s.addEventListener('dragleave',()=>s.classList.remove('nad'));
s.addEventListener('drop',v=>{v.preventDefault();const i=s.querySelector('input[type=file]');i.files=v.dataTransfer.files;go(i)});
</script>"""


def index(admin, q, pref):
    """Věci celé rodiny. `pref` = id osoby z cookie (poslední volba „kdo nahrává“ na tomhle zařízení)."""
    qtext, cat, who, zar = (q.get(k, [""])[0].strip() for k in ("q", "k", "kdo", "z"))
    who = who if who.isdigit() else ""
    retired = q.get("stav", [""])[0] == "vyrazene"
    today = dt.date.today()
    with db() as c:
        where, args = [SELECTED], []
        if qtext:
            where.append("(i.name like ? or i.manufacturer like ? or i.model like ? or v.merchant like ?)")
            args += [f"%{qtext}%"] * 4
        if who:
            where.append("v.user_id=?")
            args.append(int(who))
        retired_base, retired_args = " and ".join(where) + f" and not ({IN_INVENTORY})", args[:]
        retired_n = c.execute(f"""select count(*) from items i join invoices v on v.id=i.invoice_id
            where {retired_base}""", retired_args).fetchone()[0]
        where.append(IN_INVENTORY)
        if zar == "konci":
            where.append("i.warranty_end between ? and ?")
            args += [today.isoformat(), (today + dt.timedelta(days=59)).isoformat()]
        base = " and ".join(where)
        tabs = c.execute(f"""select c.id, c.name, count(*) n from items i join invoices v on v.id=i.invoice_id
            join categories c on c.id=i.category_id where {base} group by c.id order by n desc, c.name""", args).fetchall()
        if retired:
            base, args = retired_base, retired_args
        elif cat.isdigit():
            base += " and i.category_id=?"
            args.append(int(cat))
        items = c.execute(f"""select i.*, e.kind event_kind, e.date event_date,
            c.name category, v.merchant, v.purchase_date, v.currency, u.name owner
            from items i join invoices v on v.id=i.invoice_id join users u on u.id=v.user_id
            left join events e on e.id=(select id from events where item_id=i.id order by date desc, id desc limit 1)
            left join categories c on c.id=i.category_id where {base}
            order by v.purchase_date desc, i.id desc""", args).fetchall()
        n_all, total, ending = c.execute(f"""select count(*), coalesce(sum(case when coalesce(v.currency,'CZK')='CZK'
            then i.price_vat end), 0), coalesce(sum(i.warranty_end between ? and ?), 0) from items i
            join invoices v on v.id=i.invoice_id where {SELECTED} and {IN_INVENTORY}""",
                                         (today.isoformat(), (today + dt.timedelta(days=59)).isoformat())).fetchone()
        qhtml, pending = queue(c)
        persons = people(c)
        owners = c.execute(f"""select u.id, u.name from users u where u.active=1 and exists(select 1 from invoices v
            join items i on i.invoice_id=v.id where v.user_id=u.id and {SELECTED}) order by u.name""").fetchall()
    if len(persons) == 1:
        pref = persons[0]["id"]
    prehled = ""
    if n_all:
        pozor = (f'<a class="pozor" href="/?z=konci#vitrina"><strong>{pl(ending, "záruka končí", "záruky končí", "záruk končí")}'
                 ' do 2\u00a0měsíců</strong></a>') if ending else ""
        prehled = (f'<div class="prehled" aria-label="Přehled"><div><b>{n_all}</b><span>{plw(n_all, "věc", "věci", "věcí")} '
                   f'v šuplíku</span></div><div><b>{money(total, decimals=0)}</b><span>za ně celkem</span></div>{pozor}</div>')

    def link(**kw):
        p = {"q": qtext, "kdo": who, "z": zar, "k": cat, "stav": ""} | kw
        return "/?" + urllib.parse.urlencode({k: v for k, v in p.items() if v}) + "#vitrina"
    zal = f'<a href="{link(k="")}"{"" if cat or retired else " aria-current=true"}>Vše <b>{sum(t["n"] for t in tabs)}</b></a>' + "".join(
        f'<a href="{link(k=str(t["id"]))}"{kat(t["name"])}{" aria-current=true" if str(t["id"]) == cat and not retired else ""}>'
        f'{CAT_ICON.get(t["name"], "📦")} {E(t["name"])} <b>{t["n"]}</b></a>' for t in tabs)
    if retired_n:
        zal += (f'<a href="{link(stav="vyrazene", k="", z="")}"{" aria-current=true" if retired else ""}>'
                f'Vyřazené <b>{retired_n}</b></a>')

    def seg(val, label):
        return (f'<label><input type="radio" name="kdo" value="{val}"{" checked" if who == val else ""} '
                f'onchange="this.form.submit()"><span>{label}</span></label>')
    hidden = "".join(f'<input type="hidden" name="{k}" value="{E(v)}">' for k, v in
                     (("k", cat), ("z", zar), ("stav", "vyrazene" if retired else "")) if v)
    whoseg = (f'<div class="segment" role="radiogroup" aria-label="Kdo nahrál">{seg("", "Vše")}'
              + "".join(seg(str(o["id"]), E(o["name"])) for o in owners) + "</div>") if len(owners) > 1 or who else ""
    filt = f"""<form class="filtr" role="search" action="/#vitrina">{hidden}
<label class="hledat"><span class="vh">Hledat</span><input id="hledat" name="q" value="{E(qtext)}" placeholder="Hledej věc, značku nebo obchod…"></label>
{whoseg}<button class="vh">Hledat</button></form>"""
    cards = ""
    for i in items:
        img = f'<img src="/img/{i["id"]}" alt="" loading="lazy">' if i["image"] else \
            f'<span class="ikona" aria-hidden="true">{CAT_ICON.get(i["category"], "📦")}</span>'
        price = f'<span class="visacka-cena">{money(i["price_vat"], i["currency"])}</span>' if i["price_vat"] is not None else ""
        gray = " vyrazena" if i["event_kind"] in ("prodane", "vyrazene") else ""
        state = i["event_kind"]
        status = ""
        if state in EVENT_STAMPS:
            cls, _ = EVENT_STAMPS[state]
            label = {"reklamace": "V reklamaci od", "rozbite": "Rozbité od", "prodane": "Prodáno", "vyrazene": "Vyřazeno"}[state]
            status = f'<div class="stav-veci {cls}">{label} {cz_date(i["event_date"])}</div>'
        cards += f"""<a class="visacka{gray}" href="/vec/{i['id']}"><div class="visacka-foto"{kat(i['category'])}>{img}{event_stamp(i['event_kind'])}</div>{price}
<div class="visacka-telo"><h3>{E(i['name'])}</h3><div class="visacka-meta">{E(i['merchant'] or '')} · {cz_date(i['purchase_date'])} · {E(i['owner'])}</div>
{status}{'' if gray else warranty_bar(i['warranty_end'], i['purchase_date'])}</div></a>"""
    filtered = qtext or cat or who or zar or retired
    if cards:
        grid = f'<div class="vitrina">{cards}</div>'
    elif filtered:
        grid = empty("Nic takového jsem nenašel", f'Zkus jiné slovo nebo <a href="/#vitrina">zruš filtr</a>.', False)
    else:
        grid = empty("Šuplík je zatím prázdný", "Vhoď do něj první fakturu nebo účtenku a věci se tu objeví samy.", False)
    title_extra = " · Vyřazené" if retired else " · záruka končí do 2\u00a0měsíců" if zar == "konci" else ""
    body = f"""<h1>Co jsme koupili</h1><p class="mute vyrazne">Všechno, co rodina koupila, na jednom místě. I s dokladem a zárukou.</p>
{prehled}
<form class="supl" id="nahrat" method="post" action="/nahrat" enctype="multipart/form-data">
<div class="supl-papiry" aria-hidden="true"><i></i><i></i><i></i></div><div class="supl-celo">
<h2>Vhoď doklad do šuplíku</h2><p>Faktura v PDF nebo fotka účtenky. Věci z ní vypíšu sám, dohledám k nim fotku a pohlídám záruku. Když je jich víc, vybereš, které sem patří.</p>
<p id="osoba-nadpis"><b>Kdo doklad nahrává?</b></p>{person_seg(persons, pref, "osoba-nadpis")}
<div class="akce"><label class="btn btn-hlavni">📄 Vybrat soubor<input class="vh" type="file" name="soubor" accept="application/pdf,image/jpeg,image/png,image/webp" multiple onchange="go(this)"></label>
<label class="btn">📷 Vyfotit účtenku<input class="vh" type="file" name="soubor" accept="image/*" capture="environment" onchange="go(this)"></label></div>
<div class="supl-vybrano" aria-live="polite"></div><noscript><button class="btn">Nahrát</button></noscript></div></form>{qhtml}
<section class="sekce" id="vitrina"><div class="sekce-hlava"><h2>Věci <span class="mute">({len(items)}){title_extra}</span></h2>
{f'<a class="btn btn-tichy btn-mala" href="/#vitrina">Zrušit filtr</a>' if filtered else ''}</div>
{filt}<nav class="zalozky" aria-label="Kategorie">{zal}</nav>{grid}</section>{UPLOAD_JS}"""
    return page("Věci", body, admin, refresh=pending, active="veci")


def item_page(admin, item_id, pref=None, open_kind=""):
    with db() as c:
        i = get_item(c, item_id)
        cats = c.execute("select * from categories order by name").fetchall()
        events = c.execute("""select e.*, u.name person from events e join users u on u.id=e.user_id
            where e.item_id=? order by e.date desc, e.id desc""", (item_id,)).fetchall()
        persons = people(c)
    if not i:
        return None
    if len(persons) == 1:
        pref = persons[0]["id"]
    state = i["event_kind"]
    history = ""
    for e in events:
        claim = f'<a href="/vec/{item_id}/reklamace?udalost={e["id"]}">Reklamační list</a>' if e["kind"] == "reklamace" else ""
        confirm = f'Smazat záznam „{EVENTS[e["kind"]]}“ z {cz_date(e["date"])}? Věc se vrátí do stavu před ním.'
        remove = (f'<form method="post" action="/vec/{item_id}/udalost-smazat" onsubmit="return confirm({E(json.dumps(confirm, ensure_ascii=False))})">'
                  f'<input type="hidden" name="udalost" value="{e["id"]}"><button class="btn btn-nebezpecne btn-mala">Smazat</button></form>') if admin else ""
        history += (f'<li><time datetime="{e["date"]}">{cz_date(e["date"])}</time> · <b>{EVENTS[e["kind"]]}</b>'
                    f' · {E(e["person"])}<p class="udalost-poznamka">{E(e["note"] or "")}</p>'
                    f'<div class="akce">{claim}{remove}</div></li>')
    history = f'<section class="sekce"><h2>Co se s věcí dělo</h2><ol class="udalosti">{history}</ol></section>' if history else ""
    actions = ["reklamace", "rozbite", "prodane", "vyrazene"]
    if state == "reklamace":
        actions[0] = "vyrizeno"
    elif state == "rozbite":
        actions = ["opravene", "reklamace", "prodane", "vyrazene"]
    event_forms = ""
    today = dt.date.today().isoformat()
    if state in ("prodane", "vyrazene"):
        event_forms = '<p class="mute">Omylem? Událost může smazat správce.</p>'
    else:
        for kind in actions:
            hint = "<small>opraveno / vyměněno / peníze zpět</small>" if kind == "vyrizeno" else ""
            event_forms += f"""<details class="uprava" name="akce-veci"{' open' if open_kind == kind else ''}>
<summary class="btn" id="udalost-{kind}">{EVENTS[kind]}</summary><form class="karta" method="post" action="/vec/{item_id}/udalost">
<input type="hidden" name="kind" value="{kind}">
<div class="pole"><label for="datum-{kind}">Datum</label><input id="datum-{kind}" name="date" type="date" value="{today}" max="{today}" required></div>
<div class="pole"><label for="poznamka-{kind}">Poznámka</label><textarea id="poznamka-{kind}" name="note" maxlength="1000" rows="3"></textarea>{hint}</div>
<div class="pole"><span id="osoba-{kind}">Kdo událost zapisuje?</span>{person_seg(persons, pref, f'osoba-{kind}')}</div>
<button class="btn">Zapsat</button></form></details>"""
    icon = CAT_ICON.get(i["category"], "📦")
    img = f'<img src="/img/{i["id"]}" alt="{E(i["name"])}">' if i["image"] else f'<span class="ikona" aria-hidden="true">{icon}</span>'
    if i["id"] in SEARCHING:
        photo = '<div class="zprava info">Hledám fotku… stránka se sama obnoví.</div>'
    else:
        hint = "" if i["image"] else "<p class='mute'>Fotku se nepodařilo dohledat. Můžeš nahrát vlastní.</p>"
        photo = f"""<form class="karta" method="post" action="/vec/{i['id']}/foto" enctype="multipart/form-data">{hint}
<div class="pole"><label for="f-foto">{'Vyměnit' if i['image'] else 'Nahrát'} fotku (JPG, PNG, WEBP)</label>
<input id="f-foto" type="file" name="foto" accept="image/jpeg,image/png,image/webp" required></div>
<div class="akce"><button class="btn btn-mala">Nahrát fotku</button>
<button class="btn btn-tichy btn-mala" formaction="/vec/{i['id']}/najit-foto" formnovalidate formenctype="application/x-www-form-urlencoded">🔎 Zkusit fotku dohledat znovu</button></div></form>"""
    cls, warranty_text, _ = warranty(i["warranty_end"], i["purchase_date"])
    expiry = cz_date(i["warranty_end"])
    warranty_fact = {
        "z-nevim": "na dokladu jsem ji nenašel, doplň ji v Opravit údaje",
        "z-po": f"skončila {expiry}",
    }.get(cls, f'do {expiry} ({warranty_text.removeprefix("Záruka ")})')
    tip = (f'<div class="zprava info">Záruka brzy končí. Jestli něco nefunguje, reklamuj to nejpozději '
           f'{cz_date(i["warranty_end"])}. Doklad máš tady níž.</div>') if cls == "z-konci" else ""
    link = f'<p><a href="{E(i["product_url"])}" target="_blank" rel="noopener noreferrer">Stránka produktu ↗</a></p>' \
        if i["product_url"] else ""
    rows = [("Cena s DPH", f'<span class="velka">{money(i["price_vat"], i["currency"])}</span>'),
            ("Cena bez DPH", money(i["price_novat"], i["currency"]) +
             (f' <span class="mute">(DPH {i["vat_rate"]:g}\u00a0%)</span>' if i["vat_rate"] is not None else "")),
            ("Koupeno", f'{cz_date(i["purchase_date"])} · {E(i["merchant"] or "–")}'),
            ("Záruka", E(warranty_fact)),
            ("Výrobce a model", E(" ".join(filter(None, (i["manufacturer"], i["model"]))) or "–")),
            ("Počet kusů", E(f'{i["quantity"]:g}') if i["quantity"] else "–"),
            ("Kdo nahrál", E(i["owner"]))]
    if i["merchant_ico"]:
        rows.insert(4, ("IČO obchodu", E(i["merchant_ico"])))
    if i["note"]:
        rows.append(("Poznámka", E(i["note"])))
    delete = f"""<form class="nebezpecne-zona akce" method="post" action="/vec/{i['id']}/smazat" onsubmit="return confirm('Smazat tuto věc? Doklad zůstane.')">
<button class="btn btn-nebezpecne btn-mala">Smazat věc</button><span class="mute">Doklad zůstane, smaže se jen tahle věc.</span></form>""" \
        if admin else '<p class="mute sekce">Smazat věc může jen správce (přihlášení ve Správě).</p>'
    edit = f"""<details class="uprava" name="akce-veci"><summary class="btn">✏️ Opravit údaje</summary>
<form class="karta" method="post" action="/vec/{i['id']}/upravit">{field('name', 'Název', i['name'])}<div class="mrizka-2">
{field('manufacturer', 'Výrobce', i['manufacturer'])}{field('model', 'Model', i['model'])}
<div class="pole"><label for="f-cat">Kategorie</label><select id="f-cat" name="category_id">{''.join(opt(k['id'], k['name'], i['category_id']) for k in cats)}</select></div>
{field('quantity', 'Počet kusů', i['quantity'], 'number')}{field('price_vat', 'Cena s DPH', i['price_vat'], 'number')}
{field('price_novat', 'Cena bez DPH', i['price_novat'], 'number')}{field('warranty_end', 'Záruka do', i['warranty_end'], 'date', 'Obvykle 2\u00a0roky od nákupu.')}
{field('product_url', 'Odkaz na produkt', i['product_url'], 'url')}</div>
{area('description', 'Popis', i['description'], 3)}{area('specs', 'Parametry', i['specs'])}{area('note', 'Poznámka', i['note'])}
<p class="mute">Obchod, datum nákupu a kdo doklad nahrál opravíš u <a href="/faktura/{i['invoice_id']}">dokladu</a>.</p>
<button class="btn btn-hlavni">Uložit</button></form></details>"""
    chips = f'<span class="stitek kat"{kat(i["category"])}>{icon} {E(i["category"] or "Bez kategorie")}</span>'
    body = f"""<p><a href="/">← Zpět na věci</a></p><div class="detail"><div>
<figure class="polaroid"><div class="visacka-foto"{kat(i['category'])}>{img}</div><figcaption>{E(i['category'] or '')}</figcaption>
{event_stamp(state) or warranty_stamp(i['warranty_end'], i['purchase_date'])}</figure></div>
<div class="detail-obsah"><div class="stitky">{chips}</div><h1>{E(i['name'])}</h1>
{f'<p class="vyrazne">{E(i["description"])}</p>' if i['description'] else ''}{f'<p class="mute">{E(i["specs"])}</p>' if i['specs'] else ''}
{link}{tip}{facts(rows)}
<div class="akce"><a class="btn btn-hlavni" href="/soubor/{i['invoice_id']}" target="_blank">🧾 Ukázat doklad</a>
<a class="btn" href="/soubor/{i['invoice_id']}?dl=1">Stáhnout doklad</a>
<a class="btn btn-tichy" href="/faktura/{i['invoice_id']}">Celý doklad {E(i['number'] or '')}</a></div>{history}
<section class="sekce"><h2>Co se s věcí stalo?</h2><div class="akce akce-veci">{event_forms}{edit}</div></section>{delete}</div>
<div class="detail-foto">{photo}</div></div>"""
    return page(i["name"], body, admin, refresh=i["id"] in SEARCHING, active="veci")


def claim_page(admin, item_id, event_id=None):
    with db() as c:
        i = get_item(c, item_id)
        where, args = "item_id=? and kind='reklamace'", [item_id]
        if event_id is not None:
            where += " and id=?"
            args.append(event_id)
        e = c.execute(f"select * from events where {where} order by date desc, id desc limit 1", args).fetchone()
    if not i or not e:
        return None
    cls, text, _ = warranty(i["warranty_end"], i["purchase_date"])
    # Rozhoduje den této reklamace, ne den otevření listu.
    if i["warranty_end"] and i["warranty_end"] < e["date"]:
        text = f'Záruka skončila {cz_date(i["warranty_end"])}, zkus to jako pozáruční opravu.'
    elif cls == "z-po":
        text = f'Ke dni reklamace záruka platila do {cz_date(i["warranty_end"])}.'
    rows = [("Věc", E(i["name"])), ("Výrobce a model", E(" ".join(filter(None, (i["manufacturer"], i["model"]))) or "–")),
            ("Obchod", E(i["merchant"] or "–")), ("IČO obchodu", E(i["merchant_ico"] or "–")),
            ("Datum nákupu", cz_date(i["purchase_date"])), ("Číslo dokladu", E(i["number"] or "–")),
            ("Konec záruky", cz_date(i["warranty_end"])), ("Datum reklamace", cz_date(e["date"]))]
    img = f'<img src="/img/{item_id}" alt="{E(i["name"])}">' if i["image"] else ""
    body = f"""<article class="reklamacni-list"><h1>Reklamační list</h1>
<dl class="fakta">{''.join(f'<div><dt>{k}</dt><dd>{v}</dd></div>' for k, v in rows)}</dl>
<p>{E(text)}</p><h2>Popis závady</h2><p class="udalost-poznamka">{E(e['note'] or '–')}</p>
{img}<p><a href="/soubor/{i['invoice_id']}">Doklad k reklamaci</a></p>
<div class="akce"><button class="btn" onclick="print()">Vytisknout</button>
<a class="btn" href="/vec/{item_id}">Zpět na věc</a></div></article>"""
    return page("Reklamační list", body, admin, active="veci")


def receipt(v, items, link_items=False, limit=None, dup=False):
    """Doklad jako účtenka (.uctenka) se stavovým razítkem."""
    if v["state"] == "pending":
        rows = '<div class="uctenka-radek"><span class="mute">čtu položky</span><span>…</span></div>' \
               '<div class="uctenka-radek"><span class="mute">hledám fotky</span><span>…</span></div>'
        stamp, total = '<div class="razitko r-ceka"><b>Čtu<br>doklad</b></div>', "?"
    elif v["state"] == "error":
        rows = '<div class="uctenka-radek"><span>Nepodařilo se přečíst</span><span></span></div>'
        stamp, total = '<div class="razitko r-chyba"><b>Chyba<br>čtení</b></div>', "–"
    else:
        shown = items[:limit] if limit else items
        def label(i):
            if v["vybrat"]:
                return E(i[1])
            if not i[3]:
                return f'<s class="mute">{E(i[1])}</s>'  # na dokladu je, v šuplíku ne
            return f"<a href=/vec/{i[0]}>{E(i[1])}</a>" if link_items else E(i[1])
        rows = "".join(f'<div class="uctenka-radek"><span>{label(i)}</span><span>{money(i[2], v["currency"])}</span></div>'
                       for i in shown)
        if len(items) > len(shown):
            rows += f'<div class="uctenka-radek"><span class="mute">a {pl(len(items) - len(shown), "další", "další", "dalších")}</span><span></span></div>'
        if v["vybrat"]:
            stamp = '<p class="stav-veci r-ceka">Vyber věci do šuplíku</p><div class="razitko r-ceka"><b>Vyber<br>věci</b></div>'
        elif dup:
            stamp = '<p class="stav-veci r-ceka">Už je v šuplíku</p><div class="razitko r-ceka"><b>Už je<br>v šuplíku</b></div>'
        else:
            count = pl(sum(i[3] for i in items), "věc", "věci", "věcí")
            stamp = (f'<p class="stav-veci r-ok">Hotovo · {count}</p>'
                     f'<div class="razitko r-ok"><b>Hotovo<br>{count}</b></div>')
        total = money(v["total_vat"], v["currency"])
    sub = f'{cz_date(v["purchase_date"])} · {E(v["number"])}' if v["state"] == "ok" and v["number"] else \
        cz_date(v["purchase_date"]) if v["state"] == "ok" else f'nahráno {cz_date(v["uploaded"])}'
    sub += f' · {E(v["owner"])}'
    return (f'<article class="uctenka"><div class="uctenka-hlava"><b>{E(v["merchant"] or v["orig_name"] or "Doklad")}</b>{sub}</div>'
            f'{rows}<div class="uctenka-radek uctenka-soucet"><span>CELKEM</span><span>{total}</span></div>{stamp}</article>')


def invoices_page(admin):
    with db() as c:
        rows = c.execute("select v.*, u.name owner from invoices v join users u on u.id=v.user_id order by v.id desc").fetchall()
        items = {}
        for i in c.execute("select invoice_id, id, name, price_vat, zarazeno from items order by zarazeno desc, id"):
            items.setdefault(i[0], []).append(i[1:])
        dups = {v["id"] for v in rows if duplicate_of(c, v)}
    cards = "".join(f'<a class="uctenka-obal" href="/faktura/{v["id"]}">{receipt(v, items.get(v["id"], []), limit=4, dup=v["id"] in dups)}</a>'
                    for v in rows)
    body = f"""<div class="sekce-hlava"><h1>Doklady</h1><a class="btn btn-hlavni" href="/#nahrat">+ Nahrát doklad</a></div>
<p class="mute vyrazne">Faktury a účtenky celé rodiny. Klikni na doklad a uvidíš podrobnosti i originál.</p>
{f'<div class="uctenky sekce">{cards}</div>' if cards else empty("Zatím žádný doklad", "Nahraj první fakturu nebo účtenku.")}"""
    return page("Doklady", body, admin, refresh=any(r["state"] == "pending" for r in rows), active="doklady")


def invoice_page(admin, inv_id):
    with db() as c:
        c.execute("begin")  # generace a zobrazené položky ze stejného snímku
        v = get_invoice(c, inv_id, selection=True)
        if not v:
            return None
        items = c.execute("select id, name, price_vat, zarazeno from items where invoice_id=? order by id", (inv_id,)).fetchall()
        dup = duplicate_of(c, v)
        persons = people(c)
    if v["user_id"] not in [p["id"] for p in persons]:  # nahrála to dnes skrytá osoba: ať jde zvolit znovu
        persons.append({"id": v["user_id"], "name": v["owner"]})
    state = {"ok": "", "pending": '<div class="zprava info">Čtu doklad… obvykle 1–\u20603\u00a0minuty, stránka se sama obnoví.</div>',
             "error": f'<div class="zprava chyba"><p>{E(invoice_error(v["error"]))}</p></div>'}[v["state"]]
    choice = ""
    if v["state"] != "pending" and (items or v["vybrat"]):
        boxes = "".join(f'<label class="zatrzitko"><input type="checkbox" name="vec-{i["id"]}" value="1"{" checked" if i["zarazeno"] else ""}>'
                        f'<span>{E(i["name"])} <span class="mute">{money(i["price_vat"], v["currency"])}</span></span></label>' for i in items)
        hint = ("Zaškrtni, co patří do šuplíku. Zbytek zůstane jen na dokladu a výběr můžeš kdykoli změnit."
                if items else "Na dokladu už nejsou žádné věci. Můžeš ho uložit bez nich.")
        clear = """<button type="button" class="btn btn-tichy" onclick="this.form.querySelectorAll('[type=checkbox]').forEach(e=>e.checked=false)">Odškrtnout vše</button>""" if items else ""
        choice = f"""<form class="karta vyber-veci" method="post" action="/faktura/{v['id']}/vyber">
<input type="hidden" name="generace" value="{E(v['generation'])}">
<p>{hint}</p>{boxes}
<div class="akce"><button class="btn btn-hlavni">{'Zařadit vybrané' if v['vybrat'] else 'Uložit výběr'}</button>
{clear}</div></form>"""
    if choice and v["vybrat"]:
        state, choice = state + f'<section class="sekce"><h2>Co z dokladu patří do šuplíku?</h2>{choice}</section>', ""
    elif choice:
        choice = f'<details class="uprava"><summary class="btn">Vybrat věci</summary>{choice}</details>'
    delete = f"""<form class="nebezpecne-zona akce" method="post" action="/faktura/{v['id']}/smazat" onsubmit="return confirm('Smazat doklad i všechny věci z něj?')">
<button class="btn btn-nebezpecne btn-mala">Smazat doklad i věci</button><span class="mute">Smaže se originál i všechny věci z něj.</span></form>""" \
        if admin else '<p class="mute sekce">Smazat doklad může jen správce (přihlášení ve Správě).</p>'
    actions = f"""{choice}<details class="uprava"><summary class="btn">✏️ Opravit doklad</summary>
<form class="karta" method="post" action="/faktura/{v['id']}/upravit"><div class="mrizka-2">
{field('merchant', 'Obchod', v['merchant'])}{field('merchant_ico', 'IČO', v['merchant_ico'])}{field('number', 'Číslo dokladu', v['number'])}
{field('purchase_date', 'Datum nákupu', v['purchase_date'], 'date')}{field('total_vat', 'Celkem s DPH', v['total_vat'], 'number')}
{field('total_novat', 'Celkem bez DPH', v['total_novat'], 'number')}</div>
<div class="pole"><label id="f-osoba">Kdo doklad nahrál</label>{person_seg(persons, v['user_id'], 'f-osoba')}</div>
<label class="zatrzitko"><input type="checkbox" name="prepocet" value="1" checked> Přepočítat konec záruky věcí podle data nákupu</label>
<button class="btn{'' if v['vybrat'] else ' btn-hlavni'}">Uložit</button></form></details>{delete}"""
    cost = f' · čtení stálo {money(v["usd"], "USD", decimals=2)}' if v["usd"] and admin else ""
    if dup:
        state += (f'<div class="zprava info">Tenhle doklad už v šuplíku je jako <a href="/faktura/{dup}">starší doklad</a> '
                  '(stejný obchod i číslo). Jestli je nahraný omylem podruhé, ať ho správce smaže tlačítkem úplně dole.</div>')
    body = f"""<p><a href="/faktury">← Zpět na doklady</a></p>{state}<div class="detail">
<div class="uctenka-obal">{receipt(v, [tuple(i) for i in items], link_items=True)}</div><div class="detail-dokladu">
<h1>{E(v['merchant'] or v['orig_name'] or 'Doklad')}</h1>
<p class="mute">doklad {E(v['number'] or '–')} · koupeno {cz_date(v['purchase_date'])} · nahráno {cz_date(v['uploaded'])}{cost}</p>
<dl class="fakta"><div><dt>Celkem s DPH</dt><dd class="velka">{money(v['total_vat'], v['currency'])}</dd></div>
<div><dt>Celkem bez DPH</dt><dd>{money(v['total_novat'], v['currency'])}</dd></div>
<div><dt>Věcí v šuplíku</dt><dd>{0 if v['vybrat'] else sum(i['zarazeno'] for i in items)} z {len(items)}</dd></div><div><dt>Kdo nahrál</dt><dd>{E(v['owner'])}</dd></div></dl>
<div class="akce"><a class="btn{'' if v['vybrat'] else ' btn-hlavni'}" href="/soubor/{v['id']}" target="_blank">🧾 Ukázat originál</a>
<a class="btn" href="/soubor/{v['id']}?dl=1">Stáhnout</a>
<form method="post" action="/faktura/{v['id']}/znovu" onsubmit="return confirm('Přečíst doklad znovu? Ruční úpravy a výběr věcí z něj se přepíšou.')"><button class="btn btn-tichy">Přečíst znovu</button></form></div>{actions}</div></div>"""
    return page("Doklad", body, admin, refresh=v["state"] == "pending", active="doklady")


def admin_shell(title, body, user, current="", head_extra=""):
    links = (("/admin#aktualizace", "Aktualizace"), ("/admin#foundry", "Čtení dokladů"),
             ("/admin#osoby", "Kdo nahrává doklady"), ("/admin#kategorie", "Kategorie"),
             ("/admin/provoz", "Provoz"), ("/ucet", "Účet správce"), ("/admin/o-aplikaci", "O aplikaci"))
    current_attr = ' aria-current="page"'
    menu = "".join(f'<a href="{href}"{current_attr if href == current else ""}>{label}</a>'
                   for href, label in links)
    return page(title, f'<div class="sprava"><nav class="sprava-menu" aria-label="Správa">{menu}</nav>'
                f'<div class="sprava-obsah"><h1>{title}</h1><div>{body}</div></div></div>',
                user, active="sprava", head_extra=head_extra)


def about_page(user):
    files = {}
    for name in ("CHANGELOG.md", "LICENSE"):
        try:
            files[name] = Path(HERE, name).read_text(encoding="utf-8")
        except FileNotFoundError:
            pass
        except (OSError, UnicodeError) as exc:
            log.warning("o aplikaci: soubor %s nejde přečíst (%s)", name, type(exc).__name__)
    heading = re.search(rf"^## {re.escape(VERSION)} – ([0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}})$",
                        files.get("CHANGELOG.md", ""), re.M)
    released = cz_date(heading[1]) if heading else "–"
    version = E(VERSION) + (f' <span class="mute">vydaná {released}</span>' if released != "–" else "")
    repo = "https://github.com/vitezslavs/nakupy"
    external = 'target="_blank" rel="noopener"'
    rows = [
        ("Verze", f'{version} · <a href="{repo}/releases/tag/v{E(VERSION)}" {external}>co je nového</a>'),
        ("Licence", "MIT · svobodný software"),
        ("Zdrojový kód", f'<a href="{repo}" {external}>github.com/vitezslavs/nakupy</a>'),
        ("Autor", "Vítězslav Snorich"),
        ("Web", f'<a href="https://vitezslavsnorich.cz" {external}>vitezslavsnorich.cz</a>'),
        ("Nahlásit chybu", f'<a href="{repo}/issues" {external}>GitHub Issues</a>'),
    ]
    license_text = ""
    if "LICENSE" in files:
        license_text = f'<details><summary>Celé znění licence MIT</summary><pre>{E(files["LICENSE"])}</pre></details>'
    config, _ = settings()
    reading = "zatím nenastavené"
    provider = config["NAKUPY_PROVIDER"]
    if (provider == "openai" and config["NAKUPY_OPENAI_KEY"]
            or provider == "foundry" and config["AZURE_FOUNDRY_ENDPOINT"] and config["AZURE_FOUNDRY_KEY"]):
        service = "OpenAI" if provider == "openai" else "Azure AI Foundry"
        model = E(redact_keys(config["NAKUPY_MODEL"], config))
        reading = f"{service} (model {model}), placená služba mimo aplikaci"
    with contextlib.closing(db()) as c:
        oldest = c.execute("select min(uploaded) from invoices").fetchone()[0]
    db_size = f"{os.path.getsize(db_path()) / 1e6:.1f}".replace(".", ",")
    runtime = "Běží v Dockeru" if CODE is not None else "Běží bez Dockeru"
    since = f" · data od {cz_date(oldest)}" if oldest else ""
    body = f"""<div class="karta karta-dvoje o-aplikaci"><div>
<img src="/static/logo.svg" alt="" class="o-aplikaci-logo"><h2>Nákupy</h2>
<p class="mute">rodinný šuplík na doklady a věci</p>{facts(rows)}</div><div>
<h2>Licence</h2><p>Aplikaci smíš používat, upravovat a šířit, jen v ní nech uvedeného autora. Je bez záruky.</p>{license_text}
<h2>Použité cizí části</h2><ul>
<li>Písma Atkinson Hyperlegible Next, Fraunces a JetBrains Mono · SIL Open Font License 1.1</li>
<li>Python {sys.version_info.major}.{sys.version_info.minor} a SQLite · licence PSF a public domain</li>
<li>Čtení dokladů · {reading}</li></ul>
<h2>Technické údaje</h2><p>{runtime} · databáze {db_size} MB{since}</p></div></div>"""
    return admin_shell("O aplikaci", body, user, current="/admin/o-aplikaci")


def account_page(user, msg=""):
    body = f"""{msg}<div class="karta karta-dvoje"><div>
<p><b>{E(user['name'])}</b><br><span class="mute">{E(user['email'])}</span></p>
<p>E-mail změníš ve Správě <a href="/admin#osoba-{user['id']}">u své osoby</a>.</p>
<form method="post" action="/odhlasit"><button class="btn">Odhlásit se</button></form></div>
<form method="post" action="/ucet">
<div class="pole"><label for="f-old">Současné heslo</label><input id="f-old" type="password" name="old" required autocomplete="current-password"></div>
<div class="pole"><label for="f-new">Nové heslo</label><input id="f-new" type="password" name="new" minlength="8" required autocomplete="new-password"><small>Aspoň 8 znaků.</small></div>
<button class="btn btn-hlavni">Změnit heslo</button></form></div>"""
    return admin_shell("Účet správce", body, user, "/ucet")


UPDATE_ROUTE = "/admin/aktualizace"
UPDATE_ANCHOR = "/admin#aktualizace"


def release_notes(notes):
    chunks = []
    listed = False
    for line in notes.splitlines():
        line = line.strip().replace("**", "")
        if not line:
            continue
        bullet = line.startswith("- ")
        if bullet != listed:
            chunks.append("<ul>" if bullet else "</ul>")
            listed = bullet
        if bullet:
            chunks.append(f"<li>{E(line[2:])}</li>")
        elif line.startswith("#"):
            chunks.append(f"<p><strong>{E(line.lstrip('# '))}</strong></p>")
        else:
            chunks.append(f"<p>{E(line)}</p>")
    if listed:
        chunks.append("</ul>")
    return "".join(chunks)


def update_panel(offer, message, reload_url):
    releases = installed_releases() if CODE is not None else []
    status = read_update_status() if CODE is not None else {}

    def button(action, label, version=None, question="", variant=""):
        fields = f'<input type="hidden" name="version" value="{E(version)}">' if version else ""
        confirm = f' onsubmit="return confirm({E(json.dumps(question, ensure_ascii=False))})"' if question else ""
        return (f'<form method="post" action="{UPDATE_ROUTE}/{action}#aktualizace"{confirm}>'
                f'{fields}<button class="btn{variant}">{E(label)}</button></form>')

    last, failure = "–", ""
    if status:
        previous, version, step = (status.get(k, "–") for k in ("previous", "version", "step"))
        ok = status.get("result") == "ok"
        last = f'{cz_time(status.get("time"))} · z {E(previous)} na {E(version)} ' + status_word(ok, "v pořádku" if ok else "nepovedla se")
        if not ok:
            try:
                rollback = parse_version(version) < parse_version(previous)
            except ValueError:
                rollback = step == "návrat"
            if step in ("kontrola", "stažení"):
                reason = "novou verzi se nepodařilo stáhnout nebo ověřit"
            elif step in ("příprava", "rozbalení", "ověření kandidáta", "selftest", "migrate"):
                reason = "nová verze neprošla zkouškou"
            elif step in ("přepnutí", "exec", "zápis výsledku", "boot", "start"):
                reason = "nepodařilo se přepnout na novou verzi"
            else:
                reason = "nepodařilo se ji dokončit"
            failure = (f"Návrat na {version} se nepovedl." if rollback
                       else f"Aktualizace z {previous} na {version} se nepovedla: {reason}.")
            failure = f'<p class="zprava chyba">{E(failure)} Dál běží verze {E(VERSION)}. Podrobnosti jsou v Provozu.</p>'
    actions = ""
    if reload_url:
        rid = getattr(REQUEST, "rid", "-")
        actions = f"""<p class="zprava info">Probíhá aktualizace. Stránka se obnoví sama, jakmile nová verze naběhne (obvykle do minuty). Nic neobnovuj ani nezavírej.</p>
<div id="aktualizace-ceka" hidden><p class="zprava info">Aktualizace trvá déle než obvykle. Počkej ještě chvíli, nebo stránku obnov. Výsledek uvidíš tady a podrobnosti v Provozu.</p></div>
<script>
(() => {{
    let done = false;
    const warning = setTimeout(() => {{
        document.getElementById('aktualizace-ceka').hidden = false;
        navigator.sendBeacon?.('/chyba-klienta', JSON.stringify({{
            message: 'aktualizace: nová verze neodpověděla do 180 s (kód stránky {rid})',
            page: '/admin', file: '', line: 0
        }}));
    }}, 180000);
    async function poll() {{
        if (done) return;
        let health;
        try {{
            const response = await fetch('/health', {{cache:'no-store'}});
            if (response.status !== 502 && response.status !== 503) health = await response.json();
        }} catch {{ /* Server může být během restartu nedostupný. */ }}
        if (!done && health?.updating === false) {{
            done = true;
            clearInterval(timer);
            clearTimeout(warning);
            location.replace({json.dumps(reload_url)});
        }}
    }}
    const timer = setInterval(poll, 2000);
}})();
</script>"""
    elif CODE is not None:
        actions = '<div class="akce">' + button("zkontrolovat", "Zkontrolovat novou verzi") + "</div>"
        if offer:
            version, notes = offer
            actions += (f'<div class="aktualizace-nabidka"><h3>Je k dispozici verze {E(version)}</h3>{release_notes(notes)}'
                        + button("spustit", f"Aktualizovat na {version}", version,
                                 f"Aktualizovat na {version}? Aplikace se na pár sekund restartuje, data zůstanou.",
                                 " btn-hlavni") + "</div>")
        rollback = "".join(button("vratit", f"Vrátit se na verzi {v}", v,
                                  f"Vrátit se na {v}? Použij jen, když nová verze nefunguje. Data zůstanou.",
                                  " btn-tichy") for v in releases if parse_version(v) < parse_version(VERSION))
        if rollback:
            actions += f'<div class="nebezpecne-zona akce">{rollback}</div>'
    else:
        actions = '<p class="mute">Tahle instalace se aktualizuje ručně.</p>'
    rows = [("Běží verze", E(VERSION)), ("Uložené verze", E(", ".join(releases) or "–")), ("Poslední aktualizace", last)]
    return f"""<section class="sekce" id="aktualizace"><h2>Aktualizace</h2>
{message}<div class="karta karta-dvoje"><div>{facts(rows)}{failure}</div><div>{actions}</div></div></section>"""


def admin_page(admin, msg="", msg_target="", foundry_msg="", update_offer=None, update_msg=""):
    with db() as c:
        users = c.execute("""select u.*, (select count(*) from invoices where user_id=u.id) d, (select count(*) from items i
            join invoices v on v.id=i.invoice_id where v.user_id=u.id) n from users u order by u.active desc, u.name""").fetchall()
        cats = c.execute("select c.*, (select count(*) from items where category_id=c.id) n from categories c order by name").fetchall()
    tr = ""
    for u in users:
        me, uid = u["id"] == admin["id"], u["id"]
        anchor = f"osoba-{uid}"
        path = f"/admin/uzivatel/{uid}"
        name_id, email_id, pw_id = (f"{anchor}-{key}" for key in ("jmeno", "email", "heslo"))
        rename = f"""<form method="post" action="{path}/jmeno#{anchor}" class="radek-pole">
<label for="{name_id}">Jméno</label><input id="{name_id}" name="name" value="{E(u['name'])}" required maxlength="60">
<button class="btn btn-mala">Přejmenovat</button></form>"""
        creds, act = "", ""
        if not me:
            act += (f'<form method="post" action="{path}/aktivni#{anchor}"><button class="btn btn-mala">'
                    f'{"Skrýt ze seznamu" if u["active"] else "Vrátit do seznamu"}</button></form>')
        if u["is_admin"]:
            creds = f"""<form method="post" action="{path}/email#{anchor}" class="radek-pole">
<label for="{email_id}">E-mail (přihlašovací jméno)</label>
<input id="{email_id}" type="email" name="email" value="{E(u['email'])}" maxlength="254" required>
<button class="btn btn-mala">Změnit e-mail</button></form>
<form method="post" action="{path}/heslo#{anchor}" class="radek-pole">
<label for="{pw_id}">Nové heslo</label><input id="{pw_id}" type="password" name="pw" minlength="8"
 placeholder="aspoň 8 znaků" required autocomplete="new-password">
<button class="btn btn-mala">Nastavit heslo</button></form>"""
            if not me:
                act += (f'<form method="post" action="{path}/spravce#{anchor}" onsubmit="return confirm(\'Odebrat správce? '
                        'Smaže se e-mail i heslo, osoba zůstane.\')"><button class="btn btn-nebezpecne btn-mala">Odebrat správce</button></form>')
        else:
            act += f"""<details><summary class="btn btn-mala">Udělat správcem</summary>
<form method="post" action="{path}/spravce#{anchor}">
<div class="radek-pole"><label for="{email_id}">E-mail (přihlašovací jméno)</label>
<input id="{email_id}" type="email" name="email" maxlength="254" required></div>
<div class="radek-pole"><label for="{pw_id}">Heslo</label>
<input id="{pw_id}" type="password" name="pw" minlength="8" placeholder="aspoň 8 znaků" required autocomplete="new-password">
<button class="btn btn-mala">Udělat správcem</button></div></form></details>"""
        role = '<span class="stitek">správce</span>' if u["is_admin"] else ""
        email = f'<span class="mute">{E(u["email"])}</span>' if u["is_admin"] else ""
        hidden = "" if u["active"] else '<span class="stitek">skrytá ze seznamu</span>'
        tr += f"""<div class="karta karta-osoba" id="{anchor}">{msg if msg_target == anchor else ''}
<header class="osoba-hlava"><b>{E(u['name'])}</b>{role}{hidden}{email}
<span class="mute">{pl(u['d'], 'doklad', 'doklady', 'dokladů')} · {pl(u['n'], 'věc', 'věci', 'věcí')}</span></header>
{rename}{creds}{f'<div class="akce akce-veci">{act}</div>' if act else ''}</div>"""
    ctr = "".join(f"""<tr><td><form method="post" action="/admin/kategorie/{k['id']}#kategorie" class="radek-form">
<input name="name" value="{E(k['name'])}" aria-label="Název kategorie" required><button class="btn btn-mala">Přejmenovat</button></form></td>
<td class="mute">{pl(k['n'], 'věc', 'věci', 'věcí')}</td></tr>""" for k in cats)
    config, sources = settings()
    provider, model = config["NAKUPY_PROVIDER"], config["NAKUPY_MODEL"]
    openai = provider == "openai"
    endpoint = config["AZURE_FOUNDRY_ENDPOINT"]
    key_field = "NAKUPY_OPENAI_KEY" if openai else "AZURE_FOUNDRY_KEY"
    key = config[key_field] if provider in PRICE else ""
    masked = ("••••" + (key[-4:] if len(key) > 4 else "")) if key else "–"
    labels = {"env": "nastaveno v instalaci (proměnné prostředí), tady se nemění", "gui": "nastaveno ve Správě",
              "dev": "z vývojového souboru", "default": "výchozí"}
    configured = key and (openai or endpoint)
    service = {"openai": "OpenAI", "foundry": "Azure AI Foundry"}.get(provider, provider)
    fields = (("Poskytovatel", "NAKUPY_PROVIDER", service),
              ("Adresa služby", None if openai else "AZURE_FOUNDRY_ENDPOINT",
               f"{OPENAI_BASE} (pevná)" if openai else endpoint if provider == "foundry" else ""),
              ("Přístupový klíč", key_field, masked),
              ("Model", "NAKUPY_MODEL", model))
    verified = redact_keys(config["NAKUPY_FOUNDRY_OK"], config)
    status = reading_status(configured, verified)
    if not configured:
        status += ", nové doklady se nepřečtou."
    if provider not in PRICE:
        label = redact_keys(provider, config)
        status = status_word(False, f"Neznámý poskytovatel čtení {label}, doklady se nečtou.")
    elif model not in PRICE[provider]:
        label = redact_keys(model, config)
        status = status_word(False, f"Model {label} není schválený, doklady se nečtou.")
    rows = [("Stav", status)]
    for label, k, value in fields:
        value = E(redact_keys(value, config) or "–")
        val = f'<span class="model">{value}</span>' if k == "NAKUPY_MODEL" else value
        if k in sources or k == "NAKUPY_PROVIDER":
            val += f' <span class="mute">({labels[sources.get(k, "default")]})</span>'
        rows.append((label, val))
    try:
        limit, source = daily_limit_setting()
        limit_value = money(limit, "USD")
    except ValueError:
        limit, source = None, "env" if DAILY_LIMIT_ENV in os.environ else "gui"
        limit_value = '<span class="r-chyba">Neplatná hodnota, placené čtení i hledání jsou zastavené.</span>'
    rows.append(("Denní strop", f'{limit_value} <span class="mute">({labels[source]})</span>'))
    limit_editor = ""
    if source != "env":
        limit_editor = f"""<form method="post" action="/admin/strop#foundry">
{field('strop', 'Denní strop v USD', limit, hint='0 zastaví placené čtení i hledání fotek.')}
<div class="akce"><button class="btn">Uložit strop</button></div></form>"""
    editor = ""
    if "env" not in sources.values():
        offered = set()
        for selected, prices in PRICE.items():
            saved = config[f"NAKUPY_{selected.upper()}_MODELS"].split(",")
            offered.update(m for m in prices if saved == [""] or m in saved)
        models = dict.fromkeys(m for prices in PRICE.values() for m in prices if m in offered)
        hint = "<small>Nech prázdné a zůstane dosavadní klíč.</small>"
        editor = f"""<form method="post" action="/admin/foundry#foundry" class="cteni-form" novalidate>
<fieldset class="pole"><legend>Kdo čte doklady</legend><div class="segment">
<label><input type="radio" name="NAKUPY_PROVIDER" value="foundry"{' checked' if provider == 'foundry' else ''}><span>Azure AI Foundry</span></label>
<label><input type="radio" name="NAKUPY_PROVIDER" value="openai"{' checked' if openai else ''}><span>OpenAI</span></label>
</div><small>Čte vždy jen jeden. Klíč toho druhého zůstane uložený pro případ, že přepneš zpátky.</small></fieldset>
<div class="cteni-foundry">
{field('AZURE_FOUNDRY_ENDPOINT', 'Adresa služby Azure AI Foundry', redact_keys(endpoint, config, ''), 'url', 'Najdeš ji v portálu Azure AI Foundry u svého projektu. Začíná https://')}
<div class="pole"><label for="f-foundry-key">Přístupový klíč</label>
<input id="f-foundry-key" name="AZURE_FOUNDRY_KEY" type="password" autocomplete="new-password">
{hint if config["AZURE_FOUNDRY_KEY"] else ''}</div></div>
<div class="cteni-openai">
<div class="pole"><label for="f-openai-key">Přístupový klíč OpenAI</label>
<input id="f-openai-key" name="NAKUPY_OPENAI_KEY" type="password" autocomplete="new-password">
<small>Adresa je pevná, nic nevyplňuješ. platform.openai.com → API keys.</small>
{hint if sources.get("NAKUPY_OPENAI_KEY") == "gui" else ''}</div></div>
<div class="pole"><label for="f-NAKUPY_MODEL">Model</label><select name="NAKUPY_MODEL" id="f-NAKUPY_MODEL">
{"".join(opt(m, m, model) for m in models if redact_keys(m, config) == m)}</select><small>Čte doklady a hledá fotky věcí.</small></div>
<button class="btn btn-hlavni">Ověřit a uložit</button></form>"""
    # Stejná cesta s kotvou nestačí: prohlížeč může zůstat ve starém dokumentu.
    running = CODE is not None and UPDATE_RUNNING.is_set()
    reload_url = UPDATE_ANCHOR.replace("#", f"?reload={secrets.token_hex(8)}#", 1) if running else ""
    noscript = f'<noscript><meta http-equiv="refresh" content="30; url={E(reload_url)}"></noscript>' if reload_url else ""
    body = f"""{update_panel(update_offer, update_msg, reload_url)}
<section class="sekce" id="foundry"><h2>Čtení dokladů</h2>{foundry_msg}
<div class="karta karta-dvoje"><div>{facts(rows)}{limit_editor}</div>{editor}</div></section>
<section class="sekce" id="osoby"><h2>Kdo nahrává doklady</h2>
{msg if msg_target.startswith('osoba-') and not any(msg_target == f"osoba-{u['id']}" for u in users) else ''}
<p class="mute">Tyhle osoby se nabízí při nahrání dokladu. Skrytá osoba
se nenabízí, její doklady a věci zůstanou. Do Správy se přihlašuje jen správce.</p>{tr}
<form class="karta karta-pridat" id="pridat-osobu" method="post" action="/admin/uzivatel#pridat-osobu">
{msg if msg_target == 'pridat-osobu' else ''}<h3>Přidat osobu</h3>
{field('name', 'Jméno', '', hint='Tak, jak se má ukázat při nahrávání, třeba „Jana“.')}
<details><summary class="btn btn-tichy btn-mala">Bude to správce?</summary><div class="mrizka-2">
{field('email', 'E-mail (přihlašovací jméno)', '', 'email')}
<div class="pole"><label for="f-pw">Heslo</label><input id="f-pw" type="password" name="pw" minlength="8" autocomplete="new-password"><small>Aspoň 8 znaků. Vyplň jen u správce, ostatní heslo nepotřebují.</small></div></div></details>
<button class="btn btn-hlavni">Přidat</button></form></section>
<section class="sekce" id="kategorie"><h2>Kategorie</h2>{msg if msg_target == 'kategorie' else ''}
<div class="tabulka-obal"><table class="tabulka"><tr><th>Název</th><th>Věcí</th></tr>{ctr}
<tr><td><form method="post" action="/admin/kategorie#kategorie" class="radek-form">
<input name="name" placeholder="Nová kategorie" aria-label="Nová kategorie" required><button class="btn btn-mala">Přidat</button>
</form></td><td></td></tr></table></div></section>"""
    return admin_shell("Správa", body, admin, head_extra=noscript)


CHECK_FAILURES = {}
CHECK_LOCK = threading.Lock()


def checks():
    """Kontroly bez sítě a čtení logu; počet rozpracovaných dokladů ze stejného DB spojení."""
    failures = {}
    pending = 0
    try:
        uri = "file:" + urllib.parse.quote(os.path.abspath(db_path())) + "?mode=rw"
        with contextlib.closing(sqlite3.connect(uri, uri=True, timeout=1)) as probe:
            probe.execute("begin immediate")
            pending = probe.execute("select count(*) from invoices where state='pending'").fetchone()[0]
            probe.rollback()
    except sqlite3.Error as exc:
        failures["db"] = type(exc).__name__
    try:
        for sub in ("faktury", "img"):
            p = os.path.join(DATA, sub)
            mode = os.stat(p).st_mode
            if not stat.S_ISDIR(mode):
                raise NotADirectoryError
            if not mode & 0o222 or not os.access(p, os.W_OK | os.X_OK):
                raise PermissionError
    except OSError as exc:
        failures["dirs"] = type(exc).__name__
    config, _ = settings(warn=False)
    provider = config["NAKUPY_PROVIDER"]
    foundry_ok = bool(provider == "openai" and config["NAKUPY_OPENAI_KEY"]
                      or provider == "foundry" and config["AZURE_FOUNDRY_ENDPOINT"] and config["AZURE_FOUNDRY_KEY"])
    if not foundry_ok:
        failures["foundry"] = "NotConfigured"
    verified = redact_keys(config["NAKUPY_FOUNDRY_OK"], config)
    try:
        free = shutil.disk_usage(DATA).free
        disk = f"{free / 1e9:.2f}".replace(".", ",") + "\u00a0GB"
        if free < 1e9:
            failures["disk"] = "LowDiskSpace"
    except OSError as exc:
        disk = "nezjištěno"
        failures["disk"] = type(exc).__name__
    with CHECK_LOCK:
        t = time.monotonic()
        for key, reason in failures.items():
            if t - CHECK_FAILURES.get(key, float("-inf")) >= 600:
                CHECK_FAILURES[key] = t
                log.warning("provoz: kontrola %s selhala (%s)", key, reason)
    labels = {
        "db": "nedá se do ní zapisovat" if "db" in failures else "v pořádku",
        "dirs": "nedá se zapisovat" if "dirs" in failures else "v pořádku",
        "foundry": verified,
        "disk": disk,
    }
    return [(key, key not in failures, label) for key, label in labels.items()], pending


def ops_page(user, query):
    """Provoz pro správce: stavy faktur, věci bez fotky, náklady LLM a konec logu (nejnovější nahoře)."""
    results, _ = checks()
    labels = {"db": "Databáze", "dirs": "Úložiště dokladů a fotek", "disk": "Volné místo"}
    status_rows = [("Verze", E(VERSION)), ("Spuštěno", cz_time(STARTED))]
    status_rows.extend((labels[key], status_word(ok, value)) for key, ok, value in results if key in labels)
    if UPDATE_API != GITHUB_API:
        status_rows.append(("Zdroj aktualizací", status_word(False, "Aktualizace se hledají v testovacím zdroji, ne na GitHubu")))
    only, since, text = (query.get(key, [""])[0] for key in ("jen", "od", "text"))
    config, _ = settings(warn=False)
    since = dt.date.fromisoformat(since).isoformat() if date_or_none(since) else ""
    text = text.strip()[:300]
    with db() as c:
        states = dict(c.execute("select state, count(*) from invoices group by state").fetchall())
        spent = daily_spend(c)
        cost = c.execute("select coalesce(sum(usd),0), coalesce(sum(case when uploaded>=? then usd end),0) from invoices",
                         (dt.date.today().strftime("%Y-%m-01"),)).fetchone()
        errs = c.execute("select v.id, v.orig_name, v.error, u.name from invoices v join users u on u.id=v.user_id "
                         "where state='error' order by v.id desc").fetchall()
        noimg = c.execute("select i.id, i.name, u.name owner from items i join users u on u.id=i.user_id "
                          f"join invoices v on v.id=i.invoice_id where i.image is null and {SELECTED} order by i.id desc").fetchall()
    today = money(spent, "USD", decimals=2)
    try:
        limit = daily_limit()  # před čtením logu, aby se ukázalo i právě vzniklé varování
    except ValueError as exc:
        today += " · " + status_word(False, f"{exc} — placená volání jsou zastavená")
    else:
        today += f' z denního stropu {money(limit, "USD")}'
    levels = {"WARNING": "warn", "ERROR": "no", "CRITICAL": "no"}
    entries = deque(maxlen=300)
    needle = text.casefold()
    try:
        with open(os.path.join(DATA, "app.log"), encoding="utf-8", errors="replace") as f:
            for line in f:
                # V přehledu bez řádků tracebacku; celý je ke stažení.
                if not line[:4].isdigit() or line[:10] < since or (needle and needle not in line.casefold()):
                    continue
                parts = line.split(maxsplit=3)
                cls = levels.get(parts[2], "") if len(parts) >= 3 else ""
                if cls or not only:
                    entries.append((line.rstrip("\n"), cls))
    except OSError:
        entries.clear()
    rows = "".join(f'<div class="{cls}">{E(redact_keys(line, config))}</div>' for line, cls in reversed(entries))
    reading = [("Stav", reading_status(ok, value)) for key, ok, value in results if key == "foundry"]
    reading.extend([("Dnes", today),
                    ("Tento měsíc", money(cost[1], "USD", decimals=2)), ("Celkem", money(cost[0], "USD", decimals=2))])
    err = ""
    for r in errs:
        raw = redact_keys(r["error"] or "", config, "…")
        err += (f'<li><a href="/faktura/{r["id"]}">{E(r["orig_name"] or str(r["id"]))}</a> ({E(r["name"])}): '
                f'{E(invoice_error(r["error"]))}<small><code>{E(redact_diagnostic(raw))}</code></small></li>')
    ni = "".join(f'<li><a href="/vec/{r["id"]}">{E(r["name"])}</a></li>' for r in noimg)
    body = f"""<section class="sekce"><h2>Stav aplikace</h2>
<div class="karta karta-dvoje"><div><h3>Aplikace</h3>{facts(status_rows)}</div>
<div><h3>Čtení dokladů</h3>{facts(reading)}</div></div>
<div class="prehled"><div><b>{states.get('ok', 0)}</b><span>dokladů přečteno</span></div>
<div><b>{states.get('pending', 0)}</b><span>čte se právě</span></div>
<div><b class="{'r-chyba' if errs else ''}">{states.get('error', 0)}</b><span>nepřečteno (chyba)</span></div>
<div><b>{len(noimg)}</b><span>věcí bez fotky</span></div></div></section>
{f'<section class="sekce"><h2>Doklady s chybou</h2><div class="karta"><ul class="chyby-dokladu">{err}</ul></div></section>' if errs else ''}
{f'<section class="sekce"><h2>Věci bez fotky</h2><div class="karta"><ul class="veci-bez-fotky">{ni}</ul></div></section>' if noimg else ''}
<section class="sekce" id="log"><h2>Záznam událostí</h2>
<form class="karta" action="/admin/provoz#log" method="get">
<div class="filtr-pole">{field('od', 'Od data', since, 'date')}{field('text', 'Text nebo kód chyby', redact_keys(text, config))}
<fieldset class="pole filtr-logu"><legend>Co ukázat</legend><div class="segment">
<label><input type="radio" name="jen" value=""{"" if only else " checked"}><span>Vše</span></label>
<label><input type="radio" name="jen" value="chyby"{" checked" if only else ""}><span>Jen varování a chyby</span></label>
</div></fieldset></div><div class="akce"><button class="btn btn-hlavni">Ukázat</button>
<a class="btn" href="/admin/provoz/log">Stáhnout celý log</a></div></form>
<div class="log">{rows or 'Žádné záznamy pro tento filtr.'}</div>
<p class="mute">Celý záznam je v souboru <code>app.log</code> ve složce s daty (v Dockeru <code>/data/app.log</code>).</p></section>"""
    return admin_shell("Provoz", body, user, "/admin/provoz")


def login_page(msg="", setup=False):
    extra = """<h1>První spuštění</h1><p>Založ účet správce. Správce nastavuje čtení dokladů, spravuje osoby a jako jediný může mazat.
Tahle stránka se ukáže jen jednou, potom se správce jen přihlašuje.</p>
<div class="pole"><label for="f-name">Jméno</label><input id="f-name" name="name" required maxlength="60" autocomplete="name" autofocus></div>""" if setup else ""
    hint = "Aspoň 8 znaků." if setup else "Přihlášení je jen pro správce. Věci a doklady najdeš i bez něj."
    remember = "" if setup else ('<label class="zatrzitko"><input type="checkbox" name="zapamatovat" value="1" checked>'
                                 ' Zůstat přihlášený na tomhle zařízení</label>')
    back = "" if setup else '<p class="prihlaseni-zpet"><a href="/">← Zpět na věci</a></p>'
    body = f"""<form class="cedulka" method="post" action="{'/prvni-spusteni' if setup else '/prihlasit'}">
<div class="logo"><img src="/static/logo.svg" alt=""><span><b>Nákupy</b><small>rodinný šuplík</small></span></div>{msg}
{extra}<div class="pole"><label for="f-email">E-mail</label><input id="f-email" type="email" name="email" required autocomplete="username"{'' if setup else ' autofocus'}></div>
<div class="pole"><label for="f-pw">Heslo</label><input id="f-pw" type="password" name="pw" required
autocomplete="{'new-password' if setup else 'current-password'}"{' minlength="8"' if setup else ''}>
<small>{hint}</small></div>{remember}
<button class="btn btn-hlavni">{'Založit správce' if setup else 'Otevřít Správu'}</button></form>{back}"""
    return page("První spuštění" if setup else "Přihlášení", body, bare=True)


# ---------- HTTP ----------

CLIENT_ERRORS = {}
CLIENT_ERRORS_LOCK = threading.Lock()
CLIENT_ERRORS_SWEEP = 0


def client_text(value, limit):
    return "".join(c for c in value if c.isprintable())[:limit].strip()


def client_path(value):
    try:
        url = urllib.parse.urlsplit(value)
    except ValueError:
        return "-"
    if url.scheme not in ("", "http", "https") or not url.path.startswith("/"):
        return "-"
    return client_text(url.path, 200)


def parse_form(handler):
    n = int(handler.headers.get("Content-Length") or 0)
    if n > 100_000_000:
        raise ValueError("Příliš velký požadavek (max 100 MB najednou)")
    body = handler.rfile.read(n)
    ctype = handler.headers.get("Content-Type", "")
    if ctype.startswith("multipart/form-data"):
        msg = BytesParser(policy=email_policy).parsebytes(b"Content-Type: " + ctype.encode() + b"\r\n\r\n" + body)
        out = {}
        for part in msg.iter_parts():
            name = part.get_param("name", header="content-disposition")
            data = part.get_payload(decode=True) or b""
            if part.get_filename() is not None:
                out.setdefault(name, []).append((part.get_filename(), data))
            else:
                out[name] = data.decode("utf-8")
        return out
    return {k: v[0] for k, v in urllib.parse.parse_qs(body.decode("utf-8"), keep_blank_values=True).items()}


def num(s):
    s = (s or "").replace(" ", "").replace(",", ".")
    return float(s) if s else None


def date_or_none(s):
    return s if s and warranty_end(s, 0) else None


def sniff(data):
    for magic, mime, ext in SNIFF:
        if data.startswith(magic) and (ext != "webp" or data[8:12] == b"WEBP"):
            return mime, ext
    return None


FORM_INCOMPLETE = "Formulář přišel neúplný. Načti stránku znovu a zkus to ještě jednou."
FORM_ERRORS = {
    "datum události nesmí být v budoucnosti": "Datum nemůže být v budoucnosti. Vyber dnešní nebo starší den.",
    "neplatné datum události": "Datum se nedá přečíst. Vyber ho v kalendáři.",
    "poznámka smí mít nejvýš 1000 znaků": "Poznámka je moc dlouhá, zkrať ji na 1000 znaků.",
    "chybí aktivní osoba, vyber jméno ze seznamu": "Vyber, kdo událost zapisuje.",
    "chybí, kdo doklad nahrává. Vrať se, vyber jméno a pak soubor": "Nejdřív vyber, kdo doklad nahrává, a pak soubor.",
    "není vybraný žádný soubor": "Žádný soubor nepřišel. Vyber ho znovu.",
    "fotka musí být JPG, PNG nebo WEBP do 20 MB": "Fotka musí být JPG, PNG nebo WEBP a mít nejvýš 20 MB.",
    "název nesmí být prázdný": "Název věci nesmí být prázdný.",
    "tahle osoba v seznamu není": "Tahle osoba už v seznamu není. Vyber jinou.",
    "jméno nesmí být prázdné": "Vyplň jméno.",
    "správce potřebuje e-mail (přihlašovací jméno)": "Správce potřebuje e-mail, tím se přihlašuje.",
    "heslo musí mít aspoň 8 znaků": "Heslo musí mít aspoň 8 znaků.",
    "heslo má jen správce": "Heslo může mít jen správce.",
    "osoba neexistuje": "Tahle osoba už neexistuje.",
    "doklad se mezitím změnil": "Doklad se mezitím změnil. Otevři ho a vyber věci znovu.",
}


def form_error(exc):
    if not isinstance(exc, ValueError):
        return FORM_INCOMPLETE
    text = str(exc)
    if text.startswith("„") and text.endswith("“ už v seznamu je, zvol jiné jméno"):
        return text.removesuffix(", zvol jiné jméno") + ". Zvol jiné jméno, třeba s příjmením."
    return FORM_ERRORS.get(text, FORM_INCOMPLETE)


def redact_diagnostic(message):
    message = re.sub(r"""(?i)(?:[a-z][a-z0-9+.-]*:)?//[^\s<>"']+|[?&#][^\s<>"']+""", "…", message)
    return re.sub(r"""(?i)\b(password|heslo|passwd|pw|api[-_ ]?key|token|secret|authorization)\s*[:=]\s*"""
                  r"""(?:"[^"]*"|'[^']*'|(?:bearer\s+)?\S+)""", r"\1=…", message)


class H(BaseHTTPRequestHandler):
    def send(self, code, body=b"", ctype="text/html; charset=utf-8", loc=None, headers=(), cache="private, no-cache"):
        self.send_response(code)
        self.send_header("X-Request-Id", REQUEST.rid)
        if loc:
            self.send_header("Location", loc)
        for k, v in headers:
            self.send_header(k, v)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", cache)
        self.end_headers()
        self.wfile.write(body)

    def html(self, s, code=200):
        if s:
            return self.send(code, s.encode())
        return self.problem(404, "Tohle v šuplíku není", "Tuhle stránku jsem nenašel. Zkus věc nebo doklad vyhledat znovu.")

    def problem(self, code, title, message, *, back=None, details="", headers=()):
        back_link = (f'<a class="btn" href="{E(back)}" onclick="if(history.length>1){{history.back();return false}}">← Zpět k formuláři</a>'
                     if back else "")
        home_label = "Na věci" if back else "← Zpět na věci"
        body = (f'<h1>{E(title)}</h1><div class="zprava chyba"><div><p>{E(message)}</p>{details}</div></div>'
                f'<div class="akce">{back_link}<a class="btn btn-tichy" href="/">{home_label}</a></div>')
        return self.send(code, page(title, body, self.user).encode(), headers=headers)

    def token(self, name="s"):
        try:
            ck = http.cookies.SimpleCookie(self.headers.get("Cookie", ""))
        except http.cookies.CookieError:
            return None
        return ck[name].value if name in ck else None

    def auth(self):
        """Přihlášený správce, jinak None. Věci a doklady přihlášení nepotřebují."""
        with db() as c:
            self.user = session_user(c, self.token())
        return self.user

    def who(self):
        """Kdo akci provedl, pro log: správce, nebo IP (bez přihlášení)."""
        if getattr(self, "user", None):
            return f"správce {self.user['id']}"
        return f"ip {client_ip(self.client_address[0], self.headers.get('X-Forwarded-For'))}"

    def cookie(self, value, max_age, name="s"):
        secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
        age = f"; Max-Age={max_age}" if max_age is not None else ""  # None = session cookie
        return ("Set-Cookie", f"{name}={value}; Path=/; HttpOnly; SameSite=Lax{age}{secure}")

    def do_GET(self):
        self.guard(self.get)

    def do_POST(self):
        self.guard(self.post)

    def guard(self, fn):
        """Neošetřená chyba při požadavku: do logu (cesta, uživatel, traceback) a uživateli srozumitelná 500."""
        REQUEST.rid = secrets.token_hex(4)
        self.user = None
        try:
            path = urllib.parse.urlsplit(self.path).path
            if path != "/health" and not path.startswith("/static/") and not (
                    self.command == "POST" and path == "/chyba-klienta"):
                with db() as c:
                    initialized = c.execute(HAS_ADMIN).fetchone() is not None
                if path == "/prvni-spusteni":
                    if initialized:
                        log.warning("první spuštění odmítnuto: správce už existuje, %s", self.who())
                        return self.send(303, loc="/prihlasit")
                    if self.command == "GET":
                        return self.html(login_page(setup=True))
                elif not initialized:
                    return self.send(303, loc="/prvni-spusteni")
            fn()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            log.exception("HTTP %s %s, %s: neošetřená chyba", self.command,
                          re.split(r"[?#]", self.path, maxsplit=1)[0], self.who())
            try:
                self.problem(500, "Něco se pokazilo",
                             f"Zkus to znovu. Když to nepůjde, řekni správci kód {REQUEST.rid}. Najde ho v Provozu.")
            except Exception:
                pass
        finally:
            del REQUEST.rid

    def get(self):
        u = urllib.parse.urlsplit(self.path)
        if u.path == "/health":
            results, pending = checks()
            flags = {key: ok for key, ok, _ in results}
            status = "fail" if not (flags["db"] and flags["dirs"]) else "ok" if all(flags.values()) else "warn"
            body = json.dumps({"status": status, "checks": flags, "pending": pending, "since": STARTED,
                               "version": VERSION, "updating": CODE is not None and UPDATE_RUNNING.is_set()})
            return self.send(503 if status == "fail" else 200, body.encode(), "application/json", cache="no-store")
        m = re.fullmatch(r"/static/((?:fonts/)?[\w-]+\.(css|svg|woff2))", u.path)  # [\w-] = bez teček a lomítek, žádné ../
        if m:
            p = os.path.join(STATIC, m.group(1))
            if not os.path.isfile(p):
                return self.html(None)
            ct = {"css": "text/css; charset=utf-8", "svg": "image/svg+xml", "woff2": "font/woff2"}[m.group(2)]
            return self.send(200, open(p, "rb").read(), ct, cache="public, max-age=604800")
        self.auth()
        if u.path == "/prihlasit":
            return self.send(303, loc="/admin") if self.user else self.html(login_page())
        if u.path in ("/ucet", "/admin", "/admin/provoz", "/admin/provoz/log", "/admin/o-aplikaci") and not self.user:
            return self.send(303, loc="/prihlasit")
        m = re.fullmatch(r"/(vec|faktura|img|soubor)/(\d+)", u.path)
        if u.path == "/":
            pref = self.token("osoba")
            return self.html(index(self.user, urllib.parse.parse_qs(u.query), pref))
        if u.path == "/faktury":
            return self.html(invoices_page(self.user))
        if u.path == "/ucet":
            return self.html(account_page(self.user))
        if u.path == "/admin":
            updating = CODE is not None and UPDATE_RUNNING.is_set()
            self.html(admin_page(self.user))
            if updating:
                UPDATE_PAGE_SENT.set()
            return
        if u.path == "/admin/provoz":
            return self.html(ops_page(self.user, urllib.parse.parse_qs(u.query)))
        if u.path == "/admin/o-aplikaci":
            return self.html(about_page(self.user))
        if u.path == "/admin/provoz/log":
            try:
                with open(os.path.join(DATA, "app.log"), "rb") as f:
                    body = f.read()
            except FileNotFoundError:
                return self.html(page("Záznam zatím nevznikl", '<h1>Záznam zatím nevznikl</h1><p>Zkus to později.</p>'
                                      '<p><a href="/admin/provoz">← Zpět na provoz</a></p>', self.user, active="sprava"), 404)
            body = redact_keys(body.decode("utf-8", "replace"), settings(warn=False)[0]).encode()
            return self.send(200, body, "text/plain; charset=utf-8",
                             headers=[("Content-Disposition", 'attachment; filename="app.log"')], cache="no-store")
        claim = re.fullmatch(r"/vec/(\d+)/reklamace", u.path)
        if claim:
            event_id = urllib.parse.parse_qs(u.query, keep_blank_values=True).get("udalost", [None])[0]
            if event_id is not None and not event_id.isdigit():
                return self.html(None)
            return self.html(claim_page(self.user, int(claim.group(1)), event_id))
        if not m:
            return self.html(None)
        kind, oid = m.group(1), int(m.group(2))
        if kind == "vec":
            return self.html(item_page(self.user, oid, self.token("osoba"),
                                      urllib.parse.parse_qs(u.query).get("otevrit", [""])[0]))
        if kind == "faktura":
            return self.html(invoice_page(self.user, oid))
        with db() as c:
            row = get_item(c, oid) if kind == "img" else get_invoice(c, oid)
        if kind == "img" and row and row["image"]:
            p = os.path.join(DATA, "img", row["image"])
            ext = row["image"].rsplit(".", 1)[-1]
            return self.send(200, open(p, "rb").read(), f"image/{'jpeg' if ext == 'jpg' else ext}")
        if kind == "soubor" and row:
            fn = row["orig_name"] or row["file"]
            disp = "attachment" if "dl" in urllib.parse.parse_qs(u.query) else "inline"
            return self.send(200, open(os.path.join(DATA, "faktury", row["file"]), "rb").read(), row["mime"],
                             headers=[("Content-Disposition", f"{disp}; filename*=UTF-8''{urllib.parse.quote(fn)}")])
        self.html(None)

    def same_origin(self):
        src = self.headers.get("Origin") or self.headers.get("Referer") or ""
        return urllib.parse.urlsplit(src).netloc == self.headers.get("Host")

    def post(self):
        path = urllib.parse.urlsplit(self.path).path
        if not self.same_origin():
            log.warning("POST %s odmítnut: cizí původ", path)
            return self.problem(403, "Formulář jsem neuložil",
                                "Formulář přišel z jiné stránky, proto jsem ho neuložil. Načti stránku znovu a zkus to ještě jednou.")
        if path == "/chyba-klienta":
            return self.client_error()
        if path == "/admin/strop":
            size = self.headers.get("Content-Length", "")
            if not re.fullmatch(r"[0-9]{1,4}", size) or int(size) > 4096:
                log.warning("POST %s odmítnut: neplatná délka formuláře", path)
                return self.problem(400, "Formulář jsem neuložil", FORM_INCOMPLETE)
        try:
            form = parse_form(self)
        except ValueError as exc:
            if path == "/nahrat":
                size = self.headers.get("Content-Length", "")
                log.warning("nahrání: odmítnut požadavek při čtení formuláře (%s B, limit 100000000 B, %s), %s",
                            size if size.isascii() and size.isdecimal() and len(size) <= 20 else "-",
                            type(exc).__name__, self.who())
            return self.problem(413, "Nahrávané soubory jsou moc velké",
                                "Najednou jde nahrát nejvýš 100\u00a0MB. Vyber méně souborů a nahraj je postupně.")
        if path == "/prvni-spusteni":
            uid = None
            try:
                with db() as c:
                    c.execute("begin immediate")
                    if not c.execute(HAS_ADMIN).fetchone():
                        name, email, pw = (form.get(k, "") for k in ("name", "email", "pw"))
                        if not all(isinstance(v, str) for v in (name, email, pw)):
                            raise ValueError("Vyplň jméno, e-mail a heslo.")
                        uid = set_admin(email, person_name(c, name), pw, c)
                        token = new_session(c, uid)
            except ValueError as exc:
                log.warning("POST %s, %s: %r", path, self.who(), exc)
                return self.problem(400, "Tohle se nepodařilo uložit", form_error(exc), back=path)
            if uid is None:
                log.warning("první spuštění odmítnuto: správce už existuje, %s", self.who())
                return self.send(303, loc="/prihlasit")
            log.info("první spuštění: správce %s, %s", uid, self.who())
            return self.send(303, loc="/admin#foundry", headers=[self.cookie(token, None)])
        if path == "/prihlasit":
            return self.login(form)
        self.auth()
        try:
            if CODE is not None and (path == "/nahrat" or re.fullmatch(r"/faktura/\d+/znovu", path)):
                # Zápis pending + commit nesmí proklouznout mezi kontrolou fronty a execv.
                if not UPDATE_LOCK.acquire(blocking=False):
                    return self.problem(409, "Teď to nejde uložit",
                                        "Právě se aktualizuje aplikace nebo ukládá doklad. Zkus to za minutu znovu.")
                try:
                    return self.route(path, form)
                finally:
                    UPDATE_LOCK.release()
            self.route(path, form)
        except (ValueError, KeyError) as exc:
            log.warning("POST %s, %s: %r", path, self.who(), exc)
            match = re.match(r"^/(?:vec|faktura)/\d+/", path)
            back = match[0].rstrip("/") if match else "/admin" if path.startswith("/admin/") else "/ucet" if path == "/ucet" else "/"
            self.problem(400, "Tohle se nepodařilo uložit", form_error(exc), back=back)

    def client_error(self):
        global CLIENT_ERRORS_SWEEP
        try:
            n = int(self.headers.get("Content-Length", ""))
        except ValueError:
            return self.send(400)
        if n > 2048:
            return self.send(413)
        if n <= 0:
            return self.send(400)
        try:
            data = json.loads(self.rfile.read(n))
        except (ValueError, RecursionError):
            return self.send(400)
        if not isinstance(data, dict) or data.keys() != {"message", "page", "file", "line"} \
                or not all(isinstance(data[k], str) for k in ("message", "page", "file")) \
                or type(data["line"]) is not int or not 0 <= data["line"] <= 2**31 - 1:
            return self.send(400)
        ip = client_ip(self.client_address[0], self.headers.get("X-Forwarded-For"))
        with CLIENT_ERRORS_LOCK:
            t = time.monotonic()
            cutoff = t - 3600
            if t >= CLIENT_ERRORS_SWEEP:
                for expired in [k for k, times in CLIENT_ERRORS.items() if times[-1] <= cutoff]:
                    del CLIENT_ERRORS[expired]
                CLIENT_ERRORS_SWEEP = t + 3600
            times = [hit for hit in CLIENT_ERRORS.get(ip, ()) if hit > cutoff]
            blocked = len(times) >= 20
            if not blocked:
                CLIENT_ERRORS[ip] = times + [t]
        if blocked:
            return self.send(429)
        message = client_text(data["message"], 2048)
        # Chybová zpráva může sama obsahovat URL nebo parametry. Nepřebírat celé URL ani hodnoty.
        message = redact_diagnostic(redact_keys(message, settings(warn=False)[0], "…"))
        log.warning("prohlížeč: %s (stránka %s, soubor %s, řádek %d)", message[:300] or "-",
                    client_path(data["page"]), client_path(data["file"]), data["line"])
        return self.send(204)

    def login(self, form):
        ip = client_ip(self.client_address[0], self.headers.get("X-Forwarded-For"))
        if login_blocked(ip):
            log.warning("přihlášení: blokováno po 10 neúspěších, ip %s", ip)
            return self.html(login_page('<p class="zprava chyba">Příliš mnoho pokusů, zkus to za 15 minut.</p>'), 429)
        headers = []
        with db() as c:
            u = c.execute("select * from users where email=? and active=1 and is_admin=1 and pw is not null",
                          (form.get("email", "").strip().lower(),)).fetchone()
            if u and check_pw(form.get("pw", ""), u["pw"]):
                days = REMEMBER_DAYS if form.get("zapamatovat") else SESSION_DAYS
                token = secrets.token_urlsafe(32)
                exp = (dt.datetime.now() + dt.timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
                inserted = c.execute(
                    "insert into sessions select ?,?,? where exists "
                    "(select 1 from users where id=? and pw=? and active=1 and is_admin=1)",
                    (tok_hash(token), u["id"], exp, u["id"], u["pw"])).rowcount
                if inserted == 0:
                    log.warning("přihlášení: účet se změnil během ověření, správce %s", u["id"])
                else:
                    c.execute("delete from sessions where expires<?", (now(),))
                    log.info("přihlášení: správce %s z %s%s", u["id"], ip, ", trvalé" if form.get("zapamatovat") else "")
                    headers = [self.cookie(token, days * 86400 if form.get("zapamatovat") else None)]
        if headers:
            return self.send(303, loc="/admin", headers=headers)
        FAILS[ip].append(time.time())
        log.warning("přihlášení: neúspěch z %s", ip)
        self.html(login_page('<p class="zprava chyba">Špatný e-mail nebo heslo.</p>'), 401)

    def route(self, path, form):
        """Bez přihlášení: nahrát a opravovat. Jen správce: mazání, Správa, účet, odhlášení."""
        m = re.fullmatch(r"/(vec|faktura)/(\d+)/([\w-]+)", path)
        if not self.user and (path in ("/odhlasit", "/ucet") or path.startswith("/admin/") or (m and m.group(3) in ("smazat", "udalost-smazat"))):
            log.warning("POST %s odmítnut: jen pro správce, %s", path, self.who())
            return self.send(303, loc="/prihlasit")
        if path == "/odhlasit":
            with db() as c:
                c.execute("delete from sessions where token=?", (tok_hash(self.token() or ""),))
            log.info("odhlášení: správce %s", self.user["id"])
            return self.send(303, loc="/", headers=[self.cookie("", 0)])
        if path == "/nahrat":
            return self.upload(form)
        if path == "/ucet":
            uid = self.user["id"]
            if not check_pw(form["old"], self.user["pw"]):
                return self.html(account_page(self.user, '<p class="zprava chyba">Současné heslo nesedí.</p>'))
            with db() as c:
                if len(form["new"]) < 8:
                    raise ValueError("heslo musí mít aspoň 8 znaků")
                c.execute("update users set pw=? where id=?", (hash_pw(form["new"]), uid))
                log.info("účet: správce %s si změnil heslo", uid)
                c.execute("delete from sessions where user_id=? and token<>?", (uid, tok_hash(self.token())))
            return self.html(account_page(self.user, '<p class="zprava">Heslo změněno, ostatní zařízení jsou odhlášena.</p>'))
        if path.startswith("/admin/"):
            return self.admin(path, form)
        if not m:
            return self.html(None)
        kind, oid, action = m.group(1), int(m.group(2)), m.group(3)
        loc, headers = f"/{kind}/{oid}", []
        # Připravit odpověď v transakci, odeslat až po úspěšném commitu při opuštění with.
        with db() as c:
            if kind == "vec":
                i = c.execute("select * from items where id=?", (oid,)).fetchone()
                if i and action not in ("udalost", "udalost-smazat"):
                    log.info("věc %s: %s, %s", oid, action, self.who())
                if not i:
                    loc = None
                elif action == "udalost":
                    kind, date, note, osoba = (form.get(k, "") for k in ("kind", "date", "note", "osoba"))
                    if not all(isinstance(v, str) for v in (kind, date, note, osoba)):
                        raise ValueError("událost potřebuje textová pole")
                    if kind not in EVENTS:
                        raise ValueError("neplatný druh události")
                    date = date_or_none(date)
                    if not date:
                        raise ValueError("neplatné datum události")
                    date = dt.date.fromisoformat(date).isoformat()
                    if date > dt.date.today().isoformat():
                        raise ValueError("datum události nesmí být v budoucnosti")
                    if len(note) > 1000:
                        raise ValueError("poznámka smí mít nejvýš 1000 znaků")
                    p = c.execute("select id from users where id=? and active=1",
                                  (osoba if osoba.isdecimal() else "",)).fetchone()
                    if not p:
                        raise ValueError("chybí aktivní osoba, vyber jméno ze seznamu")
                    eid = c.execute("insert into events(item_id,user_id,date,kind,note,created) values(?,?,?,?,?,?)",
                                    (oid, p["id"], date, kind, note or None, now())).lastrowid
                    log.info("věc %s: událost %s, id %s, osoba %s, %s", oid, kind, eid, p["id"], self.who())
                    loc = f"/vec/{oid}/reklamace?udalost={eid}" if kind == "reklamace" else f"/vec/{oid}"
                    headers = [self.cookie(p["id"], 365 * 86400, "osoba")]
                elif action == "udalost-smazat":
                    eid = form.get("udalost", "")
                    e = c.execute("select * from events where id=? and item_id=?", (eid, oid)).fetchone() \
                        if isinstance(eid, str) and eid.isdigit() else None
                    if not e:
                        loc = None
                    else:
                        c.execute("delete from events where id=? and item_id=?", (e["id"], oid))
                        log.info("věc %s: smazána událost %s, id %s, osoba %s, %s", oid, e["kind"], e["id"], e["user_id"], self.who())
                elif action == "foto":
                    f = (form.get("foto") or [(None, b"")])[0][1]
                    kind = sniff(f)
                    if not kind or kind[1] == "pdf" or len(f) > MAX_FILE:
                        raise ValueError("fotka musí být JPG, PNG nebo WEBP do 20 MB")
                    name = f"{oid}.{kind[1]}"
                    if i["image"] and i["image"] != name:
                        rm("img", i["image"])
                    open(os.path.join(DATA, "img", name), "wb").write(f)
                    c.execute("update items set image=? where id=?", (name, oid))
                    log.info("obrázek %s: nahrán ručně (%d B)", oid, len(f))
                elif action == "najit-foto":
                    if claim_image(oid):
                        bg(fill_image, oid, [], [i["product_url"]])
                elif action == "upravit":
                    name = form["name"].strip()[:300]
                    if not name:
                        raise ValueError("název nesmí být prázdný")
                    c.execute("""update items set name=?, manufacturer=?, model=?, category_id=?, quantity=?,
                        price_vat=?, price_novat=?, warranty_end=?, product_url=?, description=?, specs=?, note=?
                        where id=?""", (name, form["manufacturer"].strip() or None, form["model"].strip() or None,
                                        int(form["category_id"]), num(form["quantity"]), num(form["price_vat"]),
                                        num(form["price_novat"]), date_or_none(form["warranty_end"]),
                                        url_or_none(form["product_url"].strip()), form["description"].strip() or None,
                                        form["specs"].strip() or None, form["note"].strip() or None, oid))
                elif action == "smazat":
                    if i["image"]:
                        rm("img", i["image"])
                    c.execute("delete from items where id=?", (oid,))
                    loc = "/"
            else:
                if action == "vyber":
                    c.execute("begin immediate")  # stav dokladu i id položek musí platit až do zápisu
                    v = get_invoice(c, oid, selection=True)
                else:
                    v = c.execute("select * from invoices where id=?", (oid,)).fetchone()
                if v and action != "vyber":
                    log.info("faktura %s: %s, %s", oid, action, self.who())
                if action == "vyber" and (not v or v["state"] == "pending"):
                    raise ValueError("doklad se mezitím změnil")
                elif not v:
                    loc = None
                elif action == "upravit":
                    date = date_or_none(form["purchase_date"])
                    c.execute("""update invoices set merchant=?, merchant_ico=?, number=?, purchase_date=?, total_vat=?,
                        total_novat=? where id=?""", (form["merchant"].strip() or None, form["merchant_ico"].strip() or None,
                                                      form["number"].strip() or None, date, num(form["total_vat"]),
                                                      num(form["total_novat"]), oid))
                    if form.get("prepocet") and date:
                        for i in c.execute("select id, warranty_months from items where invoice_id=?", (oid,)).fetchall():
                            c.execute("update items set warranty_end=? where id=?", (warranty_end(date, i[1] or 24), i[0]))
                    pid = int(form.get("osoba") or v["user_id"])
                    if pid != v["user_id"]:
                        if not c.execute("select 1 from users where id=? and active=1", (pid,)).fetchone():
                            raise ValueError("tahle osoba v seznamu není")
                        c.execute("update invoices set user_id=? where id=?", (pid, oid))
                        c.execute("update items set user_id=? where invoice_id=?", (pid, oid))
                        log.info("faktura %s: kdo nahrál %s → %s, %s", oid, v["user_id"], pid, self.who())
                elif action == "znovu":
                    if c.execute("update invoices set state='pending', error=null, attempts=0 "
                                 "where id=? and state<>'pending'", (oid,)).rowcount:
                        c.commit()  # worker musí vidět reset dřív, než si zapíše první pokus
                        bg(process, oid)
                        loc = "/"
                elif action == "vyber":
                    items = c.execute("select id, image, product_url, zarazeno from items where invoice_id=?", (oid,)).fetchall()
                    ids = {f'vec-{i["id"]}': i["id"] for i in items}
                    chosen = {k for k in form if isinstance(k, str) and k.startswith("vec-")}
                    generation = form.get("generace")
                    # I starý prázdný výběr smí potvrdit tentýž doklad, pokud už na něm vůbec nic nezbylo.
                    empty = (not items and not chosen and "vse" not in form and isinstance(generation, str)
                             and generation.startswith(v["file"] + ":"))
                    if not chosen <= ids.keys() or (generation != v["generation"] and not empty):
                        raise ValueError("doklad se mezitím změnil")
                    if "vse" in form:
                        chosen = ids.keys()
                    c.execute("update invoices set vybrat=0 where id=?", (oid,))
                    c.executemany("update items set zarazeno=? where id=?", [(int(k in chosen), i) for k, i in ids.items()])
                    with SEARCHING_LOCK:
                        photos = [(i["id"], i["product_url"]) for i in items if f'vec-{i["id"]}' in chosen
                                  and not i["zarazeno"] and not i["image"] and i["id"] not in SEARCHING]
                        c.commit()  # až potom smí worker číst a úspěch do logu
                        SEARCHING.update(i for i, _ in photos)
                    log.info("faktura %s: výběr, v šuplíku %d z %d věcí, vynecháno %s, %s", oid, len(chosen), len(ids),
                             sorted(ids[k] for k in ids.keys() - chosen), self.who())
                    for i, url in photos:
                        bg(fill_image, i, [], [url])
                    if v["vybrat"]:
                        loc = "/#vitrina"
                elif action == "smazat":
                    for i in c.execute("select image from items where invoice_id=? and image is not null", (oid,)):
                        rm("img", i[0])
                    c.execute("delete from invoices where id=?", (oid,))
                    rm("faktury", v["file"])
                    log.info("faktura %s smazána, %s", oid, self.who())
                    loc = "/faktury"
        return self.send(303, loc=loc, headers=headers) if loc else self.html(None)

    def upload(self, form):
        osoba = str(form.get("osoba", ""))
        with db() as c:
            p = c.execute("select id from users where id=? and active=1", (int(osoba) if osoba.isdigit() else 0,)).fetchone()
        if not p:
            raise ValueError("chybí, kdo doklad nahrává. Vrať se, vyber jméno a pak soubor")
        pid, ck = p["id"], self.cookie(p["id"], 365 * 86400, "osoba")  # zařízení si pamatuje poslední volbu
        files = [f for f in form.get("soubor", []) if isinstance(f, tuple) and f[1]]
        if not files:
            raise ValueError("není vybraný žádný soubor")
        errors, ids, status = [], [], 400
        for orig, data in files:
            orig = os.path.basename(orig or "")[:200]
            kind = sniff(data)
            if len(data) > MAX_FILE:
                status = 413
                errors.append(E(f"Soubor „{orig}“ má víc než 20\u00a0MB. Zmenši ho, nebo nahraj fotku místo skenu."))
                log.warning("nahrání: soubor překročil limit (%s B, limit %d B na soubor, soubor %d B), %s",
                            int(self.headers.get("Content-Length") or 0), MAX_FILE, len(data), self.who())
                continue
            if not kind:
                errors.append(E(f"Soubor „{orig}“ není PDF ani fotka (JPG, PNG, WEBP). Vyber jiný soubor."))
                log.warning("nahrání: osoba %s (%s), %s odmítnuto (%d B, začátek %r)", pid, self.who(), orig, len(data), data[:8])
                continue
            digest = hashlib.sha256(data).hexdigest()
            with db() as c:
                dup = known_file(c, digest)
            if dup:
                errors.append(f'Soubor „{E(orig)}“ už v šuplíku je. <a href="/faktura/{dup}">Otevřít doklad</a>')
                log.warning("nahrání: osoba %s (%s), %s odmítnuto: stejný soubor jako faktura %s", pid, self.who(), orig, dup)
                continue
            fname = f"{dt.datetime.now():%Y%m%d%H%M%S}-{secrets.token_hex(4)}.{kind[1]}"
            open(os.path.join(DATA, "faktury", fname), "wb").write(data)
            with db() as c:
                ids.append(c.execute("insert into invoices(user_id, file, orig_name, mime, uploaded, sha256) "
                                     "values(?,?,?,?,?,?)", (pid, fname, orig, kind[0], now(), digest)).lastrowid)
            log.info("nahrání: osoba %s (%s), faktura %s (%s, %d B)", pid, self.who(), ids[-1], orig, len(data))
        for iid in ids:
            bg(process, iid)
        if errors:
            return self.problem(status, "Některé soubory se nenahrály",
                                f"Nahráno {len(ids)} z {pl(len(files), 'souboru', 'souborů', 'souborů')}.",
                                details="<ul>" + "".join(f"<li>{error}</li>" for error in errors) + "</ul>", headers=[ck])
        self.send(303, loc="/", headers=[ck])

    def update_action(self, action, form):
        if CODE is None or action not in ("zkontrolovat", "spustit", "vratit"):
            return self.html(None)

        def refuse(message, status=409):
            update_step(VERSION, action, "odmítnuto", message, logging.WARNING)
            return self.html(admin_page(self.user, update_msg=f'<p class="zprava chyba">{E(message)}</p>'), status)

        if action == "zkontrolovat":
            if UPDATE_LOCK.locked():
                return self.send(303, loc=UPDATE_ANCHOR)
            try:
                version, release = latest_release()
                if parse_version(version) <= parse_version(VERSION):
                    return self.html(admin_page(self.user, update_msg=f'<p class="zprava info">Máš nejnovější verzi ({E(VERSION)}).</p>'))
                notes = release.get("body")
                notes = notes[:4000].encode("utf-8", "replace").decode("utf-8") if isinstance(notes, str) else ""
                return self.html(admin_page(self.user, update_offer=(version, notes)))
            except Exception as exc:
                update_step(VERSION, "kontrola", "selhalo", type(exc).__name__, logging.WARNING)
                return self.html(admin_page(self.user, update_msg='<p class="zprava chyba">Nepodařilo se zjistit, jestli je nová verze. Zkus to později. Podrobnosti jsou v Provozu.</p>'), 502)
        rollback = action == "vratit"
        version = form.get("version")
        try:
            order = parse_version(version)
        except ValueError:
            return refuse("Neplatná verze.", 400)
        current = parse_version(VERSION)
        if (rollback and order >= current) or (not rollback and order <= current):
            return refuse("Pro návrat vyber starší verzi." if rollback else "Aktualizace musí být novější.", 400)
        if not UPDATE_LOCK.acquire(blocking=False):
            return refuse("Jiná aktualizace nebo zápis dokladu už probíhá.")
        started = False
        try:
            if active_release() != VERSION:
                return refuse("Běžící verze neodpovídá odkazu current. Zkontroluj Provoz.")
            if rollback and version not in installed_releases():
                return refuse("Předchozí verze není dostupná.")
            with contextlib.closing(db()) as c:
                if c.execute("select 1 from invoices where state='pending' limit 1").fetchone():
                    return refuse("Nejdřív nech doběhnout rozpracované doklady.")
            log.info("aktualizace: %s %s → %s, %s", action, VERSION, version, self.who())
            UPDATE_PAGE_SENT.clear()
            UPDATE_RUNNING.set()
            try:
                self.send(303, loc=UPDATE_ANCHOR)
            finally:
                bg(update_worker, version, rollback)
                started = True
        finally:
            if not started:
                UPDATE_RUNNING.clear()
                UPDATE_LOCK.release()

    def save_daily_limit(self, form):
        me = self.user["id"]

        def result(message, status=200):
            css = "zprava chyba" if status != 200 else "zprava"
            return self.html(admin_page(self.user, foundry_msg=f'<p class="{css}">{E(message)}</p>'), status)

        if DAILY_LIMIT_ENV in os.environ:
            log.warning("správa: správce %s nezměnil denní strop (nastaveno v instalaci)", me)
            return result("Denní strop je nastavený v instalaci, tady se nemění.", 409)
        try:
            new = parse_daily_limit(form.get("strop"))
        except ValueError as exc:
            log.warning("správa: správce %s nezměnil denní strop (%s)", me, exc)
            return result("Zadej částku od 0 do 100 USD.", 400)
        error = False
        with DAILY_LIMIT_LOCK:
            try:
                old = str(daily_limit())
            except ValueError:
                old = "neplatný"
            tmp = None
            try:
                with tempfile.NamedTemporaryFile(mode="w", encoding="ascii", dir=DATA, delete=False) as f:
                    tmp = f.name
                    f.write(f"{new}\n")
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, os.path.join(DATA, "strop.txt"))
                tmp = None
            except OSError as exc:
                error = True
                log.warning("správa: správce %s, denní strop se nepodařilo uložit (%s: %s)", me,
                            type(exc).__name__, client_text(exc.strerror or str(exc), 160))
            finally:
                if tmp:
                    with contextlib.suppress(OSError):
                        os.unlink(tmp)
            if not error:
                log.info("správa: správce %s nastavil denní strop %s → %s USD", me, old, new)
        return (result("Denní strop se nepodařilo uložit. Podrobnosti jsou v Provozu.", 500) if error
                else result("Denní strop je uložený."))

    def admin(self, path, form):
        if path.startswith(UPDATE_ROUTE + "/"):
            return self.update_action(path.removeprefix(UPDATE_ROUTE + "/"), form)
        if path == "/admin/strop":
            return self.save_daily_limit(form)
        if path == "/admin/foundry":
            config, sources = settings()
            provider = form.get("NAKUPY_PROVIDER", "foundry")
            openai = provider == "openai"
            service = "OpenAI" if openai else "Foundry"
            key_field = "NAKUPY_OPENAI_KEY" if openai else "AZURE_FOUNDRY_KEY"
            offer_field = "NAKUPY_OPENAI_MODELS" if openai else "NAKUPY_FOUNDRY_MODELS"
            endpoint_field = "AZURE_FOUNDRY_ENDPOINT"
            values = (OPENAI_BASE if openai else form.get(endpoint_field, ""),
                      form.get(key_field, ""), form.get("NAKUPY_MODEL", ""))
            missing = "Vyplň adresu, klíč a model."
            not_offered = "Model {m} tvůj účet OpenAI nenabízí."
            previous = config[key_field]
            msg = ""
            if "env" in sources.values():
                msg = "Čtení dokladů je nastavené v instalaci, tady se nemění."
            elif not isinstance(provider, str) or provider not in PRICE:
                msg = "Vyber, kdo čte doklady."
            elif not all(isinstance(v, str) for v in values):
                if openai:
                    msg = "Vyplň klíč." if not isinstance(values[1], str) else "Vyber model ze seznamu."
                else:
                    msg = missing
            else:
                endpoint, entered, model = (v.strip() for v in values)
                key = entered or previous
                if openai and not key:
                    msg = "Vyplň klíč."
                elif not openai and not all((endpoint, key, model)):
                    msg = missing
                elif not openai and (not re.fullmatch(r"https://[a-zA-Z0-9.-]+(?::[0-9]{1,5})?(?:/[a-zA-Z0-9._~/-]*)?", endpoint)
                                     or len(endpoint) > 2048 or key in endpoint or redact_keys(endpoint, config) != endpoint):
                    msg = "Adresa musí začínat https:// a nesmí obsahovat klíč ani nic za otazníkem."
                elif not re.fullmatch(r"[!-~]{1,1024}", key) or any(c in key for c in "\"'"):
                    msg = "Klíč má neplatný tvar. Zkopíruj ho z portálu znovu."
                elif model not in PRICE[provider]:
                    msg = "Vyber model ze seznamu."
            if not msg:
                prices = PRICE[provider]
                candidate = {"NAKUPY_PROVIDER": provider, key_field: key, "NAKUPY_MODEL": model, offer_field: ""}
                if not openai:
                    candidate[endpoint_field] = endpoint
                verify_config = config | candidate
                step, current = "klíč", "-"
                safe_model = redact_keys(redact_keys(model, verify_config), config)
                try:
                    result = foundry("GET", "/models", config=verify_config, verify=True)
                    if not isinstance(result, dict) or result.get("error"):
                        raise RuntimeError("neplatná odpověď")
                    deployed = None
                    if openai:
                        rows = result.get("data")
                        if not isinstance(rows, list) or not all(isinstance(d, dict) and isinstance(d.get("id"), str) for d in rows):
                            raise ValueError("neplatná odpověď")
                        deployed = {d["id"] for d in rows}
                    else:
                        try:
                            base = endpoint.split("/chat/completions")[0].rstrip("/").removesuffix("/v1")
                            result = foundry("GET", "/deployments?api-version=2022-12-01",
                                             config=verify_config | {endpoint_field: base}, verify=True)
                            rows = result.get("data") if isinstance(result, dict) and not result.get("error") else None
                            if not isinstance(rows, list) or not all(isinstance(d, dict) and isinstance(d.get("id"), str)
                                                                    and isinstance(d.get("status"), str) for d in rows):
                                raise ValueError("neplatná odpověď")
                            deployed = {d["id"] for d in rows if d["status"] == "succeeded"}
                        except (RuntimeError, ValueError, OSError, http.client.HTTPException) as exc:
                            status, code, kind = exc.args if isinstance(exc, RuntimeError) and len(exc.args) == 3 else ("-", "-", "-")
                            log.warning("ověření Foundry: %s, krok seznam nasazení, HTTP %s, error.code=%s, error.type=%s",
                                        self.who(), status, redact_keys(code, config), redact_keys(kind, config))
                    if deployed is not None:
                        candidate[offer_field] = ",".join(m for m in prices if m in deployed)
                        if model not in deployed:
                            if openai:
                                log.warning("ověření OpenAI: %s, krok model, model %s, účet ho nenabízí", self.who(), safe_model)
                                msg = not_offered.format(m=safe_model)
                            else:
                                log.warning("ověření Foundry: %s, krok model, model %s, není v seznamu nasazení", self.who(), safe_model)
                                msg = (f"Model {safe_model} v téhle službě není nasazený. "
                                       "Nasaď ho v portálu Azure AI Foundry pod stejným názvem.")
                    if not msg:
                        step, current = "model", safe_model
                        with LLM_LOCK:
                            with db() as c:
                                blocked = limit_hit(c, "-", "-", "ověření modelu")
                            if blocked:
                                msg = "Na dnešek je čtení dokladů vyčerpané. Zkus ověření zítra."
                            else:
                                result = foundry("POST", "/responses",
                                                 {"model": model, "input": "Odpověz jen OK.", "max_output_tokens": 16,
                                                  "reasoning": {"effort": "low"}}, config=verify_config, verify=True)
                        if not msg and (not isinstance(result, dict) or result.get("error")
                                        or result.get("status") not in ("completed", "incomplete")):
                            raise RuntimeError("neplatná odpověď")
                except (RuntimeError, ValueError, OSError, http.client.HTTPException) as exc:
                    status = exc.args[0] if exc.args and type(exc.args[0]) is int and isinstance(exc, RuntimeError) else None
                    code, kind = exc.args[1:] if status is not None else ("-", "-")
                    log.warning("ověření %s: %s, krok %s, model %s, HTTP %s, error.code=%s, error.type=%s",
                                service, self.who(), step, current, status or "-", redact_keys(code, config), redact_keys(kind, config))
                    if openai and status == 401:
                        msg = "OpenAI klíč nepřijalo. Zkopíruj ho z platform.openai.com znovu."
                    elif openai and status == 429 and kind == "insufficient_quota":
                        msg = "Účet OpenAI nemá kredit. Dobij ho na platform.openai.com."
                    elif openai and step == "model" and status == 404 and code == "model_not_found":
                        msg = not_offered.format(m=current)
                    elif not openai and step == "klíč" and status == 401:
                        msg = "Služba klíč nepřijala. Zkontroluj, že patří k zadané adrese."
                    elif not openai and step == "model" and status == 404:
                        msg = f"Model {current} v téhle službě není nasazený. Vyber jiný, nebo ho v portálu nasaď."
                    else:
                        msg = "Službu se nepodařilo ověřit. Zkontroluj adresu a zkus to znovu."
            if not msg:
                candidate["NAKUPY_FOUNDRY_OK"] = now()
                tmp = None
                try:
                    dest = os.path.join(DATA, "foundry.env")
                    with LLM_LOCK:
                        stored = {}
                        with contextlib.suppress(FileNotFoundError):
                            stored = env_file(dest)
                        inactive = (endpoint_field, "AZURE_FOUNDRY_KEY", "NAKUPY_FOUNDRY_MODELS") if openai else (
                            "NAKUPY_OPENAI_KEY", "NAKUPY_OPENAI_MODELS")
                        saved = {k: stored[k] for k in inactive if k in stored} | candidate
                        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=DATA, delete=False) as f:
                            tmp = f.name  # soubor je už od vytvoření 0600
                            for k, v in saved.items():
                                f.write(f"{k}={v}\n")
                            f.flush()
                            os.fsync(f.fileno())
                        os.replace(tmp, dest)
                        tmp = None
                except (OSError, UnicodeError):
                    log.warning("nastavení %s: %s, zápis selhal", service, self.who())
                    msg = "Ověření prošlo, ale nastavení se nepodařilo uložit."
                finally:
                    if tmp:
                        with contextlib.suppress(OSError):
                            os.unlink(tmp)
            if msg:
                return self.html(admin_page(self.user, foundry_msg=f'<p class="zprava chyba">{E(msg)}</p>'))
            hostname = redact_keys(urllib.parse.urlsplit(endpoint).hostname, verify_config)
            offer = redact_keys(redact_keys(candidate[offer_field], verify_config), config)
            log.info("nastavení %s: %s, zdroj Správa, host %s, model %s, %s %s, klíč změněn: %s",
                     service, self.who(), hostname, safe_model, "nabídka" if openai else "nasazené schválené",
                     offer or "neznámé", "ano" if key != previous else "ne")
            return self.send(303, loc="/admin#foundry")
        m = re.fullmatch(r"/admin/(uzivatel|kategorie)(?:/(\d+))?(?:/(\w+))?", path)
        if not m:
            return self.html(None)
        kind, oid, action = m.group(1), m.group(2) and int(m.group(2)), m.group(3)
        me, msg, status = self.user["id"], '<p class="zprava">Uloženo.</p>', 200
        target = "kategorie" if kind == "kategorie" else f"osoba-{oid}" if oid else "pridat-osobu"
        log.info("správa: správce %s, %s %s %s", me, kind, oid or "nový", action or "")
        if kind == "uzivatel" and action == "email":
            if oid is None:
                return self.html(None)
            try:
                email = admin_email(form.get("email"))
            except ValueError as exc:
                reason, detail = "neplatný", str(exc)
            else:
                try:
                    with db() as c:
                        changed = c.execute("update users set email=? where id=? and is_admin=1", (email, oid)).rowcount
                except sqlite3.IntegrityError:
                    reason, detail = "duplicita", EMAIL_IN_USE
                else:
                    if changed:
                        log.info("správa: správce %s změnil e-mail správce %s", me, oid)
                        msg = f'<p class="zprava">E-mail je uložený. Správce se teď přihlašuje adresou {E(email)}.</p>'
                        return self.html(admin_page(self.user, msg, target))
                    reason, detail = "nesprávce", "E-mail má jen správce. Nejdřív ho udělej správcem."
            log.warning("správa: správce %s nezměnil e-mail správce %s (%s)", me, oid, reason)
            return self.html(admin_page(self.user, f'<p class="zprava chyba">{E(detail)}</p>', target))
        with db() as c:
            try:
                if kind == "uzivatel" and not oid:
                    name, email = person_name(c, form["name"]), form.get("email", "").strip()
                    cred = admin_creds(email, form.get("pw")) if email or form.get("pw") else (None, None)
                    c.execute("insert into users(email, name, pw, is_admin, created) values(?,?,?,?,?)",
                              (cred[0], name, cred[1], 1 if cred[0] else 0, now()))
                    log.info("správa: správce %s přidal osobu %r%s", me, name, " jako správce" if cred[0] else "")
                elif kind == "uzivatel" and action == "jmeno":
                    c.execute("update users set name=? where id=?", (person_name(c, form["name"], oid), oid))
                elif kind == "uzivatel" and action == "aktivni" and oid != me:
                    c.execute("update users set active=1-active where id=?", (oid,))
                    c.execute("delete from sessions where user_id=?", (oid,))
                elif kind == "uzivatel" and action == "heslo":
                    if len(form["pw"]) < 8:
                        raise ValueError("heslo musí mít aspoň 8 znaků")
                    if not c.execute("update users set pw=? where id=? and is_admin=1", (hash_pw(form["pw"]), oid)).rowcount:
                        raise ValueError("heslo má jen správce")
                    c.execute("delete from sessions where user_id=? and token<>?", (oid, tok_hash(self.token() or "")))
                elif kind == "uzivatel" and action == "spravce" and oid != me:
                    u = c.execute("select is_admin from users where id=?", (oid,)).fetchone()
                    if not u:
                        raise ValueError("osoba neexistuje")
                    if u["is_admin"]:
                        c.execute("update users set is_admin=0, email=null, pw=null where id=?", (oid,))
                        c.execute("delete from sessions where user_id=?", (oid,))
                        log.info("správa: správce %s odebral správce %s", me, oid)
                    else:
                        email, pw = admin_creds(form.get("email"), form.get("pw"))
                        c.execute("update users set is_admin=1, email=?, pw=? where id=?", (email, pw, oid))
                        log.info("správa: správce %s udělal správcem osobu %s", me, oid)
                elif kind == "kategorie" and form["name"].strip():
                    if oid:
                        c.execute("update categories set name=? where id=?", (form["name"].strip()[:60], oid))
                    else:
                        c.execute("insert into categories(name) values(?)", (form["name"].strip()[:60],))
            except sqlite3.IntegrityError:
                detail = f'Kategorie „{form["name"].strip()[:60]}“ už existuje.' if kind == "kategorie" else EMAIL_IN_USE
                msg = f'<p class="zprava chyba">{E(detail)}</p>'
            except (ValueError, KeyError) as exc:
                log.warning("správa: správce %s, %s %s %s: %s", me, kind, oid or "nový", action or "", type(exc).__name__)
                msg, status = f'<p class="zprava chyba">{E(form_error(exc))}</p>', 400
        self.html(admin_page(self.user, msg, target), status)

    def log_message(self, *a):
        pass

# ---------- self-test ----------

def selftest():
    from unittest.mock import patch

    global DATA
    source = Path(__file__).read_text(encoding="utf-8")
    for attr in re.finditer(r"""\bstyle\s*=\s*(["'])(.*?)\1""", source, re.I | re.S):
        assert re.fullmatch(r"--(?:kat|zbyva):[^;]+;?", attr[2]), attr[0]
    assert release_notes("- První\n\n- Druhá\n\n") == "<ul><li>První</li><li>Druhá</li></ul>"
    DATA = tempfile.mkdtemp()
    with patch.dict(os.environ, {}, clear=True), \
            patch.object(sys.modules[__name__], "ENV_FILE", ""), \
            patch.object(sys.modules[__name__], "env_file", side_effect=FileNotFoundError) as read_env:
        effective, sources = settings()
        read_env.assert_called_once_with(os.path.join(DATA, "foundry.env"))
        assert not effective["AZURE_FOUNDRY_KEY"] and not sources
        assert effective["NAKUPY_PROVIDER"] == "foundry" and not effective["NAKUPY_OPENAI_KEY"]
        assert not effective["NAKUPY_OPENAI_MODELS"]
        assert PRICE == {p: {MODEL: (2.0, 0.10, 2.5, 10.0)} for p in ("foundry", "openai")}
        assert SEARCH_USD == {"foundry": 0.007, "openai": 0.010}
        assert effective["NAKUPY_MODEL"] == MODEL and "NAKUPY_MODEL_IMG" not in effective
    assert PROXY == os.environ.get("NAKUPY_PROXY", ""), "NAKUPY_PROXY musí být ve výchozím stavu prázdné"
    with patch.object(sys.modules[__name__], "PROXY", ""):
        assert client_ip("192.0.2.99", "198.51.100.7") == "192.0.2.99"
    with patch.object(sys.modules[__name__], "PROXY", "192.0.2.1"):
        assert client_ip("192.0.2.1", "198.51.100.7, 192.0.2.1") == "198.51.100.7"
        assert client_ip("192.0.2.1", None) == "192.0.2.1"
        assert client_ip("192.0.2.99", "198.51.100.7") == "192.0.2.99"
    init()
    with db() as c:
        assert c.execute("pragma user_version").fetchone()[0] == len(MIGRATIONS)
        assert "attempts" in [r[1] for r in c.execute("pragma table_info(invoices)")]
    assert not Path(DATA, "zalohy").exists()
    assert parse_version("1.10.0") > parse_version("1.9.9")
    for bad in ("v1.3.0", "1.3", "1.3.0\n", "1.3.0-rc", "1.３.0", None):
        try:
            parse_version(bad)
            raise AssertionError(f"neplatná verze {bad!r}")
        except ValueError:
            pass
    assert add_months(dt.date(2026, 1, 31), 1) == dt.date(2026, 2, 28)
    assert add_months(dt.date(2024, 2, 29), 24) == dt.date(2026, 2, 28)
    assert warranty_end("2026-11-14", 24) == "2028-11-14" and warranty_end(None, 24) is None
    assert warranty_end("14. 11. 2026", 0) is None
    h = hash_pw("tajneheslo")
    assert check_pw("tajneheslo", h) and not check_pw("jine", h) and not check_pw("x", "rozbite")
    assert sniff(b"%PDF-1.4")[1] == "pdf" and sniff(b"\xff\xd8\xff\xe0")[1] == "jpg" and sniff(b"<svg") is None
    fixtures = os.path.join(HERE, "test")
    if os.path.isdir(fixtures):  # doklady jsou ve vývojovém stromu, ne v runtime obrazu
        for name, mime in (("faktura.pdf", "application/pdf"), ("uctenka.png", "image/png")):
            with open(os.path.join(fixtures, name), "rb") as f:
                kind = sniff(f.read(16))
            assert kind and kind[0] == mime, name
    assert money(1234.5) == "1\u00a0234,50\u00a0Kč" and money(8988.0) == "8\u00a0988\u00a0Kč"
    assert money(10, "EUR") == "10\u00a0EUR" and money(0, "USD", decimals=2) == "0,00\u00a0USD"
    assert money(1249990.1, decimals=0) == "1\u00a0249\u00a0990\u00a0Kč"
    assert cz_date("2026-12-21") == "21.\u00a012.\u00a02026"
    assert num("1 234,50") == 1234.5 and num("") is None
    assert url_or_none("javascript:alert(1)") is None and url_or_none("https://x.cz/a") == "https://x.cz/a"
    ld = '<script type="application/ld+json">{"@graph":[{"@type":"Product","image":["/p/mys.jpg"]}]}</script>' \
         '<meta property="og:image" content="https://x.cz/logo.png">'
    assert page_images(ld, "https://x.cz/a") == ["https://x.cz/p/mys.jpg"]
    assert sniff(b"RIFF\0\0\0\0WEBPVP8 ")[1] == "webp" and sniff(b"RIFF\0\0\0\0WAVEfmt ") is None
    failed = {"blok.cz"}
    assert save_image(1, ["https://www.blok.cz/a.jpg"], [], failed) is None and host("https://www.Blok.cz/x") == "blok.cz"
    assert clean("Text ([alza.cz](https://alza.cz)).") == "Text."
    s = schema(["A", "B"])
    assert s["properties"]["items"]["items"]["properties"]["category"]["enum"] == ["A", "B"]
    assert pl(1, "den", "dny", "dní") == "1\u00a0den" and pl(3, "den", "dny", "dní") == "3\u00a0dny"
    assert pl(1005, "x", "y", "dní") == "1\u00a0005\u00a0dní"
    invoice = dict(state="ok", merchant="Papírový obchod", number="", purchase_date=None,
                   currency="CZK", total_vat=60, owner="A", vybrat=0)
    assert '<p class="stav-veci r-ok">Hotovo · 6\u00a0věcí</p>' in receipt(
        invoice, [(i, f"Věc {i}", 10, 1) for i in range(6)], limit=4), "R3: stav a celý počet musí být i mimo razítko"
    assert span_text(730) == "2\u00a0roky" and span_text(457) == "1\u00a0rok a 3\u00a0měsíce" and span_text(61) == "2\u00a0měsíce"
    t = dt.date.today()
    assert warranty(None)[0] == "z-nevim" and warranty((t - dt.timedelta(1)).isoformat())[0] == "z-po"
    cls, text, share = warranty((t + dt.timedelta(34)).isoformat(), (t - dt.timedelta(696)).isoformat())
    assert cls == "z-konci" and text == "Záruka končí za 34\u00a0dní" and abs(share - 34 / 730) < 1e-9
    assert warranty((t + dt.timedelta(400)).isoformat(), t.isoformat())[:2] == ("z-plati", "Záruka ještě 1\u00a0rok a 1\u00a0měsíc")
    assert 'class="razitko z-konci"' in warranty_stamp((t + dt.timedelta(5)).isoformat(), None)
    logging.basicConfig(level=logging.ERROR)  # jen chyby na stderr
    with db() as c:
        a = c.execute("insert into users(email,name,pw,is_admin) values('a@x','A',?,1)", (hash_pw("heslo-spravce"),)).lastrowid
        b = c.execute("insert into users(name) values('B')").lastrowid  # osoba bez e-mailu a hesla
        c.execute("insert into users(name) values('C')")  # NULL v unikátním e-mailu smí být víckrát
        inv = c.execute("insert into invoices(user_id,file,mime,uploaded) values(?,'f','application/pdf','t')", (b,)).lastrowid
        item = c.execute("insert into items(invoice_id,user_id,name,created) values(?,?,'věc','t')", (inv, b)).lastrowid
        assert get_item(c, item)["owner"] == "B" and get_invoice(c, inv)["owner"] == "B" and get_item(c, 999) is None
        i1 = c.execute("insert into invoices(user_id,file,mime,uploaded,state,merchant,number,sha256) "
                       "values(?,'a','x','t','ok','Alza','42','h1')", (a,)).lastrowid
        i2 = c.execute("insert into invoices(user_id,file,mime,uploaded,state,merchant,number) values(?,'b','x','t','ok','Alza','42')", (a,)).lastrowid
        i3 = c.execute("insert into invoices(user_id,file,mime,uploaded,state,merchant,number) values(?,'c','x','t','ok','Alza','42')", (b,)).lastrowid
        row = lambda i: c.execute("select * from invoices where id=?", (i,)).fetchone()
        assert duplicate_of(c, row(i2)) == i1 and duplicate_of(c, row(i1)) is None and duplicate_of(c, row(i3)) == i1  # napříč rodinou
        assert known_file(c, "h1") == i1 and known_file(c, "jiny") is None
        assert [p["name"] for p in people(c)] == ["A", "B", "C"]
        assert person_name(c, " B ", b) == "B" and person_name(c, "D") == "D"
        for bad in ("B", " ", ""):
            try:
                person_name(c, bad)
                raise AssertionError(f"jméno {bad!r} mělo být odmítnuto")
            except ValueError:
                pass
        for bad in (("", "dlouheheslo"), ("a b@x", "dlouheheslo"), ("x" * 253 + "@y", "dlouheheslo"), ("x@y", "kratke")):
            try:
                admin_creds(*bad)
                raise AssertionError(f"údaje správce {bad!r} měly být odmítnuty")
            except ValueError:
                pass
        assert admin_creds(" X@Y.cz ", "dlouheheslo")[0] == "x@y.cz"
        assert len(admin_email("x" * 252 + "@y")) == 254
        t = new_session(c, a)
        assert session_user(c, t)["id"] == a and session_user(c, "spatny") is None
        assert session_user(c, new_session(c, b)) is None  # přihlášení platí jen pro správce
        assert session_user(c, new_session(c, a, REMEMBER_DAYS))["id"] == a
        assert c.execute("select max(expires) from sessions").fetchone()[0] > str(dt.date.today().year + 1)
    with patch.dict(os.environ, {}, clear=True), patch.multiple(sys.modules[__name__], ENV_FILE=os.devnull, CODE=None,
                                                               UPDATE_API=GITHUB_API):
        selftest_http(b, item, inv)
    with db() as c:
        c.execute("update users set active=0 where id=?", (a,))
        assert session_user(c, t) is None
    selftest_migration()
    selftest_schema()
    selftest_llm_limits()
    selftest_updater()
    selftest_reset_admin()
    print("selftest OK")


def selftest_reset_admin():
    import io
    from unittest.mock import patch

    with tempfile.TemporaryDirectory() as scratch, patch.object(sys.modules[__name__], "DATA", scratch):
        missing = Path(scratch, "missing")
        for data, args, code, message in (
            (scratch, [], 2, "Použití: python3 app.py --admin EMAIL"),
            (scratch, ["a@example.com", "A"], 2, "Použití: python3 app.py --admin EMAIL"),
            (missing, ["a@example.com"], 1, f"Databáze nenalezena: {missing / 'nakupy.db'}"),
        ):
            run = subprocess.run([sys.executable, __file__, "--admin", *args], capture_output=True, text=True,
                                 env={"NAKUPY_DATA": str(data), "FOUNDRY_ENV_FILE": os.devnull}, timeout=10)
            assert (run.returncode, run.stdout, run.stderr.strip()) == (code, "", message)
            assert not list(Path(scratch).iterdir())

        init()
        old_pw, new_pw, short_pw = "test-stare-heslo", "test-nove-heslo", "kratke"
        with db() as c:
            a = set_admin("a@example.com", "A", old_pw, c)
            b = set_admin("b@example.com", "B", old_pw, c)
            disabled = set_admin("c@example.com", "C", old_pw, c)
            c.execute("update users set active=0 where id=?", (disabled,))
            for uid in (a, a, b):
                new_session(c, uid)
            original = c.execute("select * from users order by id").fetchall()
            sessions = c.execute("select user_id from sessions order by user_id").fetchall()

        stdout, stderr = io.StringIO(), io.StringIO()
        logfile = Path(scratch, "app.log")
        test_log = logging.Logger("reset-test", level=logging.INFO)
        with contextlib.closing(logging.FileHandler(logfile, encoding="utf-8")) as handler, \
                patch.object(sys.modules[__name__], "log", test_log), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            test_log.addHandler(handler)
            for email, passwords in (("typo@example.com", ()), ("c@example.com", ()),
                                     ("a@example.com", (old_pw, new_pw)), ("a@example.com", (short_pw, short_pw))):
                with patch.object(getpass, "getpass", side_effect=passwords) as get_pw:
                    assert reset_admin(email) == 1
                    assert get_pw.call_count == len(passwords)
                with db() as c:
                    assert c.execute("select * from users order by id").fetchall() == original
                    assert c.execute("select user_id from sessions order by user_id").fetchall() == sessions
            with patch.object(getpass, "getpass", side_effect=(new_pw, new_pw)) as get_pw:
                assert reset_admin(" A@EXAMPLE.COM ") == 0
                assert get_pw.call_count == 2
        assert stdout.getvalue().strip() == "Heslo správce a@example.com změněno, odhlášeno 2 relací."
        assert "Aktivní správci: a@example.com, b@example.com" in stderr.getvalue()
        with db() as c:
            users = c.execute("select * from users order by id").fetchall()
            hashed = users[0]["pw"]
            assert check_pw(new_pw, hashed) and not check_pw(old_pw, hashed)
            assert {**dict(users[0]), "pw": original[0]["pw"]} == dict(original[0])
            assert users[1:] == original[1:]
            assert [r[0] for r in c.execute("select user_id from sessions")] == [b]
        messages = logfile.read_text(encoding="utf-8")
        for message in ("neznámý nebo neaktivní e-mail", "neshoda hesel", "krátké heslo",
                        f"správce {a} příkazem, odhlášeno 2 relací"):
            assert f"obnova hesla: {message}" in messages
        for secret in (old_pw, new_pw, short_pw, original[0]["pw"], hashed):
            assert secret not in messages + stdout.getvalue() + stderr.getvalue()
        assert "typo@example.com" not in messages


def selftest_http(person, item, inv):
    """Pravidla přístupu přes opravdový server na náhodném portu. Bez LLM: žádný platný doklad se nenahraje."""
    import io
    import stat
    from concurrent.futures import ThreadPoolExecutor
    from pathlib import Path
    from unittest.mock import patch

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    opener = urllib.request.build_opener(NoRedirect)

    def req(path, form=None, cookie="", origin=base, ctype=None, headers=None):
        data = form if form is None or isinstance(form, bytes) else urllib.parse.urlencode(form).encode()
        h = {"Cookie": cookie, "Origin": origin} | ({"Content-Type": ctype} if ctype else {}) | (headers or {})
        try:
            r = opener.open(urllib.request.Request(base + path, data=data, headers=h))
        except urllib.error.HTTPError as exc:
            r = exc
        with r:
            assert re.fullmatch(r"[a-f0-9]{8}", r.headers.get("X-Request-Id", "")), path
            return r.getcode(), r.headers, r.read().decode("utf-8", "replace")

    def upload(osoba):
        b = "hranice42"
        body = (f'--{b}\r\nContent-Disposition: form-data; name="osoba"\r\n\r\n{osoba}\r\n--{b}\r\nContent-Disposition: '
                f'form-data; name="soubor"; filename="a.txt"\r\nContent-Type: text/plain\r\n\r\nahoj\r\n--{b}--\r\n').encode()
        return req("/nahrat", body, ctype=f"multipart/form-data; boundary={b}")

    def count(sql, *args):
        with db() as c:
            return c.execute(sql, args).fetchone()[0]
    try:
        s, h, _ = req("/prvni-spusteni")
        assert s == 303 and h["Location"] == "/prihlasit"  # existující DB
        s, h, body = req("/")
        assert s == 200 and 'name="osoba"' in body and 'class="ja"' not in body
        for path in (f"/vec/{item}", f"/faktura/{inv}", "/faktury"):
            assert req(path)[0] == 200, path
        with db() as c:
            previous = c.execute("select state, error from invoices where id=?", (inv,)).fetchone()
            c.execute("update invoices set state='error', error=? where id=?",
                      ("LLM: Na dokladu jsem nenašel žádné zboží (je to faktura nebo účtenka?)", inv))
        for path in ("/", f"/faktura/{inv}"):
            assert ("Na dokladu jsem nenašel žádné zboží. Proforma, zálohová faktura ani potvrzení objednávky se nečtou, "
                    "nahraj až fakturu nebo účtenku. Když to faktura je, zkus ji vyfotit znovu a ostřeji.") in req(path)[2]
        with db() as c:
            c.execute("update invoices set state=?, error=? where id=?", (*previous, inv))
        for path in ("/admin", "/admin/provoz", "/ucet"):
            s, h, _ = req(path)
            assert s == 303 and h["Location"] == "/prihlasit", path
        for path in (f"/vec/{item}/smazat", f"/faktura/{inv}/smazat", "/admin/uzivatel", "/odhlasit"):
            s, h, _ = req(path, {"name": "X"})
            assert s == 303 and h["Location"] == "/prihlasit", path
        assert count("select count(*) from items where id=?", item) == 1 and count("select count(*) from users where name='X'") == 0
        assert 'Smazat věc</button>' not in req(f"/vec/{item}")[2]
        form = dict.fromkeys(("manufacturer", "model", "quantity", "price_vat", "price_novat", "warranty_end",
                              "product_url", "description", "specs", "note"), "") | {"name": "Opraveno", "category_id": "1"}
        assert req(f"/vec/{item}/upravit", form)[0] == 303
        assert count("select count(*) from items where id=? and name='Opraveno'", item) == 1
        assert req(f"/vec/{item}/upravit", form | {"name": "Cizí"}, origin="http://zly.example")[0] == 403
        n = count("select count(*) from invoices")
        s, h, _ = upload("")
        assert s == 400 and "Set-Cookie" not in h
        s, h, _ = upload(person)  # osoba ok, soubor není doklad: odmítne se, ale volba se zapamatuje
        assert s == 400 and f"osoba={person};" in h["Set-Cookie"] and count("select count(*) from invoices") == n
        assert f'value="{person}" checked' in req("/", cookie=f"osoba={person}")[2]
        assert req("/prihlasit", {"email": "b@x", "pw": "cokoli"})[0] == 401
        uid = count("select id from users where email='a@x'")
        real_check_pw = check_pw
        new_pw = "obnovene-heslo"

        def verify_during_reset(pw, stored):
            assert real_check_pw(pw, stored)
            # Účet je načtený a staré heslo ověřené; reset zapíše změnu před INSERT relace.
            with contextlib.closing(db()) as c, c:
                c.execute("update users set pw=? where id=?", (hash_pw(new_pw), uid))
                c.execute("delete from sessions where user_id=?", (uid,))
            return True

        failures = len(FAILS["127.0.0.1"])
        with patch.object(sys.modules[__name__], "check_pw", side_effect=verify_during_reset) as verify:
            s, h, _ = req("/prihlasit", {"email": "a@x", "pw": "heslo-spravce"})
        verify.assert_called_once()
        assert s == 401 and "Set-Cookie" not in h
        assert len(FAILS["127.0.0.1"]) == failures + 1
        assert count("select count(*) from sessions where user_id=?", uid) == 0
        s, h, _ = req("/prihlasit", {"email": "a@x", "pw": new_pw})
        assert s == 303 and h["Location"] == "/admin"
        ck = h["Set-Cookie"].split(";")[0]
        with db() as c:
            admin = session_user(c, http.cookies.SimpleCookie(ck)["s"].value)
        assert admin and admin["email"] == "a@x" and admin["is_admin"] == 1, "login session not visible after HTTP 303"
        selftest_about(req, ck)
        assert req("/admin", cookie=ck)[0] == 200 and 'Smazat věc</button>' in req(f"/vec/{item}", cookie=ck)[2]
        assert "Tahle instalace se aktualizuje ručně." in req("/admin", cookie=ck)[2]
        route = UPDATE_ROUTE + "/zkontrolovat"
        assert req(route, {}, cookie=ck)[0] == 404
        with tempfile.TemporaryDirectory() as code, \
                patch.multiple(sys.modules[__name__], CODE=Path(code), UPDATE_API="http://updater.invalid:8199"), \
                patch.object(sys.modules[__name__], "latest_release") as latest:
            offered = ".".join(str(n) for n in (*parse_version(VERSION)[:2], parse_version(VERSION)[2] + 1))
            latest.return_value = offered, {"body": "<script>poznámka</script>"}
            assert req(route, {})[0] == 303
            assert req(route, {}, cookie=ck, origin="http://jiny.invalid")[0] == 403
            latest.assert_not_called()
            s, _, body = req(route, {}, cookie=ck)
            assert s == 200 and f"Aktualizovat na {offered}" in body
            assert "&lt;script&gt;poznámka&lt;/script&gt;" in body and "<script>poznámka" not in body
            assert "✗ Aktualizace se hledají v testovacím zdroji, ne na GitHubu" in req("/admin/provoz", cookie=ck)[2]
            with patch.object(sys.modules[__name__], "active_release", return_value=VERSION):
                s, _, body = req(UPDATE_ROUTE + "/spustit", {"version": offered}, cookie=ck)
                assert s == 409 and "rozpracované doklady" in body
            assert req(UPDATE_ROUTE + "/spustit", {"version": VERSION}, cookie=ck)[0] == 400
            with UPDATE_LOCK:
                assert "Probíhá aktualizace." not in req("/admin", cookie=ck)[2]
                assert json.loads(req("/health")[2])["updating"] is False
                assert req(UPDATE_ROUTE + "/spustit", {"version": offered}, cookie=ck)[0] == 409
            queued = threading.Event()
            with contextlib.closing(db()) as c, c:
                c.execute("update invoices set state='ok' where state='pending'")
            with patch.object(sys.modules[__name__], "active_release", return_value=VERSION), \
                    patch.object(sys.modules[__name__], "bg", side_effect=lambda *args: queued.set()) as worker:
                s, h, _ = req(UPDATE_ROUTE + "/spustit", {"version": offered}, cookie=ck)
                assert s == 303 and h["Location"] == UPDATE_ANCHOR
                assert queued.wait(2)
                worker.assert_called_once_with(update_worker, offered, False)
            try:
                assert UPDATE_LOCK.locked() and UPDATE_RUNNING.is_set()
                assert json.loads(req("/health")[2])["updating"] is True
                with patch.object(sys.modules[__name__], "CODE", None):
                    assert json.loads(req("/health")[2])["updating"] is False
                refresh = r'<noscript><meta http-equiv="refresh" content="30; url=(/admin\?reload=[0-9a-f]{16}#aktualizace)"></noscript>'
                _, h, body = req("/admin", cookie=ck)
                first = re.search(refresh, body)
                assert first and body.count('http-equiv="refresh"') == 1
                assert "Probíhá aktualizace." in body and "fetch('/health', {cache:'no-store'})" in body
                assert f'location.replace("{first[1]}")' in body and UPDATE_PAGE_SENT.wait(2)
                assert 'id="aktualizace-ceka" hidden' in body and "}, 180000);" in body
                assert body.count("navigator.sendBeacon?.('/chyba-klienta'") == 1
                assert f"neodpověděla do 180 s (kód stránky {h['X-Request-Id']})" in body
                second = re.search(refresh, req(first[1].split("#")[0], cookie=ck)[2])
                assert second and second[1] != first[1]
            finally:
                with patch.object(sys.modules[__name__], "update_failure") as failed:
                    latest.side_effect = RuntimeError("selftest: selhání aktualizace")
                    update_worker(offered, False)
                    failed.assert_called_once()
            assert not UPDATE_LOCK.locked() and not UPDATE_RUNNING.is_set()
            assert json.loads(req("/health")[2])["updating"] is False
            body = req(second[1].split("#")[0], cookie=ck)[2]
            assert 'http-equiv="refresh"' not in body and "fetch('/health'" not in body
        assert req("/admin/uzivatel", {"name": "Jana"}, cookie=ck)[0] == 200
        assert req("/admin/uzivatel", {"name": "Jana"}, cookie=ck)[0] == 400  # stejné jméno podruhé
        jana = count("select id from users where name='Jana'")
        assert count("select is_admin from users where id=?", jana) == 0
        req(f"/admin/uzivatel/{jana}/aktivni", {}, cookie=ck)
        assert upload(jana)[0] == 400 and 'value="%d"' % jana not in req("/")[2]  # skrytá osoba se nenabízí
        s, h, _ = req(f"/faktura/{inv}/upravit", {"merchant": "", "merchant_ico": "", "number": "", "purchase_date": "",
                                                  "total_vat": "", "total_novat": "", "osoba": str(jana)})
        assert s == 400 and count("select user_id from invoices where id=?", inv) == person
        selftest_selection(req, person, item, ck)
        # Život věci: skutečné HTTP hranice, deterministický stav a historie reklamací.
        today = dt.date.today()
        past = (today - dt.timedelta(days=2)).isoformat()
        form_event = {"kind": "reklamace", "date": past, "osoba": str(person), "note": "<první závada>"}
        event_url = f"/vec/{item}/udalost"
        delete_url = f"/vec/{item}/udalost-smazat"
        assert req(f"/vec/{item}/reklamace")[0] == 404
        with db() as c:
            c.execute("update items set name='Život věci', category_id=1, price_vat=123, warranty_end=? where id=?",
                      ((today - dt.timedelta(days=1)).isoformat(), item))
            c.execute("update invoices set state='ok', total_vat=123 where id=?", (inv,))
        s, h, _ = req(event_url, form_event)
        first = count("select max(id) from events where item_id=?", item)
        assert s == 303 and h["Location"] == f"/vec/{item}/reklamace?udalost={first}"
        assert f"osoba={person};" in h["Set-Cookie"]
        assert count("select count(*) from events where id=? and kind='reklamace' and user_id=?", first, person) == 1
        assert "pozáruční opravu" not in req(h["Location"])[2]  # reklamace před koncem záruky
        assert 'class="razitko r-ceka"' in req(f"/vec/{item}")[2]
        assert f'value="{person}" checked' in req(f"/vec/{item}", cookie=f"osoba={person}")[2]
        assert req(event_url, form_event | {"date": today.isoformat(), "note": "druhá závada"})[0] == 303
        second = count("select max(id) from events")
        assert req(f"/vec/{item}/reklamace")[0] == 200
        assert "pozáruční opravu" in req(f"/vec/{item}/reklamace")[2]
        assert "druhá závada" in req(f"/vec/{item}/reklamace")[2]
        old = req(f"/vec/{item}/reklamace?udalost={first}")[2]
        assert "&lt;první závada&gt;" in old and "druhá závada" not in old
        assert req(event_url, form_event | {"kind": "vyrizeno", "date": today.isoformat(), "note": "x" * 1000})[0] == 303
        with db() as c:
            assert get_item(c, item)["event_kind"] == "vyrizeno"  # stejné datum: vyšší id vyhrává
        assert 'class="razitko z-po"' in req(f"/vec/{item}")[2]
        assert req(event_url, form_event | {"kind": "rozbite"})[0] == 303  # později zapsané, starší datum
        with db() as c:
            assert get_item(c, item)["event_kind"] == "vyrizeno"
        body = req(f"/vec/{item}")[2]
        assert f'/reklamace?udalost={first}' in body and f'/reklamace?udalost={second}' in body
        assert req(f"/vec/{item}/reklamace?udalost=999999")[0] == 404
        assert req(f"/vec/{item}/reklamace?udalost=xx")[0] == 404
        assert req("/vec/999999/reklamace")[0] == 404
        n_events = count("select count(*) from events")
        for change in ({"date": (today + dt.timedelta(days=1)).isoformat()}, {"kind": "xx"},
                       {"osoba": str(jana)}, {"osoba": ""}, {"osoba": "²"}, {"osoba": "9" * 100},
                       {"date": "špatně"}, {"date": ""}, {"note": "x" * 1001}):
            assert req(event_url, form_event | change)[0] == 400, change.keys()
            assert count("select count(*) from events") == n_events
        assert req("/vec/999999/udalost", form_event)[0] == 404
        assert req(event_url, form_event, origin="http://zly.example")[0] == 403
        s, h, _ = req(delete_url, {"udalost": first})
        assert s == 303 and h["Location"] == "/prihlasit" and count("select count(*) from events") == n_events
        with db() as c:
            other = c.execute("insert into items(invoice_id,user_id,name,created) values(?,?,'jiná','t')",
                              (inv, person)).lastrowid
        assert req(f"/vec/{other}/udalost-smazat", {"udalost": first}, cookie=ck)[0] == 404
        assert count("select count(*) from events") == n_events
        assert req(delete_url, {"udalost": "9" * 100}, cookie=ck)[0] == 404
        assert req(delete_url, {"udalost": first}, cookie=ck)[0] == 303
        assert count("select count(*) from events where id=?", first) == 0
        assert req(f"/vec/{item}/reklamace?udalost={first}")[0] == 404
        assert req(f"/vec/{other}/smazat", {}, cookie=ck)[0] == 303
        with db() as c:
            try:
                c.execute("insert into events(item_id,user_id,date,kind,created) values(?,?,?,'xx','t')", (item, person, past))
                raise AssertionError("CHECK events.kind neodmítl neznámý druh")
            except sqlite3.IntegrityError:
                pass
            c.execute("update items set warranty_end=? where id=?", (today.isoformat(), item))
        assert req(event_url, form_event | {"kind": "rozbite", "date": today.isoformat()})[0] == 303
        body = req(f"/vec/{item}?otevrit=opravene")[2]
        assert 'class="razitko r-chyba"' in body and 'name="akce-veci" open>\n<summary class="btn" id="udalost-opravene"' in body
        assert req(event_url, form_event | {"kind": "opravene", "date": today.isoformat()})[0] == 303
        assert 'class="razitko z-konci"' in req(f"/vec/{item}")[2]
        assert f'href="/vec/{item}"' in req("/?z=konci")[2]  # konec záruky dnes je zahrnutý
        for kind in ("prodane", "vyrazene"):
            assert req(event_url, form_event | {"kind": kind, "date": today.isoformat()})[0] == 303
            eid = count("select max(id) from events")
            with db() as c:
                assert get_item(c, item)["event_kind"] == kind
            for path in ("/", "/?z=konci"):
                body = req(path)[2]
                assert f'href="/vec/{item}"' not in body and 'class="prehled"' not in body
                assert 'Vše <b>0</b>' in body and 'Vyřazené <b>1</b>' in body
            body = req("/?stav=vyrazene")[2]
            assert f'href="/vec/{item}"' in body and 'class="visacka vyrazena"' in body
            assert f'href=/vec/{item}' in req(f"/faktura/{inv}")[2]  # doklad zachová i vyřazené věci
            assert f'<b>{EVENT_STAMPS[kind][1]}</b>' in req(f"/vec/{item}")[2]
            assert "Omylem? Událost může smazat správce." in req(f"/vec/{item}")[2]
            assert 'action="/vec/%s/udalost"' % item not in req(f"/vec/{item}")[2]
            if kind == "prodane":
                assert req(delete_url, {"udalost": eid}, cookie=ck)[0] == 303
                assert f'href="/vec/{item}"' in req("/")[2]  # smazání obnoví předchozí stav
        assert req(f"/vec/{item}/smazat", {}, cookie=ck)[0] == 303 and count("select count(*) from items where id=?", item) == 0
        assert count("select count(*) from events where item_id=?", item) == 0

        with tempfile.TemporaryDirectory() as scratch, patch.dict(os.environ, {}, clear=True), \
                patch.multiple(sys.modules[__name__], DATA=scratch, ENV_FILE=os.path.join(scratch, "dev.env")), \
                contextlib.closing(logging.FileHandler(os.path.join(scratch, "app.log"), encoding="utf-8")) as capture:
            capture.setFormatter(logging.Formatter(LOG_FORMAT))
            capture.addFilter(request_id)
            previous_level, previous_propagate = log.level, log.propagate
            log.setLevel(logging.INFO)
            log.propagate = False
            log.addHandler(capture)
            try:
                init()
                setup = "/prvni-spusteni"
                creds = {"name": "Správce", "email": "spravce@example.invalid", "pw": "falesne-heslo"}
                for path, data in (("/", None), ("/admin", None), ("/prihlasit", None), ("/nahrat", {}),
                                   ("/neznama", None), ("/admin/foundry", {})):
                    s, h, _ = req(path, data)
                    assert s == 303 and h["Location"] == setup
                assert req("/health")[0] == req("/static/nakupy.css")[0] == 200
                s, _, body = req(setup)
                assert s == 200 and 'autocomplete="new-password" minlength="8"' in body
                assert req(setup, creds, origin="http://zly.example")[0] == 403
                s, _, body = req(setup, creds | {"pw": "kratke"})
                assert s == 400 and "aspoň 8 znaků" in body and "kratke" not in body
                assert count("select count(*) from users") == count("select count(*) from sessions") == 0
                s, h, _ = req(setup, creds)
                assert s == 303 and h["Location"] == "/admin#foundry"
                ck = h["Set-Cookie"].split(";")[0]
                setup_rid = h["X-Request-Id"]
                with db() as c:
                    u = session_user(c, http.cookies.SimpleCookie(ck)["s"].value)
                    assert u and u["email"] == creds["email"] and check_pw(creds["pw"], u["pw"])
                uid = u["id"]
                for data in (None, creds | {"email": "jiny@example.invalid"}):
                    s, h, _ = req(setup, data)
                    assert s == 303 and h["Location"] == "/prihlasit" and "Set-Cookie" not in h
                assert count("select count(*) from users") == count("select count(*) from sessions") == 1
                assert req("/")[0] == 200 and "nezapnuté</span>, nové doklady se nepřečtou." in req("/admin", cookie=ck)[2]
                ops = req("/admin/provoz", cookie=ck)[2]
                assert all(label in ops for label in ("<dt>Databáze</dt><dd><span class=\"r-ok\">✓ v pořádku",
                                                       "Úložiště dokladů a fotek", "✗ nezapnuté", "Volné místo"))
                selftest_daily_limit(req, ck, uid)

                route = "/admin/foundry"
                ep, secret = "AZURE_FOUNDRY_ENDPOINT", "AZURE_FOUNDRY_KEY"
                key = "".join(("fake-foundry-", "secret-A1B2"))
                rejected = "".join(("fake-foundry-", "rejected-X9Y8"))
                config = {ep: "https://nakupy-f2.invalid/openai/v1", secret: key, "NAKUPY_MODEL": MODEL}
                deployments_url = "https://nakupy-f2.invalid/openai/deployments?api-version=2022-12-01"
                saved = Path(scratch, "foundry.env")
                # Nasazení identifikujeme podle id, nikoli podle názvu podkladového modelu.
                foreign = {"id": "cizi-model", "model": MODEL, "status": "succeeded"}
                deployed = json.dumps({"data": [foreign, {"id": MODEL, "status": "succeeded"}]}).encode()
                unavailable = json.dumps({"data": [foreign, {"id": MODEL, "status": "creating"}]}).encode()
                with patch("urllib.request.build_opener") as build, \
                        patch("urllib.request.urlopen", side_effect=AssertionError("selftest: žádná externí síť")), \
                        patch("time.sleep", side_effect=AssertionError("ověření nesmí čekat na retry")):
                    network = build.return_value.open
                    s, h, _ = req(route, config)
                    assert s == 303 and h["Location"] == "/prihlasit" and not build.called
                    s, _, _ = req(route, config, cookie=ck, origin="http://zly.example")
                    assert s == 403 and not build.called
                    with patch.dict(os.environ, {"NAKUPY_MODEL": "gpt-6-luna"}):
                        body = req("/admin", cookie=ck)[2]
                        assert '<span class="r-chyba">✗ Model gpt-6-luna není schválený, doklady se nečtou.</span>' in body
                    with patch.dict(os.environ, {"NAKUPY_PROVIDER": "xyz"}):
                        s, _, body = req("/admin", cookie=ck)
                        assert s == 200 and ('<span class="r-chyba">✗ Neznámý poskytovatel čtení xyz, '
                                             'doklady se nečtou.</span>') in body
                        build.assert_not_called()
                    s, _, body = req(route, config | {"NAKUPY_MODEL": "gpt-6-luna"}, cookie=ck)
                    assert s == 200 and "Vyber model ze seznamu." in body and not saved.exists() and not build.called
                    listing = io.BytesIO(deployed)
                    listing.status = 200
                    network.side_effect = [io.BytesIO(b'{"data":[]}'), listing]
                    with patch.dict(os.environ, {"NAKUPY_DAILY_USD": "0"}):
                        s, _, body = req(route, config, cookie=ck)
                    assert s == 200 and "Na dnešek je čtení dokladů vyčerpané." in body and not saved.exists()
                    assert [p.args[0].method for p in network.call_args_list] == ["GET", "GET"]
                    network.reset_mock()

                    network.side_effect = urllib.error.URLError("síť: " + key)
                    s, h, body = req(route, config, cookie=ck)
                    assert s == 200 and "nepodařilo ověřit" in body and not saved.exists()
                    assert network.call_count == 1 and key not in body + str(h)
                    network.reset_mock()
                    bad_payload = json.dumps({"error": {"code": "Unauthorized", "type": key, "message": key}}).encode()
                    network.side_effect = urllib.error.HTTPError(config[ep], 401, key, {}, io.BytesIO(bad_payload))
                    s, h, body = req(route, config, cookie=ck)
                    assert s == 200 and "Služba klíč nepřijala." in body and not saved.exists() and key not in body + str(h)
                    assert network.call_count == 1
                    network.reset_mock()
                    listing = io.BytesIO(deployed)
                    listing.status = 200
                    saved.write_text("NAKUPY_MODEL_IMG=gpt-6-luna\n", encoding="utf-8")
                    assert "NAKUPY_MODEL_IMG" not in settings()[0]
                    network.side_effect = [io.BytesIO(b'{"data":[]}'), listing, io.BytesIO(b'{"status":"incomplete"}')]
                    s, h, body = req(route, config, cookie=ck)
                    assert s == 303 and h["Location"] == "/admin#foundry" and key not in body + str(h)
                    assert stat.S_IMODE(saved.stat().st_mode) == 0o600 and env_file(saved)[secret] == key
                    stored = env_file(saved)
                    assert stored["NAKUPY_FOUNDRY_OK"] and "NAKUPY_MODEL_IMG" not in stored
                    assert stored["NAKUPY_FOUNDRY_MODELS"] == MODEL, "R3: nabídka musí být průnik s PRICE"
                    calls = network.call_args_list
                    assert [(p.args[0].method, p.args[0].full_url, p.kwargs["timeout"]) for p in calls] == [
                        ("GET", config[ep] + "/models", 30), ("GET", deployments_url, 30),
                        ("POST", config[ep] + "/responses", 30)]
                    assert json.loads(calls[-1].args[0].data) == {"model": MODEL, "input": "Odpověz jen OK.",
                                                                 "max_output_tokens": 16, "reasoning": {"effort": "low"}}
                    network.reset_mock()
                    s, h, body = req("/admin", cookie=ck)
                    assert s == 200 and "••••A1B2" in body and "nastaveno ve Správě" in body and key not in body + str(h)
                    assert 'name="AZURE_FOUNDRY_KEY" type="password" autocomplete="new-password">' in body
                    select = re.findall(r'<select name="NAKUPY_MODEL"[^>]*>(.*?)</select>', body, re.S)
                    assert len(select) == 1 and re.findall(r'<option value="([^"]*)"', select[0]) == [MODEL]
                    assert "Čte doklady a hledá fotky věcí." in body
                    assert "Model pro hledání fotek" not in body and 'name="NAKUPY_MODEL_IMG"' not in body
                    network.assert_not_called()
                    before = saved.read_bytes()
                    listing = io.BytesIO(unavailable)
                    listing.status = 200
                    network.side_effect = [io.BytesIO(b'{"data":[]}'), listing]
                    s, _, body = req(route, config, cookie=ck)
                    assert s == 200 and (f"Model {MODEL} v téhle službě není nasazený. "
                                         "Nasaď ho v portálu Azure AI Foundry pod stejným názvem.") in body
                    assert saved.read_bytes() == before and [p.args[0].method for p in network.call_args_list] == ["GET", "GET"]
                    network.reset_mock()
                    network.side_effect = [io.BytesIO(b'{"data":[]}'),
                                           urllib.error.HTTPError(deployments_url, 404, "", {}, io.BytesIO(b"{}")),
                                           io.BytesIO(b'{"status":"completed"}')]
                    s, h, body = req(route, config | {secret: ""}, cookie=ck)
                    assert s == 303 and env_file(saved)[secret] == key and key not in body + str(h)
                    assert env_file(saved)["NAKUPY_FOUNDRY_MODELS"] == ""
                    assert [p.args[0].method for p in network.call_args_list] == ["GET", "GET", "POST"]
                    assert all(p.args[0].get_header("Api-key") == key for p in network.call_args_list)
                    before = saved.read_bytes()
                    bad_payload = json.dumps({"error": {"code": "DeploymentNotFound", "type": rejected, "message": rejected}}).encode()
                    listing = io.BytesIO(deployed)
                    listing.status = 200
                    network.side_effect = [io.BytesIO(b'{"data":[]}'), listing,
                                           urllib.error.HTTPError(config[ep], 404, rejected, {}, io.BytesIO(bad_payload))]
                    s, h, body = req(route, config | {secret: rejected}, cookie=ck)
                    assert s == 200 and "Model gpt-6.2-sol v téhle službě není nasazený." in body
                    assert all(k not in body + str(h) for k in (key, rejected)) and saved.read_bytes() == before

                    Path(ENV_FILE).write_text(f"{ep}=https://dev.invalid\n{secret}=fake-dev-only\nNAKUPY_MODEL={MODEL}\n",
                                              encoding="utf-8")
                    assert settings()[0][ep] == config[ep] and settings()[0]["NAKUPY_MODEL"] == "gpt-6.2-sol"
                    with patch.dict(os.environ, {ep: "https://env.invalid", secret: ""}):
                        effective, sources = settings()
                        assert effective[ep] == "https://env.invalid" and effective[secret] == key
                        assert sources[ep] == "env" and sources[secret] == "gui"
                        body = req("/admin", cookie=ck)[2]
                        assert "nastaveno v instalaci (proměnné prostředí), tady se nemění" in body and "Ověřit a uložit" not in body
                        network.reset_mock()
                        assert req(route, config, cookie=ck)[0] == 200 and not network.called and saved.read_bytes() == before
                    saved.unlink()
                    assert settings()[0][ep] == "https://dev.invalid" and settings()[0]["NAKUPY_MODEL"] == MODEL

                    provider, openai_secret = "NAKUPY_PROVIDER", "NAKUPY_OPENAI_KEY"
                    openai_key = "".join(("fake-open", "ai-secret-C3D4"))
                    form = {provider: "openai", openai_secret: openai_key, "NAKUPY_MODEL": MODEL,
                            ep: "neplatná a ignorovaná adresa", secret: "ignorovaný klíč"}
                    models = json.dumps({"data": [{"id": MODEL}, {"id": "cizi-model"}]}).encode()
                    credit = b'{"error":{"code":"credit_balance_exhausted","type":"insufficient_quota"}}'
                    network.reset_mock()
                    with patch.dict(os.environ, {"OPENAI_API_KEY": openai_key}):
                        s, _, body = req(route, form | {openai_secret: ""}, cookie=ck)
                        assert s == 200 and "Vyplň klíč." in body and not saved.exists()
                    for invalid, message in (({provider: "xyz"}, "Vyber, kdo čte doklady."),
                                             ({openai_secret: "bad key"}, "Klíč má neplatný tvar."),
                                             ({"NAKUPY_MODEL": "cizi-model"}, "Vyber model ze seznamu.")):
                        s, _, body = req(route, form | invalid, cookie=ck)
                        assert s == 200 and message in body and not saved.exists()
                    network.assert_not_called()
                    network.side_effect = [io.BytesIO(models), io.BytesIO(b'{"status":"completed"}')]
                    assert req(route, form, cookie=ck)[0] == 303
                    assert not {ep, secret} & env_file(saved).keys(), "OpenAI nesmí kopírovat vývojové Foundry hodnoty"
                    with patch.object(sys.modules[__name__], "ENV_FILE", ""):
                        s, _, body = req("/health")
                        assert s == 200 and json.loads(body)["checks"]["foundry"] is True
                        assert "Čtení dokladů · OpenAI (model " + MODEL in req("/admin/o-aplikaci", cookie=ck)[2]

                    # Obě uložené konfigurace přežijí přepnutí, ale připlížená pole nikoli.
                    saved.write_text(f"{ep}={config[ep]}\n{secret}={key}\nNAKUPY_FOUNDRY_MODELS={MODEL}\n"
                                     "CIZI_KLIC=zahodit\n", encoding="utf-8")
                    before = saved.read_bytes()
                    openai_model_missing = f"Model {MODEL} tvůj účet OpenAI nenabízí."
                    for responses, message, methods in (
                        ([io.BytesIO(b'{"data":[{"id":"cizi-model"}]}')], openai_model_missing, ["GET"]),
                        ([io.BytesIO(b'{"data":[{}]}')], "nepodařilo ověřit", ["GET"]),
                        ([urllib.error.HTTPError(OPENAI_BASE, 401, "", {}, io.BytesIO(b"{}"))],
                         "OpenAI klíč nepřijalo.", ["GET"]),
                        ([io.BytesIO(models), urllib.error.HTTPError(OPENAI_BASE, 404, "", {},
                                                                    io.BytesIO(b'{"error":{"code":"model_not_found"}}'))],
                         openai_model_missing, ["GET", "POST"]),
                        ([io.BytesIO(models), urllib.error.HTTPError(OPENAI_BASE, 429, "", {}, io.BytesIO(credit))],
                         "Účet OpenAI nemá kredit.", ["GET", "POST"]),
                    ):
                        network.reset_mock()
                        network.side_effect = responses
                        s, _, body = req(route, form, cookie=ck)
                        assert s == 200 and message in body and saved.read_bytes() == before
                        assert settings()[0][provider] == "foundry"
                        assert [p.args[0].method for p in network.call_args_list] == methods
                    network.reset_mock()
                    network.side_effect = [io.BytesIO(models)]
                    with patch.dict(os.environ, {"NAKUPY_DAILY_USD": "0"}):
                        s, _, body = req(route, form, cookie=ck)
                        assert s == 200 and "Na dnešek je čtení dokladů vyčerpané." in body and saved.read_bytes() == before
                    network.assert_called_once()
                    assert network.call_args.args[0].method == "GET"
                    network.reset_mock()
                    with patch.dict(os.environ, {"NAKUPY_OPENAI_KEY": openai_key}):
                        s, _, body = req(route, form, cookie=ck)
                        assert s == 200 and "tady se nemění" in body and "Ověřit a uložit" not in body
                        assert saved.read_bytes() == before
                        network.assert_not_called()
                    network.side_effect = [io.BytesIO(models), io.BytesIO(b'{"status":"completed"}')]
                    before_files = set(saved.parent.iterdir())
                    with patch("os.replace", side_effect=OSError("test zápisu")) as replace:
                        s, _, body = req(route, form, cookie=ck)
                    replace.assert_called_once()
                    assert s == 200 and "nepodařilo uložit" in body and saved.read_bytes() == before
                    assert settings()[0][provider] == "foundry" and set(saved.parent.iterdir()) == before_files
                    network.reset_mock()
                    network.side_effect = [io.BytesIO(models), io.BytesIO(b'{"status":"completed"}')]
                    assert req(route, form, cookie=ck)[0] == 303
                    stored = env_file(saved)
                    assert stored.get(secret) == key and stored.get(ep) == config[ep], "OpenAI musí zachovat uložený Foundry klíč a endpoint"
                    assert stored == {ep: config[ep], secret: key, provider: "openai", openai_secret: openai_key,
                                      "NAKUPY_MODEL": MODEL, "NAKUPY_OPENAI_MODELS": MODEL, "NAKUPY_FOUNDRY_MODELS": MODEL,
                                      "NAKUPY_FOUNDRY_OK": stored["NAKUPY_FOUNDRY_OK"]}
                    assert stored["NAKUPY_FOUNDRY_OK"] and stat.S_IMODE(saved.stat().st_mode) == 0o600
                    calls = [p.args[0] for p in network.call_args_list]
                    assert [(p.method, p.full_url) for p in calls] == [
                        ("GET", OPENAI_BASE + "/models"), ("POST", OPENAI_BASE + "/responses")]
                    assert all(p.get_header("Authorization") == "Bearer " + openai_key and not p.has_header("Api-key") for p in calls)
                    assert json.loads(calls[-1].data)["max_output_tokens"] == 16
                    body = req("/admin", cookie=ck)[2]
                    assert '<form method="post" action="/admin/foundry#foundry" class="cteni-form" novalidate>' in body
                    assert '<legend>Kdo čte doklady</legend>' in body
                    assert 'name="NAKUPY_PROVIDER" value="openai" checked' in body
                    assert f"<dt>Poskytovatel</dt><dd>OpenAI " in body and OPENAI_BASE + " (pevná)" in body
                    assert "••••C3D4" in body and "••••A1B2" not in body
                    assert re.findall(r'<input[^>]+name="([^"]+)"', body.split('class="cteni-openai">')[1].split('</div></div>')[0]) == [
                        openai_secret]
                    with patch.dict(PRICE, {"foundry": dict.fromkeys(("schvaleny-foundry", MODEL)),
                                            "openai": dict.fromkeys(("schvaleny-openai", MODEL))}):
                        saved.write_text(before.decode() + "NAKUPY_OPENAI_MODELS=schvaleny-openai,cizi-model\n",
                                         encoding="utf-8")
                        body = req("/admin", cookie=ck)[2]
                        select = re.findall(r'<select name="NAKUPY_MODEL"[^>]*>(.*?)</select>', body, re.S)
                        assert len(select) == 1 and re.findall(r'<option value="([^"]*)"', select[0]) == [MODEL, "schvaleny-openai"]
                        saved.write_text("".join(f"{k}={v}\n" for k, v in stored.items()), encoding="utf-8")

                    Path(DATA, "faktury", "credit.pdf").write_bytes(b"%PDF-1.4\n")
                    with db() as c:
                        credit_inv = c.execute("insert into invoices(user_id,file,mime,uploaded) values(?,'credit.pdf','application/pdf',?)",
                                               (uid, now())).lastrowid
                    network.reset_mock()
                    network.side_effect = [urllib.error.HTTPError(OPENAI_BASE, 429, "", {}, io.BytesIO(credit))]
                    process(credit_inv)
                    network.assert_called_once()
                    assert network.call_args.args[0].method == "POST"
                    with db() as c:
                        invoice = get_invoice(c, credit_inv)
                        assert invoice["state"] == "error" and invoice["attempts"] == 1 and invoice["usd"] is None
                    invoice_path = f"/faktura/{credit_inv}"
                    assert "Čtení dokladů teď nejde, účet služby nemá kredit. Řekni správci." in req(invoice_path)[2]

                    # Spustit pouze produkční startovní formát, nikdy main() ani jeho server.
                    import ast
                    source = ast.parse(Path(__file__).read_text(encoding="utf-8"))
                    startup = next(n for n in source.body if isinstance(n, ast.FunctionDef) and n.name == "main")
                    start_log = next(n for n in startup.body if isinstance(n, ast.Expr) and "start verze" in ast.unparse(n))
                    start_code = compile(ast.Module(body=[start_log], type_ignores=[]), __file__, "exec")
                    both = f"<test>{key}/{openai_key}"
                    network.reset_mock()
                    with patch.dict(os.environ, {"NAKUPY_MODEL": both, "NAKUPY_FOUNDRY_OK": both}):
                        exec(start_code, globals(), {"version": 1, "config": settings()[0]})
                        with db() as c:
                            c.execute("update invoices set state='pending', attempts=0 where id=?", (credit_inv,))
                        process(credit_inv)
                        err = count("select error from invoices where id=?", credit_inv)
                        assert "není schválený" in err and not any(k in err for k in (key, openai_key))
                        for path in ("/admin", "/admin/provoz", "/admin/o-aplikaci", "/health", invoice_path):
                            s, h, body = req(path, cookie=ck)
                            assert s == 200 and not any(k in body + str(h) for k in (key, openai_key)), path
                        body = req("/admin/o-aplikaci", cookie=ck)[2]
                        assert "Čtení dokladů · OpenAI (model &lt;test&gt;••••/••••)" in body
                        with patch.dict(os.environ, {provider: "foundry"}):
                            body = req("/admin/o-aplikaci", cookie=ck)[2]
                            assert "Čtení dokladů · Azure AI Foundry (model &lt;test&gt;••••/••••)" in body
                        network.assert_not_called()
                    with db() as c:
                        c.execute("delete from invoices where id=?", (credit_inv,))
                    network.reset_mock()
                    listing = io.BytesIO(deployed)
                    listing.status = 200
                    network.side_effect = [io.BytesIO(b"{}"), listing, io.BytesIO(b'{"status":"completed"}')]
                    assert req(route, config | {provider: "foundry", secret: "", openai_secret: "ignorovat"}, cookie=ck)[0] == 303
                    assert env_file(saved)[secret] == key
                    assert env_file(saved)[provider] == "foundry" and env_file(saved)[openai_secret] == openai_key
                    assert [p.args[0].method for p in network.call_args_list] == ["GET", "GET", "POST"]
                    assert all(p.args[0].get_header("Api-key") == key for p in network.call_args_list)
                    saved.unlink()
                    Path(ENV_FILE).write_text(f"{openai_secret}={openai_key}\n", encoding="utf-8")
                    listing = io.BytesIO(deployed)
                    listing.status = 200
                    network.side_effect = [io.BytesIO(b"{}"), listing, io.BytesIO(b'{"status":"completed"}')]
                    assert req(route, config, cookie=ck)[0] == 303 and openai_secret not in env_file(saved)
                    saved.unlink()
                    Path(ENV_FILE).write_text(f"{ep}=https://dev.invalid\n{secret}=fake-dev-only\nNAKUPY_MODEL={MODEL}\n",
                                              encoding="utf-8")
                with patch.multiple(sys.modules[__name__], DATA=os.path.join(scratch, "race")):
                    init()
                    gate = threading.Barrier(2)
                    # Oba POST musí nejdřív projít centrální kontrolou, pak spolu soupeří o zámek SQLite.
                    with patch.object(H, "same_origin", side_effect=lambda: gate.wait(timeout=5) in (0, 1)), \
                            ThreadPoolExecutor(max_workers=2) as pool:
                        results = [pool.submit(req, setup, creds | {"email": f"race{i}@example.invalid"}) for i in range(2)]
                        answers = [f.result(timeout=10) for f in results]
                    assert sorted((s, h["Location"]) for s, h, _ in answers) == [(303, "/admin#foundry"), (303, "/prihlasit")]
                    assert sum("Set-Cookie" in h for _, h, _ in answers) == 1
                    assert count("select count(*) from users where is_admin=1 and pw is not null") == 1
                    assert count("select count(*) from sessions") == 1
                logged = Path(scratch, "app.log").read_text(encoding="utf-8")
                assert f"INFO [{setup_rid}] první spuštění: správce {uid}, ip 127.0.0.1" in logged
                assert logged.count("první spuštění odmítnuto: správce už existuje, ip 127.0.0.1") == 3
                assert (f"nastavení Foundry: správce {uid}, zdroj Správa, host nakupy-f2.invalid, model {MODEL}, "
                        f"nasazené schválené {MODEL}, klíč změněn: ano") in logged
                assert "nasazené schválené neznámé, klíč změněn: ne" in logged
                assert "krok model, model gpt-6.2-sol, není v seznamu nasazení" in logged
                assert len(re.findall(r"^.* WARNING .*krok seznam nasazení, HTTP 404, error.code=-, error.type=-$",
                                      logged, re.M)) == 1
                assert "krok klíč, model -, HTTP 401, error.code=Unauthorized, error.type=-" in logged
                assert "krok model, model gpt-6.2-sol, HTTP 404, error.code=DeploymentNotFound, error.type=-" in logged
                assert "nastavení OpenAI:" in logged and f"host api.openai.com, model {MODEL}, nabídka {MODEL}" in logged
                assert "start verze" in logged and "model <test>••••/••••" in logged
                assert all(v not in logged for v in (key, openai_key, rejected, "A1B2", "C3D4", "X9Y8", creds["pw"]))
                selftest_ops(req, base, ck, uid)

                with db() as c:
                    other = set_admin("druhy@example.invalid", "Druhý správce", creds["pw"], c)
                    regular = c.execute("insert into users(name) values('Osoba')").lastrowid
                email_route = f"/admin/uzivatel/{uid}/email"
                new_email = "novy@example.invalid"
                form = {"email": f" {new_email.upper()} "}
                s, h, _ = req(email_route, form)
                assert s == 303 and h["Location"] == "/prihlasit"
                assert req(email_route, form, cookie=ck, origin="http://zly.example")[0] == 403
                assert count("select email from users where id=?", uid) == creds["email"]
                warnings = []
                for target, email, reason, detail in (
                    (uid, "ne platny@example.invalid", "neplatný", "Zadej celou e-mailovou adresu"),
                    (uid, " DRUHY@EXAMPLE.INVALID ", "duplicita", EMAIL_IN_USE),
                    (regular, new_email, "nesprávce", "E-mail má jen správce. Nejdřív ho udělej správcem."),
                ):
                    s, h, body = req(f"/admin/uzivatel/{target}/email", {"email": email}, cookie=ck)
                    assert s == 200 and '<p class="zprava chyba">' + detail in body
                    warnings.append(f"WARNING [{h['X-Request-Id']}] správa: správce {uid} nezměnil e-mail správce {target} ({reason})")
                assert count("select email from users where id=?", uid) == creds["email"]
                assert count("select email from users where id=?", regular) is None

                second_email = "druhy-novy@example.invalid"
                success = []
                for target, email, data in ((uid, new_email, form), (other, second_email, {"email": second_email})):
                    before_pw = count("select pw from users where id=?", target)
                    s, h, body = req(f"/admin/uzivatel/{target}/email", data, cookie=ck)
                    assert s == 200 and "Set-Cookie" not in h
                    assert f"E-mail je uložený. Správce se teď přihlašuje adresou {email}." in body
                    assert count("select email from users where id=?", target) == email
                    assert count("select pw from users where id=?", target) == before_pw
                    success.append(f"INFO [{h['X-Request-Id']}] správa: správce {uid} změnil e-mail správce {target}")
                assert req("/ucet", cookie=ck)[0] == 200 and count("select count(*) from sessions where user_id=?", uid) == 1
                assert req("/prihlasit", {"email": creds["email"], "pw": creds["pw"]})[0] == 401
                assert req("/prihlasit", {"email": new_email, "pw": creds["pw"]})[0] == 303
                reset_pw = "nove-testovaci-heslo"
                run = subprocess.run([sys.executable, __file__, "--admin", new_email], text=True, capture_output=True,
                                     input=f"{reset_pw}\n{reset_pw}\n", start_new_session=True, timeout=10,
                                     env={"NAKUPY_DATA": scratch, "FOUNDRY_ENV_FILE": os.devnull})
                assert run.returncode == 0 and "odhlášeno 2 relací" in run.stdout
                assert req("/ucet", cookie=ck)[0] == 303 and count("select count(*) from sessions where user_id=?", uid) == 0
                assert req("/prihlasit", {"email": new_email, "pw": reset_pw})[0] == 303
                logged = Path(scratch, "app.log").read_text(encoding="utf-8")
                assert all(message in logged for message in warnings + success)
                assert "správa: správce %s, uzivatel %s email" % (uid, uid) in logged
                assert all(value not in logged for value in (creds["email"], new_email, second_email, "druhy@example.invalid",
                                                              "ne platny@example.invalid", creds["pw"], reset_pw))
            finally:
                log.removeHandler(capture)
                log.setLevel(previous_level)
                log.propagate = previous_propagate
    finally:
        srv.shutdown()
        srv.server_close()


def selftest_about(req, cookie):
    from unittest import TestCase
    from unittest.mock import patch

    path = "/admin/o-aplikaci"
    status, headers, _ = req(path)
    assert status == 303 and headers["Location"] == req("/admin/provoz")[1]["Location"] == "/prihlasit"

    with tempfile.TemporaryDirectory() as root, patch.object(sys.modules[__name__], "HERE", root):
        changelog, license_file = Path(root, "CHANGELOG.md"), Path(root, "LICENSE")
        heading = f"## {VERSION} – 2026-12-01\n"
        changelog.write_text(heading, encoding="utf-8")
        license_file.write_text("MIT <autor & ostatní>", encoding="utf-8")
        status, _, body = req(path, cookie=cookie)
        assert status == 200 and f"<dt>Verze</dt><dd>{VERSION}" in body
        assert "vydaná 1.\u00a012.\u00a02026" in body, "O aplikaci: chybí datum aktuální verze"
        assert "MIT · svobodný software" in body and "<pre>MIT &lt;autor &amp; ostatní&gt;</pre>" in body
        assert "<dt>Web</dt>" in body and "Osobní stránky" not in body
        repo = "https://github.com/vitezslavs/nakupy"
        for href in (repo, repo + "/issues", repo + f"/releases/tag/v{VERSION}", "https://vitezslavsnorich.cz"):
            assert f'href="{href}" target="_blank" rel="noopener"' in body, href
        assert f'<a href="{path}" aria-current="page">O aplikaci</a></nav>' in body
        assert "Čtení dokladů · zatím nenastavené" in body
        foundry_key = "synthetic-" + "x" * 24
        with patch.dict(os.environ, {"AZURE_FOUNDRY_ENDPOINT": "https://foundry.invalid",
                                     "AZURE_FOUNDRY_KEY": foundry_key, "NAKUPY_MODEL": f"<test>{foundry_key}"}):
            body = req(path, cookie=cookie)[2]
        assert "Azure AI Foundry (model &lt;test&gt;••••)" in body and foundry_key not in body

        prefix = "## Nevydáno\n\n## 0.0.0 – 2024-01-02\n\n"
        changelog.write_text(prefix + heading, encoding="utf-8")
        assert "vydaná 1.\u00a012.\u00a02026" in req(path, cookie=cookie)[2]
        changelog.write_text(prefix, encoding="utf-8")
        assert "vydaná " not in req(path, cookie=cookie)[2]
        changelog.unlink()
        license_file.unlink()
        with TestCase().assertNoLogs(log, "WARNING"):
            status, _, body = req(path, cookie=cookie)
        assert status == 200 and "vydaná " not in body and "<details>" not in body

        real_read = Path.read_text
        for file, absent in ((changelog, "vydaná "), (license_file, "<details>")):
            file.write_text(heading if file == changelog else "MIT", encoding="utf-8")
            for error in (OSError("sensitive path"), UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid byte")):
                def read_text(p, **kwargs):
                    if p == file:
                        raise error
                    return real_read(p, **kwargs)

                with patch.object(Path, "read_text", read_text), TestCase().assertLogs(log, "WARNING") as captured:
                    status, _, body = req(path, cookie=cookie)
                assert status == 200 and absent not in body
                assert [(r.levelname, r.getMessage()) for r in captured.records] == [
                    ("WARNING", f"o aplikaci: soubor {file.name} nejde přečíst ({type(error).__name__})")]


def selftest_selection(req, person, foreign_item, cookie):
    """Čtení → výběr → šuplík: pleny zůstanou jen na dokladu, zásuvka je v šuplíku. Model i fotky jsou náhrady."""
    from unittest.mock import patch

    module = sys.modules[__name__]

    def thing(name, category, price):
        return dict.fromkeys(("manufacturer", "model", "description", "specs", "product_url", "image_url")) | {
            "name": name, "category": category, "quantity": 1, "price_vat": price, "price_novat": None, "vat_rate": 21,
            "warranty_months": 24, "image_pages": []}
    result = {"merchant": "Zkušební obchod", "merchant_ico": None, "number": "V-1", "purchase_date": "2026-12-01",
              "currency": "CZK", "total_vat": 1500, "total_novat": None,
              "items": [thing("Pleny A", "Drogerie a kosmetika", 600), thing("Chytrá zásuvka", "Elektronika", 300),
                        thing("Pleny B", "Hračky a děti", 600)]}
    with db() as c:
        iid = c.execute("insert into invoices(user_id,file,mime,uploaded) values(?,'vyber','application/pdf',?)",
                        (person, now())).lastrowid
    path = os.path.join(DATA, "faktury", "vyber")
    Path(path).write_bytes(b"%PDF")
    page_url, choose = f"/faktura/{iid}", f"/faktura/{iid}/vyber"

    def fake_photo(item_id, *_):
        SEARCHING.discard(item_id)
        return "x"

    def read(items):
        with db() as c:
            c.execute("update invoices set state='pending', attempts=0 where id=?", (iid,))
        with patch.object(module, "call", return_value=(result | {"items": items}, 0)), \
                patch.object(module, "fill_image", side_effect=fake_photo) as photo:
            process(iid)
        with db() as c:
            rows = c.execute("select id, name, zarazeno from items where invoice_id=? order by id", (iid,)).fetchall()
        generation = re.search(r'name="generace" value="([^"]+)"', req(page_url)[2])[1]
        return ({r["name"]: r["id"] for r in rows}, [r["zarazeno"] for r in rows],
                [a.args[0] for a in photo.call_args_list], {"generace": html.unescape(generation)})

    def drawer():
        body = req("/")[2]
        return [name for name in ("Pleny A", "Chytrá zásuvka", "Pleny B") if f"<h3>{name}</h3>" in body]

    def snapshot():
        with db() as c:
            return (c.execute("select state, vybrat from invoices where id=?", (iid,)).fetchone(),
                    c.execute("select id, zarazeno from items where invoice_id=? order by id", (iid,)).fetchall())

    def rejected(form, origin=None):
        before = snapshot()
        if origin is None:
            s, _, body = req(choose, form)
            assert s == 400 and "Doklad se mezitím změnil." in body, f"{form}: HTTP {s}"
        else:
            assert req(choose, form, origin=origin)[0] == 403
        assert snapshot() == before

    def committed_photo(_, item_id, *_args):
        invoice, rows = snapshot()  # jako worker na samostatném spojení
        assert invoice["vybrat"] == 0 and dict(rows)[item_id] == 1

    try:
        overview = re.search(r'<div class="prehled"[^>]*><div><b>.*?</span></div>', req("/")[2])
        ids, picked, photos, form = read(result["items"][:1])  # i samotná drogerie se zařadí bez ptaní
        assert picked == [1] and photos == [ids["Pleny A"]] and drawer() == ["Pleny A"]
        assert 'class="tiskarna vyber"' not in req("/")[2]

        stale = form | {f'vec-{ids["Pleny A"]}': "1"}
        ids, picked, photos, form = read(result["items"])
        assert picked == [0, 1, 1] and photos == [ids["Chytrá zásuvka"], ids["Pleny B"]]  # Drogerie se nepředvybírá
        body = req("/")[2]
        assert drawer() == [] and 'class="tiskarna vyber"' in body and "Přečteno: 3\u00a0věci." in body
        assert overview and overview[0] in body and "Chytrá zásuvka" not in req("/?q=Chytr")[2]
        assert f'/vec/{ids["Chytrá zásuvka"]}"' not in req("/admin/provoz", cookie=cookie)[2]
        body = req(page_url)[2]
        assert f'name="vec-{ids["Pleny A"]}" value="1">' in body and f'name="vec-{ids["Chytrá zásuvka"]}" value="1" checked>' in body
        assert "<b>Vyber<br>věci</b>" in body and f'href=/vec/{ids["Chytrá zásuvka"]}' not in body

        one = form | {f'vec-{ids["Chytrá zásuvka"]}': "1"}
        added = form | {f'vec-{ids["Pleny A"]}': "1"}
        with patch.object(log, "warning") as warn:
            rejected(one | {f"vec-{foreign_item}": "1"})
            rejected(stale)  # původní řádek po přečtení znovu nesmí získat význam nového
            rejected(form | {"vse": "1", f"vec-{foreign_item}": "1"})
            assert warn.call_count == 3 and choose in str(warn.call_args_list[0])
        rejected(one, origin="http://zly.example")
        with patch.object(module, "bg", side_effect=committed_photo) as worker, patch.object(log, "info") as info:
            s, h, _ = req(choose, one)
            assert s == 303 and h["Location"] == "/#vitrina" and drawer() == ["Chytrá zásuvka"]
            worker.assert_not_called()  # fotka předvybrané věci se hledala už po přečtení
            assert any("výběr, v šuplíku" in str(call) and str(ids["Pleny A"]) in str(call) for call in info.call_args_list)
            body = req(page_url)[2]
            assert "<dd>1 z 3</dd>" in body and '<s class="mute">Pleny A</s>' in body and "Hotovo · 1\u00a0věc<" in body
            assert "Uložit výběr" in body and 'class="tiskarna vyber"' not in req("/")[2]
            body = req("/admin/provoz", cookie=cookie)[2]
            assert f'<a href="/vec/{ids["Chytrá zásuvka"]}">Chytrá zásuvka</a>' in body
            assert f'<a href="/vec/{ids["Pleny A"]}">Pleny A</a>' not in body
            # Změna názoru: dodatečně přidaná věc si najde fotku, vynechaná z šuplíku zmizí.
            s, h, _ = req(choose, added)
            assert s == 303 and h["Location"] == page_url and drawer() == ["Pleny A"]
            assert req(choose, form)[0] == req(choose, added)[0] == 303  # při běžícím hledání se nové nespustí
            worker.assert_called_once_with(fill_image, ids["Pleny A"], [], [None])
            SEARCHING.discard(ids["Pleny A"])
            assert req(choose, form)[0] == 303 and drawer() == []  # nic: doklad zůstane, šuplík je bez věcí
            with db() as c:
                c.execute("update items set image='test.png' where id=?", (ids["Pleny A"],))
            assert req(choose, added)[0] == 303 and worker.call_count == 1  # už má fotku
            with db() as c:
                c.execute("update items set image=null where id=?", (ids["Pleny A"],))
        ids, _, _, form = read(result["items"])
        assert f'name="vse" value="1"><input type="hidden" name="generace" value="{E(form["generace"])}">' in req("/")[2]
        with patch.object(module, "bg"):
            assert req(choose, form | {"vse": "1"})[0] == 303 and drawer() == ["Pleny A", "Chytrá zásuvka", "Pleny B"]
        with db() as c:
            c.execute("update invoices set state='pending' where id=?", (iid,))
        with patch.object(log, "warning"):
            rejected(form)  # právě se čte znovu; prázdný POST nesmí odznačit stávající výběr
        with db() as c:
            c.execute("delete from items where invoice_id=?", (iid,))
            c.execute("update invoices set state='ok', vybrat=1 where id=?", (iid,))
        assert f'action="{choose}"' in req(page_url)[2]
        with patch.object(log, "warning"), patch.object(module, "bg") as worker:
            deleted = {f'vec-{ids["Pleny A"]}': "1"}
            rejected(form | deleted)  # mezitím správce smazal všechny položky
            current = re.search(r'name="generace" value="([^"]+)"', req(page_url)[2])[1]
            rejected({"generace": html.unescape(current), "vse": "1"} | deleted)
            rejected(form | {"vse": "1"})
            worker.assert_not_called()
        with patch.object(module, "bg") as worker:
            s, h, _ = req(choose, form)
            assert s == 303 and h["Location"] == "/#vitrina" and 'class="tiskarna vyber"' not in req("/")[2]
            worker.assert_not_called()

        old, _, _, form = read(result["items"][1:])  # dva nejvyšší řádky v DB
        last = old["Pleny B"]
        assert req(f"/vec/{last}/smazat", {}, cookie=cookie)[0] == 303
        new, _, _, _ = read(result["items"][:2])
        assert new["Pleny A"] == last  # SQLite nové drogerii přidělilo právě uvolněné ID
        with patch.object(module, "bg") as worker:
            rejected(form | {f"vec-{last}": "1"})
            rejected(form | {"vse": "1", f"vec-{last}": "1"})
            rejected(form | {"vse": "1"})
            worker.assert_not_called()

        for item_id in new.values():
            assert req(f"/vec/{item_id}/smazat", {}, cookie=cookie)[0] == 303
        with patch.object(module, "now", return_value="2026-12-22 20:43:10"):
            old, _, _, form = read(result["items"][:2])
            for item_id in old.values():
                assert req(f"/vec/{item_id}/smazat", {}, cookie=cookie)[0] == 303
            new, _, _, current = read(result["items"][:2])
        assert new == old and current != form  # identické ID, obsah i sekunda vytvoření
        with patch.object(module, "bg") as worker:
            rejected(form | {f'vec-{old["Pleny A"]}': "1"})
            rejected(form | {"vse": "1"})
            rejected(form)
            worker.assert_not_called()
    finally:
        SEARCHING.clear()
        os.remove(path)
        with db() as c:
            c.execute("delete from invoices where id=?", (iid,))


def selftest_daily_limit(req, cookie, uid):
    from unittest.mock import patch

    route = "/admin/strop"
    saved = Path(DATA, "strop.txt")
    log_path = Path(DATA, "app.log")
    form = {"strop": "2,5"}
    assert daily_limit() == 5 and not saved.exists()
    body = req("/admin", cookie=cookie)[2]
    assert "(výchozí)" in body and f'action="{route}#foundry"' in body
    assert "0 zastaví placené čtení i hledání fotek." in body
    status, headers, _ = req(route, form)
    assert status == 303 and headers["Location"] == "/prihlasit"
    assert req(route, form, cookie=cookie, origin="http://zly.example")[0] == 403
    assert req(route, form, cookie=cookie, headers={"Content-Length": "-1"})[0] == 400
    assert req(route, cookie=cookie)[0] == 404 and not saved.exists()
    replace = os.replace

    def atomic(src, dst):
        assert Path(src).parent == saved.parent and Path(dst) == saved
        assert Path(src).read_text() == "2.5\n" and Path(src).stat().st_mode & 0o777 == 0o600
        assert not saved.exists()
        replace(src, dst)

    with patch("os.replace", side_effect=atomic) as swap, \
            patch.object(sys.modules[__name__], "foundry", side_effect=AssertionError("placené volání")) as paid:
        status, _, body = req(route, form, cookie=cookie)
        assert status == 200 and '<section class="sekce" id="foundry"><h2>Čtení dokladů</h2>' \
            '<p class="zprava">Denní strop je uložený.</p>' in body
        swap.assert_called_once()
        paid.assert_not_called()
    assert daily_limit() == 2.5 and saved.read_text() == "2.5\n"
    body = req("/admin", cookie=cookie)[2]
    assert "2,50\u00a0USD" in body and "(nastaveno ve Správě)" in body
    with patch.dict(os.environ, {"NAKUPY_DAILY_USD": "neplatna-hodnota-prostredi"}):
        status, _, body = req("/admin/provoz", cookie=cookie)
        assert status == 200 and '<span class="r-chyba">✗ NAKUPY_DAILY_USD musí být konečné číslo od 0 do 100' in body
        assert "placená volání jsou zastavená" in body and "neplatna-hodnota-prostredi" not in body
    with patch.dict(os.environ, {"NAKUPY_DAILY_USD": "3"}):
        assert daily_limit() == 3
        body = req("/admin", cookie=cookie)[2]
        assert f'action="{route}#foundry"' not in body
        assert "3\u00a0USD" in body and "(nastaveno v instalaci (proměnné prostředí), tady se nemění)" in body
        assert req(route, {"strop": "42"}, cookie=cookie)[0] == 409
    assert daily_limit() == 2.5
    for bad in ("100,01", "-1", "nan", "inf", "nezapisovat-tento-text"):
        status, _, body = req(route, {"strop": bad}, cookie=cookie)
        assert status == 400 and '<p class="zprava chyba">Zadej částku od 0 do 100 USD.</p>' in body
        assert daily_limit() == 2.5
    with patch("os.replace", side_effect=PermissionError("test zápisu")) as swap:
        status, _, body = req(route, {"strop": "1"}, cookie=cookie)
        assert status == 500 and "Denní strop se nepodařilo uložit." in body
        assert daily_limit() == 2.5 and not Path(swap.call_args.args[0]).exists()
    for value in ("0", "100"):
        assert req(route, {"strop": value}, cookie=cookie)[0] == 200 and daily_limit() == float(value)
    assert saved.read_text() == "100.0\n"

    saved.write_text("neplatny-soukromy-obsah")
    warning = "denní strop: strop.txt je neplatný nebo nejde přečíst"
    with patch.object(sys.modules[__name__], "DAILY_LIMIT_WARNED", False):
        status, _, body = req("/admin/provoz?jen=chyby&text=strop.txt", cookie=cookie)
        assert status == 200 and '<span class="r-chyba">✗ Neplatný denní strop v strop.txt' in body
        assert re.search(r'<div class="warn">[^<]*' + re.escape(warning), body)
        assert "neplatny-soukromy-obsah" not in body
        for _ in range(2):
            try:
                with db() as c:
                    limit_hit(c, "-", "-", "test")
            except ValueError as exc:
                assert str(exc) == "Neplatný denní strop v strop.txt"
            else:
                raise AssertionError("neplatný soubor nesmí povolit placené volání")
        with patch.dict(os.environ, {"NAKUPY_DAILY_USD": "3"}):
            assert daily_limit() == 3
        assert req(route, form, cookie=cookie)[0] == 200 and daily_limit() == 2.5
    logged = log_path.read_text(encoding="utf-8")
    assert f"správa: správce {uid} nastavil denní strop 5.0 → 2.5 USD" in logged
    for reason in ("mimo rozsah", "není konečné číslo", "není číslo"):
        assert f"správa: správce {uid} nezměnil denní strop ({reason})" in logged
    assert f"správa: správce {uid}, denní strop se nepodařilo uložit (PermissionError: test zápisu)" in logged
    assert logged.count(warning) == 1
    assert not any(v in logged for v in ("nezapisovat-tento-text", "neplatny-soukromy-obsah", "neplatna-hodnota-prostredi"))
    saved.unlink()


def selftest_ops(req, base, cookie, uid):
    from pathlib import Path
    from unittest.mock import patch

    log_path = Path(DATA, "app.log")
    img = Path(DATA, "img")
    with db() as c:
        c.execute("insert into invoices(user_id,file,mime,uploaded) values(?,'test','application/pdf',?)", (uid, now()))

    def health(http, status, checks=None, pending=1):
        s, h, body = req("/health")
        assert s == http and h.get_content_type() == "application/json"
        flags = dict.fromkeys(("db", "dirs", "foundry", "disk"), True) | (checks or {})
        assert json.loads(body) == {"status": status, "checks": flags, "pending": pending,
                                    "since": STARTED, "version": VERSION, "updating": False}

    # Falešné Foundry z předchozího testu; disk a čas jsou deterministické, žádná vnější síť.
    clock = [1000]
    with patch("shutil.disk_usage") as disk, \
            patch("time.monotonic", side_effect=lambda: clock[0]), patch.dict(CHECK_FAILURES, clear=True):
        disk.return_value.free = 2_000_000_000
        health(200, "ok")
        with patch.object(sys.modules[__name__], "ENV_FILE", os.devnull):
            health(200, "warn", checks={"foundry": False})
        mode = stat.S_IMODE(img.stat().st_mode)
        try:
            img.chmod(mode & ~0o222)
            health(503, "fail", checks={"dirs": False})
            clock[0] += 599
            # Stejný mechanismus jako Dockerfile HEALTHCHECK: urlopen při 503 vyhodí HTTPError.
            try:
                with urllib.request.urlopen(base + "/health", timeout=5):
                    raise AssertionError("urlopen mělo selhat při HTTP 503")
            except urllib.error.HTTPError as exc:
                with exc:
                    assert exc.code == 503
            health(503, "fail", checks={"dirs": False})
            marker = "provoz: kontrola dirs selhala (PermissionError)"
            assert log_path.read_text(encoding="utf-8").count(marker) == 1
            clock[0] += 1
            health(503, "fail", checks={"dirs": False})
            assert log_path.read_text(encoding="utf-8").count(marker) == 2
        finally:
            img.chmod(mode)
        missing_db = Path(DATA, "missing.db")
        with patch.object(sys.modules[__name__], "db_path", return_value=str(missing_db)):
            health(503, "fail", checks={"db": False}, pending=0)
        assert not missing_db.exists()

    def explode(_handler):
        worker = bg(log.info, "selftest bg")
        worker.join(timeout=2)
        raise RuntimeError("selftest 500")

    with patch.object(H, "get", explode):
        s, h, body = req("/health?q=private-http-query")
    failure = h["X-Request-Id"]
    assert s == 500 and f"řekni správci kód {failure}" in body and "RuntimeError" not in body
    logged = log_path.read_text(encoding="utf-8")
    assert f"INFO [{failure}] selftest bg" in logged and f"ERROR [{failure}] HTTP GET /health" in logged
    H.guard(type("Probe", (), {"path": "/health"})(), lambda: None)
    assert not hasattr(REQUEST, "rid")
    log.info("selftest mimo požadavek")

    client = "/chyba-klienta"
    payload = {"message": "f3-test\u0000\n <detail> https://example.invalid/a?sig=private-message",
               "page": "/vec/1?q=private-page&foo=private-query#private-fragment",
               "file": "https://example.invalid/static/x.js?v=private-file", "line": 42}
    encoded = json.dumps(payload).encode()
    assert req(client, encoded, origin="http://zly.example")[0] == 403
    assert req(client, b"x" * 2049)[0] == 413
    assert req(client, json.dumps(payload | {"extra": "private-extra"}).encode())[0] == 400
    # Hlásit lze bez session a bez dotazu do DB; podsunuté XFF ani střídání cookie limit neobejdou.
    with patch.object(sys.modules[__name__], "db", side_effect=AssertionError("beacon nepotřebuje DB")), \
            patch.object(sys.modules[__name__], "PROXY", "192.0.2.1"):
        for i in range(21):
            s, h, body = req(client, encoded, cookie=f"osoba={i}", headers={"X-Forwarded-For": f"192.0.2.{i}"})
            assert s == (204 if i < 20 else 429) and not body
            if i == 0:
                report_id = h["X-Request-Id"]
    logged = log_path.read_text(encoding="utf-8")
    assert logged.count("prohlížeč:") == 20
    assert f"WARNING [{report_id}] prohlížeč: f3-test <detail> … (stránka /vec/1, soubor /static/x.js, řádek 42)" in logged
    assert "INFO [-] selftest mimo požadavek" in logged
    assert "private-" not in logged and "?q=" not in logged and "&foo=" not in logged and "\x00" not in logged

    s, h, _ = req("/nahrat", b"", headers={"Content-Length": "100000001"})
    assert s == 413 and f"WARNING [{h['X-Request-Id']}] nahrání: odmítnut požadavek" in log_path.read_text(encoding="utf-8")
    b = "hranice-f3"
    body = (f'--{b}\r\nContent-Disposition: form-data; name="osoba"\r\n\r\n{uid}\r\n--{b}\r\nContent-Disposition: '
            f'form-data; name="soubor"; filename="private-upload.pdf"\r\n\r\n%PDF-1.4\r\n--{b}--\r\n').encode()
    with patch.object(sys.modules[__name__], "MAX_FILE", 7):
        s, h, _ = req("/nahrat", body, ctype=f"multipart/form-data; boundary={b}")
    assert s == 413
    logged = log_path.read_text(encoding="utf-8")
    assert f"WARNING [{h['X-Request-Id']}] nahrání: soubor překročil limit ({len(body)} B, limit 7 B" in logged
    assert "private-upload" not in logged

    hist = f"2000-01-01 12:00:00,000 WARNING [{report_id}] starý záznam"
    with log_path.open("a", encoding="utf-8") as f:
        f.write(hist + "\n")
    ops = "/admin/provoz"
    url = f"{ops}?jen=chyby&text={report_id.upper()}"
    s, _, body = req(url, cookie=cookie)
    assert s == 200 and hist in body and f"[{report_id}] prohlížeč: f3-test &lt;detail&gt;" in body
    assert "<dt>Spuštěno</dt>" in body and body.count("prohlížeč:") == 1
    assert f"<dt>Verze</dt><dd>{VERSION}" in body and "0,00\u00a0USD z denního stropu 5\u00a0USD" in body
    s, _, body = req(url + f"&od={dt.date.today().isoformat()}", cookie=cookie)
    assert s == 200 and hist not in body and body.count("prohlížeč:") == 1
    assert "selftest bg" not in req(f"{ops}?jen=chyby&text={failure}", cookie=cookie)[2]
    s, h, _ = req(ops + "/log")
    assert s == 303 and h["Location"] == "/prihlasit"
    s, h, body = req(ops + "/log", cookie=cookie)
    assert s == 200 and h.get_content_type() == "text/plain" and h["Cache-Control"] == "no-store"
    assert h["Content-Disposition"] == 'attachment; filename="app.log"' and body == log_path.read_text(encoding="utf-8")
    assert "Traceback (most recent call last):" in body and "RuntimeError: selftest 500" in body

    with db() as c:
        iid = c.execute("update invoices set state='error', attempts=4, error='test' returning id").fetchone()[0]

    def retry(fn, oid):
        assert fn is process and oid == iid
        with db() as c:
            assert tuple(c.execute("select state, attempts, error from invoices where id=?", (iid,)).fetchone()) == \
                ("pending", 0, None)

    with patch.object(sys.modules[__name__], "bg", side_effect=retry) as worker:
        assert req(f"/faktura/{iid}/znovu", {})[0] == 303
        req(f"/faktura/{iid}/znovu", {})  # už čeká, nesmí se spustit druhý worker
    worker.assert_called_once()


def selftest_migration():
    """Stará DB (e-mail a heslo povinné všem) → v1.2: správce zůstane, ostatním zmizí e-mail, heslo i přihlášení."""
    import tempfile
    global DATA
    DATA = tempfile.mkdtemp()
    c = sqlite3.connect(db_path())
    c.executescript("""create table users(id integer primary key, email text unique not null, name text not null,
            pw text not null, is_admin integer not null default 0, active integer not null default 1, created text);
        create table sessions(token text primary key, user_id integer not null references users(id) on delete cascade,
            expires text not null);
        create table invoices(id integer primary key, user_id integer not null references users(id),
            file text not null, orig_name text, mime text not null, uploaded text not null,
            state text not null default 'pending', error text, share_new integer not null default 0,
            merchant text, merchant_ico text, number text, purchase_date text, currency text,
            total_vat real, total_novat real, model text, usd real);
        insert into users values(1,'admin@x','Správce','h1',1,1,'t'),(2,'test@example.com','Testka','h2',0,1,'t');
        insert into sessions values('s1',1,'2999'),('s2',2,'2999');
        insert into invoices(user_id,file,mime,uploaded) values(2,'f','application/pdf','t');""")
    c.close()
    init()
    init()  # podruhé nic
    with db() as c:
        assert [r[3] for r in c.execute("pragma table_info(users)") if r[1] in ("email", "pw")] == [0, 0]
        assert [tuple(r) for r in c.execute("select id, email, pw, is_admin from users order by id")] == \
            [(1, "admin@x", "h1", 1), (2, None, None, 0)]
        assert [r[0] for r in c.execute("select token from sessions")] == ["s1"]
        assert c.execute("select user_id from invoices").fetchone()[0] == 2 and not c.execute("pragma foreign_key_check").fetchall()
        try:
            c.execute("insert into invoices(user_id,file,mime,uploaded) values(99,'f','x','t')")
            raise AssertionError("cizí klíč invoices → users po přestavbě nefunguje")
        except sqlite3.IntegrityError:
            pass


def selftest_schema():
    from unittest.mock import patch

    module = sys.modules[__name__]
    with tempfile.TemporaryDirectory() as tmp, patch.object(module, "DATA", tmp):
        with patch.object(module, "migrate") as deferred:
            init()  # pouze základ schématu 0
        deferred.assert_called_once_with()
        with contextlib.closing(db()) as c, c:
            c.execute("insert into users(id,name) values(1,'Test')")
            c.execute("insert into invoices(user_id,file,mime,uploaded,usd) values(1,'f','x',?,0.42)", (now(),))
            c.execute("insert into items(id,invoice_id,user_id,name,created) values(1,1,1,'Věc',?)", (now(),))
        tables = ("users", "sessions", "categories", "invoices", "items", "events")
        with contextlib.closing(db()) as c:
            before = {table: c.execute(f"select * from {table} order by rowid").fetchall() for table in tables}
            columns = {table: ", ".join(r[1] for r in c.execute(f"pragma table_info({table})")) for table in tables}
        with patch.object(module, "migration_backup", side_effect=OSError("test zálohy")), patch.object(log, "error") as error:
            try:
                migrate()
                raise AssertionError("bez zálohy se nesmí migrovat")
            except OSError:
                pass
        error.assert_called_once()
        with db() as c:
            assert c.execute("pragma user_version").fetchone()[0] == 0
            assert [r[1] for r in c.execute("pragma table_info(invoices)")] == columns["invoices"].split(", ")

        folder = Path(tmp, "zalohy")
        folder.mkdir()
        olds = [folder / f"nakupy-pred-schema{9-i}-20000101-00000{i}.db" for i in range(6)]
        for old in olds:
            old.touch()
        other = folder / "rucni.db"
        other.touch()
        migrate()
        backup, = folder.glob("nakupy-pred-schema0-*.db")
        assert set(folder.iterdir()) == {*olds[2:], backup, other}
        with contextlib.closing(sqlite3.connect(backup)) as copy:
            assert copy.execute("pragma integrity_check").fetchall() == [("ok",)]
            assert copy.execute("pragma user_version").fetchone()[0] == 0
            for table, rows in before.items():
                assert copy.execute(f"select * from {table} order by rowid").fetchall() == list(map(tuple, rows))
        with db() as c:
            assert c.execute("pragma user_version").fetchone()[0] == MIGRATIONS[-1][0]
            assert tuple(c.execute("select attempts, vybrat from invoices").fetchone()) == (0, 0)
            assert c.execute("select zarazeno from items").fetchone()[0] == 1  # dosavadní věci zůstávají v šuplíku
            for table, rows in before.items():
                assert c.execute(f"select {columns[table]} from {table} order by rowid").fetchall() == rows
            assert not c.execute("pragma foreign_key_check").fetchall()
        with patch.object(module, "migration_backup") as no_backup:
            init()  # opakovaný start
        no_backup.assert_not_called()

        known = MIGRATIONS[-1][0]
        invalid = MIGRATIONS + [(known + 1, "vratný krok", "create table test_rollback(id integer)"),
                                (known + 2, "vadný krok", "neplatné SQL")]
        with patch.object(module, "MIGRATIONS", invalid), patch.object(log, "error") as error:
            try:
                migrate()
                raise AssertionError("vadná migrace měla selhat")
            except sqlite3.OperationalError:
                pass
        error.assert_called_once()
        assert error.call_args.args[1:4] == (known + 2, "vadný krok", "transakce")
        with db() as c:
            assert c.execute("pragma user_version").fetchone()[0] == known
            assert not c.execute("select 1 from sqlite_schema where name='test_rollback'").fetchone()
            c.execute("create table future(id integer)")
            c.execute("pragma user_version=9")
        with patch.object(log, "warning") as warn, patch.object(module, "migration_backup") as no_backup:
            init()
        warn.assert_called_once()
        no_backup.assert_not_called()
        with db() as c:
            assert c.execute("pragma user_version").fetchone()[0] == 9
            c.execute("select * from future")


def selftest_llm_limits():
    import io
    from unittest.mock import patch

    endpoint = "https://foundry.example.invalid"
    foundry_key = "".join(("synthetic", "-foundry-key"))
    openai_key = "".join(("synthetic", "-openai-key"))
    config = {"AZURE_FOUNDRY_ENDPOINT": endpoint + "/chat/completions", "AZURE_FOUNDRY_KEY": foundry_key,
              "NAKUPY_OPENAI_KEY": openai_key}
    body = {"input": "test"}
    with patch("urllib.request.build_opener") as build, patch("time.sleep") as sleep:
        network = build.return_value.open
        for service, base, current in (("Foundry", endpoint, config),
                                       ("OpenAI", "https://api.openai.com/v1", config | {"NAKUPY_PROVIDER": "openai"})):
            url = base + "/responses"
            for error, expected in (
                (urllib.error.URLError(ssl.SSLError("handshake")), None),
                (urllib.error.URLError(ConnectionRefusedError()), None),
                (urllib.error.URLError(socket.gaierror()), None),
                (urllib.error.URLError(ConnectionResetError()), f"{service} se nepodařilo kontaktovat."),
                (urllib.error.HTTPError(url, 429, "", {}, io.BytesIO(
                    b'{"error":{"code":"rate_limit_exceeded","type":"rate_limit_exceeded"}}')), None),
                (urllib.error.HTTPError(url, 429, "", {}, io.BytesIO(
                    b'{"error":{"code":"credit_balance_exhausted","type":"insufficient_quota"}}')),
                 f"{service} HTTP 429: credit_balance_exhausted / insufficient_quota"),
                (urllib.error.HTTPError(url, 503, "", {}, io.BytesIO(b"{}")), f"{service} HTTP 503: - / -"),
            ):
                network.reset_mock()
                sleep.reset_mock()
                network.side_effect = [error, io.BytesIO(b'{"ok":true}')]
                try:
                    result = foundry("POST", "/responses", body, config=current)
                except RuntimeError as exc:
                    assert str(exc) == expected
                    network.assert_called_once()
                    sleep.assert_not_called()
                    if "insufficient_quota" in expected:
                        assert invoice_error(f"LLM: {exc}") == (
                            "Čtení dokladů teď nejde, účet služby nemá kredit. Řekni správci.")
                else:
                    assert expected is None and result == {"ok": True}
                    assert network.call_count == 2, repr(error)
                    sleep.assert_called_once_with(20)
                for opened in network.call_args_list:
                    (req,) = opened.args
                    assert opened.kwargs == {"timeout": 120}
                    assert req.full_url == url and req.get_method() == "POST" and json.loads(req.data) == body
                    assert req.get_header("Content-type") == "application/json"
                    if service == "OpenAI":
                        assert req.get_header("Authorization") == f"Bearer {openai_key}" and not req.has_header("Api-key")
                    else:
                        assert req.get_header("Api-key") == foundry_key and not req.has_header("Authorization")
                assert build.call_args.args[0].redirect_request() is None

            network.reset_mock()
            sleep.reset_mock()
            network.side_effect = urllib.error.HTTPError(url, 429, "", {}, io.BytesIO(
                b'{"error":{"code":"credit_balance_exhausted","type":"insufficient_quota"}}'))
            try:
                foundry("POST", "/responses", body, config=current, verify=True)
                raise AssertionError("ověření musí odmítnout účet bez kreditu")
            except RuntimeError as exc:
                assert exc.args == (429, "credit_balance_exhausted", "insufficient_quota")
            network.assert_called_once()
            assert network.call_args.kwargs == {"timeout": 30}
            sleep.assert_not_called()
        build.reset_mock()
        try:
            foundry("GET", "/models", config={"NAKUPY_PROVIDER": "openai"})
            raise AssertionError("OpenAI bez klíče nesmí volat")
        except RuntimeError as exc:
            assert str(exc) == "Čtení dokladů není nastaveno."
            assert invoice_error(f"LLM: {exc}") == invoice_error("LLM: Foundry není nastaveno.")
        build.assert_not_called()

    module = sys.modules[__name__]
    with tempfile.TemporaryDirectory() as tmp, patch.object(module, "DATA", tmp), \
            patch.object(module, "ENV_FILE", ""), patch.dict(os.environ, {}, clear=True):
        stored = Path(tmp, "foundry.env")
        fallback = Path(tmp, "fallback.env")
        fallback.write_text(f"NAKUPY_PROVIDER=foundry\nNAKUPY_OPENAI_KEY={openai_key}\nNAKUPY_OPENAI_MODELS=ignorovat\n")
        stored.write_text(f"NAKUPY_PROVIDER=openai\nNAKUPY_OPENAI_MODELS={MODEL}\n")
        with patch.object(module, "ENV_FILE", str(fallback)), \
                patch.dict(os.environ, {"OPENAI_API_KEY": foundry_key, "NAKUPY_OPENAI_MODELS": "ignorovat"}):
            effective, sources = settings()
            assert effective["NAKUPY_PROVIDER"] == "openai" and sources["NAKUPY_PROVIDER"] == "gui"
            assert effective["NAKUPY_OPENAI_KEY"] == openai_key and sources["NAKUPY_OPENAI_KEY"] == "dev"
            assert effective["NAKUPY_OPENAI_MODELS"] == MODEL and "NAKUPY_OPENAI_MODELS" not in sources
            with patch.dict(os.environ, {"NAKUPY_PROVIDER": "foundry", "NAKUPY_OPENAI_KEY": foundry_key}):
                effective, sources = settings()
                assert effective["NAKUPY_PROVIDER"] == "foundry" and sources["NAKUPY_PROVIDER"] == "env"
                assert effective["NAKUPY_OPENAI_KEY"] == foundry_key and sources["NAKUPY_OPENAI_KEY"] == "env"
            stored.unlink()
            assert settings()[0]["NAKUPY_PROVIDER"] == "foundry"
            assert not settings()[0]["NAKUPY_OPENAI_MODELS"]
        with patch.dict(os.environ, {"OPENAI_API_KEY": openai_key}):
            assert not settings()[0]["NAKUPY_OPENAI_KEY"]
        init()
        with db() as c:
            c.execute("insert into users(id,name) values(1,'Test')")
            c.execute("insert into invoices(id,user_id,file,mime,uploaded,attempts) values(1,1,'f','x',?,3)", (now(),))
            c.execute("insert into invoices(id,user_id,file,mime,uploaded,usd) values(2,1,'old','x','2000-01-01',99)")
            c.execute("insert into items(id,invoice_id,user_id,name,manufacturer,created) values(1,1,1,'Věc','Výrobce',?)",
                      (now(),))
            assert daily_spend(c) == 0
        selftest_call()
        with patch.object(module, "call", side_effect=AssertionError("placené volání")) as paid, \
                patch.object(log, "warning") as warn:
            process(1)
            process(999)
            with db() as c:
                v = get_invoice(c, 1)
                assert v["attempts"] == 4 and v["state"] == "error" and "ani na 3 pokusy" in v["error"]
                assert daily_spend(c) == 0 < daily_limit()
            assert search_image(1, set()) is None
            paid.assert_not_called()
            msg, *args = warn.call_args.args
            assert msg % tuple(args) == "LLM fotka věci 1: doklad 1, pokus 4, maximum 3, denní součet $0.000, limit $5"
            with db() as c:
                c.execute("update invoices set state='pending', attempts=0, usd=5 where id=1")
            process(1)
            assert search_image(1, set()) is None
            with db() as c:
                v = get_invoice(c, 1)
                assert v["state"] == "error" and v["attempts"] == 1 and "limit čtení (5 USD)" in v["error"]
                c.execute("update invoices set attempts=3, usd=4.875 where id=1")
            paid.assert_not_called()
            assert warn.call_count == 4
            assert "fotka" in str(warn.call_args)

        # Třetí pokus fotku povolí, cena hledání přesně zaplní limit.
        response = {"status": "completed", "usage": {"output_tokens": 12_500},
                    "output": [{"type": "message", "content": [{"type": "output_text", "text": '{"candidates":[]}'}]}]}
        with patch.object(module, "foundry", return_value=response) as paid:
            assert search_image(1, set()) is None
        paid.assert_called_once()
        with db() as c:
            assert daily_spend(c) == daily_limit() == 5
            c.execute("update invoices set state='pending', attempts=0, usd=0.25 where id=1")
        Path(tmp, "faktury", "f").write_bytes(b"fixture")
        with patch.dict(os.environ, {"NAKUPY_PROVIDER": "xyz"}), \
                patch.object(module, "foundry", side_effect=AssertionError("neznámý poskytovatel nesmí volat")) as paid, \
                patch.object(log, "exception"), patch.object(log, "warning") as warn:
            process(1)
            paid.assert_not_called()
            warn.assert_called_once()
            with db() as c:
                v = get_invoice(c, 1)
                assert v["state"] == "error" and v["attempts"] == 1 and v["usd"] == 0.25
                assert v["error"] == "LLM: Neznámý poskytovatel čtení xyz."
                c.execute("update invoices set state='pending', attempts=0 where id=1")
        model = "gpt-6-luna"
        with patch.dict(os.environ, {"NAKUPY_MODEL": model}), \
                patch.object(module, "foundry", return_value=response) as paid, patch.object(log, "warning") as warn:
            process(1)
            assert not paid.called, "R4: neschválený model nesmí volat Foundry"
            warn.assert_called_once_with("LLM %s: model %s není schválený, volání se neposílá, doklad %s", "doklad", model, 1)
            with db() as c:
                v = get_invoice(c, 1)
                assert v["state"] == "error" and v["attempts"] == 1 and v["usd"] == 0.25
                assert invoice_error(v["error"]) == ("Čtení dokladů má nastavený model, který Nákupy nepodporují. "
                                                     "Řekni správci, ať ho ve Správě změní.")
            warn.reset_mock()
            try:
                search_image(1, set())
                raise AssertionError("R4: hledání musí odmítnout neschválený model")
            except RuntimeError as exc:
                assert str(exc) == f"Model {model} není schválený pro Nákupy."
            paid.assert_not_called()
            warn.assert_called_once_with("LLM %s: model %s není schválený, volání se neposílá, doklad %s", "fotka", model, 1)
            with db() as c:
                assert get_invoice(c, 1)["usd"] == 0.25
                c.execute("update invoices set usd=null where id=1")
        selftest_image_search()

        with patch.dict(os.environ, {"NAKUPY_DAILY_USD": "nan"}):
            try:
                daily_limit()
                raise AssertionError("neplatný limit nesmí povolit placené volání")
            except ValueError:
                pass


def selftest_call():
    from unittest.mock import patch

    module = sys.modules[__name__]
    search = {"type": "web_search_call"}
    message = {"type": "message", "content": [{"type": "output_text", "text": "{}"}]}
    completed = {"status": "completed", "output": [message]}
    usage = {"input_tokens": 10_000, "output_tokens": 1_000,
             "input_tokens_details": {"cached_tokens": 2_000, "cache_write_tokens": 3_000}}
    priced = dict(completed, output=[message, search, search, search], usage=usage)
    sample = dict(priced, tool_usage={"web_search": {"num_requests": 6}})
    content = [{"type": "input_text", "text": "Test dokladu"}]
    fmt = {"type": "object", "properties": {}, "additionalProperties": False}
    args = (content, 6, fmt, "doklad", MODEL, 1)
    body = {"model": MODEL, "input": [{"role": "user", "content": content}], "background": True,
            "tools": [{"type": "web_search"}], "max_tool_calls": 6, "reasoning": {"effort": "low"},
            "text": {"format": {"type": "json_schema", "name": "doklad", "strict": True, "schema": fmt}}}

    def run(responses, cost, posts, waits=(), error=None, provider="foundry"):
        with db() as c:
            c.execute("update invoices set usd=null where id=1")
        with patch.dict(os.environ, {"NAKUPY_PROVIDER": provider}), \
                patch.object(module, "foundry", side_effect=responses) as paid, patch("time.sleep") as sleep, \
                patch.object(log, "info") as info, patch.object(log, "warning") as warn:
            try:
                result, usd = call(*args)
            except (RuntimeError, ValueError) as exc:
                assert error and error in str(exc) and "synteticky-obsah" not in str(exc), exc
            else:
                assert not error and result == {}
                assert math.isclose(usd, cost, abs_tol=1e-9), f"{provider}: vrácená cena {usd} != {cost}"
            calls = [c for c in paid.call_args_list if c.args[0] == "POST"]
            assert len(calls) == posts and all(c.args == ("POST", "/responses", body) for c in calls)
            assert all(c.kwargs["config"]["NAKUPY_PROVIDER"] == provider for c in paid.call_args_list)
            assert [c.args[0] for c in sleep.call_args_list] == list(waits)
            assert info.call_count == posts
            assert warn.call_count == waits.count(30)
        with db() as c:
            usd = get_invoice(c, 1)["usd"]
            assert math.isclose(usd, cost, abs_tol=1e-9), f"{provider}: invoices.usd {usd} != {cost}"
            c.execute("update invoices set usd=null where id=1")
        return info, warn

    info, _ = run([sample], 0.0697, 1)
    fmt, *values = info.call_args.args
    assert fmt % tuple(values) == ("LLM doklad foundry/gpt-6.2-sol: 10000 vstupních (2000 z cache, 3000 zápis) "
                                   "a 1000 výstupních tokenů, 6 dotazů hledání, $0.069700000")
    run([dict(priced, tool_usage={"web_search": {"num_requests": 0}})], 0.0277, 1)
    run([priced], 0.0487, 1)
    run([completed], 0, 1)
    run([dict(sample, output=[search])], 0.0697, 1, error="Expecting value")
    for code in ("rate_limit_exceeded", "service_unavailable_error", "server_error"):
        failed = dict(sample, status="failed", error={"code": code, "message": "synteticky-obsah"})
        _, warn = run([{"status": "queued", "id": "test"}, failed, sample], 0.1394, 2, (10, 30))
        fmt, *values = warn.call_args.args
        assert fmt % tuple(values) == f"LLM doklad: přechodná chyba {code}, doklad 1, zopakuji za 30 s"
        run([failed, failed], 0.1394, 2, (30,), error=f"failed: {code}")
    rejected = dict(sample, status="failed", error={"code": "invalid_request", "message": "synteticky-obsah"})
    run([rejected], 0.0697, 1, error="failed: invalid_request")

    two_requests = dict(sample, tool_usage={"web_search": {"num_requests": 2}})
    without_write = dict(usage, input_tokens_details={"cached_tokens": 2_000})
    with patch.object(module, "PRICE", {"foundry": {MODEL: (1, 2, 3, 4)}, "openai": {MODEL: (4, 3, 2, 1)}}):
        run([two_requests], 0.022 + 2 * 0.007, 1, provider="foundry")
        info, _ = run([two_requests], 0.033 + 2 * 0.010, 1, provider="openai")
        assert info.call_args.args[1:4] == ("doklad", "openai", MODEL)
        run([dict(two_requests, usage=without_write)], 0.039 + 2 * 0.010, 1, provider="openai")


def selftest_image_search():
    from unittest.mock import patch

    module = sys.modules[__name__]
    product = "https://shop.example.invalid/produkt"
    image = "https://shop.example.invalid/fotka.jpg"
    model = {"NAKUPY_MODEL_IMG": "gpt-6-luna", "NAKUPY_MODEL": MODEL}
    response = {"status": "completed", "output": [{"type": "message", "content": [
        {"type": "output_text", "text": json.dumps({"candidates": [{"page_url": product, "image_url": ""}]})}]}]}
    with patch.dict(os.environ, model), patch.object(module, "foundry", return_value=response) as paid, \
            patch.object(module, "fetch") as fetch_mock, patch.object(module, "page_images", wraps=page_images) as pages, \
            patch.object(log, "info") as info, patch.object(log, "warning") as warn:
        fetch_mock.side_effect = [(f'<meta property="og:image" content="{image}">'.encode(), "text/html"),
                                  (b"x" * 1001, "image/jpeg")]
        assert url_or_none("") is None and fill_image(1, [], []) == "1.jpg"
        paid.assert_called_once()
        body = paid.call_args.args[2]
        assert body["model"] == MODEL
        prompt = body["input"][0]["content"][0]["text"]
        assert prompt.startswith("Najdi stránky, na kterých je fotka tohoto produktu: Věc Výrobce\n")
        assert prompt.endswith("–, alza.cz, heureka.cz, apple.com.")
        pages.assert_called_once()
        assert pages.call_args.args[1] == product
        assert [c.args[0] for c in fetch_mock.call_args_list] == [product, image]
        info.assert_any_call("obrázek %s: hledání %s $%.3f, %d kandidátů", 1, MODEL, 0, 1)

        paid.reset_mock()
        fetch_mock.reset_mock()
        fetch_mock.side_effect = PermissionError("test")
        assert fill_image(1, [], []) is None
        paid.assert_called_once()
        warn.assert_called_once_with("obrázek %s: fotka nenalezena (odmítli: %s)", 1, "shop.example.invalid")
        with db() as c:
            c.execute("update items set manufacturer=null, model=null where id=1")
        paid.reset_mock()
        fetch_mock.reset_mock()
        assert search_image(1, set()) is None
        paid.assert_not_called()
        fetch_mock.assert_not_called()
        info.assert_called_with("obrázek %s: bez výrobce a modelu, hledání se přeskočí", 1)


def selftest_updater():
    import io
    from types import SimpleNamespace
    from unittest.mock import MagicMock, patch

    module = sys.modules[__name__]
    assert parse_version("1.4.0") > parse_version("1.3.9")

    def rejected(call, text):
        try:
            call()
        except (ValueError, RuntimeError) as exc:
            assert text in str(exc), str(exc)
        else:
            raise AssertionError(f"chybí odmítnutí: {text}")

    rejected(lambda: parse_version("../1.4.0"), "X.Y.Z")

    # Skutečné HTTPResponse a životnost socketu, bez síťového serveru.
    origin = "http://zdroj.invalid"
    payload = b"{}"
    for protocol, connection in (("1.0", "close"), ("1.1", "close"), ("1.1", "keep-alive")):
        client, peer = socket.socketpair()
        with client, peer, io.BytesIO() as data, patch.object(module, "UPDATE_API", origin), \
                patch.object(http.client.HTTPConnection, "connect", lambda conn: setattr(conn, "sock", client)):
            peer.sendall((f"HTTP/{protocol} 200 OK\r\nConnection: {connection}\r\n"
                          f"Content-Length: {len(payload)}\r\n\r\n").encode("ascii") + payload)
            assert update_get(origin, VERSION, "kontrola", len(payload), 1, data) == (
                len(payload), hashlib.sha256(payload).hexdigest())
            assert data.getvalue() == payload

    with tempfile.TemporaryDirectory() as folder, patch.object(module, "CODE", Path(folder, "code")):
        image, version = Path(folder, "image"), "1.4.0"
        image.mkdir()
        (image / "app.py").write_text(f'VERSION = "{version}"\n')
        (image / "README.md").write_text("další soubor")
        for bad in ("../app.py", "/app.py", f"nakupy-{version}/../app.py", f"nakupy-{version}/link"):
            archive = Path(folder, "bad.tgz")
            with tarfile.open(archive, "w:gz") as t:
                entry = tarfile.TarInfo(bad)
                if bad.endswith("link"):
                    entry.type = tarfile.SYMTYPE
                    entry.linkname = "app.py"
                t.addfile(entry)
            assert not activate(archive, version)
            assert not (CODE / "releases" / f"{version}.tmp").exists()
            assert "neplatná položka" in read_update_status()["reason"]
        with tarfile.open(archive, "w:gz") as t:
            t.add(image, arcname=f"nakupy-{version}")
        with patch.object(module, "UPDATE_UNPACK_MAX", 8):
            assert not activate(archive, version) and "překročil limit" in read_update_status()["reason"]

        releases = CODE / "releases"
        for v in ("1.1.0", "1.2.0", "1.3.9"):
            dst = releases / v
            dst.mkdir()
            (dst / "app.py").write_text(f'VERSION = "{v}"\n')
        update_switch("1.3.9")
        abandoned = releases / "1.3.10"
        abandoned.mkdir()
        (abandoned / UPDATE_UNVERIFIED).touch()
        assert "1.3.10" not in installed_releases()
        with patch.object(subprocess, "run") as child:
            ok, fail = SimpleNamespace(returncode=0), SimpleNamespace(returncode=1)
            for step, results in (("selftest", [fail]), ("migrate", [ok, fail])):
                child.side_effect = results
                assert not activate(image, version)
                assert active_release() == "1.3.9" and not (releases / version).exists()
                assert read_update_status()["step"] == step and "EXIT 1" in read_update_status()["reason"]
            child.reset_mock()
            child.side_effect = [ok, ok]
            assert activate(archive, version) and active_release() == version
            assert (releases / version / "README.md").read_text() == "další soubor"
            assert installed_releases() == [version, "1.3.9", "1.2.0"]
            assert not abandoned.exists()
            assert [c.args[0][-1] for c in child.call_args_list] == ["--selftest", "--migrate"]
            assert all(c.kwargs["timeout"] == 300 and c.kwargs["env"]["NAKUPY_DATA"] == os.path.abspath(DATA)
                       and c.args[0][1] == str(releases / version / "app.py") for c in child.call_args_list)

        with patch.multiple(module, VERSION=version, HERE=str(image)), patch.object(module, "activate") as install, \
                patch.object(os, "execv") as execv:
            for previous, success in ((None, True), ("1.3.9", True), (version, True), ("1.5.0", True),
                                      (None, False), ("1.3.9", False)):
                install.reset_mock(return_value=True)
                execv.reset_mock()
                install.return_value = success
                with patch.object(module, "active_release", return_value=previous):
                    result = boot_update()
                if previous in (None, "1.3.9"):
                    install.assert_called_once_with(str(image), version)
                else:
                    install.assert_not_called()
                if previous is None and not success:
                    assert result == 1
                    execv.assert_not_called()
                else:
                    execv.assert_called_once_with(sys.executable, [sys.executable, str(CODE / "current" / "app.py")])

        def response(payload=b"", status=200, location=None):
            r = MagicMock()
            r.__enter__.return_value = r
            r.status, r.length = status, 0
            r.isclosed.return_value = False
            r.getheader.side_effect = {"Location": location}.get
            r.read1 = io.BytesIO(payload).read1
            return r

        name = f"nakupy-{version}.tar.gz"
        github = f"https://github.com/vitezslavs/nakupy/releases/download/v{version}/{name}"
        cdn = "https://release-assets.githubusercontent.com/podepsana-cesta?example=synthetic"
        asset = {"name": name, "browser_download_url": github}
        release = {"assets": [asset], "tag_name": "v" + version}
        target = Path(folder, "download.tgz")
        payload = b"fake archiv"
        with patch.object(module, "UPDATE_API", GITHUB_API), patch.object(http.client, "HTTPSConnection") as https, \
                patch.object(http.client, "HTTPConnection") as plain:
            request = https.return_value
            request.getresponse.return_value = response(json.dumps(release).encode())
            assert latest_release() == (version, release)
            assert https.call_args.args[:2] == ("api.github.com", 443)
            assert request.request.call_args.args == ("GET", UPDATE_REPO)
            https.reset_mock()
            rejected(lambda: download_release(version, release, target), "digest")
            asset["digest"] = "sha256:0000"
            rejected(lambda: download_release(version, release, target), "digest")
            https.assert_not_called()
            asset["digest"] = "sha256:" + "0" * 64
            request.getresponse.side_effect = [response(status=302, location=cdn), response(payload)]
            rejected(lambda: download_release(version, release, target), "nesouhlasí")
            assert [c.args[:2] for c in https.call_args_list] == [("github.com", 443), ("release-assets.githubusercontent.com", 443)]
            target.unlink()
            asset["digest"] = "sha256:" + hashlib.sha256(payload).hexdigest()
            request.getresponse.side_effect = [response(status=302, location=cdn), response(payload)]
            download_release(version, release, target)
            assert target.read_bytes() == payload
            target.unlink()
            https.reset_mock()
            for url in (github.replace("github.com", "cizi.invalid"), github.replace("github.com", "github.com@cizi.invalid"),
                        github.replace("https:", "http:"), github + "#fragment"):
                asset["browser_download_url"] = url
                rejected(lambda: download_release(version, release, target), "aktualizace")
                target.unlink()
            https.assert_not_called()
            asset["browser_download_url"] = github
            request.getresponse.side_effect = [response(status=302, location="https://cizi.invalid/?tajny=synthetic")]
            rejected(lambda: download_release(version, release, target), "cizí")
            https.assert_called_once()
            target.unlink()

            with patch.object(module, "UPDATE_API", "http://zdroj.invalid:8199"):
                next_url = "http://zdroj.invalid:8199/slozka/archiv"
                asset["browser_download_url"] = next_url
                fake = plain.return_value
                fake.getresponse.side_effect = [response(status=302, location="novy-archiv"), response(payload)]
                download_release(version, release, target)
                assert [c.args[:2] for c in plain.call_args_list] == [("zdroj.invalid", 8199)] * 2
                assert fake.request.call_args.args == ("GET", "/slozka/novy-archiv")
                target.unlink()
                for url in (next_url.replace("8199", "8198"), next_url.replace("http:", "https:"), github):
                    asset["browser_download_url"] = url
                    rejected(lambda: download_release(version, release, target), "cizí")
                    target.unlink()
                asset["browser_download_url"] = next_url
                fake.getresponse.side_effect = [response(status=302, location="//jiny.invalid:8199/archiv")]
                rejected(lambda: download_release(version, release, target), "cizí")


def main():
    daily_limit()  # neplatná konfigurace nesmí spustit čtení ani web
    with db() as c:
        version = c.execute("pragma user_version").fetchone()[0]
        stuck = [r[0] for r in c.execute("select id from invoices where state='pending'")]
    config, _ = settings()
    log.info("start verze %s, schéma %d, :%s, data %s, model %s", VERSION, version, PORT, redact_keys(DATA, config),
             redact_keys(config["NAKUPY_MODEL"], config))
    for iid in stuck:  # restart uprostřed zpracování → pokračuj
        log.info("faktura %s: navazuji po restartu", iid)
        bg(process, iid)
    with ThreadingHTTPServer(("0.0.0.0", PORT), H) as server:
        if CODE is not None and Path(__file__).absolute() == CODE / "current" / "app.py":
            status = read_update_status()
            if status.get("result") == "ok":
                if status.get("version") == VERSION:
                    update_step(VERSION, "start", f"ok, běží {VERSION}")
                else:
                    update_step(VERSION, "start", "verze neodpovídá poslední aktivaci", level=logging.WARNING)
        server.serve_forever()


if __name__ == "__main__":
    admin = "--admin" in sys.argv[1:]
    if admin:
        if len(sys.argv) != 3 or sys.argv[1] != "--admin" or not sys.argv[2].strip():
            print("Použití: python3 app.py --admin EMAIL", file=sys.stderr)
            sys.exit(2)
        if not os.path.isfile(db_path()):
            sys.exit(f"Databáze nenalezena: {db_path()}")
    elif "--selftest" in sys.argv:
        selftest()
        sys.exit()
    else:
        os.makedirs(DATA, exist_ok=True)
    handlers = [logging.StreamHandler()]
    if not ("--migrate" in sys.argv and os.environ.get("NAKUPY_UPDATE_CHILD") == "1"):
        handlers.append(logging.handlers.RotatingFileHandler(os.path.join(DATA, "app.log"), maxBytes=5_000_000,
                                                             backupCount=5, encoding="utf-8"))
    for handler in handlers:
        handler.addFilter(request_id)
    logging.basicConfig(level=logging.INFO, format=LOG_FORMAT, handlers=handlers)  # před init(): migrace se loguje
    if admin:
        try:
            sys.exit(reset_admin(sys.argv[2]))
        except sqlite3.Error:
            log.error("obnova hesla: přístup k databázi selhal")
            sys.exit(1)
    if "--boot" in sys.argv:
        if CODE is None:
            sys.exit("--boot vyžaduje NAKUPY_CODE")
        try:
            sys.exit(boot_update())
        except Exception as exc:
            update_step(VERSION, "boot", "selhalo", type(exc).__name__, logging.ERROR)
            sys.exit(1)
    init()
    if "--migrate" in sys.argv:
        sys.exit()
    main()
