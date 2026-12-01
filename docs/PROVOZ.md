# Provoz Nákupů

Instalace a první spuštění jsou v [README](../README.md). Aplikaci zpřístupni jen v důvěryhodné LAN nebo VPN: kdokoli s přístupem k webu vidí doklady a může je upravovat. Při čtení se doklady odesílají do Azure AI Foundry.

## Konfigurace

| Proměnná | Výchozí hodnota | Význam |
|---|---|---|
| `NAKUPY_DATA` | `data/` vedle `app.py`; v kontejneru `/data` | Složka s databází, doklady, fotkami a logy. |
| `NAKUPY_CODE` | nenastaveno; v obrazu `/data/code` | Updater v Dockeru; složka s instalovaným kódem a výsledkem aktualizace. |
| `NAKUPY_UPDATE_API` | `https://api.github.com` | Náhrada zdroje **jen pro testy**. V provozu nenastavuj; jiná hodnota je ve Správě → Provoz označená ✗. |
| `NAKUPY_PORT` | `8098` | Port procesu. V dodaném kontejneru jej neměň: mapování i kontrola zdraví očekávají `8098`. |
| `NAKUPY_HOST_PORT` | `8098` | Port na hostiteli pro Docker Compose; při kolizi jej změň v `.env`. |
| `NAKUPY_PROXY` | prázdné | Žádná důvěryhodná proxy, IP z TCP spojení. Jinak jedna IP proxy, viz níže. |
| `FOUNDRY_ENV_FILE` | prázdné (doplňkový soubor se nečte); obraz používá `/dev/null` | Volitelná cesta k doplňkovému souboru s konfigurací Foundry. |
| `AZURE_FOUNDRY_ENDPOINT` | prázdné | HTTPS endpoint Azure AI Foundry. |
| `AZURE_FOUNDRY_KEY` | prázdné | Klíč k endpointu. Nezapisuj jej do Gitu ani do hlášení chyb. |
| `NAKUPY_MODEL` | `gpt-6.1-sol` | Název nasazeného modelu pro čtení dokladů. |
| `NAKUPY_MODEL_IMG` | `gpt-6-luna` | Název nasazeného modelu pro hledání fotek. |
| `NAKUPY_DAILY_USD` | `5` | Denní strop odhadovaných nákladů v USD; nezáporné konečné číslo s desetinnou tečkou. `0` blokuje placená volání. |
| `NAKUPY_FOUNDRY_OK` | prázdné | Interní údaj o čase ověření; zapisuje jej Správa, nenastavuj jej ručně. |
| `PYTHONUNBUFFERED` | `1` v obrazu | Nastavení Pythonu pro okamžitý zápis na výstup kontejneru. |

Compose volitelně předává `.env` do kontejneru; vzor je v [`.env.example`](../.env.example). Pro každou hodnotu Foundry platí pořadí **neprázdná proměnná prostředí → `foundry.env` v datové složce → soubor z `FOUNDRY_ENV_FILE` → výchozí hodnota**. Je-li některá hodnota Foundry z prostředí, formulář nelze použít ke změně nastavení. Nastavení uložené ve Správě je v `foundry.env` s právy `0600` a projeví se bez restartu.

### Reverzní proxy

Pro HTTPS použij reverzní proxy uvnitř LAN/VPN. Zachovej původní `Host` a nastav `X-Forwarded-Proto` podle spojení klienta; při hodnotě `https` aplikace přidá přihlašovací cookie příznak `Secure`. Proxy musí přepsat `X-Forwarded-For` hodnotou skutečné IP klienta, nikoli slepě předat klientovu hlavičku.

`NAKUPY_PROXY` nastav na IP, ze které přichází TCP spojení **z pohledu aplikace** (např. `192.168.1.10`; v Dockeru se může lišit od adresy proxy na hostiteli). Jen od tohoto protějšku se bere první adresa z `X-Forwarded-For`, mimo jiné pro limit přihlášení. Bez proxy nech hodnotu prázdnou. Omez přímý přístup k portu aplikace tak, aby proxy nešlo obejít.

## Záloha a obnova

V Compose je `./data` připojeno jako `/data`. Zálohuj celou složku: `nakupy.db` (SQLite v režimu WAL), `faktury/` (originály), `img/` (fotky), `app.log` včetně rotací a případný `foundry.env` (obsahuje klíč). Chraň zálohu jako samotné doklady a klíč; případné `.env` mimo `data/` zálohuj odděleně a také zabezpeč.

