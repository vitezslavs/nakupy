"""Snímky reálné aplikace + kontrola: python3 test/shots.py <soubor s heslem> <e-mail správce> [base] [složka]
Před založením správce: python3 test/shots.py --first-run [base] [složka] (bez hesla, nic nemění).
Původní režim: 1440 a 375 px, snímky, konzole, HTTP a přetečení dokumentu.
Vzorek: přidej --sample [--first-base http://127.0.0.1:8199] [--update-offer].
Režim vzorku měří šest šířek a uloží findings.json; --update-offer vyžaduje místní falešné API.
Veřejné stránky (PAGES) jdou bez přihlášení, pak přihlášení správce a stránky Správy (ADMIN)."""
import argparse
from collections import Counter
from datetime import date, timedelta
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright
from playwright.sync_api import TimeoutError as PlaywrightTimeout

from vzorek import EMAIL, NAMES, ROOT

parser = argparse.ArgumentParser(description=__doc__)
mode = parser.add_mutually_exclusive_group()
mode.add_argument("--first-run", action="store_true")
mode.add_argument("--sample", action="store_true")
parser.add_argument("--first-base")
parser.add_argument("--update-offer", action="store_true")
parser.add_argument("args", nargs="*")
options = parser.parse_intermixed_args()
first = options.first_run
args = options.args if first else options.args[2:]
if (not first and len(options.args) < 2) or len(args) > 2:
    parser.error("Zadej soubor s heslem a e-mail, nebo použij --first-run.")
if (options.first_base or options.update_offer) and not options.sample:
    parser.error("--first-base a --update-offer patří k --sample.")
base = args[0].rstrip("/") if args else "http://localhost:8098"
out = Path(args[1]) if len(args) > 1 else Path("/tmp")
if options.sample:
    for origin in filter(None, (base, options.first_base)):
        url = urlsplit(origin)
        if (url.scheme != "http" or url.hostname != "127.0.0.1" or not url.port
                or url.path or url.query or url.fragment or url.username):
            parser.error("--sample vyžaduje izolovaný náhled na http://127.0.0.1:<port>.")
    if options.args[1] != EMAIL or Path(options.args[0]).resolve().is_relative_to(ROOT):
        parser.error("--sample vyžaduje účet vzorku a soubor s fiktivním heslem mimo repo.")
    if out.resolve().is_relative_to(ROOT / "data"):
        parser.error("Snímky nepatří do živých dat.")
if not first:
    with open(options.args[0], encoding="utf-8") as file:
        pw = file.readline().strip()
    email = options.args[1]
PAGES = os.environ.get("PAGES", "index=/ konci=/?z=konci vec=/vec/3 doklady=/faktury faktura=/faktura/1 vec-udalosti=/vec/3?otevrit=reklamace#udalost-reklamace vyrazene=/?stav=vyrazene reklamace=/vec/3/reklamace").split()
ADMIN = os.environ.get("ADMIN", "ucet=/ucet admin=/admin provoz=/admin/provoz o-aplikaci=/admin/o-aplikaci vec-spravce=/vec/3").split()

SAMPLE = """
index=/ konci=/?z=konci vyrazene=/?stav=vyrazene hledani=/?q=projektor nic=/?q=nenajdes
doklady=/faktury faktura=/faktura/1 faktura-dup=/faktura/2 faktura-eur=/faktura/3
faktura-chyba=/faktura/4 faktura-cte=/faktura/5 faktura-dlouhy-obchod=/faktura/6 faktura-vyber=/faktura/8
vec=/vec/1 vec-skoncila=/vec/2 vec-reklamace=/vec/3 reklamace=/vec/3/reklamace
vec-rozbita=/vec/4 vec-prodana=/vec/5 vec-vyrazena=/vec/6 vec-eur=/vec/7 vec-dlouhy-nazev=/vec/8
vec-opravena=/vec/9 vec-neznamy-konec=/vec/10 nenalezeno=/vec/9999
vec-udalosti=/vec/9?otevrit=reklamace#udalost-reklamace
""".split()

STABLE = """async () => {
    await document.fonts.ready;
    let last, stable = 0;
    for (let i = 0; i < 90; i++) {
        await new Promise(requestAnimationFrame);
        const key = [scrollX, scrollY, ...[...document.querySelectorAll(
            'main, .horni, .spodni, h1, .razitko, input, button, summary, img, :target'
        )].flatMap(e => {
            const r = e.getBoundingClientRect();
            return [r.x, r.y, r.width, r.height];
        })].join(',');
        stable = key === last ? stable + 1 : 0;
        if (stable === 3) return true;
        last = key;
    }
    return false;
}"""

