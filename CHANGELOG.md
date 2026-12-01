# Změny v Nákupích

## 1.4.0 – 2026-11-30

- Správce v Dockeru může zkontrolovat nové vydání na GitHubu, ověřený archiv použít k aktualizaci a vrátit předchozí kód bez obnovy databáze.
- Aktualizace i start z novějšího obrazu před přepnutím spustí selftest a případné migrace s ověřenou zálohou. Poslední výsledek zůstane ve Správě i po přepnutí.

## 1.3.0 – 2026-11-30

- Docker, založení správce při prvním spuštění a nastavení čtení dokladů ve Správě.
- Kontrola zdraví, provozní logy a hlášení chyb z prohlížeče.
- Číslo verze v Provozu, v `/health` a v logu. Aditivní migrace SQLite s ověřenou zálohou.
- Nejvýš tři automatické pokusy o čtení dokladu a nastavitelný denní strop pro čtení a hledání fotek.