Živou SQLite databázi nekopíruj jako obyčejný soubor. Použij `sqlite3 .backup`, bez přenášení živých souborů `-wal` a `-shm`. Pro konzistentní zálohu databáze **i** souborů zastav na dobu pořízení zálohy zápisy do obou: nech doběhnout rozpracované doklady, zajisti, že nepřicházejí další, a zastav službu (`docker compose stop`). Příklad z kořene projektu se zálohou v novém soukromém adresáři (vyžaduje `sqlite3` na hostiteli; příkazy se `sudo` jsou kvůli právům na data):

```sh
zaloha=$(mktemp -d)
sudo sqlite3 ./data/nakupy.db ".backup $zaloha/nakupy.db"
sudo sqlite3 "$zaloha/nakupy.db" "PRAGMA integrity_check;"
sudo tar -C ./data --exclude=./nakupy.db --exclude=./nakupy.db-wal \
  --exclude=./nakupy.db-shm -cf "$zaloha/soubory.tar" .
```

Očekávej `ok` z kontroly integrity. Oba soubory přesuň do chráněného úložiště; až potom obnov běžný provoz (`docker compose up -d`). Obnovu vyzkoušej i mimo běžící instalaci: zastav cílovou službu, původní složku odlož a do prázdné `data/` rozbal `soubory.tar` a vlož záložní `nakupy.db`. Zkontroluj integritu a práva (v Compose potřebuje UID 1000 číst i zapisovat), nemíchej obnovenou databázi se starými soubory WAL. Po spuštění zkontroluj `/health` a dostupnost dokladů a fotek. Při zkušební obnově použij [izolovaný náhled bez klíče](VYVOJ.md#náhled-na-kopii-dat), aby se po startu znovu neplatilo za rozpracované doklady.

### Záloha před migrací schématu

Při startu nebo při `python3 app.py --migrate` se čekající migrace aplikují v jedné transakci. Před nimi aplikace zkopíruje SQLite databázi pomocí SQLite backup API do `zalohy/nakupy-pred-schema<N>-<YYYYmmdd-HHMMSS>.db`, kde `<N>` je dosavadní `PRAGMA user_version`. Pokud `PRAGMA integrity_check` zálohy nevrátí `ok`, migrace se nespustí. Aplikace ponechá pět nejnovějších migračních záloh; nová nevznikne, pokud není co migrovat nebo v databázi nejsou žádné osoby ani doklady.

Migrační záloha neobsahuje originály dokladů ani fotky a nenahrazuje pravidelnou zálohu celé složky. Obnova není automatická. Při obnově postupuj podle [README](../README.md#ruční-obnova-po-migraci): zastav službu, ověř vybranou zálohu, zkopíruj ji jako `nakupy.db` bez starých `-wal` a `-shm`, zkontroluj práva a spusť službu. Novější aditivní schéma starší kód nepřepisuje; zaznamená varování.

## Zdraví a logy

`GET /health` nevyžaduje přihlášení a vrací JSON bez ukládání do mezipaměti:

- `status`: `ok` (HTTP 200), `warn` (HTTP 200) nebo `fail` (HTTP 503).
- `checks`: booleany `db` (lze zahájit zápis do SQLite), `dirs` (lze zapisovat do `faktury/` i `img/`), `foundry` (neprázdný endpoint a klíč), `disk` (nejméně 1 GB volného místa v datovém úložišti).
- `pending`: počet dokladů ve stavu `pending` (0, pokud se počet nepodaří přečíst); `since`: čas startu procesu v ISO 8601.
- `version`: běžící verze aplikace. Startovní log uvádí verzi aplikace i číslo schématu.

Pokud neprojde `db` nebo `dirs`, výsledek je `fail`. Pokud neprojde jen `foundry` nebo `disk` (nebo obojí), je to `warn`. Kontrola nevolá Foundry ani nečte log; `foundry: true` neříká, zda klíč nebo model opravdu funguje.

**Správa → Provoz** ukazuje stav dokladů, věci bez fotky, odhad nákladů a log s filtrem a stažením. Podrobnosti jsou v `data/app.log` (`/data/app.log` v kontejneru; rotace po 5 MB s pěti staršími soubory). `docker compose logs nakupy` ukazuje výstup kontejneru (samostatná rotace, tři soubory po 5 MB). Kód chyby ze stránky 500 odpovídá `X-Request-Id` a identifikátoru v logu. Logy mohou obsahovat IP a názvy dokladů; nesdílej je bez očištění.

### Limit čtení

Po třech pokusech o čtení už opakovaný start nepřečte rozpracovaný doklad počtvrté. **Přečíst znovu** nebo **Zkusit znovu** počítadlo vynuluje, neobchází ale denní strop.

Řádek **LLM dnes** sčítá známé odhadované ceny čtení i hledání fotek podle místního dne nahrání dokladu. Po dosažení `NAKUPY_DAILY_USD` skončí další čtení chybou a placené hledání fotky i ověření modelu se přeskočí. Jde o brzdu před dalším voláním, ne o fakturační limit Azure: poslední volání může hranici překročit, starší doklady se do dnešního součtu nepočítají a ověřovací volání nemají vlastní doklad v evidenci.

## Obnova hesla správce

Od verze 1.4.1 zadej e-mail existujícího aktivního správce a nové heslo (nejméně osm znaků) dvakrát do skrytých výzev na důvěryhodném terminálu. V Dockeru to může provést jen ten, kdo má shell na hostiteli s právem na Docker, a má tedy přístup k celé instalaci.

V běžícím kontejneru:

```sh
docker compose exec nakupy python /data/code/current/app.py --admin spravce@example.com
```

Pokud kontejner neběží:

```sh
docker compose run --rm nakupy python /data/code/current/app.py --admin spravce@example.com
```

Použij cestu `/data/code/current/app.py` a ponech výchozí TTY pro skryté zadávání. Samotné `python app.py` spustí kód z obrazu, ne právě instalovanou verzi.

Bez Dockeru použij stejnou datovou složku jako služba: `NAKUPY_DATA=/cesta/k/datum python3 app.py --admin spravce@example.com`.

Příkaz neotevírá web ani nezakládá účet; po úspěchu odhlásí všechny relace daného správce. Případná blokace přihlášení po neúspěšných pokusech příkazem nezmizí a odezní nejpozději za 15 minut.

## Aktualizace

V Dockeru od verze 1.4.0 otevři **Správa → Aktualizace → Zkontrolovat**. Novější publikované vydání ukáže poznámky a tlačítko **Aktualizovat na X**. Nech doběhnout rozpracované doklady, pořiď zálohu a aktualizaci potvrď. Aplikace ověří SHA-256 archivu, otestuje kandidáta, provede případné migrace a spustí nový kód bez výměny kontejneru. Stránka se během aktualizace sama obnovuje. Výsledek najdeš ve Správě, kroky v logu a běžící verzi v `/health`. Na pozadí se nové verze samy nehledají.

**Vrátit verzi Y** přepne pouze kód; databáze zůstane v novějším aditivním schématu. Aplikace drží aktuální a až dvě předchozí verze. Když web nejde otevřít, zastav službu, dosaď za `<Y>` skutečnou verzi z `code/releases/` a přepni odkaz ručně:

```sh
docker compose stop nakupy
docker compose run --rm --entrypoint sh nakupy -c 'ln -sfn releases/<Y> /data/code/current.tmp && mv -T /data/code/current.tmp /data/code/current'
docker compose up -d
```

Ověř `/health` a log. Při startu má přednost novější verze z obrazu, pokud projde stejným testem a migrací. Chceš-li ručně obnovit verzi **nižší než verze v obrazu**, použij pro start i odpovídající starší obraz s podporou updateru. Databáze se automaticky nevrací; při potřebě obnovy postupuj podle [návodu k záloze](#záloha-před-migrací-schématu).

### Kdy znovu sestavit obraz

Přechod z 1.3.0 na 1.4.0 vyžaduje **jednorázové nové sestavení**. Archiv později mění jen kód na svazku; změny `Dockerfile`, příkazu startu nebo Pythonu v obrazu vždy vyžadují nové sestavení. Nech doběhnout čtení dokladů, pořiď zálohu a z kořene klonu spusť:

```sh
git pull --ff-only
docker compose up -d --build
```

Ověř `/health`, úvodní stránku a log. Při běžném startu aplikace znovu spustí zpracování rozpracovaných dokladů; s nastaveným Foundry to může znamenat další placené volání. Bez Dockeru je aktualizace ruční přes Git a následný restart služby.

## Řešení potíží

| Příznak | Co zkontrolovat |
|---|---|
| Klíč nesedí nebo Foundry není nastavené | Zkontroluj endpoint a klíč ze stejného prostředku Azure. Při HTTP 401 ověř, zda stará hodnota z prostředí nemá přednost před Správou. |
| Model není nasazený | Při HTTP 404 ve fázi ověření modelu zkontroluj, zda jsou oba vybrané modely nasazené na daném endpointu pod očekávanými názvy. |
| Limit Foundry (`429`, `rate_limit_exceeded`) | Ověř kvótu a vytížení nasazení. Aplikace některé chyby opakuje sama; po odeznění limitu lze neúspěšný doklad zkusit přečíst znovu. |
| Dochází místo | Ověř volné místo na svazku s daty (`df -h ./data`). Při méně než 1 GB hlásí `/health` varování. Uvolni místo bez mazání originálů a DB. |
| `/health` vrací HTTP 503 | Podle `checks.db` a `checks.dirs` prověř připojení složky, práva uživatele kontejneru, existenci `faktury/` a `img/` nebo dočasný zámek SQLite; důvod hledej v logu. |
