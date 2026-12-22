# Provoz Nákupů

Instalace a první spuštění jsou v [Instalaci](INSTALACE.md). Aplikaci zpřístupni jen v důvěryhodné LAN nebo VPN: kdokoli s přístupem k webu vidí doklady a může je upravovat. Při čtení se doklady odesílají zvolenému poskytovateli (Azure AI Foundry nebo OpenAI). OpenAI ukládá odpovědi zpracované na pozadí podle svých pravidel.

## Přechod do provozu

### Příprava

Stáhni archiv vybraného [vydání](https://github.com/vitezslavs/nakupy/releases). Spočítej jeho SHA-256 (`sha256sum nakupy-X.Y.Z.tar.gz`, dosaď stažený název) a porovnej s digestem stejné přílohy podle [Vydání verze](../vyvoj/VYVOJ.md#vydání-verze). Archiv rozbal až po shodě.

V kořeni rozbalené instalace přidej do `.env` tento řádek; nahraď ukázkovou adresu LAN adresou hostitele a případně zvol jiný volný port:

```dotenv
NAKUPY_HOST_PORT=192.0.2.10:8098
```

Port zpřístupni jen zamýšleným klientům nebo proxy. Po startu ověř na hostiteli pomocí `ss -ltn 'sport = :8098'` (dosaď vlastní port), že naslouchá jen zvolená LAN adresa, ne všechna rozhraní ani localhost. První start po sestavení obrazu může trvat desítky sekund.

### Čistá instance nebo přenos dat

**Čistá instance:** Připrav `./data` podle [Rychlého startu](INSTALACE.md#rychlý-start-v-dockeru), spusť `docker compose up -d --build` a na zvolené LAN adrese ihned dokonči **První spuštění**. Do té doby může správce založit kdokoli s přístupem k webu.

**Přenos:** Podle [Zálohy a obnovy](#záloha-a-obnova) nech doběhnout rozpracované doklady a zastav zápisy: zdrojovou službu odstav a znovu ji nespouštěj. Na cíli použij stejnou nebo novější verzi aplikace. Následující příkazy spouštěj v Bash z kořene příslušné instalace. Na zdroji vytvoř v soukromém adresáři zálohu jen přenášených dat:

```bash
zaloha=$(mktemp -d)
(
  set -e
  sudo sqlite3 -readonly ./data/nakupy.db ".backup $zaloha/nakupy.db"
  sudo chown "$(id -u):$(id -g)" "$zaloha/nakupy.db"
  test "$(sqlite3 -readonly "$zaloha/nakupy.db" 'PRAGMA integrity_check;')" = ok
  (umask 077; sudo tar -C ./data -cf - faktury img > "$zaloha/soubory.tar")
)
```

Po úspěchu nastav `strana=zdroj` a spusť následující blok. Na cíli tentýž blok spusť po rozbalení dat, s `strana=cil` a `zaloha` nastavenou na soukromý adresář s přenesenou zálohou.

```bash
(
  set -eo pipefail
  umask 077
  cd ./data
  {
    for tabulka in users sessions categories invoices items events; do
      sudo sqlite3 -readonly nakupy.db "SELECT '$tabulka', count(*) FROM $tabulka;"
    done
    sudo find faktury img -type f -print0 | LC_ALL=C sort -z | sudo xargs -0 -r sha256sum
  } > "$zaloha/$strana.txt"
)
```

Bezpečným kanálem přenes `nakupy.db`, `soubory.tar` a `zdroj.txt` do soukromého adresáře na cíli. Ze zdroje nečti ani nekopíruj `foundry.env`, `.env` ani klíče žádného z obou poskytovatelů; cíl si nastaví vlastní klíč podle [Rychlého startu](INSTALACE.md#rychlý-start-v-dockeru). S vypnutou cílovou službou nastav `zaloha` na **absolutní cestu** k přenesené záloze a obnov data; pokud `./data` už existuje, nejdřív ji odlož pod volný název.

```bash
(
  set -e
  sudo mkdir -m 0700 ./data
  sudo install -m 0600 "$zaloha/nakupy.db" ./data/nakupy.db
  sudo tar -C ./data -xf "$zaloha/soubory.tar"
  sudo chown -R 1000 ./data
)
```

Spusť blok s počty a SHA-256 s `strana=cil` ještě před prvním startem. `diff -u "$zaloha/zdroj.txt" "$zaloha/cil.txt"` musí skončit bez rozdílů. Až pak spusť `docker compose up -d --build` a po ověření webu, dokladů a fotek přesměruj provoz na cíl.

### Přístup přes proxy

Pokud provoz vede přes HTTPS proxy, nastav ji podle [Reverzní proxy](#reverzní-proxy), včetně ověření IP klienta při přístupu z jiné sítě Compose.

### Hlídání

Na hostiteli nebo z monitoru, který dosáhne na zvolený port, použij například:

```sh
curl -fsS --max-time 5 http://192.0.2.10:8098/health | grep -q '"status": "ok"'
```

Nula znamená `ok`; nenula znamená nedostupnost, `fail` nebo i `warn`, přestože `warn` má HTTP 200. Bez nastaveného čtení dokladů je `warn` očekávaný. Upozornění nastav až po několika po sobě jdoucích neúspěších a příčinu rozliš podle [Zdraví a logů](#zdraví-a-logy).

### Pravidelná záloha

Zapoj novou instanci do pravidelného zálohování a ověř zálohu zkušební obnovou mimo běžící instalaci podle [Zálohy a obnovy](#záloha-a-obnova).

### Návrat

Zastav zápisy a odstav novou instanci. Pokud mezitím nepřijala nové doklady ani jiné změny dat, spusť původní instanci a přepni proxy zpět. Jinak odlož původní datovou složku a přenes aktuální data stejným postupem opačným směrem, včetně porovnání počtů a SHA-256. Proxy přepni zpět až po ověření obnovené instance.

## Konfigurace

| Proměnná | Výchozí hodnota | Význam |
|---|---|---|
| `NAKUPY_DATA` | `data/` vedle `app.py`; v kontejneru `/data` | Složka s databází, doklady, fotkami a logy. |
| `NAKUPY_CODE` | nenastaveno; v obrazu `/data/code` | Updater v Dockeru; složka s instalovaným kódem a výsledkem aktualizace. |
| `NAKUPY_UPDATE_API` | `https://api.github.com` | Náhrada zdroje **jen pro testy**. V provozu nenastavuj; jiná hodnota je ve Správě → Provoz označená ✗. |
| `NAKUPY_PORT` | `8098` | Port procesu. V dodaném kontejneru jej neměň: mapování i kontrola zdraví očekávají `8098`. |
| `NAKUPY_HOST_PORT` | `8098` | Port na hostiteli pro Docker Compose; při kolizi jej změň v `.env`. |
| `NAKUPY_PROXY` | prázdné | Žádná důvěryhodná proxy, IP z TCP spojení. Jinak jedna IP proxy, viz níže. |
| `FOUNDRY_ENV_FILE` | prázdné (doplňkový soubor se nečte); obraz používá `/dev/null` | Volitelná cesta k doplňkovému souboru s konfigurací čtení dokladů. |
| `NAKUPY_PROVIDER` | `foundry` | Aktivní poskytovatel: `foundry` nebo `openai`. Jiná hodnota čtení zastaví. |
| `AZURE_FOUNDRY_ENDPOINT` | prázdné | HTTPS endpoint Azure AI Foundry. |
| `AZURE_FOUNDRY_KEY` | prázdné | Klíč k endpointu. Nezapisuj jej do Gitu ani do hlášení chyb. |
| `NAKUPY_OPENAI_KEY` | prázdné | Klíč pro OpenAI; `OPENAI_API_KEY` aplikace nepoužívá. Adresa je pevná: `https://api.openai.com/v1`. Nezapisuj klíč do Gitu ani do hlášení chyb. |
| `NAKUPY_MODEL` | `gpt-6.2-sol` | Čtení dokladů i hledání fotek; jen schválený model (dnes `gpt-6.2-sol`). |
| `NAKUPY_DAILY_USD` | hodnota ze Správy (`strop.txt`), jinak `5` | Denní strop odhadovaných nákladů v USD (0–100). Je-li proměnná nastavena, má přednost a strop ve Správě nelze měnit. `0` blokuje placená volání. |
| `NAKUPY_FOUNDRY_OK` | prázdné | Interní údaj o čase posledního úspěšného ověření aktivního poskytovatele; zapisuje jej Správa, nenastavuj jej ručně. |
| `PYTHONUNBUFFERED` | `1` v obrazu | Nastavení Pythonu pro okamžitý zápis na výstup kontejneru. |

Compose volitelně předává `.env` do kontejneru; vzor je v [`.env.example`](../../.env.example). Pro poskytovatele, adresu Foundry, klíče, model a čas ověření platí pořadí **neprázdná proměnná prostředí → `foundry.env` v datové složce → soubor z `FOUNDRY_ENV_FILE` → výchozí hodnota**. Je-li některá z těchto hodnot z prostředí, formulář nelze použít ke změně nastavení. Nastavení uložené ve Správě je v `foundry.env` s právy `0600` a projeví se bez restartu.

Správa zobrazuje jeden výběr modelu se sjednocenou uloženou nabídkou obou poskytovatelů; bez uložené nabídky zobrazí schválené modely. Při „Ověřit a uložit“ načte nabídku jen pro zvoleného poskytovatele a model ověří krátkým placeným voláním, pokud to dovolí denní strop. Čte vždy jen jeden poskytovatel, bez automatického přepnutí; klíč druhého, který už je uložený v `foundry.env`, zůstane uložený.

### Reverzní proxy

Pro HTTPS použij reverzní proxy uvnitř LAN/VPN. Zachovej původní `Host` a nastav `X-Forwarded-Proto` podle spojení klienta; při hodnotě `https` aplikace přidá přihlašovací cookie příznak `Secure`. Proxy musí přepsat `X-Forwarded-For` hodnotou skutečné IP klienta, nikoli slepě předat klientovu hlavičku.

`NAKUPY_PROXY` nastav na IP, ze které přichází TCP spojení **z pohledu aplikace**. Jen od tohoto protějšku se bere první adresa z `X-Forwarded-For`, mimo jiné pro limit přihlášení. Bez proxy nech hodnotu prázdnou. Omez přímý přístup k portu aplikace tak, aby proxy nešlo obejít.

Proxy v jiné síti Compose, která na stejném hostiteli volá jeho publikovaný LAN port, vidí aplikace jako **bránu své vlastní sítě Compose**, ne jako IP kontejneru proxy. Při opětovném vytvoření sítě se výchozí adresa může změnit. Do místního `.env` nastav `NAKUPY_DOCKER_SUBNET` na správcem zvolenou pevnou privátní podsíť v zápisu CIDR, která nekoliduje s LAN, VPN ani dalšími sítěmi Dockeru; `NAKUPY_DOCKER_GATEWAY` nastav na vybranou adresu brány v ní. Soubor `compose.proxy.yml`:

```yaml
services:
  nakupy:
    environment:
      NAKUPY_PROXY: "${NAKUPY_DOCKER_GATEWAY:?nastav adresu brány}"
networks:
  default:
    ipam:
      config:
        - subnet: "${NAKUPY_DOCKER_SUBNET:?nastav podsíť}"
          gateway: "${NAKUPY_DOCKER_GATEWAY:?nastav adresu brány}"
```

Přidej override při prvním startu: `docker compose -f docker-compose.yml -f compose.proxy.yml up -d --build`. Pokud už síť existuje s jinými parametry, nejdřív odstav tento projekt pomocí `down` (bez mazání dat). Se stejnou dvojicí `-f` pak projekt i spravuj. Proxy směruj na LAN adresu hostitele a publikovaný port, ne na localhost ani na interní port kontejneru. K tomuto portu nepouštěj nedůvěryhodné kontejnery: za bránou by mohly vystupovat jako proxy.

Na izolované instalaci ověř samotnou cestu z jiného kontejneru v síti proxy: spusť v něm následující příkaz (s `curl` a po dosazení skutečné LAN adresy a portu do první řádky). Simuluje požadavek s hlavičkou, kterou v provozu nastavuje proxy.

```sh
url=http://192.0.2.10:8098
curl -sS -o /dev/null -w '%{http_code}\n' \
  -H "Origin: $url" -H 'X-Forwarded-For: 203.0.113.7' \
  --data 'email=test@example.com&pw=neplatne' "$url/prihlasit"
```

Očekávej HTTP 401. Na hostiteli ukáže `docker compose -f docker-compose.yml -f compose.proxy.yml logs --tail=20 nakupy` u neúspěšného přihlášení IP `203.0.113.7`; bez override a s prázdným `NAKUPY_PROXY` uvidíš místo ní adresu brány.

## Záloha a obnova

V Compose je `./data` připojeno jako `/data`. Zálohuj celou složku: `nakupy.db` (SQLite v režimu WAL), `faktury/` (originály), `img/` (fotky), `app.log` včetně rotací, případný `foundry.env` (může obsahovat klíče obou poskytovatelů) a `strop.txt`, pokud byl denní strop uložen ve Správě. Chraň zálohu jako samotné doklady a klíče; případné `.env` mimo `data/` zálohuj odděleně a také zabezpeč.

Živou SQLite databázi nekopíruj jako obyčejný soubor. Použij `sqlite3 .backup`, bez přenášení živých souborů `-wal` a `-shm`. Pro konzistentní zálohu databáze **i** souborů zastav na dobu pořízení zálohy zápisy do obou: nech doběhnout rozpracované doklady, zajisti, že nepřicházejí další, a zastav službu (`docker compose stop`). Příklad z kořene projektu se zálohou v novém soukromém adresáři (vyžaduje `sqlite3` na hostiteli; příkazy se `sudo` jsou kvůli právům na data):

```sh
zaloha=$(mktemp -d)
sudo sqlite3 ./data/nakupy.db ".backup $zaloha/nakupy.db"
sudo sqlite3 "$zaloha/nakupy.db" "PRAGMA integrity_check;"
sudo tar -C ./data --exclude=./nakupy.db --exclude=./nakupy.db-wal \
  --exclude=./nakupy.db-shm -cf "$zaloha/soubory.tar" .
```

Očekávej `ok` z kontroly integrity. Oba soubory přesuň do chráněného úložiště; až potom obnov běžný provoz (`docker compose up -d`). Obnovu vyzkoušej i mimo běžící instalaci: zastav cílovou službu, původní složku odlož a do prázdné `data/` rozbal `soubory.tar` a vlož záložní `nakupy.db`. Zkontroluj integritu a práva (v Compose potřebuje UID 1000 číst i zapisovat), nemíchej obnovenou databázi se starými soubory WAL. Po spuštění zkontroluj `/health` a dostupnost dokladů a fotek. Při zkušební obnově použij [izolovaný náhled bez klíče](../vyvoj/VYVOJ.md#náhled-na-kopii-dat), aby se po startu znovu neplatilo za rozpracované doklady.

### Záloha před migrací schématu

Při startu nebo při `python3 app.py --migrate` se čekající migrace aplikují v jedné transakci. Před nimi aplikace zkopíruje SQLite databázi pomocí SQLite backup API do `zalohy/nakupy-pred-schema<N>-<YYYYmmdd-HHMMSS>.db`, kde `<N>` je dosavadní `PRAGMA user_version`. Pokud `PRAGMA integrity_check` zálohy nevrátí `ok`, migrace se nespustí. Aplikace ponechá pět nejnovějších migračních záloh; nová nevznikne, pokud není co migrovat nebo v databázi nejsou žádné osoby ani doklady.

Migrační záloha neobsahuje originály dokladů ani fotky a nenahrazuje pravidelnou zálohu celé složky. Obnova není automatická. Při obnově postupuj podle [Ruční obnovy po migraci](#ruční-obnova-po-migraci): zastav službu, ověř vybranou zálohu, zkopíruj ji jako `nakupy.db` bez starých `-wal` a `-shm`, zkontroluj práva a spusť službu. Novější aditivní schéma starší kód nepřepisuje; zaznamená varování.

### Ruční obnova po migraci

Zastav aplikaci a odlož současnou databázi včetně jejích případných souborů `-wal` a `-shm`. Ověřenou zálohu ze složky `zalohy/` zkopíruj do datové složky jako `nakupy.db`; u obnovené databáze nesmí zůstat staré `nakupy.db-wal` ani `nakupy.db-shm`. Zkontroluj práva, spusť aplikaci a ověř `/health` a dostupnost dokladů. Obnova vrací databázi do stavu zálohy; pozdější změny se do ní nepřenesou. Podrobnosti viz [Záloha a obnova](#záloha-a-obnova).

## Zdraví a logy

`GET /health` nevyžaduje přihlášení a vrací JSON bez ukládání do mezipaměti:

- `status`: `ok` (HTTP 200), `warn` (HTTP 200) nebo `fail` (HTTP 503).
- `checks`: booleany `db` (lze zahájit zápis do SQLite), `dirs` (lze zapisovat do `faktury/` i `img/`), `foundry`, `disk` (nejméně 1 GB volného místa v datovém úložišti).
- `pending`: počet dokladů ve stavu `pending` (0, pokud se počet nepodaří přečíst); `since`: čas startu procesu v ISO 8601.
- `version`: běžící verze aplikace. Startovní log uvádí verzi aplikace i číslo schématu.
- `updating`: `true`, pokud právě běží aktualizace, jinak `false`; bez `NAKUPY_CODE` je vždy `false`.

`checks.foundry` si kvůli kompatibilitě ponechává název a znamená, že aktivní poskytovatel má vyplněné potřebné údaje (Foundry adresu a klíč, OpenAI jen klíč). Pokud neprojde `db` nebo `dirs`, výsledek je `fail`. Pokud neprojde jen `foundry` nebo `disk` (nebo obojí), je to `warn`. Kontrola nevolá poskytovatele ani nečte log; `foundry: true` neříká, zda klíč nebo model opravdu funguje.

**Správa → Provoz** ukazuje stav dokladů, věci bez fotky, odhad nákladů a log s filtrem a stažením. Podrobnosti jsou v `data/app.log` (`/data/app.log` v kontejneru; rotace po 5 MB s pěti staršími soubory). `docker compose logs nakupy` ukazuje výstup kontejneru (samostatná rotace, tři soubory po 5 MB). Kód chyby ze stránky 500 odpovídá `X-Request-Id` a identifikátoru v logu. Logy mohou obsahovat IP a názvy dokladů; nesdílej je bez očištění.

### Limit čtení

Po třech pokusech o čtení už opakovaný start nepřečte rozpracovaný doklad počtvrté. **Přečíst znovu** nebo **Zkusit znovu** počítadlo vynuluje, neobchází ale denní strop.

Řádek **LLM dnes** sčítá známé odhadované ceny čtení i hledání fotek podle místního dne nahrání dokladu. Odhad vychází z ceníku použitého poskytovatele a zahrnuje běžné vstupní tokeny, čtení z cache, zápis do cache, výstupní tokeny a jednotlivé dotazy webového hledání (7 USD za 1 000 dotazů u Foundry, 10 USD u OpenAI).

V **Správě → Čtení dokladů** lze uložit denní strop společný pro oba poskytovatele i s desetinnou čárkou; změna platí bez restartu. Neplatný `strop.txt` (nebo nadřazená proměnná) placená volání nepovolí. Po dosažení stropu skončí další čtení chybou a placené hledání fotky i ověření modelu se přeskočí. Jde o brzdu před dalším voláním, ne o fakturační limit poskytovatele: poslední volání může hranici překročit, starší doklady se do dnešního součtu nepočítají a ověřovací volání nemají vlastní doklad v evidenci.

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

V Dockeru od verze 1.4.0 otevři **Správa → Aktualizace → Zkontrolovat**. Novější publikované vydání ukáže poznámky a tlačítko **Aktualizovat na X**. Nech doběhnout rozpracované doklady, pořiď zálohu a aktualizaci potvrď. Aplikace ověří SHA-256 archivu, otestuje kandidáta, provede případné migrace a spustí nový kód bez výměny kontejneru. Při aktualizaci z verze 1.4.3 nebo novější stránka s povoleným JavaScriptem čeká na odpověď `/health`, že aktualizace už neběží, a pak se jednou obnoví. Výsledek najdeš ve Správě, kroky v logu a běžící verzi v `/health`. Na pozadí se nové verze samy nehledají.

**Vrátit verzi Y** přepne pouze kód; databáze zůstane v novějším aditivním schématu. Po návratu na verzi 1.5.0 nebo starší se v šuplíku ukážou i věci vynechané při výběru z dokladu; po nové aktualizaci výběr zase platí. Aplikace drží aktuální a až dvě předchozí verze. Když web nejde otevřít, zastav službu, dosaď za `<Y>` skutečnou verzi z `code/releases/` a přepni odkaz ručně:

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

Ověř `/health`, úvodní stránku a log. Při běžném startu aplikace znovu spustí zpracování rozpracovaných dokladů; s nastaveným poskytovatelem čtení to může znamenat další placené volání. Bez Dockeru je aktualizace ruční přes Git a následný restart služby.

## Řešení potíží

| Příznak | Co zkontrolovat |
|---|---|
| Klíč nesedí nebo čtení není nastavené (např. HTTP 401) | U Foundry zkontroluj endpoint a klíč ze stejného prostředku Azure, u OpenAI zkopíruj klíč z `platform.openai.com`. U obou ověř, zda hodnota z prostředí nemá přednost před Správou. |
| Model není dostupný (např. HTTP 404 při ověření) | U Foundry ověř nasazení modelu pod očekávaným názvem na daném endpointu; u OpenAI ověř, že účet vybraný model nabízí. |
| Limit služby (HTTP 429) | U Foundry ověř kvótu a vytížení nasazení, u OpenAI kvótu účtu a kredit. Při `insufficient_quota` aplikace volání neopakuje; u OpenAI dobij kredit na `platform.openai.com`. Běžný limit rychlosti aplikace může zkusit znovu sama. |
| Dochází místo | Ověř volné místo na svazku s daty (`df -h ./data`). Při méně než 1 GB hlásí `/health` varování. Uvolni místo bez mazání originálů a DB. |
| `/health` vrací HTTP 503 | Podle `checks.db` a `checks.dirs` prověř připojení složky, práva uživatele kontejneru, existenci `faktury/` a `img/` nebo dočasný zámek SQLite; důvod hledej v logu. |
