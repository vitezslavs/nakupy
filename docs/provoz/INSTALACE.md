# Instalace Nákupů

Postup pro Docker na Linuxu, od stažení po první přečtený doklad. Běžný provoz (zálohy, aktualizace, reverzní proxy, řešení potíží) popisuje [Provoz](PROVOZ.md).

## Rychlý start v Dockeru

Potřebuješ Docker a Docker Compose v2 (alespoň 2.24 kvůli volitelnému `.env`). Na Linuxu spusť:

```sh
git clone https://github.com/vitezslavs/nakupy.git
cd nakupy
sudo install -d -m 0700 -o 1000 ./data
docker compose up -d --build
```

Kontejner zapisuje do `./data` jako uživatel s UID 1000. Pro první spuštění nepotřebuješ `.env` ani klíč k žádnému poskytovateli. Compose ve výchozím stavu zveřejní port `8098` na všech rozhraních hostitele; **ještě před spuštěním** omez přístup firewallem na důvěryhodnou LAN/VPN. Pokud je port obsazený, nastav `NAKUPY_HOST_PORT` v `.env` a použij nový port i v prohlížeči.

Pro běžný provoz doporučujeme publikovat port jen na LAN IP hostitele podle návodu [Přechod do provozu](PROVOZ.md#přechod-do-provozu).

1. Na hostiteli otevři [http://localhost:8098](http://localhost:8098). Na stránce **První spuštění** založ správce (jméno, e-mail a heslo). První účet může vytvořit kdokoli, kdo má k nové instalaci síťový přístup.
2. Otevři **Správa → Čtení dokladů** a vyber, kdo bude doklady číst. Pro **Azure AI Foundry** potřebuješ HTTPS adresu služby, klíč a nasazený schválený model. Pro **OpenAI** stačí klíč k účtu, který schválený model nabízí; adresa je pevná. Jeden model (`gpt-6.2-sol`) čte doklady i hledá fotky.
3. Vyplň údaje vybraného poskytovatele, zvol model a klikni na **Ověřit a uložit**. Ověření modelu provede krátké **placené volání**. Pro vyzkoušení instalace bez klíče a nákladů nech formulář prázdný a nic nenahrávej. Při čtení se doklady odesílají jen zvolenému poskytovateli.
4. V přehledu **Věci** vyber, kdo doklad nahrává, a vlož fakturu nebo fotku účtenky. Zpracování běží na pozadí.

Od verze 1.4.0 může správce v Dockeru použít **Správa → Aktualizace** a případně vrátit předchozí kód. Přechod z 1.3.0 a změny samotného obrazu vyžadují [nové sestavení](PROVOZ.md#aktualizace).

## Kdo má k čemu přístup

**Pouze pro důvěryhodnou LAN nebo VPN. Nevystavuj aplikaci veřejnému internetu.** Doklady i věci jsou společné: kdokoli s přístupem k webu je může bez přihlášení prohlížet, přidávat a upravovat. Mazání a Správa (osoby, kategorie, nastavení a logy) vyžadují přihlášení správce e-mailem a heslem. Volba osoby u dokladu není přihlášení ani omezení přístupu.

Aktualizace ukládá spustitelný kód na zapisovatelný svazek; kdo může na svazek zapisovat, může změnit i to, co aplikace spustí.
