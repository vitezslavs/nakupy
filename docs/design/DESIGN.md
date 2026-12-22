# Design „Rodinný šuplík“ · Nákupy

> **Závazný dokument pro každého, kdo mění vzhled Nákupů (člověk i agent).**
> Verze 1.2 · 2026-11-29 · **nasazeno v `app.py`** · zdroj pravdy: `docs/design/nakupy.css` (aplikace ho servíruje přímo) + prototyp `docs/design/prototyp/*.html`.
> Než cokoli změníš na UI, otevři `prototyp/styleguide.html` a podívej se na snímky v `screens/`.

![Věci, desktop](screens/index-1440.png)

## 1. Koncept v jedné větě

Každá rodina má šuplík, kam padají účtenky a záruční listy. Nákupy jsou **ten šuplík, jen s pořádkem**.
Celé UI stojí na fyzických předmětech, které zná každý, i ten, kdo s počítači moc neumí:

| Předmět | Komponenta | Co sděluje |
|---|---|---|
| **Šuplík** (petrolejové čelo s mosaznou úchytkou, nahoře vykukují papírky) | `.supl` | „Sem vhoď doklad.“ Nahrání je hlavní akce aplikace. |
| **Tiskárna účtenek** (štěrbina, ze které jede papír) | `.tiskarna` | „Doklad se čte, chvíli to trvá.“ |
| **Visačka s cenovkou** (karta věci, tmavá cenovka na provázku) | `.visacka` + `.visacka-cena` | Jedna koupená věc a kolik stála. |
| **Účtenka** (papír se zoubky dole, strojové písmo, tečky k ceně) | `.uctenka` | Doklad: obchod, položky, součet. |
| **Razítko** (kulaté, pootočené, barva podle stavu) | `.razitko` | Záruka nebo stav dokladu. Je vidět na první pohled. |
| **Kartotéka** (záložky kategorií jako u šanonu) | `.zalozky` | Třídění věcí. |
| **Polaroid** (fotka věci v bílém rámečku) | `.polaroid` | Detail věci. |
| **Cedulka v mosazném rámečku** | `.cedulka` | Přihlášení správce do Správy. |

Metaforu drž. Nový prvek si nejdřív představ jako předmět z domácnosti (lísteček, sponka, šňůrka,
přihrádka). Teprve když žádný nesedí, použij obyčejnou `.karta`.

## 2. Principy (v tomhle pořadí, když se perou)

1. **Jasné na první pohled.** Uživatel nemusí nic vědět o aplikacích. Každá obrazovka má jednu hlavní akci
   (jediné rajčatové tlačítko). Stav říká barva, ikona **i slovo**, nikdy jen barva.
2. **Lidská řeč.** „Záruka končí za 34 dní“, ne „warranty_end 2027-01-02“. Viz §7.
3. **Velké cíle pro prsty.** Ovládací prvky mají aspoň 48 px (`--dotyk`), text 17 px, mobil první (375 px).
4. **Hravé, ne dětské.** Hravost je v tvarech a materiálech (papír, razítko, cenovka), ne v neonu ani v animacích.
   Barvy jsou tlumené, „zemité“. Žádné gradienty přes celé plochy, žádný glassmorphism, žádná neonová záře.
5. **Bez JS, když to jde.** Všechno v prototypu je čisté HTML + CSS (`<details>`, `:has`, `:focus-within`, radio
   v `.segment`). JS jen na opravdové chování (náhled vybraného souboru, drag-and-drop třída `.nad` na šuplíku).

## 3. Barvy

Tokeny jsou v `:root` v `nakupy.css`. **Nikdy nepiš hex do komponent, vždy `var(--…)`.**

