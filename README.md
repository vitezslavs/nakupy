<p align="center"><img src="docs/design/logo.svg" width="72" alt=""></p>

<h1 align="center">Nákupy</h1>

<p align="center"><b>Rodinný šuplík na doklady.</b><br>
Vhoď fakturu nebo fotku účtenky a Nákupy z ní vypíšou věci, cenu a do kdy platí záruka.</p>

<p align="center">
  <a href="https://github.com/vitezslavs/nakupy/releases/latest"><img alt="Poslední vydání" src="https://img.shields.io/github/v/release/vitezslavs/nakupy?label=verze&color=1C5A61"></a>
  <a href="LICENSE"><img alt="Licence MIT" src="https://img.shields.io/badge/licence-MIT-1C5A61"></a>
</p>

![Přehled věcí na počítači](docs/snimky/veci-pocitac.png)

Nákupy jsou malá webová aplikace pro domácnost. Běží na vlastním počítači nebo domácím serveru a celá rodina do ní z mobilu nebo počítače ukládá doklady od všeho, co koupila. Model umělé inteligence (Azure AI Foundry nebo OpenAI) z dokladu přečte jednotlivé věci, obchod, datum a cenu, dohledá k nim fotku a spočítá konec záruky. Původní doklad zůstane u věci, takže při reklamaci nemusíš nic hledat.

<p align="center">
  <img src="docs/snimky/veci-mobil.png" width="31%" alt="Přehled na mobilu">&nbsp;
  <img src="docs/snimky/vec-mobil.png" width="31%" alt="Detail věci s cenou a zárukou">&nbsp;
  <img src="docs/snimky/doklad-mobil.png" width="31%" alt="Doklad jako účtenka">
</p>
<p align="center"><sub>Snímky jsou z aplikace s vymyšlenými daty.</sub></p>

## Co umí

- **Přečte doklad za tebe.** PDF, JPG, PNG nebo WebP, i víc souborů najednou. Pozná, když stejný doklad už máš.
- **Eviduješ jen to, co chceš.** Z dokladu s více věcmi vybereš, co patří do šuplíku; zbytek zůstane jen na dokladu.
- **Hlídá záruky.** U každé věci ukáže, kolik záruky zbývá, a na přehledu upozorní na ty, které končí do dvou měsíců.
- **Najde věc i doklad.** Hledání podle názvu, výrobce, modelu nebo obchodu, třídění podle kategorií a podle toho, kdo doklad nahrál.
- **Pamatuje si, co se s věcí dělo.** Reklamace, oprava, prodej nebo vyřazení; reklamační list připraví k tisku.
- **Nic nemusíš instalovat do telefonu.** Stačí prohlížeč; rozhraní je dělané nejdřív pro mobil.
- **Stará se o sebe.** Aktualizace jedním tlačítkem ve Správě s možností vrátit předchozí verzi, záloha databáze před každou změnou schématu a denní strop útraty za čtení.

## Rychlý start

Potřebuješ Linux s Dockerem a Docker Compose v2.

```sh
git clone https://github.com/vitezslavs/nakupy.git
cd nakupy
sudo install -d -m 0700 -o 1000 ./data
docker compose up -d --build
```

Otevři [http://localhost:8098](http://localhost:8098), založ správce a ve **Správě → Čtení dokladů** zadej klíč k Azure AI Foundry nebo OpenAI. Bez klíče si můžeš aplikaci prohlédnout, jen nebude číst doklady. Port 8098 je ve výchozím stavu dostupný ze všech rozhraní hostitele; před spuštěním si přečti [Instalaci](docs/provoz/INSTALACE.md).

## Soukromí a bezpečnost

- **Jen pro domácí síť nebo VPN.** Kdo se dostane na web, může doklady prohlížet a přidávat bez přihlášení. Mazání a Správa vyžadují přihlášeného správce. Aplikaci nevystavuj do internetu.
- **Data zůstávají u tebe.** Databáze SQLite, originály dokladů a fotky leží v jedné složce `data/`.
- **Doklad odchází jen ke zvolenému poskytovateli**, a to jen při čtení. Každé čtení je placené volání, u běžné faktury v řádu centů; denní strop nastavíš ve Správě.

## Dokumentace

| Dokument | Co v něm najdeš |
|---|---|
| [Instalace](docs/provoz/INSTALACE.md) | Docker krok za krokem, první spuštění, nastavení čtení dokladů |
| [Provoz](docs/provoz/PROVOZ.md) | Proměnné prostředí, zálohy, aktualizace, logy, řešení potíží |
| [Vývoj](docs/vyvoj/VYVOJ.md) | Jak je aplikace postavená, testy, vydání verze |
| [Plán vývoje](docs/vyvoj/ROADMAP.md) | Co je hotové a co přijde |
| [Design](docs/design/DESIGN.md) | Vzhled „Rodinný šuplík“, barvy, písma a komponenty |
| [Změny](CHANGELOG.md) | Co přinesla která verze |

## Jak je postavená

Jeden soubor [`app.py`](app.py) se standardní knihovnou Pythonu a SQLite. Žádný webový framework, žádné balíčky z PyPI, žádný build frontendu; v Dockeru běží s Pythonem 3.13. Testy spustíš příkazem `python3 app.py --selftest`.

## Licence

Aplikace je svobodný software pod licencí [MIT](LICENSE). Písma Atkinson Hyperlegible Next, Fraunces a JetBrains Mono jsou pod licencí [SIL OFL 1.1](docs/design/fonts/OFL.txt).

Autor: Vítězslav Snorich, [vitezslavsnorich.cz](https://vitezslavsnorich.cz).

Chybu nebo nápad nahlas v [Issues](https://github.com/vitezslavs/nakupy/issues).