MEASURE = r"""({admin, width}) => {
    const findings = [];
    const add = (type, detail, coverage) => findings.push({type, detail, ...(coverage ? {coverage} : {})});
    const all = [...document.querySelectorAll('body *:not(svg, svg *)')].filter(e =>
        !e.closest('.vh, details:not([open]) > :not(summary)') &&
        e.checkVisibility({visibilityProperty: true, opacityProperty: true, contentVisibilityAuto: true}) &&
        e.getBoundingClientRect().width > 0 && e.getBoundingClientRect().height > 0);
    const bounds = new Map(all.map(e => [e, e.getBoundingClientRect()]));
    const viewport = document.documentElement.clientWidth;
    const label = e => `${e.tagName.toLowerCase()}${e.id ? '#' + e.id : ''}${[...e.classList].map(c => '.' + c).join('')}` +
        ` "${(e.innerText || e.getAttribute('aria-label') || '').trim().replace(/\s+/g,' ').slice(0, 64)}"`;
    const overlap = (a, b) => [Math.min(a.right, b.right) - Math.max(a.left, b.left),
                              Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top)];
    const chrome = e => e.closest('.horni, .spodni');
    const range = document.createRange();
    const ctx = document.createElement('canvas').getContext('2d');
    const textRects = (node, start = 0, end = node.length) => {
        range.setStart(node, start); range.setEnd(node, end);
        return [...range.getClientRects()].filter(r => r.width > .5 && r.height > .5);
    };
    const textNodes = e => [...e.childNodes].filter(n => n.nodeType === Node.TEXT_NODE && n.data.trim());
    const insetY = (r, inset) => ({left: r.left, right: r.right, top: r.top + inset, bottom: r.bottom - inset});
    const lineBox = (r, cs) => insetY(r, Math.max(0, (r.height - parseFloat(cs.lineHeight)) / 2));
    const unrotated = (e, measure) => {
        const transforms = [];
        for (let a = e; a && a !== document.body; a = a.parentElement) {
            if (getComputedStyle(a).transform === 'none' && getComputedStyle(a).rotate === 'none') continue;
            transforms.push([a, a.getAttribute('style')]);
            a.style.setProperty('transform', 'none', 'important');
            a.style.setProperty('rotate', 'none', 'important');
        }
        try {
            return measure();
        } finally {
            for (const [a, s] of transforms) s === null ? a.removeAttribute('style') : a.setAttribute('style', s);
        }
    };

    // Measure rendered text fragments, not the footprint of their layout containers.
    const text = [];
    const space = '[ \\u00a0\\u202f]';
    const number = `\\d+(?:${space}\\d{3})*(?:[,.]\\d+)?`;
    const units = 'Kč|EUR|USD|%|GB|MB|px|ks|věcí|věci|věc|dokladu|dokladů|doklady|doklad|dnů|dní|dny|den|měsíců|měsíce|měsíc|let|roky|rok|minuty|minut|minuta';
    const tokens = new RegExp(`(?<![\\p{L}\\d])(?:\\d{1,2}\\.${space}*\\d{1,2}\\.${space}*\\d{4}|(?:\\d+–\\u2060?)?${number}${space}+(?:${units}))(?![\\p{L}\\d])`, 'giu');
    for (const e of all) for (const n of textNodes(e)) {
        const clip = e.closest('.uctenka-radek > span:first-child, .visacka h3, .zalozky, .log, .o-aplikaci pre');
        for (const r of textRects(n)) {
            const c = clip && getComputedStyle(clip).overflowX !== 'visible' && bounds.get(clip);
            // Ellipsized names, two-line titles and tab/log/license scrollers only paint inside their clip.
            const visible = c ? {left: Math.max(c.left, r.left), right: Math.min(c.right, r.right),
                                 top: Math.max(c.top, r.top), bottom: Math.min(c.bottom, r.bottom)} : r;
            if (visible.right > visible.left && visible.bottom > visible.top) text.push({e, n, r: visible});
            const own = bounds.get(e);
            if (!c && !e.closest('.razitko') && getComputedStyle(e).overflowX === 'visible' &&
                (r.left < own.left - 2 || r.right > own.right + 2))
                add('text-bounds', `${n.data.trim().slice(0, 64)} — ${label(e)}`);
        }
        for (const m of n.data.matchAll(tokens)) {
            const rows = new Set(textRects(n, m.index, m.index + m[0].length).map(r => Math.round(r.top)));
            if (rows.size !== 1)
                add('text-rows', `${JSON.stringify(m[0])}: ${rows.size} řádků — ${label(e)}`,
                    e.closest('.prehled') ? 'G2' : admin && e.closest('table') ? 'G8' : undefined);
        }
    }
    text.sort((a, b) => a.r.top - b.r.top);
    const iconInk = ({e, n, r}) => {
        const cs = getComputedStyle(e);
        ctx.font = `${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;
        const m = ctx.measureText(n.data);
        const baseline = r.top + (r.bottom - r.top + m.fontBoundingBoxAscent - m.fontBoundingBoxDescent) / 2;
        return {left: r.left, right: r.right, top: baseline - m.actualBoundingBoxAscent, bottom: baseline + m.actualBoundingBoxDescent};
    };
    const collisions = new Set();
    for (let i = 0; i < text.length; i++) for (let j = i + 1; j < text.length && text[j].r.top < text[i].r.bottom; j++) {
        const a = text[i], b = text[j];
        // Don't confuse fixed/sticky navigation passing over scrollable content with an in-flow collision.
        const stamp = a.e.closest('.razitko');
        if (a.n === b.n || chrome(a.e) !== chrome(b.e) || (stamp && stamp === b.e.closest('.razitko'))) continue;
        let ar = a.r, br = b.r;
        const heading = a.e.closest('.sekce-hlava h2');
        if (heading && heading === b.e.closest('.sekce-hlava h2')) {
            // Adjacent lines in this heading can have overlapping font extents but disjoint line boxes.
            ar = lineBox(ar, getComputedStyle(a.e));
            br = lineBox(br, getComputedStyle(b.e));
        }
        if (a.e.matches('.visacka .ikona') && b.e.matches('.visacka-cena')) ar = iconInk(a);
        if (b.e.matches('.visacka .ikona') && a.e.matches('.visacka-cena')) br = iconInk(b);
        if (overlap(ar, br).every(v => v > 2)) {
            const detail = `${label(a.e)} × ${label(b.e)}`;
            if (!collisions.has(detail)) add('text-overlap', detail);
            collisions.add(detail);
        }
    }

    for (const [e, r] of bounds) {
        // These decorations may cross their immediate parent, but not the viewport.
        const projecting = e.matches('.visacka-cena, .polaroid > .razitko, .zalozky');
        const tab = e.closest('.zalozky');
        const scrolledTab = tab && tab !== e && /^(auto|scroll)$/.test(getComputedStyle(tab).overflowX);
        if (!scrolledTab && (r.left < -1 || r.right > viewport + 1))
            add('viewport-bounds', `${r.left.toFixed(1)}–${r.right.toFixed(1)} / ${viewport} — ${label(e)}`);
        const p = e.parentElement, parent = bounds.get(p);
        if (parent && !(scrolledTab && p === tab)) {
            const cs = getComputedStyle(p), own = getComputedStyle(e), position = own.position;
            const sideways = !projecting && cs.overflowX === 'visible' &&
                (r.left < parent.left - 1 || r.right > parent.right + 1);
            // The raised upload icon and layered papers belong to their controls but project upward.
            const raised = e.matches('.spodni .plus > span, .supl-papiry, .supl-papiry > i');
            const outsideY = (box, container) => box.top < container.top - 2 || box.bottom > container.bottom + 2;
            let vertical = !projecting && !raised && position !== 'fixed' && position !== 'sticky' &&
                cs.overflowY === 'visible' && outsideY(r, parent);
            // Fraunces' inline font bounds are taller than the CSS line box in these two labels.
            if (vertical && e.matches('.logo b, .fakta .velka') && own.display === 'inline' &&
                position === 'static' && own.transform === 'none' && own.rotate === 'none')
                vertical = [...e.getClientRects()].some(box => outsideY(lineBox(box, own), parent));
            // The polaroid's intended tilt projects its corners, not its in-flow box.
            if (vertical && e.matches('.polaroid'))
                vertical = unrotated(e, () => outsideY(e.getBoundingClientRect(), p.getBoundingClientRect()));
            if (cs.display !== 'inline' && (sideways || vertical))
                add('parent-bounds', `${label(e)} mimo ${label(p)} (${sideways ? 'X' : 'Y'})`,
                    admin && e.closest('table') ? 'G8' : undefined);
        }
        // A category table must fit even when its wrapper currently hides the overflow by scrolling.
        if (admin && e.matches('div:has(> .tabulka)') && e.scrollWidth > e.clientWidth + 2)
            add('content-overflow', `${e.scrollWidth} > ${e.clientWidth} — ${label(e)}`, 'G8');
    }

    for (const e of all.filter(e => e.matches('.razitko'))) {
        const caption = e.parentElement.querySelector(':scope > figcaption');
        if (caption && bounds.has(caption)) {
            const r = bounds.get(e);
            for (const n of textNodes(caption)) for (const t of textRects(n)) {
                // Test intersection with the disk, not the empty corners of its bounding box.
                const cx = (r.left + r.right) / 2, cy = (r.top + r.bottom) / 2;
                const dx = Math.max(t.left - cx, cx - t.right, 0), dy = Math.max(t.top - cy, cy - t.bottom, 0);
                if (Math.hypot(dx, dy) < Math.min(e.offsetWidth, e.offsetHeight) / 2 - 1)
                    add('caption-covered', `${label(e)} × ${label(caption)}`, 'G3');
            }
            const below = e.closest('.detail')?.querySelector('.detail-obsah .stitky');
            if (below && bounds.has(below)) {
                const next = bounds.get(below), figure = bounds.get(e.parentElement);
                if (next.top >= figure.top + figure.height / 2 && next.top - r.bottom < 15.5)
                    add('caption-clearance', `${(next.top - r.bottom).toFixed(1)} < 16 px pod razítkem`, 'G3');
            }
        }
        // Undo rotation synchronously, including the rotated carrier. Restore exact styles before screenshots.
        unrotated(e, () => {
            const r = e.getBoundingClientRect(), cs = getComputedStyle(e);
            const ring = Math.max(0, ...cs.boxShadow.split(/,(?![^()]*\))/).filter(s => s.includes('inset'))
                .map(s => [...s.matchAll(/(-?[\d.]+)px/g)].map(m => Number(m[1]))[3] || 0));
            const radius = Math.min(r.width, r.height) / 2 - parseFloat(cs.borderLeftWidth) - ring;
            const cx = (r.left + r.right) / 2, cy = (r.top + r.bottom) / 2;
            const fragments = [e, ...e.querySelectorAll('*')].filter(a => bounds.has(a))
                .flatMap(a => textNodes(a).flatMap(n => textRects(n)));
            if (fragments.some((a, i) => fragments.slice(i + 1).some(b => overlap(a, b).every(v => v > 3))))
                add('text-overlap', `Text se překrývá uvnitř ${label(e)}`);
            const extent = Math.max(...fragments.flatMap(t => [t.left, t.right].flatMap(x =>
                [t.top, t.bottom].map(y => Math.hypot(x - cx, y - cy)))));
            if (!fragments.length || !Number.isFinite(radius))
                add('missing-measurement', `Vnitřek razítka — ${label(e)}`, 'G1');
            else if (extent > radius + 1)
                add('stamp-ring', `text ${extent.toFixed(1)} px od středu, vnitřní poloměr ${radius.toFixed(1)} px — ${label(e)}`, 'G1');
        });
    }

    if (width < 760) {
        for (const e of all.filter(e => e.matches('main form[action^="/admin/uzivatel/"] input[name="name"]'))) {
            const cs = getComputedStyle(e);
            ctx.font = `${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;
            const need = ctx.measureText(e.value).width;
            const usable = e.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
            if (need > usable + 1) add('field-width', `${need.toFixed(1)} > ${usable.toFixed(1)} px — ${e.value}`, 'G8');
        }
        const primary = '.btn, summary, select, textarea, .segment label, .segment a, .zalozky a, .spodni a, a.ja, a.logo, .zatrzitko,' +
            'input:not([type=hidden]):not([type=radio]):not(.zatrzitko input)';
        const controls = all.filter(e => e.matches(`${primary}, .uctenka-radek a, p a, li a, dd a`))
            .map(e => ({e, r: bounds.get(e), min: e.matches(primary) ? 44 : e.closest('.uctenka-radek') ? 32 : 24}));
        for (const target of controls) {
            const {e, r, min} = target;
            if (e.matches('a.ja, a.logo')) {
                // A pseudo-element may expand a compact icon. Require a real clickable 44 px strip
                // and use its actual extent for spacing from neighbors.
                const center = (r.top + r.bottom) / 2, x = (r.left + r.right) / 2;
                let top = Math.min(r.top, center - 22), bottom = Math.max(r.bottom, center + 22);
                if (top < 0 && bottom - top <= 44) { bottom -= top; top = 0; }
                if ([top + .5, (top + bottom) / 2, bottom - .5].every(y => e.contains(document.elementFromPoint(x, y))))
                    target.r = {...r.toJSON(), top, bottom};
                else
                    add('touch-hit', `Skutečná dotyková plocha nedosahuje 44 px — ${label(e)}`);
            } else if (min !== 24 && r.height < min - .5) {
                add('touch-height', `${r.height.toFixed(1)} < ${min} px — ${label(e)}`, min === 32 ? 'G9' : undefined);
            }
        }
        for (let i = 0; i < controls.length; i++) for (let j = i + 1; j < controls.length; j++) {
            const a = controls[i], b = controls[j];
            const group = a.e.closest('.segment, .zalozky, .spodni');
            if (a.e.contains(b.e) || b.e.contains(a.e) || chrome(a.e) !== chrome(b.e) ||
                (group && group === b.e.closest('.segment, .zalozky, .spodni'))) continue;
            const [dx, dy] = overlap(a.r, b.r);
            const distance = Math.hypot(Math.min(dx, 0), Math.min(dy, 0));
            if (a.min === 24 || b.min === 24) {
                // WCAG 2.5.8: a 24 px circle centered on an undersized inline target
                // must not intersect another target or the circle of another undersized target.
                const small = t => t.min === 24 && Math.min(t.r.width, t.r.height) < 24;
                for (const [t, o] of [[a, b], [b, a]]) {
                    if (!small(t)) continue;
                    const x = (t.r.left + t.r.right) / 2, y = (t.r.top + t.r.bottom) / 2;
                    const gap = small(o) ? Math.hypot(x - (o.r.left + o.r.right) / 2, y - (o.r.top + o.r.bottom) / 2)
                        : Math.hypot(Math.max(o.r.left - x, x - o.r.right, 0), Math.max(o.r.top - y, y - o.r.bottom, 0));
                    if (gap < (small(o) ? 24 : 12) - .5) {
                        add('inline-target-spacing', `${label(t.e)} × ${label(o.e)}`);
                        break;
                    }
                }
            } else if (distance < 7.5) {
                add('touch-spacing', `${distance.toFixed(1)} < 8 px — ${label(a.e)} × ${label(b.e)}`,
                    a.min === 32 || b.min === 32 ? 'G9' : undefined);
            }
        }
    }

    // Provoz intentionally shows technical detail in code/pre and literal log rows.
    const words = admin ? /\b(?:LLM|Neplatný vstup|svazku)\b|\$\d/gi
        : /\b(?:LLM|Foundry|endpoint|Neplatný vstup|upload|pending|error)\b/gi;
    const rendered = text.filter(({e}) => !(admin && location.pathname === '/admin/provoz' &&
        e.closest('main code, main pre, .log > div'))).map(({n}) => n.data);
    for (const word of new Set(rendered.join(' ').match(words) || []))
        add('forbidden-word', word, !admin && /LLM|Foundry/i.test(word) ? 'T1' :
            /Neplatný vstup/i.test(word) ? 'T11' : undefined);
    return findings;
}"""