| Token | Hex | Role | Kontrast na `--papir` |
|---|---|---|---|
| `--papir` | `#F4EDE1` | pozadí stránky (+ jemný tečkovaný rastr 22 px) | – |
| `--papir-2` | `#EBE2D2` | zapuštěné plochy, prázdná osa záruky, segment | – |
| `--bila` | `#FFFCF6` | karty, pole, účtenky (teplá bílá, nikdy `#fff` na velké ploše) | – |
| `--linka` | `#DCCFB8` | okraje polí, přerušované čáry | – |
| `--ink` | `#1D2733` | text, cenovka, aktivní záložka | 13,0 : 1 |
| `--mute` | `#5A6470` | vedlejší text | 5,2 : 1 |
| `--rajce` | `#C2421F` | **jen** plné hlavní tlačítko, „+“ v liště, logo. Bílý text na něm 5,1 : 1 | 4,4 (jako text nepoužívat) |
| `--petrolej` | `#1C5A61` | šuplík, odkazy, fokus | 6,7 : 1 |
| `--salvej` | `#2F6E48` | záruka platí, hotovo, úspěch | 5,2 : 1 |
| `--horcice` / `--horcice-text` | `#E0A526` / `#8A5A00` | záruka končí, čeká se. Plocha hořčice, text vždy `--horcice-text` nebo `--ink` | text 5,1 : 1 |
| `--svestka` | `#6A4787` | kolečko přihlášeného správce (`.ja`), zaškrtávátka. Do v1.2 „rodina / sdílené“: sdílení je zrušené, všechno je společné | 6,3 : 1 |
| `--cihla` | `#9B2C20` | chyba, mazání | 6,5 : 1 |
| `--vybledle` | `#6B655B` | záruka skončila (vybledlé razítko, žádný poplach) | 4,6 : 1 na bílé |

Každá barva stavu má světlou variantu `-sv` pro pozadí zpráv a štítků.

**Kategorie** mají jemný tón pozadí dlaždice (`style="--kat:…"`). Do `app.py` patří jako slovník `CAT_COLOR`
vedle `CAT_ICON`:

| Kategorie | `--kat` | | Kategorie | `--kat` |
|---|---|---|---|---|
| Elektronika 💻 | `#DCE6EE` | | Hračky a děti 🧸 | `#FBE6C2` |
| Domácí spotřebiče 🧺 | `#DDEBE4` | | Zahrada 🌱 | `#E1EDCF` |
| Oblečení a obuv 👕 | `#F2DFE4` | | Auto-moto 🚗 | `#DFE2E8` |
| Nábytek a bydlení 🛋️ | `#EEE1CC` | | Knihy a média 📚 | `#E9E0F0` |
| Nářadí a dílna 🔧 | `#E6E1D6` | | Drogerie a kosmetika 🧴 | `#F5E0D6` |
| Sport a outdoor ⚽ | `#D9EDE6` | | Potraviny 🥫 | `#F3E9C4` |
| (jiná / nová) | `--papir-2` | | | |

## 4. Písmo

Self-hosted (OFL) v `docs/design/fonts/`, `@font-face` v `fonts.css` (latin + latin-ext = česká diakritika).
Google Fonts přímo z prohlížeče **ne** (Referer s doménou, viz rozcestník; a soukromí).

| Rodina | Použití | Poznámka |
|---|---|---|
| **Fraunces** (`--f-display`) | nadpisy, ceny, čísla v přehledu, cenovka | variabilní, `font-variation-settings:"SOFT" 100,"opsz" 72` = měkké, přátelské tvary |
| **Atkinson Hyperlegible Next** (`--f-text`) | veškerý text a ovládání | navržené pro slabozraké: rozliší Il1 / 0O. Klíčové pro méně zkušené uživatele |
| **JetBrains Mono** (`--f-mono`) | účtenky, čísla dokladů, razítka, log | „pokladní“ písmo |

Velikosti: `h1` clamp 30–44 px, `h2` 22–28 px, text 17 px, vedlejší 15 px, nejméně 13 px.
Výjimka: razítko na kartě a účtence může mít 11–12 px, pokud je stejná informace i v běžném textu ≥ 15 px na téže stránce.

## 5. Komponenty

