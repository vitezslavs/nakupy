# Vývoj Nákupů

```text
prohlížeč ── HTTP / HTML ── app.py (Python stdlib, ThreadingHTTPServer)
                              ├── SQLite + soubory: doklady a fotky
                              └── vlákna na pozadí → Responses API (Azure AI Foundry nebo OpenAI)
                                                     + webové hledání a stažení fotek
```

Bez webového frameworku, aplikačních balíčků a buildu frontendu. Dodaný Docker obraz používá Python 3.13. Vzhled je v [`docs/design/`](../design/); aplikace servíruje CSS, fonty a ikony z této složky, prototyp je samostatné statické HTML.

## Mapa `app.py`

| Část | Kde začít |
|---|---|
| Data a přístup | `db()`, `init()`, `migrate()`, `migrate_users()`; `hash_pw()`, `session_user()`, `set_admin()`, `client_ip()` |
| Evidence a záruky | `known_file()`, `duplicate_of()`, `get_item()`, `get_invoice()`, `warranty_end()` |
| Zpracování dokladů a fotek | `settings()`, `foundry()`, `call()`, `process()`, `fill_image()`; `bg()` spouští práci na pozadí |
| HTML a provoz | `page()`, `index()`, `item_page()`, `invoice_page()`, `admin_page()`, `checks()`, `ops_page()` |
| HTTP a start | `H.get()`, `H.post()`, `H.upload()` a `H.admin()`; `main()` obnoví rozpracované doklady a spustí server |
| Updater v Dockeru | `boot_update()`, `activate()`, `update_worker()`, `H.update_action()` |
| Testy | `selftest()`, `selftest_http()`, `selftest_ops()`, `selftest_migration()`, `selftest_schema()`, `selftest_llm_limits()`, `selftest_selection()` |

Doklad s více věcmi čeká na výběr (`invoices.vybrat`), `items.zarazeno` je předvýběr a po potvrzení rozhodnutí; co je v šuplíku, určuje jediná podmínka `SELECTED`.

`fill_image()` nejdřív zkusí odkazy ze čtení dokladu. Když neuspěje a věc má výrobce nebo model, `search_image()` jednou použije stejný model jako čtení. Ten vrací zejména stránky produktů; `page_images()` z nich získá fotku. Pokud ani to nevyjde, fotku lze doplnit ručně. Schválené modely jsou klíče `PRICE` pro aktivního poskytovatele.

## Testy

```sh
python3 app.py --selftest
```

Očekávej `selftest OK`. Testy pokrývají logiku záruky, přístup přes HTTP, konfiguraci Azure AI Foundry nebo OpenAI, provoz, migrace, zálohy a omezení čtení i fotek. Používají dočasné databáze, místní HTTP a náhrady volání obou poskytovatelů; nepotřebují klíč ani běžící instalaci.

`selftest_updater()` používá dočasnou složku pro kód, podvrženou síť a subprocess.

Pro UI použij `test/shots.py` se systémovým `python3`, se zpřístupněným modulem Playwright a Chromium v `/usr/bin/chromium`. Příklad s připravenou **testovací** instancí na portu 8198 a souborem s testovacím heslem mimo Git (první řádek, práva `0600`):

```sh
python3 test/shots.py /cesta/k/testovacimu-heslu spravce@example.com http://127.0.0.1:8198
# Na nové instanci před založením správce, bez hesla:
python3 test/shots.py --first-run http://127.0.0.1:8198
```

Volitelným posledním argumentem je složka pro snímky (jinak `/tmp`). Kontrolují se šířky 1440 a 375 px, stav HTTP, chyby konzole a JavaScriptu a vodorovné přetečení. Běžný režim nejprve projde veřejné stránky, pak se přihlásí do Správy a prověří i hlášení chyby z prohlížeče. Výchozí výběr očekává doklad č. 1 a věc č. 3 s reklamací; připrav je na testovací instanci nebo nastav `PAGES` a `ADMIN` jako seznamy `název=/cesta` oddělené mezerou.

Režim `test/shots.py --sample` na izolovaném náhledu s fiktivním vzorkem z `test/vzorek.py` ověřuje rozložení v **320, 375, 768, 1024, 1536 a 1920 px** a zahrnuje i Správu se všemi rozbalenými formuláři. Snímky statického prototypu (`docs/design/shots.py`) zůstávají na 1440 a 375 px. Snímky aplikace do README obnoví `python3 docs/snimky/snimky.py`: vymyšlená data v dočasné složce, náhled jen na 127.0.0.1, bez klíčů.

## Náhled na kopii dat

