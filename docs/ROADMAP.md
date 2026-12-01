# Nákupy · plán vývoje

Měřítko pro nové funkce: pomohou rodině najít věc, její doklad a záruku rychleji nebo spolehlivěji?

## Hotovo

- Společný inventář pro LAN/VPN bez přihlášení; mazání a správa jen pro přihlášeného správce.
- Čtení faktur a účtenek přes Azure AI Foundry, uchování originálu, rozpoznání duplicit a dohledání fotek.
- Hledání, kategorie, filtr podle nahrávajícího a přehled záruk končících do 60 dní.
- Historie věcí, vyřazený inventář a tisk reklamačního listu.
- Spuštění v Dockeru, založení správce a nastavení Foundry v prohlížeči, kontrola zdraví a provozní logy.
- ✅ Nasazeno ve verzi 1.3.0: číslované verze, migrace s ověřenou zálohou a denní strop čtení.
- Verze 1.4.1: [obnova hesla správce z terminálu](PROVOZ.md#obnova-hesla-správce) včetně odhlášení jeho relací.
- F6: [návod k přechodu do provozu](PROVOZ.md#přechod-do-provozu) včetně přenosu dat, hlídání a návratu.
- Verze 1.4.4: rychlejší čtení dokladů modelem GPT-6.2 Sol, spolehlivější dohledání fotek, přesnější odhad ceny a denní strop nastavitelný ve Správě.

## Co přijde

- Verze 1.4.0: aktualizace na vyžádání ve Správě v Dockeru s návratem k předchozímu kódu; ověření před vydáním zbývá.
- Připomínání končících záruk i bez otevření aplikace.
- Ruční přidání věci bez dokladu (např. dar nebo starší nákup); doklad půjde připojit později.
- Pohodlnější příjem dokladů: přeposlání faktury e-mailem, více fotek jako jeden doklad a podpora HEIC. Dnes lze pro vícestránkový doklad použít PDF.
- Export soupisu věcí a dokladů například pro pojišťovnu.
- Jedno nastavení modelu pro čtení i fotky; rozdělit znovu, jen když měření ukáže levnější model se stejnou úspěšností fotek.

## Vědomě ne

- Veřejná služba na internetu, oddělené soukromé inventáře ani přihlášení přes externí poskytovatele.
- Samostatná mobilní aplikace; stačí web přizpůsobený telefonu.
- Rozpočty, grafy výdajů, bankovní napojení, sledování slev a cen nebo automatické mazání dokladů.