Všechny jsou živě v `prototyp/styleguide.html`. Markup kopíruj z prototypu, třídy nevymýšlej nové, když existuje stávající.

### Rozvržení a navigace
- **`.horni`**: lepkavá horní lišta, logo (`logo.svg` + „Nákupy“ + „rodinný šuplík“), od 760 px záložky
  `Věci · Doklady · Správa` (aktivní = `aria-current`, tmavá pilulka) a **jen u přihlášeného správce** `.ja` (kolečko s iniciálou
  ve švestkové, vede na Účet správce). Bez přihlášení vpravo nic není.
- **`.spodni`**: jen mobil (< 760 px), pevná dole: `Věci · Doklady · [+ Nahrát] · Hledat · ⚙️ Správa`.
  Prostřední „+“ je velký rajčatový knoflík vystouplý nad lištu. `body` má kvůli ní `padding-bottom:88px`.
  „Hledat“ vede přímo na pole hledání a předá mu fokus.
- `main` max 1180 px. Sekce `.sekce` (mezera 36 px), hlavička sekce `.sekce-hlava` (nadpis vlevo, akce vpravo).
- Správa (`/admin`), Provoz (`/admin/provoz`) a Účet (`/ucet`) sdílejí `.sprava`: nejdřív
  `nav.sprava-menu` s `aria-label="Správa"`, pak `.sprava-obsah` s nadpisem a obsahem. Menu vede v tomto
  pořadí na Aktualizaci, Čtení dokladů, Kdo nahrává doklady, Kategorie, Provoz a Účet správce.
  Aktuální Provoz nebo Účet má `aria-current="page"` (bílá pilulka se stínem); na Správě se kotvy
  při rolování nezvýrazňují.
- Od 1024 px je menu vlevo ve sloupci 220 px, 40 px od obsahu, lepkavé s `top:84px`.
  Pod 1024 px jsou stejné pilulky pod nadpisem, zalamují se a nejsou lepkavé. Cíle mají
  alespoň 44 px a mezery 8 px.

### Šuplík `.supl` (nahrání)
Petrolejové čelo, mosazná úchytka (`::before`), nad ním tři papírky `.supl-papiry i`, které při hoveru,
fokusu nebo přetažení souboru (`.supl.nad`, přidá JS na `dragover`) povyskočí. Uvnitř: nadpis „Vhoď doklad do šuplíku“,
jedna věta co se stane, **„Kdo doklad nahrává?“** jako `.segment` s osobami (**před** tlačítky: výběr souboru doklad hned odešle;
povinné, zařízení si pamatuje poslední volbu v cookie `osoba`, jediná osoba je předvybraná, bez volby JS soubor neodešle a řekne proč) a **dvě** cesty:
`📄 Vybrat soubor` (hlavní) a `📷 Vyfotit účtenku` (`accept="image/*" capture="environment"` otevře na mobilu rovnou foťák).
Výběr i přetažení souboru odešle formulář hned (`UPLOAD_JS` v `app.py`, pod tlačítky se ukáže „Nahrávám …“), bez JS je tu `<noscript>` tlačítko.
File input je `.vh` (skrytý, ale fokusovatelný) uvnitř `label.btn`, tlačítko dostane fokus přes `:has`.

### Fronta a tiskárna `.tiskarna`
Řádek ve frontě: vlevo animovaná tiskárna (papír vyjíždí), vpravo název souboru + „Čtu doklad… obvykle 1–3 minuty,
stránka se sama obnoví.“ Chyba = `.tiskarna.chyba` (cihlové pozadí, papír stojí nakřivo), lidský důvod
a co dělat dál + „Přečíst znovu“ a „Otevřít doklad“. Kontejner `.fronta` má `aria-live="polite"`.
Přečtený doklad čekající na výběr = `.tiskarna.vyber` (hořčicové pozadí, papír vyjetý, bez animace). Počet věcí
doplň otázkou „Co z toho patří do šuplíku?“ a akcemi „Vybrat věci“ a „Zařadit všechny“. Výběr patří na stránku
dokladu, ne do fronty, která se při čtení jiného dokladu sama obnovuje.

