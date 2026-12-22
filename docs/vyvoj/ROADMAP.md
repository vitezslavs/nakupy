# Nákupy · plán vývoje

Měřítko pro nové funkce: pomohou rodině najít věc, její doklad a záruku rychleji nebo spolehlivěji?

## Hotovo

- Společný inventář pro LAN/VPN bez přihlášení; mazání a správa jen pro přihlášeného správce.
- Čtení faktur a účtenek přes Azure AI Foundry nebo OpenAI, uchování originálu, rozpoznání duplicit a dohledání fotek.
- Hledání, kategorie, filtr podle nahrávajícího a přehled záruk končících do 60 dní.
- Historie věcí, vyřazený inventář a tisk reklamačního listu.
- Spuštění v Dockeru, založení správce a nastavení Azure AI Foundry nebo OpenAI v prohlížeči, kontrola zdraví a provozní logy.
- ✅ Nasazeno ve verzi 1.3.0: číslované verze, migrace s ověřenou zálohou a denní strop čtení.
- Verze 1.4.0: aktualizace na vyžádání ve Správě v Dockeru s návratem k předchozímu kódu, ověřená v provozu (1.4.1–1.4.4).
- Verze 1.4.1: [obnova hesla správce z terminálu](../provoz/PROVOZ.md#obnova-hesla-správce) včetně odhlášení jeho relací.
- F6: [návod k přechodu do provozu](../provoz/PROVOZ.md#přechod-do-provozu) včetně přenosu dat, hlídání a návratu.
- Verze 1.4.4: rychlejší čtení dokladů modelem GPT-6.2 Sol, spolehlivější dohledání fotek, přesnější odhad ceny a denní strop nastavitelný ve Správě.
- Verze 1.4.5: jeden schválený model pro čtení i fotky, nabídka podle nasazení ve Foundry.
- Verze 1.5.0: čtení dokladů i přes OpenAI (přepínač ve Správě) a stránka O aplikaci.
- Verze 1.6.0: výběr věcí z dokladu, do šuplíku jde jen to, co chceš evidovat.

## Co přijde

- Připomínání končících záruk i bez otevření aplikace.
- Ruční přidání věci bez dokladu (např. dar nebo starší nákup); doklad půjde připojit později.
- Pohodlnější příjem dokladů: přeposlání faktury e-mailem, více fotek jako jeden doklad a podpora HEIC. Dnes lze pro vícestránkový doklad použít PDF.
- Export soupisu věcí a dokladů například pro pojišťovnu.

## Vědomě ne

- Veřejná služba na internetu, oddělené soukromé inventáře ani přihlášení přes externí poskytovatele.
- Samostatná mobilní aplikace; stačí web přizpůsobený telefonu.
- Rozpočty, grafy výdajů, bankovní napojení, sledování slev a cen nebo automatické mazání dokladů.