Použij syntetická data nebo kopii pořízenou podle [návodu k záloze](../provoz/PROVOZ.md#záloha-a-obnova), nikdy živou složku. Ke spuštění náhledu stačí `nakupy.db`, `faktury/` a `img/`; `foundry.env` ani `.env` nekopíruj. Bezklíčový náhled spusť z kořene projektu se správnou cestou ke kopii a pouze s výslovně povolenými proměnnými:

```sh
env -i PATH="$PATH" NAKUPY_DATA=/cesta/ke/kopii NAKUPY_PORT=8198 \
  FOUNDRY_ENV_FILE=/dev/null NAKUPY_DAILY_USD=0 \
  python3 app.py
```

`env -i` nepřebírá `AZURE_FOUNDRY_*`, `NAKUPY_PROVIDER` ani `NAKUPY_OPENAI_KEY` z okolního prostředí. `/dev/null` vyřadí doplňkový soubor a nulový strop blokuje placená volání. Použij volný port a důvěryhodné prostředí: server naslouchá na všech rozhraních. Náhled při startu může upravit kopii databáze a pokusí se znovu přečíst rozpracované doklady; čtení skončí chybou v kopii.

## Migrace a vydání

- Do `MIGRATIONS` přidej trojici `(další číslo, popis, jeden SQL příkaz)`. Pouze přidávej tabulky, indexy nebo sloupce s výchozí hodnotou; nemaž ani nepřejmenovávej objekty a neměň význam sloupců. `PRAGMA user_version` označuje fyzické schéma, ne verzi aplikace.
- Čekající kroky běží po ověřené záloze v jedné transakci `begin immediate`, každý přes `execute`. Nepoužívej `executescript`, který může otevřenou transakci potvrdit. Na odstavené instalaci lze před aktivací kódu použít `NAKUPY_DATA=/cesta/k/datum python3 app.py --migrate`, bez spuštění webu nebo čtení dokladů.
- Vydání je anotovaný tag a GitHub release s jediným archivem z `git archive`. Postup od změny `VERSION` po ověření názvu a digestu přílohy je v [Vydání verze](#vydání-verze).

## Vydání verze

1. Zvyš `VERSION` v `app.py`, doplň [`CHANGELOG.md`](../../CHANGELOG.md) a změny commitni.
2. Vytvoř anotovaný tag `git tag -a vX.Y.Z -m "Nákupy X.Y.Z"` a odešli ho přes `git push origin vX.Y.Z`.
3. Vytvoř jedinou přílohu přímo z tagu:

   ```sh
   git archive --format=tar.gz --prefix=nakupy-X.Y.Z/ -o nakupy-X.Y.Z.tar.gz vX.Y.Z
   ```

4. Vytvoř GitHub release s přílohou a výtahem z changelogu v souboru `poznamky.md`:

   ```sh
   gh release create vX.Y.Z nakupy-X.Y.Z.tar.gz --title X.Y.Z --notes-file poznamky.md
   ```

5. Ověř tag, název archivu a jeho digest (`sha256:…`):

   ```sh
   gh api repos/vitezslavs/nakupy/releases/latest --jq '.tag_name, .assets[0].name, .assets[0].digest'
   ```

Samotný push tagu GitHub release nevytvoří.

## Updater v Dockeru

`/app` obsahuje původní strom z obrazu. `NAKUPY_CODE=/data/code` na svazku obsahuje `releases/X.Y.Z/`, relativní odkaz `current` a atomicky zapisovaný výsledek `aktualizace.json`. `--boot` instaluje chybějící nebo novější verzi z obrazu stejnou funkcí `activate()` jako updater; při neúspěchu se startuje existující `current`. Starší ani stejný obraz `current` nepřepisuje.

`activate()` připraví strom v `releases/X.Y.Z.tmp`, ověří `app.py` a `VERSION`, spustí `--selftest` a `--migrate` a teprve poté atomicky přepne `current`. `execv` spustí aktivní kód ve stejném procesu, bez Docker socketu. Návrat přepíná jen kód. Bez `NAKUPY_CODE` se ve Správě ukáže pouze verze a „Aktualizace přes git“.

Pro test v izolovaném kontejneru použij kopii dat bez klíčů obou poskytovatelů a nastav `NAKUPY_UPDATE_API` na původ testovacího HTTP serveru. Server vrací GitHub JSON z `GET /repos/vitezslavs/nakupy/releases/latest` (`tag_name`, `body`, `assets` s `name`, `digest`, `browser_download_url`). Vytvoř `git archive` s prefixem `nakupy-X.Y.Z/` a odpovídající `VERSION` a SHA-256. Příloha i všechna přesměrování musí mít stejné schéma, host a port jako testovací API. Bez této proměnné se přijímá příloha pouze z GitHubu a jeho povolené HTTPS CDN. Server a archivy nech mimo repozitář.

Obnovení stránky zkoušej mimo repozitář na izolovaném náhledu s fiktivními daty, bez klíčů obou poskytovatelů a s falešným API vydání. Připrav pomalého kandidáta (prodleva v selftestu), 3 s po zobrazení „Probíhá aktualizace“ zastav náhled podle jeho PID a za 22 s ho znovu spusť. Skutečné přepnutí na zkušební vydání vyzkoušej i přes reverzní proxy: prohlížeč má zůstat na stránce během výpadku a obnovit ji jednou, do 5 s od návratu náhledu nebo od chvíle, kdy `/health` ukáže novou verzi. Ověř také, že neúspěšný selftest kandidáta zobrazí výsledek ve Správě a že bez JavaScriptu funguje obnovení po 30 s.

## Pravidla pro změny

- Zachovej jeden `app.py`, standardní knihovnu a SQLite. Nová funkce nepotřebuje novou vrstvu. Nákupy evidují věci s doklady a zárukami, ne osobní finance.
- Zachovej přístup jen pro LAN/VPN a společný inventář; mazání a Správa patří přihlášenému správci.
- U nové funkce přidej spustitelnou kontrolu do `--selftest` a loguj příčinu, krok a identifikátor; nikdy hesla ani klíče. Zachovej propojení chyb prohlížeče a serverového logu.
- Navrhuj nejdřív pro mobil, používej lidskou češtinu a stávající komponenty v [DESIGN.md](../design/DESIGN.md). U změny UI ověř všech šest šířek režimu `--sample` a porovnej vzhled s prototypem.
- Před každým pushem spusť tuto kontrolu sledovaných cest. Správný výsledek je žádný výstup (`grep` skončí s kódem 1). Do repozitáře nepatří ani reálné doklady či místní provozní dokumentace.

  ```sh
  git ls-files | grep -E '^(\.aidev|\.github|\.vscode|graphify-out|data)/|(^|/)\.env$|\.db$'
  ```