LAYOUT = r"""({width, menuPaths}) => {
    const findings = [];
    const add = (type, detail) => findings.push({type, detail});
    const main = document.querySelector('main');
    const rect = e => e.getBoundingClientRect();
    const css = e => getComputedStyle(e);
    const px = v => `${v.toFixed(1)} px`;
    const visible = e => !e.closest('.vh, details:not([open]) > :not(summary)') &&
        e.checkVisibility({visibilityProperty: true, opacityProperty: true}) &&
        rect(e).width > 0 && rect(e).height > 0;
    const select = (selector, root = main) => [...root.querySelectorAll(selector)].filter(visible);
    const text = e => (e.innerText || e.getAttribute('aria-label') || e.name || '').trim().replace(/\s+/g, ' ');
    const label = e => `${e.tagName.toLowerCase()}${e.id ? '#' + e.id : ''}${[...e.classList].map(c => '.' + c).join('')}` +
        ` "${text(e).slice(0, 64)}"`;
    const pair = (a, b) => `${label(a)} × ${label(b)}`;
    const rawText = e => [...e.childNodes].filter(n => n.nodeType === Node.TEXT_NODE && n.data.trim());
    const range = document.createRange();
    const ownInk = e => rawText(e).flatMap(n => {
        range.setStart(n, n.data.search(/\S/));
        range.setEnd(n, n.data.trimEnd().length);
        return [...range.getClientRects()].filter(r => r.width > .5);
    });
    const ink = e => [e, ...select('*', e)].flatMap(ownInk);
    const inkLeft = boxes => Math.min(...boxes.map(r => r.left));
    const content = e => {
        const r = rect(e), s = css(e);
        return {left: r.left + parseFloat(s.borderLeftWidth) + parseFloat(s.paddingLeft),
                width: e.clientWidth - parseFloat(s.paddingLeft) - parseFloat(s.paddingRight)};
    };
    const dx = (a, b) => Math.min(a.right, b.right) - Math.max(a.left, b.left);
    const dy = (a, b) => Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
    const pairs = (elements, check) => {
        const boxes = elements.map(e => [e, rect(e)]);
        for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length; j++) {
            const [a, ar] = boxes[i], [b, br] = boxes[j];
            if (!a.contains(b) && !b.contains(a)) check(a, b, ar, br);
        }
    };

    const block = '.karta, .fakta, .prehled > *, .tabulka, .log, .zprava, .tiskarna, .btn';
    pairs(select(block), (a, b, ar, br) => {
        const min = a.matches('.btn') && b.matches('.btn') ? 8 : 12;
        if (dx(ar, br) > .5 && -dy(ar, br) < min)
            add('block-gap', `${px(-dy(ar, br))} < ${min} px — ${pair(a, b)}`);
    });

    const exceptions = '.btn, button, a, label, summary, .zprava, .zatrzitko, li, dd, .stitek';
    for (const e of select('*', document.body)) {
        if (e.childElementCount && !e.matches(exceptions) && rawText(e).length &&
            /(?:grid|flex)$/.test(css(e).display))
            add('grid-text', `${label(e)} — ${rawText(e).map(n => n.data.trim()).join(' ').slice(0, 64)}`);
    }

    const card = '.karta, .sekce:has(.tabulka)';
    const fields = 'input:not([type]), input:is([type=text], [type=email], [type=password], [type=url], [type=search], [type=tel]), textarea';
    const column = (e, group) => {
        const grid = e.closest('.mrizka-2, .karta-dvoje');
        if (!grid || !group.contains(grid) || !css(grid).gridTemplateColumns.includes(' ')) return group;
        while (e.parentElement !== grid) e = e.parentElement;
        return e;
    };
    pairs(select(fields), (a, b, ar, br) => {
        const group = a.closest(card);
        // A field spanning the card doesn't share the edges of a half-width column.
        if (group && group === b.closest(card) && dy(ar, br) <= .5 &&
            column(a, group) === column(b, group) &&
            dx(ar, br) > Math.min(ar.width, br.width) / 2 &&
            (Math.abs(ar.left - br.left) > 1.5 || Math.abs(ar.right - br.right) > 1.5))
            add('field-align', `${label(group)} — ${pair(a, b)} (Δ L ${px(ar.left - br.left)}, P ${px(ar.right - br.right)})`);
    });

    const controls = select('.btn, button');
    const buttonGroup = '.akce, .radek-form, form, .karta';
    pairs(controls, (a, b, ar, br) => {
        let group = a.parentElement.closest(buttonGroup);
        while (group && !group.contains(b)) group = group.parentElement.closest(buttonGroup);
        if (!group) return;
        const sameRow = dy(ar, br) > Math.min(ar.height, br.height) / 2;
        if (sameRow && Math.abs(ar.height - br.height) > 2)
            add('button-size', `výška ${px(ar.height)} / ${px(br.height)} — ${pair(a, b)}`);
        // An expanded action's submit is not part of the outer button column.
        else if (a.closest('details') === b.closest('details') && dy(ar, br) <= .5 &&
                 Math.abs(ar.right - br.right) <= 2 && Math.abs(ar.width - br.width) > 2)
            add('button-size', `šířka ${px(ar.width)} / ${px(br.width)} — ${pair(a, b)}`);
    });

    for (const e of select('.pole label, .pole legend, .pole > span')) {
        const field = e.control || e.closest('.pole').querySelector(e.matches('legend') ? '.segment, input, select, textarea' :
            'input:not([type=hidden]), select, textarea, .segment');
        const weight = Number(css(e).fontWeight);
        const offset = field && visible(field) ? inkLeft(ink(e)) - rect(field).left : null;
        if (weight < 700 || (Number.isFinite(offset) && Math.abs(offset) > 1.5))
            add('label', `váha ${weight}${Number.isFinite(offset) ? `, Δ L ${px(offset)}` : ''} — ${label(e)}`);
    }

    const tichy = select('.btn-tichy');
    const textBoxes = tichy.length ? select('*').flatMap(e => ownInk(e).map(r => ({e, r}))) : [];
    for (const e of tichy) {
        const r = rect(e), group = e.closest('.karta, .tiskarna, .detail-obsah, .sekce, main');
        // A two-column card has its own content edge in each column.
        let edge = group;
        if (group.matches('.karta-dvoje')) {
            edge = e;
            while (edge.parentElement !== group) edge = edge.parentElement;
            if (edge === e) edge = group;
        }
        const boxes = ink(e);
        const offset = inkLeft(boxes) - content(edge).left;
        const preceding = textBoxes.some(a => !e.contains(a.e) && edge.contains(a.e) && a.r.right <= r.left + .5 &&
            boxes.some(b => dy(a.r, b) > Math.min(a.r.height, b.height) / 2)) ||
            controls.some(a => a !== e && edge.contains(a) && rect(a).right <= r.left + .5 &&
                dy(rect(a), r) > Math.min(rect(a).height, r.height) / 2);
        if (!preceding && Number.isFinite(offset) && Math.abs(offset) > 2)
            add('tichy-align', `Δ L ${px(offset)} — ${label(e)} v ${label(group)}`);
    }

    if (['/admin', '/admin/provoz', '/ucet', '/admin/o-aplikaci'].includes(location.pathname)) {
        const column = main.querySelector('.sprava-obsah') || main;
        const colWidth = content(column).width;
        if (colWidth >= 760) {
            for (const e of select('.karta, .tabulka, .log, .prehled', column)) {
                if (e.parentElement.closest('.karta, .fakta')) continue;
                if (rect(e).width < colWidth * .98) {
                    const heading = e.querySelector('h2, h3') || e.closest('.sekce')?.querySelector('h2, h3') ||
                        (location.pathname === '/ucet' && column.querySelector('h1'));
                    add('narrow-block', `${px(rect(e).width)} / ${px(colWidth)} — ${heading ? text(heading) + ': ' : ''}${label(e)}`);
                }
            }
        }

        const menu = main.querySelector('nav.sprava-menu');
        if (!menu || !visible(menu)) {
            add('menu', 'Chybí viditelné nav.sprava-menu.');
        } else {
            const links = select('a', menu);
            const paths = links.map(a => a.origin === location.origin ? a.pathname + a.search + a.hash : a.href);
            if (menu.querySelectorAll('a').length !== menuPaths.length || links.length !== menuPaths.length ||
                menuPaths.some(path => !paths.includes(path)))
                add('menu', `Očekáváno ${menuPaths.length} viditelných odkazů na ${menuPaths.join(', ')} — nalezeno ${paths.join(', ')}`);
            if (width < 1024) {
                if (['sticky', 'fixed'].includes(css(menu).position))
                    add('menu', `Menu je pod 1024 px ${css(menu).position}.`);
                for (const a of links) if (rect(a).height < 44)
                    add('menu', `${px(rect(a).height)} < 44 px — ${label(a)}`);
            } else {
                const y = scrollY;
                window.scrollTo({top: document.documentElement.scrollHeight, behavior: 'instant'});
                const r = rect(menu), header = document.querySelector('.horni');
                if (!header || r.top < rect(header).bottom - .5 || r.bottom > innerHeight + .5 ||
                    r.left < -.5 || r.right > document.documentElement.clientWidth + .5 ||
                    links.some(a => rect(a).left < r.left - .5 || rect(a).right > r.right + .5 ||
                                    rect(a).top < r.top - .5 || rect(a).bottom > r.bottom + .5))
                    add('menu', 'Menu nebo jeho odkazy nejsou celé ve viewportu pod lištou po odrolování na konec.');
                window.scrollTo({top: y, behavior: 'instant'});
            }
        }
    }
    return findings;
}"""

