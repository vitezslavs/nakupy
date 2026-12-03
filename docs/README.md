# Dokumentace Nákupů

| Složka | Pro koho | Co v ní je |
|---|---|---|
| [`provoz/`](provoz/) | kdo Nákupy instaluje a spravuje | [Instalace](provoz/INSTALACE.md) a [Provoz](provoz/PROVOZ.md): Docker, první spuštění, konfigurace, zálohy, aktualizace, řešení potíží |
| [`vyvoj/`](vyvoj/) | kdo mění kód | [Vývoj](vyvoj/VYVOJ.md) (architektura, testy, vydání verze) a [Plán vývoje](vyvoj/ROADMAP.md) |
| [`design/`](design/) | kdo mění vzhled | [Pravidla vzhledu](design/DESIGN.md), statický prototyp a jeho snímky. CSS, písma a ikony z této složky aplikace přímo servíruje, proto se nepřesouvají. |
| [`snimky/`](snimky/) | README | Snímky aplikace s vymyšlenými daty; obnoví je `python3 docs/snimky/snimky.py`. |

Změny po verzích jsou v [CHANGELOG](../CHANGELOG.md), licence v [LICENSE](../LICENSE).
