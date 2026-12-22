# Změny v Nákupích

## Nevydáno

## 1.6.0 – 2026-12-22

- Z dokladu s více věcmi si po přečtení vybereš, které patří do šuplíku. Ostatní zůstanou jen na dokladu, přeškrtnuté. Doklad s jednou věcí se zařadí sám jako dosud.
- Drogerie a potraviny nejsou ve výběru předem zaškrtnuté.
- Výběr můžeš kdykoli změnit, i u dříve nahraných dokladů: otevři doklad a klikni na Vybrat věci.

## 1.5.0 – 2026-12-03

- Doklady může místo Azure AI Foundry číst OpenAI. Přepíná se ve Správě → Čtení dokladů, u OpenAI stačí klíč.
- Čte vždy jen jeden poskytovatel; klíč toho druhého zůstane uložený.
- Ve Správě přibyla stránka O aplikaci: verze, licence, odkaz na zdrojový kód a na web autora.

## 1.4.5 – 2026-12-01

- Ve Správě se volí jen jeden model, který čte doklady i hledá fotky. Nabízí se jen schválený model, který je ve službě Azure AI Foundry opravdu nasazený.
- Jiný než schválený model aplikace nepoužije ani při nastavení v instalaci.
- U proformy, zálohové faktury nebo potvrzení objednávky aplikace vysvětlí, proč doklad nepřečetla.
- Proměnná `NAKUPY_MODEL_IMG` se už nepoužívá; fotky hledá model z `NAKUPY_MODEL`.
- Dokumentace přechodu do provozu: přenos a kontrola dat, síťové nastavení, hlídání, záloha a návrat.

## 1.4.4 – 2026-12-01

- Doklady se čtou rychleji a fotky věcí se dohledají spolehlivěji.
- Správce může ve Správě nastavit, kolik smí čtení dokladů denně stát.
- Odhad nákladů ve Správě teď lépe odpovídá skutečnému vyúčtování.

## 1.4.3 – 2026-12-01

- Ve Správě se snáz dostaneš k tomu, co hledáš. Na počítači zůstává menu po ruce i při posouvání stránky a karty využívají celý volný prostor.
- U osoby ve Správě můžeš změnit e-mail, kterým se správce přihlašuje. Po uložení zůstaneš u místa, kde jsi změnu udělal.
- V Provozu snadněji najdeš stav čtení dokladů i záznam událostí. Na dokladu je „Přečíst znovu“ hned vedle ostatních akcí.
- Kdyby se při této aktualizaci ještě naposledy ukázala chybová stránka, počkej pár sekund a obnov ji. Od příští aktualizace se stránka obnoví sama, jakmile nová verze naběhne.

## 1.4.2 – 2026-12-01

- Na mobilu se částky a data už nelámou, texty v razítkách se vejdou do kroužku a na ovládání se lépe klepá.
- Konec záruky najdeš přímo v údajích o věci. Na kartě hned poznáš, jestli je věc v reklamaci, rozbitá, prodaná nebo vyřazená.
- Když se nepodaří nahrát nebo přečíst doklad, Nákupy srozumitelně poradí, co zkusit dál. Ve Správě je přehlednější stav aplikace i aktualizací.

## 1.4.1 – 2026-12-01

- `--admin EMAIL` obnoví heslo existujícího aktivního správce, odhlásí všechny jeho relace a zapíše výsledek do logu bez hesla.
- `--admin` už nebere jméno ani nezakládá správce. Proměnná `NAKUPY_ADMIN_PASSWORD` je zrušená; nové heslo zadáš dvakrát do skryté výzvy.
- Přihlášení nevytvoří relaci, pokud se mezitím změnilo ověřované heslo nebo účet už není aktivním správcem.

## 1.4.0 – 2026-11-30

- Správce v Dockeru může zkontrolovat nové vydání na GitHubu, ověřený archiv použít k aktualizaci a vrátit předchozí kód bez obnovy databáze.
- Aktualizace i start z novějšího obrazu před přepnutím spustí selftest a případné migrace s ověřenou zálohou. Poslední výsledek zůstane ve Správě i po přepnutí.

## 1.3.0 – 2026-11-30

- Docker, založení správce při prvním spuštění a nastavení čtení dokladů ve Správě.
- Kontrola zdraví, provozní logy a hlášení chyb z prohlížeče.
- Číslo verze v Provozu, v `/health` a v logu. Aditivní migrace SQLite s ověřenou zálohou.
- Nejvýš tři automatické pokusy o čtení dokladu a nastavitelný denní strop pro čtení a hledání fotek.