### Přehled `.prehled`
Dvě velká čísla (počet věcí, celková hodnota) + žlutý proužek `a.pozor` „N záruk končí do 2 měsíců →“ (odkaz na
filtr). Proužek se ukazuje **jen když N > 0**. Celková hodnota je v celých korunách; pod 560 px je jedna dlaždice na řádek.

### Visačka `.visacka` (karta věci)
Dlaždice fotky `.visacka-foto` (pozadí `--kat`, foto `object-fit:contain` + `mix-blend-mode:multiply`, aby bílé pozadí
produktových fotek splynulo; bez fotky velká ikona kategorie), **cenovka** `.visacka-cena` (inkoustová, s dírkou,
pootočená o 4°, přesahuje pravý okraj), název (max 2 řádky), meta `obchod · datum · kdo nahrál`,
štítky (dnes jen v prototypu) a **osa záruky** dole. Celá karta je jeden odkaz. Hover: zvednutí + pootočení −0,5°.
Mřížka `.vitrina` (auto-fill, min 250 px), na mobilu jeden sloupec s fotkou 16:9.

### Záruka: osa `.zaruka` a razítko `.razitko`
Čtyři stavy, vždy barva + znak + slova:

| Stav | Třída | Kdy | Text (vzor) |
|---|---|---|---|
| platí | `.z-plati` ✓ šalvěj | zbývá ≥ 60 dní | „Záruka ještě 1 rok a 3 měsíce“ |
| končí | `.z-konci` ⏰ hořčice | 0–59 dní | „Záruka končí za 34 dní“ |
| skončila | `.z-po` – vybledlá | po konci | „Záruka skončila 8. 11. 2025“ |
| neznámá | `.z-nevim` ? šedá, čárkovaná osa | `warranty_end` je NULL | „Záruku jsem na dokladu nenašel“ |

Osa: `style="--zbyva:0.62"` = zbývající podíl (zbývá dní / celková délka záruky, oříznout 0–1).
Hranici 60 dní už používá `warranty_badge()` v `app.py`, drž ji.
**Razítko** na detailu věci přesahuje roh polaroidu; na účtence (`.r-ok` / `.r-ceka` / `.r-chyba`) ukazuje stav dokladu.

**Život věci:** poslední událost podle data a id nahrazuje razítko záruky: `V REKLAMACI` (`r-ceka`),
`ROZBITÉ` (`r-chyba`), `PRODÁNO` a `VYŘAZENO` (`z-po`, `--vybledle`). Vždy `.razitko`, `role="img"` a
`aria-label`. Na visačce malé razítko přes fotku doplňuje textový řádek se stavem a datem. `.vyrazena` má
fotku v odstínech šedi a nemá osu záruky. Po `vyrizeno` /
`opravene` se vrací záruka. Vyřazené jsou jen v poslední záložce „Vyřazené N“ (pokud N > 0).
Detail má osu `.udalosti` „Co se s věcí dělo“, datum, poznámku, osobu a formuláře v `<details>`.
Reklamační list je HTML s `print()`, tisk skryje lišty a jeho tlačítka; do prototypu se list nepřidává.

### Účtenka `.uctenka` (doklad)
Zoubkovaný spodní okraj je `mask: conic-gradient(...)`, stín proto nese obal `.uctenka-obal` (`filter: drop-shadow`).
Hlavička = obchod (Fraunces) + datum · číslo dokladu, řádky `.uctenka-radek` (název … tečky … cena), součet,
dole razítko stavu (`r-ok` Hotovo · `r-ceka` Čtu doklad / **Vyber věci** / **Už je v šuplíku** = duplicita · `r-chyba` Chyba čtení).
Přeškrtnutý název (`<s class="mute">`, bez odkazu na věc) znamená: na dokladu je, v šuplíku ne. Částka dokladu
se nemění. Seznam dokladů = mřížka `.uctenky`, na každé účtence jsou zařazené věci první.