MENU_PATHS = ("/admin#aktualizace", "/admin#foundry", "/admin#osoby", "/admin#kategorie", "/admin/provoz", "/ucet",
              "/admin/o-aplikaci")

bad = []
findings = []
measured = []
if options.sample:
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        parser.error("--sample vyžaduje prázdnou výstupní složku, aby nepřepsal důkazy.")

with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/chromium")
    widths = (320, 375, 768, 1024, 1536, 1920) if options.sample else (1440, 375)
    for w in widths:
        pg = b.new_page(viewport={"width": w, "height": 812 if w < 760 else 900}, reduced_motion="reduce")
        name, url, expected, admin = "start", "", None, False
        intentional = False
        menu_seen = False

        def find(kind, detail, coverage=None):
            findings.append(dict(type=kind, page=name, url=url, width=w, detail=detail,
                                 **({"coverage": coverage} if coverage else {})))

        def console_error(message):
            if message.type != "error":
                return
            if not options.sample:
                bad.append(f"{w} konzole: {message.text}")
            elif not (expected and message.location.get("url") == expected[0]
                      and message.text.startswith("Failed to load resource:")
                      and str(expected[1]) in message.text):
                find("console", message.text)

        def page_error(exc):
            if not intentional or str(exc).splitlines()[0] not in ("f3-test", "Error: f3-test"):
                if options.sample:
                    find("javascript", str(exc))
                else:
                    bad.append(f"{w} JavaScript: {exc}")

        pg.on("console", console_error)
        pg.on("pageerror", page_error)
        if options.sample:
            def resource_error(response):
                if response.status >= 400 and not response.request.is_navigation_request():
                    find("resource-http", f"HTTP {response.status} — {response.url}")

            pg.on("response", resource_error)

        def anchor_geometry(anchor):
            return pg.evaluate("""anchor => {
                const target = document.getElementById(anchor);
                const header = document.querySelector('.horni');
                if (!target || !header || !target.getClientRects().length) return null;
                return {top: target.getBoundingClientRect().top, bottom: header.getBoundingClientRect().bottom,
                        margin: parseFloat(getComputedStyle(target).scrollMarginTop), focused: document.activeElement === target,
                        height: header.getBoundingClientRect().height};
            }""", anchor)

        def capture(response, origin, status=200, anchor=None, focus=False, selector=None, same_document=False):
            global menu_seen
            if not ((response and response.status == status) or (response is None and same_document and status == 200)):
                find("http", f"Očekáváno HTTP {status}, přišlo {response.status if response else 'nic'}")
            if not pg.url.startswith(origin + "/"):
                find("navigation", f"Neočekávaný původ dokumentu: {pg.url}")
                return
            if not pg.evaluate(STABLE):
                find("unstable-geometry", "Rozložení se neustálilo.")
            if not pg.evaluate("""() => [...document.styleSheets].some(s =>
                s.href && new URL(s.href).origin === location.origin &&
                new URL(s.href).pathname === '/static/nakupy.css' && s.cssRules.length > 0)"""):
                find("missing-stylesheet", "nakupy.css není načtená v CSSOM.")
            main = pg.locator("main")
            if not main.is_visible() or (selector and not pg.locator(selector).first.is_visible()):
                find("missing-measurement", f"main nebo očekávaný prvek chybí: {selector}")
            for entry in pg.evaluate(MEASURE, {"admin": admin, "width": w}):
                find(entry["type"], entry["detail"], entry.get("coverage"))
            if main.is_visible():
                menu_seen |= pg.locator("main nav.sprava-menu").count() > 0
                for entry in pg.evaluate(LAYOUT, {"width": w, "menuPaths": MENU_PATHS}):
                    find(entry["type"], entry["detail"])
            if pg.evaluate("document.documentElement.scrollWidth") > w:
                find("document-overflow", "Dokument přetéká do šířky.")
            if anchor or focus:
                result = anchor_geometry(anchor)
                if not result:
                    find("missing-measurement", f"Kotva #{anchor} nebo .horni chybí.", "G5")
                elif result["top"] < result["bottom"] + 11.5 or result["margin"] < result["height"] + 11.5:
                    find("anchor-offset", f"#{anchor}: {result}", "G5")
                if focus and (not result or not result["focused"] or pg.locator("#hledat:focus").count() != 1):
                    find("anchor-focus", "Hledat nepředalo fokus vyhledávacímu poli.", "G5")
            pg.screenshot(path=out / f"{name}-{w}.png", full_page=not anchor)
            if w in (375, 1536) and name in ("foundry", "aktualizace", "aktualizace-nabidka"):
                pg.evaluate("window.scrollTo({top: 0, behavior: 'instant'})")
                pg.screenshot(path=out / f"{name}-cela-{w}.png", full_page=True)
            if w in (1024, 1920) and name == "admin" and menu_seen:
                pg.evaluate("window.scrollTo({top: document.documentElement.scrollHeight, behavior: 'instant'})")
                pg.screenshot(path=out / f"menu-dole-{w}.png")
            measured.append(dict(page=name, url=url, width=w, status=response.status if response else None))

        required = {
            "index": 'main:has(.tiskarna.vyber .btn) .prehled b',
            "faktura-vyber": 'input[name="vec-13"]:checked', "faktura-eur": '.uctenka s',
            "vec": '.polaroid .razitko', "vec-reklamace": '.polaroid .razitko',
            "faktura": '.uctenka-radek a', "faktura-dup": '.uctenka .razitko',
            "faktura-cte": '.uctenka .razitko', "faktura-chyba": '.uctenka .razitko',
            "admin": 'form[action^="/admin/uzivatel/"] input[name="name"]',
            "o-aplikaci": '.fakta a[href^="https://github.com/vitezslavs/nakupy"]',
            "foundry": '#foundry', "provoz": 'main h1', "prvni-spusteni": '.cedulka',
            "prihlaseni": '.cedulka input[name=email]',
        }

        def shoot(item):
            global name, url, expected
            name, url = item.split("=", 1)
            if options.sample:
                origin = options.first_base if name == "prvni-spusteni" else base
                status = 404 if name == "nenalezeno" else 200
                expected = (origin + url, status) if status == 404 else None
                same_document = "#" in url and pg.url.split("#", 1)[0] == origin + url.split("#", 1)[0]
                response = pg.goto(origin + url)
                if pg.url != origin + url:
                    find("navigation", f"Neočekávané přesměrování: {pg.url}")
                if name == "admin-details":
                    if not pg.locator("main details").count():
                        find("missing-measurement", "Správa nemá žádné details k otevření.")
                    pg.locator("main details").evaluate_all("elements => elements.forEach(e => e.open = true)")
                capture(response, origin, status, anchor=url.partition("#")[2], selector=required.get(name),
                        same_document=same_document)
                expected = None
                return
            r = pg.goto(base + url); pg.wait_for_timeout(300)
            if r and r.status >= 400:  # navigace jen na kotvu nemusí mít HTTP odpověď
                bad.append(f"{w} {url}: HTTP {r.status}")
            if name in ("prvni-spusteni", "foundry") and pg.url != base + url:
                bad.append(f"{w} {url}: nečekané přesměrování ({pg.url})")
            if name == "foundry" and not pg.locator("#foundry").is_visible():
                bad.append(f"{w} {url}: sekce Čtení dokladů chybí")
            if pg.evaluate("document.documentElement.scrollWidth") > w:
                bad.append(f"{w} {url}: přetéká do šířky")
            pg.screenshot(path=f"{out}/{name}-{w}.png", full_page=True)
        if first:
            shoot("prvni-spusteni=/prvni-spusteni")
            pg.close()
            continue
        if options.sample:
            allowed = {base, options.first_base}
            pg.route("**/*", lambda route: route.continue_() if
                     f"{urlsplit(route.request.url).scheme}://{urlsplit(route.request.url).netloc}" in allowed
                     else route.abort())
            pg.goto(base + "/")
            if not pg.locator("main .segment").get_by_text(NAMES[0], exact=True).first.is_visible():
                find("fixture", "Na náhledu chybí osoba z testovacího vzorku; nic neodesílám.")
                pg.close()
                continue
        for item in SAMPLE if options.sample else PAGES:
            shoot(item)
        if options.sample:
            if options.first_base:
                shoot("prvni-spusteni=/prvni-spusteni")
            if w < 760:
                for name, title in (("kotva-nahrat", "Nahrát"), ("kotva-hledat", "Hledat")):
                    pg.goto(base + "/faktury")
                    link = pg.locator(".spodni a").filter(has_text=title)
                    href = link.get_attribute("href")
                    url = href
                    if not url.partition("#")[2]:
                        find("missing-measurement", f"{title}: odkaz nemá kotvu.", "G5")
                    with pg.expect_navigation() as nav:
                        link.click()
                    capture(nav.value, base, anchor=url.partition("#")[2], focus=title == "Hledat")
            name, url = "chyba-400", "/vec/9/udalost"
            pg.goto(base + "/vec/9?otevrit=reklamace")
            event_form = pg.locator('details:is(#udalost-reklamace, :has(> #udalost-reklamace)) form[action="/vec/9/udalost"]')
            event_form.locator('input[name=date]').evaluate(
                """(e, tomorrow) => {
                    e.removeAttribute('max'); e.value = tomorrow;
                    e.form.querySelector('input[name=osoba]').checked = true;
                }""", (date.today() + timedelta(days=1)).isoformat())
            expected = (base + url, 400)
            with pg.expect_navigation() as nav:
                event_form.evaluate("f => f.requestSubmit()")
            capture(nav.value, base, 400)
            expected = None
        name, url = "hlaseni-prohlizece", "/?q=f3-query-marker"
        pg.goto(base + "/?q=f3-query-marker")
        report_id = None
        intentional = True
        try:
            with pg.expect_response(lambda r: r.url == base + "/chyba-klienta" and r.request.method == "POST",
                                    timeout=2000) as response:
                pg.evaluate("setTimeout(() => { throw new Error('f3-test'); }, 0)")
            beacon = response.value
            report_id = beacon.headers.get("x-request-id")
            if beacon.status != 204 or not report_id:
                if options.sample:
                    find("browser-report", f"HTTP {beacon.status} nebo chybí X-Request-Id")
                else:
                    bad.append(f"{w} hlášení z prohlížeče: HTTP {beacon.status} nebo chybí X-Request-Id")
        except PlaywrightTimeout:
            if options.sample:
                find("browser-report", "Hlášení z prohlížeče nedorazilo do 2 s.")
            else:
                bad.append(f"{w} hlášení z prohlížeče nedorazilo do 2 s")
        finally:
            intentional = False
        if options.sample:
            shoot("prihlaseni=/prihlasit")
        else:
            pg.goto(base + "/prihlasit"); pg.screenshot(path=f"{out}/prihlaseni-{w}.png", full_page=True)
        pg.fill("input[name=email]", email); pg.fill("input[name=pw]", pw); pg.click("button")
        if "/admin" not in pg.url:
            if options.sample:
                find("login", f"Přihlášení správce selhalo ({pg.url})")
                pg.close()
                continue
            bad.append(f"{w} přihlášení správce selhalo ({pg.url})")
        admin = True
        admin_pages = ("ucet=/ucet admin=/admin admin-details=/admin provoz=/admin/provoz o-aplikaci=/admin/o-aplikaci "
                       "vec-spravce=/vec/3 faktura-spravce=/faktura/1 faktura-chyba-spravce=/faktura/4").split() if options.sample else ADMIN
        for item in [*admin_pages, "foundry=/admin#foundry"]:
            shoot(item)
        if options.sample and options.update_offer:
            shoot("aktualizace=/admin#aktualizace")
            name, url = "aktualizace-nabidka", "/admin/aktualizace/zkontrolovat#aktualizace"
            with pg.expect_navigation() as nav:
                pg.locator('form[action^="/admin/aktualizace/zkontrolovat"] button').click()
            capture(nav.value, base, anchor="aktualizace", selector='#aktualizace form[action^="/admin/aktualizace/spustit"]')
        if report_id:
            shoot(f"provoz-filtr=/admin/provoz?jen=chyby&text={report_id}")
            rows = pg.locator(".log > div").all_text_contents()
            if len(rows) != 1 or f"[{report_id}] prohlížeč: Uncaught Error: f3-test" not in rows[0] or "f3-query-marker" in rows[0]:
                if options.sample:
                    find("browser-report", f"Filtr nenašel právě jedno očištěné hlášení pro {report_id}.")
                else:
                    bad.append(f"{w} Provoz: filtr nenašel právě jedno očištěné hlášení pro {report_id}")
        if options.sample and menu_seen:
            for url in MENU_PATHS:
                name = "cil-menu"
                anchor = url.partition("#")[2]
                response = pg.goto(base + url)
                if pg.url != base + url or (response is not None and response.status != 200) or not pg.evaluate(STABLE):
                    find("menu", f"Cíl {url} není dostupný nebo se rozložení neustálilo.")
                elif anchor:
                    result = anchor_geometry(anchor)
                    if not result or result["top"] < result["bottom"] + 11.5 or result["margin"] < result["height"] + 11.5:
                        find("menu", f"Kotva #{anchor}: {result}", "G5")
        pg.close()
    b.close()
if options.sample:
    with (out / "findings.json").open("x", encoding="utf-8") as file:
        json.dump({"measured": measured, "findings": findings}, file, ensure_ascii=False, indent=2)
    for f in findings:
        print(f'{f["type"]}\t{f["page"]}\t{f["width"]}\t{f.get("coverage", "-")}\t{f["detail"]}')
    for w in widths:
        counts = Counter(f["type"] for f in findings if f["width"] == w)
        print(f'{w}: {sum(m["width"] == w for m in measured)} měření, {counts.total()} nálezů — {dict(sorted(counts.items()))}')
else:
    print("\n".join(bad) or "OK: bez chyb konzole a bez přetečení")
sys.exit(1 if bad or findings else 0)
