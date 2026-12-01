# Nákupy · rodinný šuplík na doklady

Nákupy jsou společná evidence toho, co rodina koupila a dokdy to má v záruce. Nahraj fakturu v PDF nebo fotku účtenky a aplikace z dokladu vypíše jednotlivé věci, obchod, datum nákupu, cenu a záruku. Původní doklad zůstane po ruce k prohlédnutí nebo stažení.

*Ukázky vzhledu ze statického prototypu s ilustračními daty.*

![Přehled věcí na počítači](docs/design/screens/index-1440.png)
![Detail věci s historií na mobilu](docs/design/screens/vec-375.png)

## Co umí

- Přijme PDF, JPG, PNG nebo WebP, i několik souborů najednou. Upozorní na duplicitní doklady.
- Vyhledá věci podle názvu, výrobce, modelu nebo obchodu; třídí je podle kategorií a osoby, která doklad nahrála. Umí zobrazit záruky končící do 60 dní.
- Zkusí dohledat fotku produktu. Údaje z dokladu lze opravit a fotku doplnit ručně.
- Uchová historii věci, třeba reklamaci, opravu nebo vyřazení, a připraví reklamační list k tisku.

## Rychlý start v Dockeru

Potřebuješ Docker a Docker Compose v2 (alespoň 2.24 kvůli volitelnému `.env`). Na Linuxu spusť:

```sh
git clone https://github.com/vitezslavs/nakupy.git
cd nakupy
sudo install -d -m 0700 -o 1000 ./data
docker compose up -d --build
```

Kontejner zapisuje do `./data` jako uživatel s UID 1000. Pro první spuštění nepotřebuješ `.env` ani klíč k Foundry. Compose ve výchozím stavu zveřejní port `8098` na všech rozhraních hostitele; **ještě před spuštěním** omez přístup firewallem na důvěryhodnou LAN/VPN. Pokud je port obsazený, nastav `NAKUPY_HOST_PORT` v `.env` a použij nový port i v prohlížeči.

Pro běžný provoz doporučujeme publikovat port jen na LAN IP hostitele podle návodu [Přechod do provozu](docs/PROVOZ.md#přechod-do-provozu).

1. Na hostiteli otevři [http://localhost:8098](http://localhost:8098). Na stránce **První spuštění** založ správce (jméno, e-mail a heslo). První účet může vytvořit kdokoli, kdo má k nové instalaci síťový přístup.
2. Otevři **Správa → Čtení dokladů**. Až budeš chtít číst doklady, potřebuješ prostředek Azure AI Foundry, HTTPS endpoint, klíč a nasazené modely pro čtení dokladů a hledání fotek (lze použít stejný model). Použitá nasazení musí podporovat Responses API a webové vyhledávání (`web_search`); čtecí model musí také přijmout PDF nebo obrázek a vrátit strukturovaná data.
3. Vyplň endpoint, klíč a modely a klikni na **Ověřit a uložit**. Ověření provede krátké **placené volání** na každý různý zvolený model. Pro vyzkoušení instalace bez klíče a nákladů nech formulář prázdný a nic nenahrávej. Při čtení se doklady odesílají do Foundry.
4. V přehledu **Věci** vyber, kdo doklad nahrává, a vlož fakturu nebo fotku účtenky. Zpracování běží na pozadí.

Od verze 1.4.0 může správce v Dockeru použít **Správa → Aktualizace** a případně vrátit předchozí kód. Přechod z 1.3.0 a změny samotného obrazu vyžadují [nové sestavení](docs/PROVOZ.md#aktualizace).

## Kdo má k čemu přístup

**Pouze pro důvěryhodnou LAN nebo VPN. Nevystavuj aplikaci veřejnému internetu.** Doklady i věci jsou společné: kdokoli s přístupem k webu je může bez přihlášení prohlížet, přidávat a upravovat. Mazání a Správa (osoby, kategorie, nastavení a logy) vyžadují přihlášení správce e-mailem a heslem. Volba osoby u dokladu není přihlášení ani omezení přístupu.

Aktualizace ukládá spustitelný kód na zapisovatelný svazek; kdo může na svazek zapisovat, může změnit i to, co aplikace spustí.

## Vydání verze

1. Zvyš `VERSION` v `app.py`, doplň [`CHANGELOG.md`](CHANGELOG.md) a změny commitni.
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

## Ruční obnova po migraci

Zastav aplikaci a odlož současnou databázi včetně jejích případných souborů `-wal` a `-shm`. Ověřenou zálohu ze složky `zalohy/` zkopíruj do datové složky jako `nakupy.db`; u obnovené databáze nesmí zůstat staré `nakupy.db-wal` ani `nakupy.db-shm`. Zkontroluj práva, spusť aplikaci a ověř `/health` a dostupnost dokladů. Obnova vrací databázi do stavu zálohy; pozdější změny se do ní nepřenesou. Podrobnosti viz [Provoz](docs/PROVOZ.md#záloha-a-obnova).

## Další informace

- [Provoz](docs/PROVOZ.md) – proměnné prostředí, zálohy, logy a řešení potíží.
- [Vývoj](docs/VYVOJ.md) – architektura, testy a náhled na kopii dat.
- [Plán vývoje](docs/ROADMAP.md) a [pravidla vzhledu](docs/design/DESIGN.md).
- Licence aplikace [MIT](LICENSE); písma: SIL OFL 1.1, viz [`docs/design/fonts/OFL.txt`](docs/design/fonts/OFL.txt).