### Detail věci `.detail`
Vlevo `.polaroid` (od 900 px lepkavý) s razítkem záruky, vpravo: štítky, `h1`, popis `.vyrazne`, odkaz na produkt,
**kontextová rada** (`.zprava.info`, když záruka končí: „reklamuj nejpozději …, doklad máš níž“), list faktů `.fakta`
(`<dl>`, popisek vlevo, hodnota tučně vpravo, cena velká, záruka hned za „Koupeno“), akce (hlavní = „Ukázat doklad“),
události a opravy v jedné skupině `<details>` pod „Co se s věcí stalo?“
a úplně dole oddělená `.nebezpecne-zona` se `Smazat věc` + vysvětlením, co se stane.
Vlastní fotka a „Zkusit fotku dohledat znovu“ jsou v `.detail-foto`: na mobilu až na konci stránky, na desktopu pod polaroidem.
File input má styl přes `::file-selector-button` (pilulka jako `.btn`).

### Formuláře
`.pole` = `label` nad polem (tučný), pole 48 px, nápověda `small` pod polem normální větou.
`legend` ve filtru logu vypadá jako `label`: váha 700, nulové odsazení, stejná levá hrana.
`.radek-pole` má viditelný `label for` a od 560 px šířky obsahu řádek
`popisek | pole | tlačítko` (`9em minmax(0,1fr) 11em`); pod touto hranicí jsou prvky pod sebou
a pole i tlačítko vyplní šířku. Zaškrtávátko `.zatrzitko`
(22 px, švestkové). Volba z pár možností = `.segment` (radio pilulky, při víc možnostech se zalomí), ne `select`. Hledání `.hledat` (kulaté pole s lupou z CSS). Dvousloupec `.mrizka-2` od 760 px.
`.vyber-veci` je karta se zaškrtávátky `.zatrzitko` (název a cena) a tichou akcí „Odškrtnout vše“. U čekajícího
dokladu je hned nahoře pod „Co z dokladu patří do šuplíku?“ s jedinou hlavní akcí „Zařadit vybrané“. U hotového
dokladu je pod „Vybrat věci“ vedle „Opravit doklad“ a potvrzuje se tlačítkem „Uložit výběr“.

### Zprávy `.zprava`
Úspěch (šalvěj ✓), `.info` (hořčice i), `.chyba` (cihla ✗). Vždy celá věta, co se stalo a co dál.

### Prázdný stav `.prazdno`
Ilustrace prázdného šuplíku (inline SVG ve styleguidu) + „Šuplík je zatím prázdný“ + jedno hlavní tlačítko.

### Přihlášení `.cedulka`
Jen pro správce (věci a doklady přihlášení nepotřebují). Jediný formulář na stránce v mosazném rámečku se šroubky,
tlačítko „Otevřít Správu“, pod ním odkaz „← Zpět na věci“. Bez spodní lišty.

### Správa a Provoz
- Pod společným menu mají karty, tabulka, dlaždice i log plnou šířku sloupce obsahu, bez vlastního `max-width`.
  Mezi bloky a řadami akcí je mezera 16 px, mezi sekcemi 36 px; sousední bloky nemají být blíž než 12 px.
  Ve všech `.karta` nemá první prvek horní a poslední prvek dolní vnější okraj.
- `.karta-dvoje` skládá obsah shora dolů (mezera 24 px), od 760 px šířky obsahu má dva stejně široké
  sloupce s mezerou 40 px a zarovnáním nahoru. Aktualizace má stav a akce, Čtení dokladů stav a formulář,
  Stav aplikace v Provozu fakta o aplikaci a o čtení, Účet údaje s odhlášením a změnu hesla.
