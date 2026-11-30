#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
build.py — Compilador da Wiki de Kozakura
=========================================

Lê recursivamente todos os verbetes `.md` com frontmatter YAML (ignorando
README.md e arquivos sem frontmatter), converte Markdown + [[Wikilinks]] em
HTML, calcula backlinks e índice de busca, e gera um único `index.html`
totalmente autocontido na raiz do repositório (GitHub Pages / file://).

Uso:
    python3 build.py            # gera index.html
    python3 build.py --strict   # falha (exit 1) se houver links quebrados

Somente biblioteca padrão do Python 3.
"""

import html
import json
import os
import re
import sys
import unicodedata

ROOT = os.path.dirname(os.path.abspath(__file__))
OUTPUT = os.path.join(ROOT, "index.html")

# Ordem lógica das seções na barra lateral: (pasta, rótulo, ícone)
SECTIONS = [
    ("", "Referência Geral", "卷"),
    ("01_Historia_e_Eras", "História e Eras", "史"),
    ("02_Geografia", "Geografia", "島"),
    ("03_Clans_e_Faccoes", "Clãs e Facções", "紋"),
    ("04_Personalidades", "Personalidades", "人"),
    ("05_Cultura_e_Religiao", "Cultura e Religião", "神"),
    ("06_Povos_e_Linhagens", "Povos e Linhagens", "血"),
]

# Ordem das sete ilhas na página inicial (nome do arquivo sem extensão)
ISLANDS = ["Taramuri", "Shinkoku", "Kanshu", "Iki", "Oojime", "Mifune", "Yarujima"]

QUICK_ACCESS = [
    ("00_GUIA_DOS_JOGADORES", "Guia dos Jogadores", "Comece aqui: espécies, classes, origens e a Sessão 0.", "筆"),
    ("00_BIBLIA_DO_CENARIO", "Bíblia do Cenário", "A visão panorâmica do arquipélago e das forças em conflito.", "卷"),
    ("Rumores_e_Misterios_do_Arquipelago", "Rumores e Mistérios", "Sussurros de taverna, ganchos de aventura e segredos.", "噂"),
    ("INDICE_MESTRE", "Índice Mestre", "O catálogo completo de todos os verbetes da enciclopédia.", "目"),
]

ISLAND_KANJI = {
    "Taramuri": "南", "Shinkoku": "鉄", "Kanshu": "馬", "Iki": "漁",
    "Oojime": "雪", "Mifune": "影", "Yarujima": "社",
}


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------

def strip_accents(s):
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def norm_key(s):
    """Chave canônica para resolver wikilinks (sem acento, minúscula)."""
    s = strip_accents(s).lower()
    s = re.sub(r"\.md$", "", s)
    s = re.sub(r"[_\-—–,.:;'\"!?()/]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def slugify(s):
    s = strip_accents(s).lower()
    s = re.sub(r"[^a-z0-9]+", "-", s)
    return s.strip("-") or "secao"


# ---------------------------------------------------------------------------
# Frontmatter
# ---------------------------------------------------------------------------

FM_RE = re.compile(r"\A﻿?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*\r?\n?", re.S)


def unquote(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        v = v[1:-1]
    return v


def parse_frontmatter(text):
    m = FM_RE.match(text)
    if not m:
        return None, text
    meta = {}
    current_list = None
    for line in m.group(1).splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        item = re.match(r"^\s*-\s+(.*)$", line)
        if item and current_list is not None:
            meta[current_list].append(unquote(item.group(1)))
            continue
        kv = re.match(r"^([A-Za-z_][\w\-]*)\s*:\s*(.*)$", line)
        if not kv:
            continue
        key, val = kv.group(1).strip(), kv.group(2).strip()
        current_list = None
        if val.startswith("[") and val.endswith("]"):
            inner = val[1:-1].strip()
            meta[key] = [unquote(x) for x in inner.split(",") if x.strip()] if inner else []
        elif val == "":
            meta[key] = []
            current_list = key
        else:
            meta[key] = unquote(val)
    return meta, text[m.end():]


# ---------------------------------------------------------------------------
# Markdown -> HTML
# ---------------------------------------------------------------------------

WIKILINK_RE = re.compile(r"\[\[([^\[\]]+?)\]\]")


class Renderer:
    def __init__(self, resolver):
        self.resolver = resolver  # função(target) -> slug | None
        self.links = set()
        self.broken = []
        self.headings = []
        self._used_ids = set()

    # ---- inline -----------------------------------------------------------
    def inline(self, text):
        tokens = []

        def stash(h):
            tokens.append(h)
            return "\x00%d\x00" % (len(tokens) - 1)

        # código inline
        text = re.sub(r"`([^`]+)`", lambda m: stash("<code>%s</code>" % html.escape(m.group(1))), text)

        # wikilinks
        def wl(m):
            raw = m.group(1)
            if "|" in raw:
                target, label = raw.split("|", 1)
            else:
                target, label = raw, None
            target = target.strip()
            anchor = ""
            if "#" in target:
                target, anchor = target.split("#", 1)
            slug = self.resolver(target)
            label_html = self.inline(label.strip()) if label else html.escape(target.strip())
            if slug:
                self.links.add(slug)
                href = "#" + slug
                return stash('<a class="wl" href="%s" data-slug="%s">%s</a>' % (href, slug, label_html))
            self.broken.append(raw)
            return stash('<span class="wl-broken" title="Verbete inexistente">%s</span>' % label_html)

        text = WIKILINK_RE.sub(wl, text)

        # links markdown comuns [texto](url)
        def ml(m):
            label, url = m.group(1), m.group(2).strip()
            ext = re.match(r"^https?://", url) is not None
            attrs = ' target="_blank" rel="noopener"' if ext else ""
            return stash('<a href="%s"%s>%s</a>' % (html.escape(url, quote=True), attrs, self.inline(label)))

        text = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", ml, text)

        text = html.escape(text, quote=False)

        text = re.sub(r"\*\*\*(?!\s)(.+?)(?<!\s)\*\*\*", r"<strong><em>\1</em></strong>", text)
        text = re.sub(r"\*\*(?!\s)(.+?)(?<!\s)\*\*", r"<strong>\1</strong>", text)
        text = re.sub(r"__(?!\s)(.+?)(?<!\s)__", r"<strong>\1</strong>", text)
        text = re.sub(r"(?<![\*\w])\*(?![\s\*])(.+?)(?<![\s\*])\*(?![\*\w])", r"<em>\1</em>", text)
        text = re.sub(r"(?<![\w])_(?![\s_])(.+?)(?<![\s_])_(?![\w])", r"<em>\1</em>", text)
        text = re.sub(r"~~(.+?)~~", r"<del>\1</del>", text)
        text = re.sub(r"  \n|\\\n", "<br>", text)
        # atribuição de citação ("— Autor") em linha própria
        if re.search(r"\n(?=—)", text):
            text = re.sub(r"\n(?=—)", '<br><span class="attr">', text, count=1) + "</span>"

        # restaura tokens (pode haver aninhamento)
        for _ in range(4):
            if "\x00" not in text:
                break
            text = re.sub(r"\x00(\d+)\x00", lambda m: tokens[int(m.group(1))], text)
        return text

    # ---- blocos -----------------------------------------------------------
    def heading_id(self, text):
        base = slugify(re.sub(r"<[^>]+>", "", text))
        hid, n = base, 2
        while hid in self._used_ids:
            hid = "%s-%d" % (base, n)
            n += 1
        self._used_ids.add(hid)
        return hid

    def render(self, md):
        lines = md.replace("\r\n", "\n").replace("\t", "    ").split("\n")
        return self.blocks(lines)

    def blocks(self, lines):
        out = []
        i, n = 0, len(lines)
        para = []

        def flush():
            if para:
                out.append("<p>%s</p>" % self.inline("\n".join(para).strip()))
                para.clear()

        while i < n:
            line = lines[i]
            s = line.strip()

            if not s:
                flush(); i += 1; continue

            # bloco de código cercado
            if s.startswith("```") or s.startswith("~~~"):
                flush()
                fence = s[:3]
                i += 1
                code = []
                while i < n and not lines[i].strip().startswith(fence):
                    code.append(lines[i]); i += 1
                i += 1
                out.append("<pre><code>%s</code></pre>" % html.escape("\n".join(code)))
                continue

            # cabeçalho
            m = re.match(r"^(#{1,6})\s+(.*?)\s*#*\s*$", s)
            if m:
                flush()
                level = len(m.group(1))
                inner = self.inline(m.group(2))
                hid = self.heading_id(m.group(2))
                if level in (2, 3):
                    self.headings.append({"level": level, "id": hid,
                                          "text": re.sub(r"<[^>]+>", "", inner)})
                out.append('<h%d id="%s">%s</h%d>' % (level, hid, inner, level))
                i += 1
                continue

            # divisor
            if re.match(r"^([-*_])(\s*\1){2,}$", s):
                flush(); out.append('<hr>'); i += 1; continue

            # citação
            if s.startswith(">"):
                flush()
                quote = []
                while i < n and lines[i].strip().startswith(">"):
                    quote.append(re.sub(r"^\s*>\s?", "", lines[i])); i += 1
                inner = self.blocks(quote)
                cls = ' class="epigraph"' if not out else ""
                out.append("<blockquote%s>%s</blockquote>" % (cls, inner))
                continue

            # tabela
            if s.startswith("|") and i + 1 < n and re.match(r"^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$", lines[i + 1].strip()):
                flush()
                out.append(self.table(lines, i))
                i += 2
                while i < n and lines[i].strip().startswith("|"):
                    i += 1
                continue

            # lista
            if re.match(r"^\s*([*+\-]|\d+[.)])\s+", line):
                flush()
                html_list, i = self.list_block(lines, i)
                out.append(html_list)
                continue

            para.append(line)
            i += 1

        flush()
        return "\n".join(out)

    @staticmethod
    def split_row(row):
        row = row.strip()
        if row.startswith("|"):
            row = row[1:]
        if row.endswith("|"):
            row = row[:-1]
        cells, buf, depth = [], "", 0
        k = 0
        while k < len(row):
            ch = row[k]
            if row.startswith("[[", k):
                depth += 1; buf += "[["; k += 2; continue
            if row.startswith("]]", k) and depth:
                depth -= 1; buf += "]]"; k += 2; continue
            if ch == "\\" and k + 1 < len(row) and row[k + 1] == "|":
                buf += "|"; k += 2; continue
            if ch == "|" and depth == 0:
                cells.append(buf.strip()); buf = ""
            else:
                buf += ch
            k += 1
        cells.append(buf.strip())
        return cells

    def table(self, lines, i):
        head = self.split_row(lines[i])
        aligns = []
        for spec in self.split_row(lines[i + 1]):
            spec = spec.strip()
            if spec.startswith(":") and spec.endswith(":"):
                aligns.append("center")
            elif spec.endswith(":"):
                aligns.append("right")
            else:
                aligns.append("")
        def td(tag, cell, idx):
            al = aligns[idx] if idx < len(aligns) else ""
            style = ' style="text-align:%s"' % al if al else ""
            return "<%s%s>%s</%s>" % (tag, style, self.inline(cell), tag)
        rows = []
        j = i + 2
        while j < len(lines) and lines[j].strip().startswith("|"):
            cells = self.split_row(lines[j])
            rows.append("<tr>%s</tr>" % "".join(td("td", c, k) for k, c in enumerate(cells)))
            j += 1
        thead = "<tr>%s</tr>" % "".join(td("th", c, k) for k, c in enumerate(head))
        return ('<div class="table-wrap"><table><thead>%s</thead><tbody>%s</tbody></table></div>'
                % (thead, "".join(rows)))

    def list_block(self, lines, i):
        n = len(lines)
        first = re.match(r"^(\s*)([*+\-]|\d+[.)])\s+", lines[i])
        base_indent = len(first.group(1))
        ordered = first.group(2)[0].isdigit()
        start = int(re.match(r"\d+", first.group(2)).group()) if ordered else 1
        items = []
        cur = None
        while i < n:
            line = lines[i]
            if not line.strip():
                # lista continua se a próxima linha não-vazia for item ou continuação indentada
                j = i + 1
                while j < n and not lines[j].strip():
                    j += 1
                if j < n:
                    nm = re.match(r"^(\s*)([*+\-]|\d+[.)])\s+", lines[j])
                    ind = len(lines[j]) - len(lines[j].lstrip())
                    if nm and len(nm.group(1)) == base_indent and (nm.group(2)[0].isdigit() == ordered):
                        i = j; continue
                    if ind > base_indent and cur is not None:
                        cur.append(""); i = j; continue
                break
            m = re.match(r"^(\s*)([*+\-]|\d+[.)])\s+(.*)$", line)
            ind = len(line) - len(line.lstrip())
            if m and len(m.group(1)) == base_indent:
                if m.group(2)[0].isdigit() != ordered:
                    break
                cur = [m.group(3)]
                items.append(cur)
            elif ind > base_indent and cur is not None:
                cur.append(line[base_indent + 2:] if len(line) > base_indent + 2 else line.strip())
            elif m and len(m.group(1)) < base_indent:
                break
            elif cur is not None and not m and ind <= base_indent and not re.match(r"^\s*(#|>|\|)", line):
                cur.append(line.strip())  # continuação preguiçosa
            else:
                break
            i += 1
        lis = []
        for it in items:
            sub = [l for l in it[1:]]
            body = self.inline(it[0])
            if any(l.strip() for l in sub):
                body += self.blocks(sub) if any(re.match(r"^\s*([*+\-]|\d+[.)])\s+", l) for l in sub) \
                    else "<br>" + self.inline("\n".join(l for l in sub if l.strip()))
            lis.append("<li>%s</li>" % body)
        tag = "ol" if ordered else "ul"
        start_attr = ' start="%d"' % start if ordered and start != 1 else ""
        return "<%s%s>%s</%s>" % (tag, start_attr, "".join(lis), tag), i


def plain_text(md):
    t = WIKILINK_RE.sub(lambda m: m.group(1).split("|", 1)[-1], md)
    t = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", t)
    t = re.sub(r"^\s*(#{1,6}|>|[*+\-]|\d+[.)])\s*", "", t, flags=re.M)
    t = re.sub(r"[*_`~|]+", " ", t)
    t = re.sub(r"^\s*:?-{3,}.*$", " ", t, flags=re.M)
    return re.sub(r"\s+", " ", t).strip()


# ---------------------------------------------------------------------------
# Coleta
# ---------------------------------------------------------------------------

def collect():
    articles = []
    skipped = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d not in ("node_modules",))
        for fn in sorted(filenames):
            if not fn.lower().endswith(".md"):
                continue
            path = os.path.join(dirpath, fn)
            rel = os.path.relpath(path, ROOT).replace(os.sep, "/")
            if fn.lower() == "readme.md":
                skipped.append((rel, "README"))
                continue
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            meta, body = parse_frontmatter(text)
            if meta is None or not meta.get("titulo"):
                skipped.append((rel, "sem frontmatter"))
                continue
            folder = os.path.dirname(rel)
            stem = os.path.splitext(fn)[0]
            tags = meta.get("tags") or []
            if isinstance(tags, str):
                tags = [t.strip() for t in tags.split(",") if t.strip()]
            articles.append({
                "file": rel,
                "folder": folder,
                "stem": stem,
                "slug": slugify(stem),
                "title": meta.get("titulo", stem),
                "category": meta.get("categoria", ""),
                "region": meta.get("regiao", ""),
                "era": meta.get("era", ""),
                "summary": meta.get("resumo", ""),
                "tags": [str(t) for t in tags],
                "body": body,
            })
    return articles, skipped


def build():
    strict = "--strict" in sys.argv
    articles, skipped = collect()

    # índice de resolução de links
    index = {}
    def reg(key, slug):
        k = norm_key(key)
        if k and k not in index:
            index[k] = slug
    for a in articles:
        reg(a["title"], a["slug"])
        reg(a["stem"], a["slug"])
        reg(a["file"], a["slug"])
    for a in articles:  # variantes: sem subtítulo após vírgula/travessão
        for sep in [",", " — ", " - ", ":"]:
            if sep in a["title"]:
                reg(a["title"].split(sep)[0], a["slug"])

    def resolve(target):
        k = norm_key(target)
        if k in index:
            return index[k]
        k2 = norm_key(target.split("/")[-1])
        return index.get(k2)

    # renderização
    broken_total = []
    for a in articles:
        r = Renderer(resolve)
        body = a["body"].lstrip("\n")
        # remove o primeiro H1 (o título é exibido no cabeçalho do artigo)
        body = re.sub(r"\A#\s+[^\n]*\n", "", body, count=1)
        a["html"] = r.render(body)
        a["links"] = sorted(r.links - {a["slug"]})
        a["toc"] = r.headings
        a["text"] = plain_text(body)
        a["words"] = len(a["text"].split())
        for b in r.broken:
            broken_total.append((a["file"], b))

    by_slug = {a["slug"]: a for a in articles}
    for a in articles:
        a["backlinks"] = []
    for a in articles:
        for l in a["links"]:
            by_slug[l]["backlinks"].append(a["slug"])
    for a in articles:
        a["backlinks"].sort(key=lambda s: norm_key(by_slug[s]["title"]))

    # seções da barra lateral
    section_order = {f: k for k, (f, _, _) in enumerate(SECTIONS)}
    sections = []
    for folder, label, icon in SECTIONS:
        items = [a for a in articles if a["folder"] == folder]
        if folder == "02_Geografia":
            items.sort(key=lambda a: (a["stem"] not in ISLANDS,
                                      ISLANDS.index(a["stem"]) if a["stem"] in ISLANDS else 0,
                                      norm_key(a["title"])))
        elif folder == "":
            pref = ["00_GUIA_DOS_JOGADORES", "00_BIBLIA_DO_CENARIO", "INDICE_MESTRE"]
            items.sort(key=lambda a: (pref.index(a["stem"]) if a["stem"] in pref else 99, norm_key(a["title"])))
        else:
            items.sort(key=lambda a: norm_key(a["title"]))
        if items:
            sections.append({"id": slugify(label), "label": label, "icon": icon,
                             "items": [a["slug"] for a in items]})
    # pastas desconhecidas (caso surjam novas)
    extra = sorted({a["folder"] for a in articles if a["folder"] not in section_order})
    for folder in extra:
        label = re.sub(r"^\d+_", "", folder).replace("_", " ")
        items = sorted([a for a in articles if a["folder"] == folder], key=lambda a: norm_key(a["title"]))
        sections.append({"id": slugify(label), "label": label, "icon": "書", "items": [a["slug"] for a in items]})
    for s in sections:
        for slug in s["items"]:
            by_slug[slug]["section"] = s["label"]

    stem_to_slug = {a["stem"]: a["slug"] for a in articles}
    home = {
        "quick": [{"slug": stem_to_slug.get(stem), "label": lab, "desc": d, "icon": ic}
                  for stem, lab, d, ic in QUICK_ACCESS if stem in stem_to_slug],
        "islands": [{"slug": stem_to_slug[s], "kanji": ISLAND_KANJI.get(s, "島")}
                    for s in ISLANDS if s in stem_to_slug],
    }

    data = {
        "articles": {a["slug"]: {
            "title": a["title"], "category": a["category"], "region": a["region"],
            "era": a["era"], "summary": a["summary"], "tags": a["tags"], "file": a["file"],
            "section": a.get("section", ""), "html": a["html"], "toc": a["toc"],
            "backlinks": a["backlinks"], "links": a["links"], "text": a["text"], "words": a["words"],
        } for a in articles},
        "sections": sections,
        "home": home,
    }

    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    payload = payload.replace("</", "<\\/").replace("<!--", "<\\!--")
    page = TEMPLATE.replace("__DATA__", payload).replace("__COUNT__", str(len(articles)))
    with open(OUTPUT, "w", encoding="utf-8") as fh:
        fh.write(page)

    # relatório
    print("Kozakura Wiki — build concluído")
    print("  Artigos compilados : %d" % len(articles))
    for rel, why in skipped:
        print("  Ignorado           : %s (%s)" % (rel, why))
    total_links = sum(len(WIKILINK_RE.findall(a["body"])) for a in articles)
    print("  Wikilinks          : %d ocorrências" % total_links)
    print("  Links quebrados    : %d" % len(broken_total))
    for f, b in broken_total:
        print("    ✗ %s → [[%s]]" % (f, b))
    orphans = [a["file"] for a in articles if not a["backlinks"]]
    if orphans:
        print("  Sem backlinks      : %s" % ", ".join(orphans))
    print("  Saída              : %s (%.0f KB)" % (os.path.relpath(OUTPUT, ROOT), os.path.getsize(OUTPUT) / 1024))
    if broken_total and strict:
        sys.exit(1)


# ---------------------------------------------------------------------------
# Template HTML
# ---------------------------------------------------------------------------

TEMPLATE = r"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Kozakura — Lore Homebrew do Forgotten Realms</title>
<meta name="description" content="Enciclopédia do cenário de Kozakura: lore homebrew do Forgotten Realms. __COUNT__ verbetes de história, geografia, clãs, personalidades, cultura e povos.">
<meta name="theme-color" content="#14111a">
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'%3E%3Ccircle cx='32' cy='32' r='30' fill='%23b8323a'/%3E%3Ctext x='32' y='44' font-size='34' text-anchor='middle' fill='%23f4ead5' font-family='serif'%3E桜%3C/text%3E%3C/svg%3E">
<style>
:root{
  --bg:#14111a; --bg2:#1b1722; --panel:#211c2a; --panel2:#2a2434; --line:#3a3245;
  --ink:#ece3d2; --ink2:#c4b8a4; --muted:#8f8497;
  --accent:#d0464e; --accent2:#e8b86a; --link:#efc27a; --link-h:#ffd99a; --broken:#e07a7a;
  --shadow:0 10px 30px rgba(0,0,0,.35);
  --serif:"Iowan Old Style","Palatino Linotype",Palatino,"Book Antiqua",Georgia,"Noto Serif",serif;
  --sans:system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;
  --cjk:"Hiragino Mincho ProN","Yu Mincho","Noto Serif CJK JP","Noto Serif JP",serif;
  --sidebar:290px;
  color-scheme:dark;
}
:root[data-theme="light"]{
  --bg:#f3ecdf; --bg2:#ebe2d1; --panel:#fbf7ef; --panel2:#f1e9da; --line:#d9ccb4;
  --ink:#2a2220; --ink2:#4c403a; --muted:#857668;
  --accent:#a8262f; --accent2:#a0702a; --link:#9b2f2a; --link-h:#c2382f; --broken:#b04040;
  --shadow:0 8px 24px rgba(80,50,20,.12);
  color-scheme:light;
}
*{box-sizing:border-box}
html{scroll-behavior:smooth;-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);font-family:var(--serif);font-size:17px;line-height:1.7;
  background-image:radial-gradient(1200px 600px at 80% -10%,rgba(208,70,78,.08),transparent 60%),radial-gradient(900px 500px at -10% 110%,rgba(232,184,106,.05),transparent 60%);
  background-attachment:fixed}
a{color:var(--link);text-decoration:none}
a:hover{color:var(--link-h)}
:focus-visible{outline:2px solid var(--accent2);outline-offset:2px;border-radius:3px}

/* ---------- topo ---------- */
.topbar{position:sticky;top:0;z-index:40;display:flex;align-items:center;gap:12px;height:58px;padding:0 16px;
  background:color-mix(in srgb,var(--bg) 88%,transparent);backdrop-filter:blur(10px);-webkit-backdrop-filter:blur(10px);border-bottom:1px solid var(--line)}
.brand{display:flex;align-items:center;gap:10px;color:var(--ink);font-weight:600;letter-spacing:.02em;white-space:nowrap}
.brand .seal{display:grid;place-items:center;width:32px;height:32px;border-radius:50%;background:var(--accent);color:#f8eedb;font-family:var(--cjk);font-size:18px;box-shadow:0 0 0 3px color-mix(in srgb,var(--accent) 25%,transparent)}
.brand small{display:block;font-family:var(--sans);font-weight:400;font-size:11px;letter-spacing:.14em;text-transform:uppercase;color:var(--muted);line-height:1}
.brand span.t{display:block;line-height:1.15;font-size:18px}
.iconbtn{display:grid;place-items:center;width:38px;height:38px;border-radius:10px;border:1px solid var(--line);background:var(--panel);color:var(--ink2);cursor:pointer;font-size:17px;flex:none}
.iconbtn:hover{color:var(--ink);border-color:var(--muted)}
#menuBtn{display:none}
.search{position:relative;flex:1;max-width:520px;margin-left:auto}
.search input{width:100%;height:40px;padding:0 70px 0 38px;border-radius:12px;border:1px solid var(--line);background:var(--panel);color:var(--ink);font:15px var(--sans)}
.search input::placeholder{color:var(--muted)}
.search input:focus{outline:none;border-color:var(--accent2);box-shadow:0 0 0 3px color-mix(in srgb,var(--accent2) 20%,transparent)}
.search .glass{position:absolute;left:12px;top:50%;transform:translateY(-50%);color:var(--muted);pointer-events:none}
.search kbd{position:absolute;right:10px;top:50%;transform:translateY(-50%);font:11px var(--sans);color:var(--muted);border:1px solid var(--line);border-radius:5px;padding:1px 6px}
.results{position:absolute;top:46px;left:0;right:0;max-height:min(70vh,560px);overflow:auto;background:var(--panel);border:1px solid var(--line);border-radius:14px;box-shadow:var(--shadow);display:none;padding:6px}
.results.open{display:block}
.results a{display:block;padding:10px 12px;border-radius:10px;color:var(--ink)}
.results a.sel,.results a:hover{background:var(--panel2)}
.results .rt{font-weight:600}
.results .rc{font:11px var(--sans);letter-spacing:.08em;text-transform:uppercase;color:var(--accent2);margin-left:8px}
.results .rs{display:block;font:13px/1.5 var(--sans);color:var(--ink2);margin-top:2px}
.results mark,.article mark{background:color-mix(in srgb,var(--accent2) 35%,transparent);color:inherit;border-radius:2px;padding:0 1px}
.results .empty{padding:14px;color:var(--muted);font:14px var(--sans)}
.results .more{display:block;text-align:center;font:13px var(--sans);color:var(--accent2);padding:8px}

/* ---------- layout ---------- */
.layout{display:grid;grid-template-columns:var(--sidebar) minmax(0,1fr);min-height:calc(100vh - 58px)}
.sidebar{position:sticky;top:58px;height:calc(100vh - 58px);overflow:auto;border-right:1px solid var(--line);padding:18px 12px 40px;background:color-mix(in srgb,var(--bg2) 70%,transparent);scrollbar-width:thin}
.sidebar .home-link{display:flex;align-items:center;gap:10px;padding:8px 10px;border-radius:9px;color:var(--ink);font-weight:600;margin-bottom:6px}
.sidebar .home-link:hover,.sidebar .home-link.active{background:var(--panel)}
.nav-tools{display:flex;gap:6px;padding:0 4px 12px;border-bottom:1px solid var(--line);margin-bottom:10px}
.nav-tools button{flex:1;font:12px var(--sans);padding:7px 6px;border-radius:8px;border:1px solid var(--line);background:var(--panel);color:var(--ink2);cursor:pointer}
.nav-tools button:hover{color:var(--ink)}
details.sec{margin:2px 0}
details.sec summary{list-style:none;display:flex;align-items:center;gap:10px;cursor:pointer;padding:8px 10px;border-radius:9px;font:600 13px var(--sans);letter-spacing:.08em;text-transform:uppercase;color:var(--ink2)}
details.sec summary::-webkit-details-marker{display:none}
details.sec summary:hover{background:var(--panel);color:var(--ink)}
details.sec summary .k{font-family:var(--cjk);color:var(--accent);font-size:16px;width:20px;text-align:center;text-transform:none;letter-spacing:0}
details.sec summary .c{margin-left:auto;font-weight:400;color:var(--muted);font-size:11px}
details.sec summary .chev{transition:transform .2s;color:var(--muted);font-size:10px}
details.sec[open] summary .chev{transform:rotate(90deg)}
details.sec ul{list-style:none;margin:2px 0 8px;padding:0 0 0 22px;border-left:1px solid var(--line);margin-left:20px}
details.sec li a{display:block;padding:5px 10px;border-radius:7px;color:var(--ink2);font-size:15px;line-height:1.35}
details.sec li a:hover{color:var(--ink);background:var(--panel)}
details.sec li a.active{color:var(--ink);background:var(--panel2);box-shadow:inset 2px 0 0 var(--accent)}
.scrim{display:none}

main{min-width:0;padding:0 0 80px}
.wrap{max-width:1180px;margin:0 auto;padding:28px 32px}

/* ---------- home ---------- */
.hero{position:relative;overflow:hidden;border-radius:22px;margin:24px 32px 0;padding:70px 48px 56px;min-height:360px;
  background:linear-gradient(180deg,#2b1b2e 0%,#5a2a36 38%,#b5544a 64%,#e2a35f 82%,#f1cc8a 100%);color:#fbf1df;box-shadow:var(--shadow);isolation:isolate}
.hero svg.scene{position:absolute;inset:auto 0 0 0;width:100%;height:62%;z-index:-1}
.hero .sun{position:absolute;right:12%;top:40%;width:170px;height:170px;border-radius:50%;background:radial-gradient(circle,#ffe3a8 0%,#f6b26b 55%,rgba(246,178,107,0) 72%);z-index:-2;opacity:.9}
.hero .eyebrow{font:600 12px var(--sans);letter-spacing:.28em;text-transform:uppercase;opacity:.85}
.hero h1{margin:.25em 0 .1em;font-size:clamp(34px,6vw,64px);line-height:1.05;font-weight:600;letter-spacing:.01em;text-shadow:0 2px 24px rgba(40,10,20,.45)}
.hero h1 em{display:block;font-style:italic;font-weight:400;font-size:.52em;opacity:.92;margin-top:.25em}
.hero p.sub{max-width:620px;font-size:18px;opacity:.94;margin:.8em 0 0;text-shadow:0 1px 12px rgba(40,10,20,.4)}
.hero blockquote{max-width:620px;margin:28px 0 0;padding:14px 18px;border-left:3px solid #fbe2b0;background:rgba(30,12,22,.32);border-radius:0 12px 12px 0;font-style:italic;font-size:16px;backdrop-filter:blur(2px)}
.hero blockquote cite{display:block;font-style:normal;font:12px var(--sans);letter-spacing:.14em;text-transform:uppercase;margin-top:8px;opacity:.8}
.hero .stats{display:flex;flex-wrap:wrap;gap:8px 18px;margin-top:22px;font:13px var(--sans);opacity:.9}
.hero .stats b{font-family:var(--serif);font-size:18px}
.petal{position:absolute;width:10px;height:8px;background:#ffd1d6;border-radius:8px 0 8px 0;opacity:.7;animation:fall linear infinite;z-index:-1}
@keyframes fall{from{transform:translate(0,-20px) rotate(0)}to{transform:translate(-120px,420px) rotate(360deg)}}
@media (prefers-reduced-motion:reduce){.petal{display:none}}

h2.band{display:flex;align-items:center;gap:14px;font-size:24px;font-weight:600;margin:46px 0 18px}
h2.band::after{content:"";flex:1;height:1px;background:linear-gradient(90deg,var(--line),transparent)}
h2.band .k{font-family:var(--cjk);color:var(--accent);font-size:22px}
.grid{display:grid;gap:16px}
.grid.quick{grid-template-columns:repeat(auto-fill,minmax(230px,1fr))}
.grid.isles{grid-template-columns:repeat(auto-fill,minmax(250px,1fr))}
.grid.cats{grid-template-columns:repeat(auto-fill,minmax(200px,1fr))}
.card{position:relative;display:flex;flex-direction:column;gap:6px;padding:20px;border-radius:16px;background:var(--panel);border:1px solid var(--line);color:var(--ink);transition:transform .18s,border-color .18s,box-shadow .18s;overflow:hidden}
.card:hover{transform:translateY(-3px);border-color:color-mix(in srgb,var(--accent2) 55%,var(--line));box-shadow:var(--shadow);color:var(--ink)}
.card .k{font-family:var(--cjk);font-size:30px;color:var(--accent);line-height:1}
.card h3{margin:6px 0 0;font-size:20px;line-height:1.25}
.card p{margin:0;color:var(--ink2);font:14px/1.55 var(--sans)}
.card .meta{margin-top:auto;padding-top:10px;font:11px var(--sans);letter-spacing:.1em;text-transform:uppercase;color:var(--accent2)}
.card.q{background:linear-gradient(160deg,var(--panel2),var(--panel))}
.card.q::before{content:"";position:absolute;inset:0 0 auto 0;height:3px;background:linear-gradient(90deg,var(--accent),var(--accent2))}
.card.isle .k{position:absolute;right:14px;top:10px;font-size:64px;opacity:.13;color:var(--accent2)}
.card.isle .num{font:600 11px var(--sans);letter-spacing:.2em;color:var(--accent)}
.card.cat{flex-direction:row;align-items:center;gap:14px;padding:16px}
.card.cat .k{font-size:26px}
.card.cat b{display:block;font-size:16px}
.card.cat span{font:12px var(--sans);color:var(--muted)}
.home-foot{margin-top:40px;display:flex;flex-wrap:wrap;gap:10px}
.btn{display:inline-flex;align-items:center;gap:8px;padding:10px 16px;border-radius:11px;border:1px solid var(--line);background:var(--panel);color:var(--ink);font:14px var(--sans);cursor:pointer}
.btn:hover{border-color:var(--accent2);color:var(--ink)}
.tagcloud{display:flex;flex-wrap:wrap;gap:8px}

/* ---------- artigo ---------- */
.article-grid{display:grid;grid-template-columns:minmax(0,1fr) 240px;gap:40px;align-items:start}
.crumbs{font:13px var(--sans);color:var(--muted);margin-bottom:14px;display:flex;flex-wrap:wrap;gap:6px;align-items:center}
.crumbs a{color:var(--ink2)}
.art-head h1{font-size:clamp(30px,4.6vw,46px);line-height:1.12;margin:0 0 10px;font-weight:600}
.art-head .lead{font-size:19px;color:var(--ink2);font-style:italic;margin:0 0 18px;max-width:760px}
.infobox{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:1px;background:var(--line);border:1px solid var(--line);border-radius:14px;overflow:hidden;margin:0 0 18px}
.infobox div{background:var(--panel);padding:10px 14px}
.infobox dt{font:600 10.5px var(--sans);letter-spacing:.16em;text-transform:uppercase;color:var(--accent2)}
.infobox dd{margin:2px 0 0;font-size:15px;line-height:1.4}
.tags{display:flex;flex-wrap:wrap;gap:6px;margin:0 0 26px}
.tag{display:inline-block;font:12px var(--sans);padding:3px 10px;border-radius:999px;border:1px solid var(--line);color:var(--ink2);background:var(--panel)}
.tag:hover{border-color:var(--accent2);color:var(--ink)}
.tag i{font-style:normal;color:var(--muted);margin-left:4px}
.article{max-width:780px}
.article h2{font-size:27px;margin:2em 0 .5em;padding-bottom:.25em;border-bottom:1px solid var(--line);line-height:1.25;scroll-margin-top:76px}
.article h3{font-size:21px;margin:1.6em 0 .4em;color:var(--ink);scroll-margin-top:76px}
.article h4{font:600 14px var(--sans);letter-spacing:.1em;text-transform:uppercase;color:var(--accent2);margin:1.6em 0 .4em}
.article p{margin:0 0 1.05em}
.article ul,.article ol{padding-left:1.4em;margin:0 0 1.1em}
.article li{margin:.35em 0}
.article ul li::marker{color:var(--accent)}
.article ol li::marker{color:var(--accent2);font-weight:600}
.article strong{color:color-mix(in srgb,var(--ink) 100%,#fff 10%);font-weight:650}
.article hr{border:0;height:24px;margin:2em 0;background:none;position:relative}
.article hr::after{content:"✿  ✿  ✿";position:absolute;inset:0;text-align:center;color:var(--accent);opacity:.55;letter-spacing:.4em;font-size:12px;line-height:24px}
.article blockquote{margin:1.3em 0;padding:14px 20px;border-left:3px solid var(--accent);background:linear-gradient(90deg,var(--panel),transparent);border-radius:0 12px 12px 0;color:var(--ink2)}
.article blockquote p:last-child{margin-bottom:0}
.article blockquote .attr{display:block;margin-top:6px;font-style:normal;font-size:.86em;color:var(--muted)}
.article blockquote.epigraph{font-size:18px;border-left-color:var(--accent2);margin-top:0}
.article code{font:.88em ui-monospace,SFMono-Regular,Menlo,monospace;background:var(--panel2);padding:1px 6px;border-radius:5px}
.article pre{overflow:auto;background:var(--panel);padding:14px;border-radius:10px;border:1px solid var(--line)}
.article pre code{background:none;padding:0}
a.wl{color:var(--link);border-bottom:1px dotted color-mix(in srgb,var(--link) 55%,transparent)}
a.wl:hover{color:var(--link-h);border-bottom-style:solid}
.wl-broken{color:var(--broken);border-bottom:1px dashed var(--broken);cursor:help}
.table-wrap{overflow-x:auto;-webkit-overflow-scrolling:touch;margin:1.3em 0 1.6em;border:1px solid var(--line);border-radius:12px;background:var(--panel)}
.table-wrap table{border-collapse:collapse;width:100%;min-width:560px;font:14.5px/1.5 var(--sans)}
.table-wrap th{background:var(--panel2);text-align:left;font-weight:600;font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:var(--accent2);position:sticky;top:0}
.table-wrap th,.table-wrap td{padding:10px 14px;border-bottom:1px solid var(--line);vertical-align:top}
.table-wrap tbody tr:last-child td{border-bottom:0}
.table-wrap tbody tr:nth-child(even) td{background:color-mix(in srgb,var(--panel2) 45%,transparent)}
.table-wrap tbody tr:hover td{background:var(--panel2)}

.toc{position:sticky;top:84px;font:14px/1.45 var(--sans);max-height:calc(100vh - 110px);overflow:auto;padding-left:16px;border-left:1px solid var(--line)}
.toc h4{margin:0 0 10px;font:600 11px var(--sans);letter-spacing:.18em;text-transform:uppercase;color:var(--muted)}
.toc a{display:block;padding:4px 0;color:var(--ink2)}
.toc a.l3{padding-left:14px;font-size:13px;color:var(--muted)}
.toc a:hover{color:var(--ink)}
.toc a.on{color:var(--accent2)}
.toc .side-meta{margin-top:22px;padding-top:14px;border-top:1px solid var(--line);color:var(--muted);font-size:12.5px}
.toc .side-meta button{margin-top:10px}

.backlinks{margin-top:56px;padding:24px;border-radius:18px;background:linear-gradient(160deg,var(--panel2),var(--panel));border:1px solid var(--line)}
.backlinks h2{display:flex;align-items:center;gap:12px;margin:0 0 4px;font-size:22px;border:0;padding:0}
.backlinks h2 .k{font-family:var(--cjk);color:var(--accent)}
.backlinks .hint{margin:0 0 16px;font:13px var(--sans);color:var(--muted)}
.bl-list{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:10px}
.bl-list a{display:block;padding:12px 14px;border-radius:12px;background:var(--bg2);border:1px solid var(--line);color:var(--ink)}
.bl-list a:hover{border-color:var(--accent2)}
.bl-list b{display:block;font-size:15.5px;line-height:1.3}
.bl-list span{display:block;font:11px var(--sans);letter-spacing:.08em;text-transform:uppercase;color:var(--accent2);margin-top:3px}
.related{margin-top:18px}
.related h3{font:600 12px var(--sans);letter-spacing:.16em;text-transform:uppercase;color:var(--muted);margin:0 0 10px}
.pager{display:flex;justify-content:space-between;gap:12px;margin-top:28px}
.pager a{flex:1;padding:14px 16px;border-radius:12px;border:1px solid var(--line);background:var(--panel);color:var(--ink);font-size:15px}
.pager a:hover{border-color:var(--accent2)}
.pager small{display:block;font:11px var(--sans);letter-spacing:.12em;text-transform:uppercase;color:var(--muted)}
.pager a.next{text-align:right}

/* ---------- listas (tag/busca/categoria) ---------- */
.listing h1{font-size:34px;margin:0 0 6px}
.listing .sub{color:var(--muted);font:14px var(--sans);margin:0 0 24px}
.rows{display:grid;gap:10px}
.rows a{display:block;padding:14px 18px;border-radius:12px;background:var(--panel);border:1px solid var(--line);color:var(--ink)}
.rows a:hover{border-color:var(--accent2)}
.rows b{font-size:18px}
.rows .c{font:11px var(--sans);letter-spacing:.1em;text-transform:uppercase;color:var(--accent2);margin-left:8px}
.rows p{margin:4px 0 0;font:14px/1.55 var(--sans);color:var(--ink2)}

/* ---------- pré-visualização ---------- */
.preview{position:fixed;z-index:60;max-width:340px;padding:14px 16px;border-radius:14px;background:var(--panel);border:1px solid var(--line);box-shadow:var(--shadow);pointer-events:none;opacity:0;transform:translateY(4px);transition:opacity .12s,transform .12s}
.preview.on{opacity:1;transform:none}
.preview b{display:block;font-size:17px;line-height:1.25}
.preview .c{font:11px var(--sans);letter-spacing:.1em;text-transform:uppercase;color:var(--accent2)}
.preview p{margin:6px 0 0;font:13.5px/1.55 var(--sans);color:var(--ink2)}

.foot{margin-top:60px;padding-top:20px;border-top:1px solid var(--line);font:13px var(--sans);color:var(--muted);text-align:center}
.totop{position:fixed;right:18px;bottom:18px;z-index:30;opacity:0;pointer-events:none;transition:opacity .2s}
.totop.on{opacity:1;pointer-events:auto}

/* ---------- responsivo ---------- */
@media (max-width:1100px){
  .article-grid{grid-template-columns:minmax(0,1fr)}
  .toc{display:none}
}
@media (max-width:860px){
  #menuBtn{display:grid}
  .layout{grid-template-columns:minmax(0,1fr)}
  .sidebar{position:fixed;top:58px;left:0;bottom:0;height:auto;width:min(86vw,320px);z-index:50;background:var(--bg2);transform:translateX(-102%);transition:transform .25s ease;box-shadow:var(--shadow)}
  body.nav-open .sidebar{transform:none}
  body.nav-open .scrim{display:block;position:fixed;inset:58px 0 0 0;background:rgba(0,0,0,.45);z-index:45}
  .wrap{padding:20px 16px}
  .hero{margin:16px 16px 0;padding:44px 22px 36px;min-height:0;border-radius:18px}
  .hero .sun{width:110px;height:110px;right:6%;top:46%}
  .brand small{display:none}
  .search kbd{display:none}
  .search input{padding-right:12px}
  body{font-size:16.5px}
}
@media (max-width:520px){
  .brand span.t{display:none}
  .grid.quick,.grid.isles{grid-template-columns:1fr}
  .pager{flex-direction:column}
}
@media print{
  .topbar,.sidebar,.toc,.backlinks,.pager,.totop{display:none!important}
  .layout{display:block}
  body{background:#fff;color:#000}
}
</style>
</head>
<body>
<header class="topbar">
  <button class="iconbtn" id="menuBtn" aria-label="Abrir menu" aria-controls="sidebar" aria-expanded="false">☰</button>
  <a class="brand" href="#" aria-label="Página inicial">
    <span class="seal">桜</span>
    <span><small>Enciclopédia</small><span class="t">Kozakura</span></span>
  </a>
  <div class="search" role="search">
    <span class="glass" aria-hidden="true">⌕</span>
    <input id="q" type="search" placeholder="Buscar verbetes, tags, nomes…" autocomplete="off" aria-label="Buscar na wiki" aria-controls="results">
    <kbd>/</kbd>
    <div class="results" id="results" role="listbox"></div>
  </div>
  <button class="iconbtn" id="themeBtn" aria-label="Alternar tema claro/escuro" title="Alternar tema">◐</button>
</header>

<div class="layout">
  <nav class="sidebar" id="sidebar" aria-label="Navegação da wiki"></nav>
  <div class="scrim" id="scrim"></div>
  <main id="main" tabindex="-1"></main>
</div>

<div class="preview" id="preview" role="tooltip"></div>
<button class="iconbtn totop" id="totop" aria-label="Voltar ao topo">↑</button>

<script id="wiki-data" type="application/json">__DATA__</script>
<script>
(function(){
"use strict";
var DATA = JSON.parse(document.getElementById("wiki-data").textContent);
var A = DATA.articles, SECTIONS = DATA.sections;
var ORDER = []; SECTIONS.forEach(function(s){ ORDER = ORDER.concat(s.items); });
var $ = function(s, r){ return (r||document).querySelector(s); };
var main = $("#main"), sidebar = $("#sidebar");

function esc(s){ return String(s).replace(/[&<>"']/g, function(c){ return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]; }); }
function fold(s){ return String(s).normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase(); }
function store(k, v){ try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); } catch(e){ return null; } }

/* ---------- tema ---------- */
var root = document.documentElement;
var savedTheme = store("kz-theme");
if (savedTheme) root.setAttribute("data-theme", savedTheme);
$("#themeBtn").addEventListener("click", function(){
  var t = root.getAttribute("data-theme") === "light" ? "dark" : "light";
  root.setAttribute("data-theme", t); store("kz-theme", t);
});

/* ---------- tags ---------- */
var TAGS = {};
Object.keys(A).forEach(function(slug){ A[slug].tags.forEach(function(t){ (TAGS[t] = TAGS[t] || []).push(slug); }); });
function byTitle(a, b){ return A[a].title.localeCompare(A[b].title, "pt"); }

/* ---------- sidebar ---------- */
var openState = {};
try { openState = JSON.parse(store("kz-nav") || "{}") || {}; } catch(e){ openState = {}; }
function buildSidebar(){
  var h = '<a class="home-link" href="#" data-home="1"><span style="font-family:var(--cjk);color:var(--accent)">桜</span> Página Inicial</a>';
  h += '<div class="nav-tools"><button type="button" id="randBtn" title="Abrir um verbete aleatório">⚄ Aleatório</button><button type="button" id="tagsBtn">#&nbsp;Tags</button><button type="button" id="collapseBtn" title="Recolher/expandir seções">⇕</button></div>';
  SECTIONS.forEach(function(s){
    var open = openState[s.id] !== undefined ? openState[s.id] : true;
    h += '<details class="sec" data-sec="' + s.id + '"' + (open ? " open" : "") + '><summary><span class="chev">▶</span><span class="k">' + s.icon + '</span>' + esc(s.label) + '<span class="c">' + s.items.length + '</span></summary><ul>';
    s.items.forEach(function(slug){ h += '<li><a href="#' + slug + '" data-slug="' + slug + '">' + esc(A[slug].title) + '</a></li>'; });
    h += '</ul></details>';
  });
  sidebar.innerHTML = h;
  sidebar.querySelectorAll("details.sec").forEach(function(d){
    d.addEventListener("toggle", function(){ openState[d.getAttribute("data-sec")] = d.open; store("kz-nav", JSON.stringify(openState)); });
  });
  $("#randBtn").addEventListener("click", randomArticle);
  $("#tagsBtn").addEventListener("click", function(){ location.hash = "tags"; });
  $("#collapseBtn").addEventListener("click", function(){
    var ds = sidebar.querySelectorAll("details.sec"), anyOpen = Array.prototype.some.call(ds, function(d){ return d.open; });
    ds.forEach(function(d){ d.open = !anyOpen; });
  });
}
function markActive(slug){
  sidebar.querySelectorAll("a.active").forEach(function(a){ a.classList.remove("active"); });
  var el = slug ? sidebar.querySelector('a[data-slug="' + slug + '"]') : sidebar.querySelector("a[data-home]");
  if (el){
    el.classList.add("active");
    var d = el.closest("details"); if (d && !d.open) d.open = true;
    var r = el.getBoundingClientRect(), sr = sidebar.getBoundingClientRect();
    if (r.top < sr.top || r.bottom > sr.bottom) el.scrollIntoView({block:"center"});
  }
}
function randomArticle(){
  var keys = Object.keys(A), cur = location.hash.slice(1), s;
  do { s = keys[Math.floor(Math.random() * keys.length)]; } while (s === cur && keys.length > 1);
  location.hash = s;
}

/* ---------- menu móvel ---------- */
var menuBtn = $("#menuBtn");
function setNav(open){ document.body.classList.toggle("nav-open", open); menuBtn.setAttribute("aria-expanded", open); }
menuBtn.addEventListener("click", function(){ setNav(!document.body.classList.contains("nav-open")); });
$("#scrim").addEventListener("click", function(){ setNav(false); });

/* ---------- home ---------- */
function petals(n){ var h = ""; for (var i = 0; i < n; i++){ h += '<span class="petal" style="left:' + (10 + Math.random()*90).toFixed(1) + '%;top:' + (-10 + Math.random()*20).toFixed(1) + '%;animation-duration:' + (9 + Math.random()*9).toFixed(1) + 's;animation-delay:-' + (Math.random()*14).toFixed(1) + 's"></span>'; } return h; }
function renderHome(){
  document.title = "Kozakura — Lore Homebrew do Forgotten Realms";
  var total = Object.keys(A).length, words = 0, links = 0;
  Object.keys(A).forEach(function(k){ words += A[k].words; links += A[k].links.length; });
  var h = '<section class="hero">' + petals(14) +
    '<div class="sun"></div>' +
    '<svg class="scene" viewBox="0 0 1200 300" preserveAspectRatio="none" aria-hidden="true">' +
      '<path d="M0 190 L120 130 L210 170 L330 80 L430 160 L520 120 L640 175 L760 95 L880 150 L980 110 L1100 160 L1200 130 L1200 300 L0 300Z" fill="rgba(60,22,40,.55)"/>' +
      '<path d="M0 230 L90 200 L180 220 L300 170 L400 215 L520 190 L620 225 L740 180 L860 220 L960 195 L1080 225 L1200 200 L1200 300 L0 300Z" fill="rgba(36,14,28,.75)"/>' +
      '<g fill="rgba(24,8,18,.92)"><rect x="840" y="150" width="8" height="90"/><rect x="900" y="150" width="8" height="90"/><rect x="822" y="140" width="104" height="9" rx="3"/><rect x="830" y="160" width="88" height="6"/></g>' +
      '<path d="M0 255 Q300 240 600 258 T1200 250 L1200 300 L0 300Z" fill="rgba(18,6,14,.95)"/>' +
    '</svg>' +
    '<div class="eyebrow">Enciclopédia da campanha · D&amp;D</div>' +
    '<h1>Kozakura<em>Lore Homebrew do Forgotten Realms</em></h1>' +
    '<p class="sub">Sete ilhas suspensas entre a memória de uma era dourada e o presságio da guerra civil — onde a poesia da corte imperial encontra o aço dos clãs samurais, e os yōkai voltam a marchar nas noites sem lua.</p>' +
    '<blockquote>“O som do sino de Gion Shōja ecoa a impermanência de todas as coisas; a cor das flores de sāla revela a verdade de que o próspero há de declinar.”<cite>— Heike Monogatari</cite></blockquote>' +
    '<div class="stats"><span><b>' + total + '</b> verbetes</span><span><b>7</b> ilhas</span><span><b>' + links + '</b> conexões</span><span><b>' + Math.round(words/1000) + ' mil</b> palavras de lore</span></div>' +
  '</section><div class="wrap">';

  h += '<h2 class="band"><span class="k">門</span>Acesso Rápido</h2><div class="grid quick">';
  DATA.home.quick.forEach(function(q){
    if (!q.slug || !A[q.slug]) return;
    h += '<a class="card q" href="#' + q.slug + '"><span class="k">' + q.icon + '</span><h3>' + esc(q.label) + '</h3><p>' + esc(q.desc) + '</p><span class="meta">' + esc(A[q.slug].category) + '</span></a>';
  });
  h += '</div>';

  h += '<h2 class="band"><span class="k">島</span>As Sete Ilhas de Kozakura</h2><div class="grid isles">';
  DATA.home.islands.forEach(function(it, i){
    var a = A[it.slug];
    h += '<a class="card isle" href="#' + it.slug + '"><span class="k">' + it.kanji + '</span><span class="num">ILHA ' + ["I","II","III","IV","V","VI","VII"][i] + '</span><h3>' + esc(a.title) + '</h3><p>' + esc(a.summary) + '</p><span class="meta">Mencionada em ' + a.backlinks.length + ' verbetes</span></a>';
  });
  h += '</div>';

  h += '<h2 class="band"><span class="k">書</span>Explorar por Categoria</h2><div class="grid cats">';
  SECTIONS.forEach(function(s){
    h += '<a class="card cat" href="#categoria/' + s.id + '"><span class="k">' + s.icon + '</span><div><b>' + esc(s.label) + '</b><span>' + s.items.length + ' verbete' + (s.items.length === 1 ? '' : 's') + '</span></div></a>';
  });
  h += '</div>';

  var hubs = Object.keys(A).sort(function(a, b){ return A[b].backlinks.length - A[a].backlinks.length; }).slice(0, 8);
  h += '<h2 class="band"><span class="k">縁</span>Os Mais Citados</h2><div class="rows">';
  hubs.forEach(function(s){ h += rowHtml(s, A[s].backlinks.length + " menções"); });
  h += '</div>';

  h += '<div class="home-foot"><button class="btn" type="button" id="homeRand">⚄ Verbete aleatório</button><a class="btn" href="#tags"># Todas as tags</a></div>';
  h += footer() + '</div>';
  main.innerHTML = h;
  $("#homeRand").addEventListener("click", randomArticle);
}
function footer(){ return '<div class="foot">Kozakura — Lore Homebrew do Forgotten Realms · ' + Object.keys(A).length + ' verbetes · cenário de campanha para Dungeons &amp; Dragons</div>'; }
function rowHtml(slug, extra){
  var a = A[slug];
  return '<a href="#' + slug + '" data-slug="' + slug + '"><b>' + esc(a.title) + '</b><span class="c">' + esc(extra || a.category) + '</span><p>' + esc(a.summary) + '</p></a>';
}

/* ---------- artigo ---------- */
var tocObserver = null;
function renderArticle(slug, section){
  var a = A[slug];
  document.title = a.title + " · Kozakura";
  var sec = SECTIONS.filter(function(s){ return s.items.indexOf(slug) >= 0; })[0];
  var h = '<div class="wrap"><div class="article-grid"><div>';
  h += '<nav class="crumbs" aria-label="Trilha"><a href="#">Início</a><span>›</span>' + (sec ? '<a href="#categoria/' + sec.id + '">' + esc(sec.label) + '</a><span>›</span>' : '') + '<span>' + esc(a.title) + '</span></nav>';
  h += '<header class="art-head"><h1>' + esc(a.title) + '</h1>';
  if (a.summary) h += '<p class="lead">' + esc(a.summary) + '</p>';
  h += '<dl class="infobox">';
  [["Categoria", a.category], ["Região", a.region], ["Era", a.era]].forEach(function(p){ if (p[1]) h += '<div><dt>' + p[0] + '</dt><dd>' + esc(p[1]) + '</dd></div>'; });
  h += '<div><dt>Conexões</dt><dd>' + a.links.length + ' saídas · ' + a.backlinks.length + ' entradas</dd></div></dl>';
  if (a.tags.length){
    h += '<div class="tags">';
    a.tags.forEach(function(t){ h += '<a class="tag" href="#tag/' + encodeURIComponent(t) + '">#' + esc(t) + '<i>' + TAGS[t].length + '</i></a>'; });
    h += '</div>';
  }
  h += '</header><article class="article">' + a.html + '</article>';

  h += '<section class="backlinks" aria-labelledby="bl-h"><h2 id="bl-h"><span class="k">縁</span>Mencionado em</h2>';
  if (a.backlinks.length){
    h += '<p class="hint">' + a.backlinks.length + ' verbete' + (a.backlinks.length > 1 ? 's citam' : ' cita') + ' “' + esc(a.title) + '”.</p><div class="bl-list">';
    a.backlinks.forEach(function(s){ h += '<a href="#' + s + '" data-slug="' + s + '"><b>' + esc(A[s].title) + '</b><span>' + esc(A[s].category) + '</span></a>'; });
    h += '</div>';
  } else {
    h += '<p class="hint">Nenhum outro verbete cita esta página ainda.</p>';
  }
  var related = relatedTo(slug);
  if (related.length){
    h += '<div class="related"><h3>Veja também (tags em comum)</h3><div class="tagcloud">';
    related.forEach(function(s){ h += '<a class="tag" href="#' + s + '" data-slug="' + s + '">' + esc(A[s].title) + '</a>'; });
    h += '</div></div>';
  }
  h += '</section>';

  var idx = ORDER.indexOf(slug), prev = ORDER[idx - 1], next = ORDER[idx + 1];
  h += '<nav class="pager" aria-label="Verbetes vizinhos">' +
    (prev ? '<a href="#' + prev + '" data-slug="' + prev + '"><small>← Anterior</small>' + esc(A[prev].title) + '</a>' : '<span></span>') +
    (next ? '<a class="next" href="#' + next + '" data-slug="' + next + '"><small>Próximo →</small>' + esc(A[next].title) + '</a>' : '<span></span>') + '</nav>';
  h += footer() + '</div>';

  h += '<aside class="toc" aria-label="Sumário">';
  if (a.toc.length){
    h += '<h4>Nesta página</h4>';
    a.toc.forEach(function(t){ h += '<a href="#' + slug + '/' + t.id + '" class="l' + t.level + '" data-id="' + t.id + '">' + esc(t.text) + '</a>'; });
  }
  h += '<div class="side-meta">' + a.words.toLocaleString("pt-BR") + ' palavras · ~' + Math.max(1, Math.round(a.words / 220)) + ' min de leitura<br><span style="opacity:.75">' + esc(a.file) + '</span><br><button class="btn" type="button" id="copyLink">⧉ Copiar link</button></div></aside>';
  h += '</div></div>';
  main.innerHTML = h;

  var cb = $("#copyLink");
  if (cb) cb.addEventListener("click", function(){
    var url = location.href.split("#")[0] + "#" + slug;
    var done = function(){ cb.textContent = "✓ Link copiado"; setTimeout(function(){ cb.textContent = "⧉ Copiar link"; }, 1600); };
    if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(url).then(done, function(){ prompt("Link do verbete:", url); });
    else prompt("Link do verbete:", url);
  });

  if (tocObserver) tocObserver.disconnect();
  if ("IntersectionObserver" in window && a.toc.length){
    var links = main.querySelectorAll(".toc a[data-id]");
    tocObserver = new IntersectionObserver(function(entries){
      entries.forEach(function(e){
        if (e.isIntersecting){
          links.forEach(function(l){ l.classList.toggle("on", l.getAttribute("data-id") === e.target.id); });
        }
      });
    }, {rootMargin:"-70px 0px -70% 0px"});
    main.querySelectorAll(".article h2[id], .article h3[id]").forEach(function(el){ tocObserver.observe(el); });
  }
  if (section){
    var target = document.getElementById(section);
    if (target){ target.scrollIntoView(); return true; }
  }
  return false;
}
function relatedTo(slug){
  var a = A[slug], score = {};
  var linked = {}; a.links.concat(a.backlinks).forEach(function(s){ linked[s] = 1; });
  a.tags.forEach(function(t){
    if (TAGS[t].length > 20) return; // tags muito genéricas
    TAGS[t].forEach(function(s){ if (s !== slug && !linked[s]) score[s] = (score[s] || 0) + 1; });
  });
  return Object.keys(score).sort(function(x, y){ return score[y] - score[x] || byTitle(x, y); }).slice(0, 8);
}

/* ---------- listagens ---------- */
function renderTag(tag){
  var items = (TAGS[tag] || []).slice().sort(byTitle);
  document.title = "#" + tag + " · Kozakura";
  var h = '<div class="wrap listing"><nav class="crumbs"><a href="#">Início</a><span>›</span><a href="#tags">Tags</a><span>›</span><span>#' + esc(tag) + '</span></nav>';
  h += '<h1>#' + esc(tag) + '</h1><p class="sub">' + items.length + ' verbete' + (items.length === 1 ? '' : 's') + ' com esta tag.</p><div class="rows">';
  items.forEach(function(s){ h += rowHtml(s); });
  if (!items.length) h += '<p>Nenhum verbete com esta tag.</p>';
  main.innerHTML = h + '</div>' + footer() + '</div>';
}
function renderTags(){
  document.title = "Tags · Kozakura";
  var names = Object.keys(TAGS).sort(function(a, b){ return TAGS[b].length - TAGS[a].length || a.localeCompare(b, "pt"); });
  var h = '<div class="wrap listing"><nav class="crumbs"><a href="#">Início</a><span>›</span><span>Tags</span></nav><h1>Todas as tags</h1><p class="sub">' + names.length + ' tags extraídas do frontmatter dos verbetes.</p><div class="tagcloud">';
  names.forEach(function(t){ h += '<a class="tag" href="#tag/' + encodeURIComponent(t) + '" style="font-size:' + Math.min(17, 11.5 + TAGS[t].length * 0.35).toFixed(1) + 'px">#' + esc(t) + '<i>' + TAGS[t].length + '</i></a>'; });
  main.innerHTML = h + '</div>' + footer() + '</div>';
}
function renderCategory(id){
  var s = SECTIONS.filter(function(x){ return x.id === id; })[0];
  if (!s) return renderNotFound(id);
  document.title = s.label + " · Kozakura";
  var h = '<div class="wrap listing"><nav class="crumbs"><a href="#">Início</a><span>›</span><span>' + esc(s.label) + '</span></nav><h1><span style="font-family:var(--cjk);color:var(--accent)">' + s.icon + '</span> ' + esc(s.label) + '</h1><p class="sub">' + s.items.length + ' verbetes nesta seção.</p><div class="rows">';
  s.items.forEach(function(slug){ h += rowHtml(slug); });
  main.innerHTML = h + '</div>' + footer() + '</div>';
}
function renderSearchPage(q){
  document.title = "Busca: " + q + " · Kozakura";
  var res = search(q, 200);
  var h = '<div class="wrap listing"><nav class="crumbs"><a href="#">Início</a><span>›</span><span>Busca</span></nav><h1>Resultados para “' + esc(q) + '”</h1><p class="sub">' + res.length + ' verbete' + (res.length === 1 ? '' : 's') + ' encontrado' + (res.length === 1 ? '' : 's') + '.</p><div class="rows">';
  res.forEach(function(r){ h += '<a href="#' + r.slug + '"><b>' + highlight(A[r.slug].title, r.terms) + '</b><span class="c">' + esc(A[r.slug].category) + '</span><p>' + snippet(r.slug, r.terms) + '</p></a>'; });
  main.innerHTML = h + '</div>' + footer() + '</div>';
}
function renderNotFound(slug){
  document.title = "Não encontrado · Kozakura";
  main.innerHTML = '<div class="wrap listing"><h1>Verbete não encontrado</h1><p class="sub">Nenhuma página corresponde a “' + esc(slug) + '”.</p><p><a class="btn" href="#">← Voltar à página inicial</a></p></div>';
}

/* ---------- busca ---------- */
var IDX = Object.keys(A).map(function(slug){
  var a = A[slug];
  return { slug: slug, title: fold(a.title), summary: fold(a.summary), tags: fold(a.tags.join(" ")), meta: fold([a.category, a.region, a.era].join(" ")), text: fold(a.text) };
});
function search(q, limit){
  var terms = fold(q).split(/\s+/).filter(function(t){ return t.length > 0; });
  if (!terms.length) return [];
  var out = [];
  IDX.forEach(function(d){
    var score = 0, ok = true;
    terms.forEach(function(t){
      var s = 0;
      if (d.title === t) s += 120;
      if (d.title.indexOf(t) === 0) s += 40;
      if (d.title.indexOf(t) >= 0) s += 30;
      if (d.tags.indexOf(t) >= 0) s += 14;
      if (d.summary.indexOf(t) >= 0) s += 10;
      if (d.meta.indexOf(t) >= 0) s += 6;
      var c = 0, p = d.text.indexOf(t);
      while (p >= 0 && c < 25){ c++; p = d.text.indexOf(t, p + t.length); }
      s += Math.min(c, 25) * 1.2;
      if (!s) ok = false;
      score += s;
    });
    if (ok) out.push({ slug: d.slug, score: score + A[d.slug].backlinks.length * 0.05, terms: terms });
  });
  out.sort(function(a, b){ return b.score - a.score; });
  return out.slice(0, limit || 10);
}
function highlight(str, terms){
  var f = fold(str), marks = [];
  terms.forEach(function(t){ var p = f.indexOf(t); while (p >= 0){ marks.push([p, p + t.length]); p = f.indexOf(t, p + t.length); } });
  if (!marks.length) return esc(str);
  marks.sort(function(a, b){ return a[0] - b[0]; });
  var res = "", last = 0;
  marks.forEach(function(m){ if (m[0] < last) return; res += esc(str.slice(last, m[0])) + "<mark>" + esc(str.slice(m[0], m[1])) + "</mark>"; last = m[1]; });
  return res + esc(str.slice(last));
}
function snippet(slug, terms){
  var a = A[slug], fs = fold(a.summary);
  if (terms.some(function(t){ return fs.indexOf(t) >= 0; })) return highlight(a.summary, terms);
  var ft = fold(a.text), pos = -1;
  terms.some(function(t){ pos = ft.indexOf(t); return pos >= 0; });
  if (pos < 0) return esc(a.summary);
  var st = Math.max(0, pos - 70), en = Math.min(a.text.length, pos + 130);
  return (st > 0 ? "…" : "") + highlight(a.text.slice(st, en), terms) + (en < a.text.length ? "…" : "");
}
var q = $("#q"), results = $("#results"), sel = -1;
function showResults(){
  var v = q.value.trim();
  if (!v){ results.classList.remove("open"); results.innerHTML = ""; return; }
  var res = search(v, 8), h = "";
  if (!res.length) h = '<div class="empty">Nada encontrado para “' + esc(v) + '”.</div>';
  res.forEach(function(r, i){
    h += '<a href="#' + r.slug + '" role="option" data-i="' + i + '"><span class="rt">' + highlight(A[r.slug].title, r.terms) + '</span><span class="rc">' + esc(A[r.slug].category) + '</span><span class="rs">' + snippet(r.slug, r.terms) + '</span></a>';
  });
  if (res.length) h += '<a class="more" href="#busca/' + encodeURIComponent(v) + '">Ver todos os resultados ↵</a>';
  results.innerHTML = h; results.classList.add("open"); sel = -1;
}
q.addEventListener("input", showResults);
q.addEventListener("focus", showResults);
q.addEventListener("keydown", function(e){
  var items = results.querySelectorAll("a");
  if (e.key === "ArrowDown" || e.key === "ArrowUp"){
    e.preventDefault(); if (!items.length) return;
    sel = (sel + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
    items.forEach(function(a, i){ a.classList.toggle("sel", i === sel); });
    items[sel].scrollIntoView({block:"nearest"});
  } else if (e.key === "Enter"){
    e.preventDefault();
    if (sel >= 0 && items[sel]) location.hash = items[sel].getAttribute("href").slice(1);
    else if (q.value.trim()) location.hash = "busca/" + encodeURIComponent(q.value.trim());
    closeSearch();
  } else if (e.key === "Escape"){ closeSearch(); q.blur(); }
});
results.addEventListener("click", function(){ closeSearch(); });
function closeSearch(){ results.classList.remove("open"); }
document.addEventListener("click", function(e){ if (!e.target.closest(".search")) closeSearch(); });
document.addEventListener("keydown", function(e){
  if (e.key === "/" && document.activeElement !== q && !/input|textarea/i.test(document.activeElement.tagName)){ e.preventDefault(); q.focus(); q.select(); }
  if (e.key === "Escape") setNav(false);
});

/* ---------- pré-visualização ao passar o mouse ---------- */
var pv = $("#preview"), pvTimer = null;
if (window.matchMedia && window.matchMedia("(hover:hover)").matches){
  main.addEventListener("mouseover", function(e){
    var a = e.target.closest("a.wl");
    if (!a) return;
    var s = a.getAttribute("data-slug"); if (!A[s]) return;
    clearTimeout(pvTimer);
    pvTimer = setTimeout(function(){
      pv.innerHTML = '<span class="c">' + esc(A[s].category) + (A[s].region ? ' · ' + esc(A[s].region) : '') + '</span><b>' + esc(A[s].title) + '</b><p>' + esc(A[s].summary) + '</p>';
      var r = a.getBoundingClientRect(), w = Math.min(340, window.innerWidth - 24);
      pv.style.left = Math.max(12, Math.min(r.left, window.innerWidth - w - 12)) + "px";
      pv.style.top = "0px"; pv.classList.add("on");
      var ph = pv.offsetHeight;
      pv.style.top = (r.bottom + ph + 12 < window.innerHeight ? r.bottom + 8 : r.top - ph - 8) + "px";
    }, 280);
  });
  main.addEventListener("mouseout", function(e){ if (e.target.closest("a.wl")){ clearTimeout(pvTimer); pv.classList.remove("on"); } });
}

/* ---------- topo ---------- */
var totop = $("#totop");
window.addEventListener("scroll", function(){ pv.classList.remove("on"); totop.classList.toggle("on", window.scrollY > 700); }, {passive:true});
totop.addEventListener("click", function(){ window.scrollTo({top:0}); });

/* ---------- roteador (hash) ---------- */
function route(){
  var raw = location.hash.replace(/^#\/?/, "");
  var hash; try { hash = decodeURIComponent(raw); } catch(e){ hash = raw; }
  clearTimeout(pvTimer); pv.classList.remove("on"); closeSearch(); setNav(false);
  var scrolled = false;
  if (!hash){ renderHome(); markActive(null); }
  else if (hash === "tags"){ renderTags(); markActive("__none"); }
  else if (hash.indexOf("tag/") === 0){ renderTag(hash.slice(4)); markActive("__none"); }
  else if (hash.indexOf("categoria/") === 0){ renderCategory(hash.slice(10)); markActive("__none"); }
  else if (hash.indexOf("busca/") === 0){ var term = hash.slice(6); q.value = term; renderSearchPage(term); markActive("__none"); }
  else {
    var parts = hash.split("/"), slug = parts[0].toLowerCase();
    if (A[slug]){ scrolled = renderArticle(slug, parts[1]); markActive(slug); }
    else { renderNotFound(hash); markActive("__none"); }
  }
  if (!scrolled) window.scrollTo(0, 0);
}
// sumário: rolar para a seção sem perder o histórico do verbete
main.addEventListener("click", function(e){
  var t = e.target.closest(".toc a[data-id]");
  if (!t) return;
  e.preventDefault();
  var el = document.getElementById(t.getAttribute("data-id"));
  if (el){ el.scrollIntoView({behavior:"smooth"}); history.replaceState(null, "", t.getAttribute("href")); }
});
buildSidebar();
window.addEventListener("hashchange", route);
route();
})();
</script>
</body>
</html>
"""


if __name__ == "__main__":
    build()