- `.karta-osoba` má samostatnou zalamovanou `.osoba-hlava`: tučné jméno, štítky správce či skryté osoby,
  u správce e-mail a vpravo počty dokladů a věcí. Pod ní jsou `.radek-pole` pro jméno, e-mail a nové heslo
  (poslední dvě jen u správce); další akce jsou dole v `.akce` s tlačítky `.btn-mala`.
  Poslední karta sekce je „Přidat osobu“. Nová kategorie je poslední řádek `.tabulka` se stejnou `.radek-form`
  a velikostí tlačítka jako u přejmenování.
- V Provozu jsou pod stavem čtyři dlaždice s počty; náklady jsou ve `.fakta`. Filtr logu s tlačítky
  je v kartě a od 760 px šířky obsahu má tři sloupce. Tmavý `.log` s neproporcionálním písmem je
  16 px pod kartou, vysvětlení 12 px pod logem. Stav ukazuje znak, slovo i barvu (`.r-ok` / `.r-chyba`).

## 6. Pohyb

Krátký a fyzický: zvednutí karty (180 ms), stisk tlačítka „dolů“ o 3 px, povyskočení papírků v šuplíku (pružina),
tiskárna (2,4 s smyčka, jen když se opravdu čte). `prefers-reduced-motion` vše vypne. Nic nebliká, nic se netočí.

## 7. Hlas a texty (čeština, tykání)

- Tykáme, krátké věty, slovesa: „Vhoď“, „Vyfoť“, „Vyber, kdo nahrává“. Aplikace mluví v 1. osobě jako pomocník:
  „Čtu doklad“, „Záruku jsem nenašel“.
- **Slovník:** doklad (= faktura i účtenka) · věc · záruka · rodina (= všichni, všechno je společné) · šuplík (= celá evidence).
  Nikdy: upload, LLM, AI, položka faktury, invoice, pending, error, endpoint, krok, svazek, „Neplatný vstup“, sdílení s ID.
  Název Foundry patří jen do Správy; místo `$` piš „0,07 USD“. Technické podrobnosti patří do záznamu událostí.
- Čísla: `18 490 Kč` (nedělitelné mezery mezi tisíci a jednotkou), data `2. 1. 2027`, relativně „včera“, „dnes 17:42“.
- Doba záruky lidsky: < 60 dní „za N dní“, jinak „N měsíců“ / „1 rok a 3 měsíce“ / „2 roky“.
- Chyba = co se stalo + co udělat: „Doklad je rozmazaný nebo to není faktura. Zkus ho vyfotit znovu a ostřeji.“
- Mazání vždy říká důsledek: „Doklad zůstane, smaže se jen tahle věc.“

## 8. Přístupnost (minimum, neslevovat)

Kontrast textu ≥ 4,5 : 1 (tabulka §3), fokus = 3px petrolejový obrys všude, hlavní akce ≥ 48 px, stav nikdy jen barvou,
`lang="cs"`, `label` u každého pole, dekorace `aria-hidden`, razítko má `role="img"` + `aria-label`, fronta `aria-live`.
Pod 760 px mají hlavní ovládací prvky alespoň 44 px a odstup alespoň 8 px mimo společné přepínače a lišty.
Logo a účet mají větší dotykovou plochu bez zvětšení ikony. Odkazy v souvislém textu mají výjimku podle WCAG 2.5.8;
řádky účtenek s odkazy mají alespoň 32 px.

## 9. Co je v prototypu záměrně jinak než v dnešním `app.py`

| Dnes | Nově | Proč |
|---|---|---|
| menu „Faktury“ | **„Doklady“** (URL `/faktury` může zůstat) | účtenka není faktura, „doklad“ pokryje obojí |
| select „Moje i sdílené“ | segment `Vše · <osoby>` = kdo nahrál (v1.2; do té doby `Vše · Moje · 👪 Rodiny`) | méně kliků, vidět všechny volby |
| select kategorií | záložky `.zalozky` s počty | vidět, co v šuplíku je |
| záruka jako text | osa + 4 stavy + razítko | čitelné bez čtení |
| jen „Nahrát“ | + „Vyfotit účtenku“ (`capture`) | na mobilu to je hlavní cesta |
| žádný přehled | `.prehled` + upozornění na končící záruky | hlavní užitek evidence |
| 👪 emoji jako stav sdílení | `.stitek.rodina` (švestková); od v1.2 sdílení není, štítek se nepoužívá | jednotný význam barvy |

## 10. Jak je design zapojený v `app.py`

| Kde | Co |
|---|---|
| `GET /static/<soubor>` a `/static/fonts/<soubor>` | servíruje `nakupy.css`, `fonts.css`, `logo.svg`, `favicon.svg`, `fonts/*.woff2` přímo z `docs/design/` (regex `[\w-]+` = žádné `../`), cache 7 dní |
| `STATIC_V` | `?v=<mtime nakupy.css>` u odkazu na CSS. Počítá se **při startu**: po změně CSS `systemctl --user restart nakupy`, jinak prohlížeče drží staré CSS |
| `page(title, body, admin, refresh, active, bare)` | `.horni` + `.spodni` pro každého; `admin` = přihlášený správce (`.ja`), `bare` = jen přihlášení; `active` ∈ `veci, doklady, sprava` |
| `warranty()` / `warranty_bar()` / `warranty_stamp()` | 4 stavy záruky, lidský text (`pl()`, `span_text()` = české tvary), `--zbyva` |
| `index()` | `.prehled` → `.supl` (+ `person_seg()` = kdo nahrává) → `queue()` (`.tiskarna`) → filtr (`.hledat`, `.segment` kdo nahrál `?kdo=<id>`, jen když věci má víc osob), `.zalozky` s počty, `.vitrina` / `.prazdno`; filtr `?z=konci` = záruka do 60 dní |
| `item_page()`, `receipt()`, `invoices_page()`, `invoice_page()` | detail věci, účtenka (sdílená funkce pro seznam i detail dokladu) |
| `account_page()` (je tu i Odhlásit), `admin_page()`, `ops_page()`, `login_page()` | `.karta`, `.tabulka`, `.log`, `.cedulka` |
| `CAT_COLOR`, `kat()` | tóny kategorií (§3); přejmenovaná/nová kategorie = `--papir-2` |
| `Dockerfile` | kopíruje jen CSS, fonty a loga z `docs/design/` (bez prototypu a snímků) |

**Ověření po každé změně UI:**

```
python3 app.py --selftest                     # vč. textů záruky a českých tvarů
python3 test/shots.py <soubor s heslem> <e-mail správce> [http://localhost:8098] [složka]
```

`test/shots.py` projde veřejné stránky bez přihlášení, pak se přihlásí a projde Správu, vše v 1440 i 375 px, uloží snímky a skončí chybou při chybě v konzoli, HTTP ≥ 400
nebo vodorovném přetečení. Snímky porovnej s `docs/design/screens/`. Stavy, které v datech nejsou (končící záruka,
chyba, čtení), ověř na **kopii** dat (`NAKUPY_DATA=<kopie> NAKUPY_PORT=8198 FOUNDRY_ENV_FILE=/dev/null`, bez
`AZURE_FOUNDRY_*` = žádné placené volání), nikdy úpravou ostré databáze.
Pozn.: bez barevného emoji fontu mohou být emoji na snímcích jako čtverečky.

Prototyp a jeho snímky: `python3 docs/design/shots.py`.

## 11. Změny designu

Měň design jen tady: uprav `nakupy.css`, prototyp a tento dokument **ve stejném commitu**, obnov snímky
a zapiš řádek níž. Nové barvy jen se zdůvodněním role a změřeným kontrastem.

Při změně životního cyklu věci `vec.html`, `index.html`, `styleguide.html` a snímky
přegenerované pomocí `docs/design/shots.py` patří do stejného
commitu jako kód a CSS. Reklamační list do prototypu nepatří.

| Datum | Změna |
|---|---|
| 2026-11-29 | Život věci: stavová razítka bez nových barev, šedé vyřazené karty, záložka Vyřazené, časová osa a formuláře bez JS, tisk reklamačního listu. UI a tisk ověřeny na kopii dat v 375 i 1440 px bez regrese rozložení; 10 snímků prototypu obnoveno (6 změněno). Pixelový baseline nebyl dostupný. Nasazeno 2026-11-29. |
| 2026-11-29 | v1: koncept „Rodinný šuplík“, tokeny, 5 obrazovek, styleguide |
| 2026-11-29 | v1.1: nasazeno do `app.py`. Zaškrtávátko „rodina“ před tlačítky šuplíku, `.detail-foto`, styl file inputu, `.segment a` (odkazy), barvy řádků `.log`, opravy přetečení na 375 px (`min-width:0`, razítko u polaroidu) |
| 2026-11-29 | razítko „Už je v šuplíku“ (hořčicové `r-ceka`) pro duplicitní doklad, bez nové barvy |
| 2026-11-29 | v1.2 bez přihlášení: v šuplíku „Kdo doklad nahrává?“ (`.segment`) místo „Ukázat věci i rodině“, filtr kdo nahrál, jméno v metě karty i na účtence, štítek „Rodina“ pryč, `.ja` jen u správce, ve spodní liště Správa místo Účtu, přihlášení = jen Správa, osoby ve Správě jako karty. CSS: `.segment` se zalamuje (`flex-wrap`, rádius `--r-l`), `.supl .segment` na střed |
| 2026-12-01 | v1.4.2: nedělitelné údaje, čitelná razítka i běžný text, kotvy pod lištou, prostor pro dotyk a přehlednější Správa a chybové stránky. |
| 2026-12-01 | v1.4.3: boční menu Správy na desktopu, zalamované menu na mobilu, karty na plnou šířku sloupce a jednotné zarovnání polí a tlačítek. |
| 2026-12-22 | v1.6.0: výběr věcí z dokladu — hořčicová karta ve frontě, formulář v dokladu, razítko „Vyber věci“ a přeškrtnuté nezařazené věci na účtence. |

## 12. Kontrolní seznam před odevzdáním UI

- [ ] Částky, data a počty s jednotkami se nelámou (`money()`, `cz_date()`, `pl()`); atributy formulářů a `datetime` zůstávají ISO.
- [ ] Nejdelší reálný obsah se vejde i na úzkém mobilu. Text razítka nepřesáhne vnitřní kroužek a je také v běžném textu.
- [ ] Kotvy končí alespoň 12 px pod horní lištou. Hledání předá fokus do pole.
- [ ] Pod 760 px ověř 44/48 px a odstupy, skutečný zásah loga i ikony účtu, 32 px pro odkazy na účtence.
- [ ] Použij `.fakta` a `.radek-form`; v HTML z `app.py` jsou v inline stylu povolené jen vlastní proměnné `--kat` a `--zbyva`. Každé mazání potvrď s popisem důsledku.
- [ ] Připrav fiktivní data přes `test/vzorek.py` a spusť `test/shots.py --sample` na izolovaném náhledu v 320, 375, 768, 1024, 1536 a 1920 px.
- [ ] Desktop: ověř i 1024 a 1536 px a celou stránku prohlédni. Správu (i rozbalenou), Provoz a Účet prohlédni celé i na 375 px.
- [ ] Bloky ≥ 12 px od sebe, pole v kartě se stejnými hranami, tlačítka v řadě stejně vysoká, žádný volný text přímo v gridu nebo flexu, tiché tlačítko na hraně obsahu.
- [ ] Automatické obnovení stránky čeká na odpověď serveru, nikdy pevný časovač naslepo.
- [ ] Obnov snímky prototypu přes `python3 docs/design/shots.py`; DESIGN, CSS, prototyp a snímky patří do stejného commitu.
