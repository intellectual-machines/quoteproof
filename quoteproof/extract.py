"""Pull citations (a link and the quoted words beside it) out of an article.

Reads a CSV list, Markdown, HTML and plain text. The rule: a quote ("...") in the
same sentence as a link is treated as words the writer says that page contains.
Quotes with no link beside them are returned too, so nothing is skipped silently.
"""
from __future__ import annotations

import csv
import io
import re
from html.parser import HTMLParser
from typing import List, NamedTuple, Tuple
from urllib.parse import urljoin

from .core import Citation, is_doi

QUOTE_RE = re.compile(r'"([^"\u201c\u201d]{3,1500})"|\u201c([^\u201c\u201d]{3,1500})\u201d|\u00ab([^\u00ab\u00bb]{3,1500})\u00bb')
URL_RE = re.compile(r'https?://(?:[^\s<>()\[\]"\'\u201c\u201d]|\([^\s()]*\))+')
DOI_RE = re.compile(r'\b10\.\d{4,9}/[^\s"<>\u201d]+')
MD_LINK = re.compile(r'(!?)\[((?:[^\[\]]|\[[^\[\]]*\])*)\]\(\s*<?((?:[^()\s<>]|\([^()\s]*\))+)>?(?:\s+"[^"]*"|\s+\'[^\']*\')?\s*\)')
MD_REFDEF = re.compile(r'^[ \t]{0,3}\[\^?([^\]\n]+)\]:?[ \t]+(?:[^\n]*?)(<?https?://[^\s>]+>?|10\.\d{4,9}/\S+)[^\n]*$', re.M)
MD_REFUSE = re.compile(r'\[([^\[\]]+)\]\[([^\[\]]*)\]|\[\^?([^\[\]]+)\](?!\()')
MD_CODE = re.compile(r'^(```|~~~).*?^\1[^\n]*$|`[^`\n]+`', re.M | re.S)
BLOCK_SPLIT = re.compile(r'\n\s*\n|\n(?=\s*(?:[-*+]|\d+[.)]|#{1,6}|\|)\s)')
SENT_SPLIT = re.compile(r'(?<=[.!?])["\u201d\u00bb)\]]*\s+(?=["\u201c\u00ab(\[]*[^\W\d_a-z]|["\u201c\u00ab(\[]*\d|[\[(])')
TRAIL = ".,;:!?'\""


class Link(NamedTuple):
    start: int
    end: int
    url: str


class Extracted(NamedTuple):
    citations: List[Citation]
    unlinked: List[str]          # quotes with no link beside them


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def _quotes(text: str) -> List[Tuple[int, int, str]]:
    out = []
    for m in QUOTE_RE.finditer(text):
        q = _clean(m.group(1) or m.group(2) or m.group(3) or "")
        # one-word quotes are nearly always scare quotes; CJK has no spaces
        if len(q.split()) >= 2 or re.search(r"[\u3040-\u30ff\u3400-\u9fff]{4}", q):
            out.append((m.start(), m.end(), q))
    return out


def _sentences(text: str, links: List[Link]) -> List[Tuple[int, int]]:
    """Sentence spans. Quotes and links are masked first, so neither is ever cut in two."""
    masked = list(text)
    spans = [(m.start() + 1, m.end() - 1) for m in QUOTE_RE.finditer(text)] + [(l.start, l.end) for l in links]
    for a, b in spans:
        # keep a full stop that ends a quote: it can end the sentence
        for i in range(a, b - 1 if b - a > 1 and text[b - 1] in ".!?" else b):
            masked[i] = "x"
    m = "".join(masked)
    cuts = [0] + [x.end() for x in SENT_SPLIT.finditer(m)] + [len(text)]
    out: List[Tuple[int, int]] = []
    for a, b in zip(cuts, cuts[1:]):
        # "He said so. [1] Then ..." and "... said so. (Source) Then ...": a bracketed or
        # numbered link that opens a sentence belongs to the sentence before it
        while out:
            l = next((x for x in links if a <= x.start < b), None)
            if not l or re.search(r"\w", text[a:l.start]):
                break
            tail = re.match(r"[\s)\].,;]*", text[l.end:b]).end()
            alone = not re.search(r"\w", text[l.end:b])
            if not (alone or re.search(r"[(\[]", text[a:l.start]) or text[l.start:l.end].strip("[]^").isdigit()):
                break
            a = l.end + tail
            out[-1] = (out[-1][0], a)
        if b > a:
            out.append((a, b))
    return out


def _collect(text: str, links: List[Link], cites: List[Citation], unlinked: List[str]) -> None:
    quotes = _quotes(text)
    links = sorted(set(links))
    for a, b in _sentences(text, links):
        ls = [l for l in links if a <= l.start < b]
        qs = [q for q in quotes if a <= q[0] < b]
        if not ls:
            unlinked.extend(q for _, _, q in qs)
            continue
        ctx = _clean(text[a:b])[:300]
        urls = list(dict.fromkeys(l.url for l in ls))
        given = {u: [] for u in urls}
        also = {u: {} for u in urls}
        for qa, qb, q in qs:
            # prefer the link around the quote, then the next one after it, then the last one before it
            near = next((l for l in ls if l.start < qb and l.end > qa), None) \
                or next((l for l in ls if l.start >= qb), None) or ls[-1]
            given[near.url].append(q)
            if len(urls) > 1:
                also[near.url][q] = [u for u in urls if u != near.url]
        for u in urls:
            cites.append(Citation(id="", url=u, phrases=given[u], context=ctx, also=also[u]))


def _merge(cites: List[Citation]) -> List[Citation]:
    """One entry per URL; quotes combined, order kept."""
    seen = {}
    for c in cites:
        k = c.url
        if k not in seen:
            seen[k] = c
            continue
        s = seen[k]
        if c.phrases and not s.phrases:
            s.context = c.context
        s.phrases += [p for p in c.phrases if p not in s.phrases]
        for p, us in c.also.items():
            s.also[p] = list(dict.fromkeys(s.also.get(p, []) + us))
    out = list(seen.values())
    for i, c in enumerate(out, 1):
        c.id = str(i)
    return out


def from_csv(text: str) -> Extracted:
    out = []
    for i, row in enumerate(csv.DictReader(io.StringIO(text)), 1):
        url = (row.get("url") or "").strip()
        if url:
            phrases = [x.strip() for x in (row.get("phrases") or "").split("||") if x.strip()]
            out.append(Citation(id=(row.get("id") or str(i)).strip(), url=url, phrases=phrases))
    ids = {}
    merged = []
    for c in out:                       # the same URL twice: keep the first id
        if c.url in ids:
            ids[c.url].phrases += [p for p in c.phrases if p not in ids[c.url].phrases]
        else:
            ids[c.url] = c
            merged.append(c)
    return Extracted(merged, [])


def _good(u: str) -> bool:
    return u.startswith(("http://", "https://")) or is_doi(u)


def from_markdown(text: str) -> Extracted:
    text = MD_CODE.sub(lambda m: " " * 3, text.replace("\r\n", "\n"))
    refs = {k.strip().lower(): v.strip("<>").rstrip(TRAIL) for k, v in MD_REFDEF.findall(text)}
    body = MD_REFDEF.sub("", text)
    cites: List[Citation] = []
    unlinked: List[str] = []
    for block in BLOCK_SPLIT.split(body):
        block = re.sub(r"^\s*>\s?", "", block, flags=re.M).replace("\n", " ")
        plain, links, pos = "", [], 0
        # replace links by their text, remembering where each one sits
        for m in sorted(list(MD_LINK.finditer(block)) + list(MD_REFUSE.finditer(block)), key=lambda x: (x.start(), -x.end())):
            if m.start() < pos:
                continue
            if m.re is MD_LINK:
                bang, label, url = m.groups()
                if bang:                # an image
                    plain += block[pos:m.start()] + " "
                    pos = m.end()
                    continue
            else:
                label = m.group(1) or m.group(3)
                url = refs.get((m.group(2) or label).strip().lower(), "")
                if not url:
                    continue            # ordinary brackets, for example "[sic]"
            plain += block[pos:m.start()]
            a = len(plain)
            plain += label
            pos = m.end()
            if _good(url):
                links.append(Link(a, len(plain), url))
        plain += block[pos:]
        for rx in (URL_RE, DOI_RE):
            for m in rx.finditer(plain):
                u = m.group(0).rstrip(TRAIL)
                if not any(l.start <= m.start() < l.end for l in links):
                    links.append(Link(m.start(), m.start() + len(u), u))
        _collect(plain, links, cites, unlinked)
    return Extracted(_merge(cites), unlinked)


class _Html(HTMLParser):
    BLOCKS = {"p", "li", "blockquote", "td", "th", "dd", "dt", "h1", "h2", "h3", "h4", "h5", "h6",
              "figcaption", "div", "section", "article", "main", "ul", "ol", "table", "tr", "br"}
    SKIP = {"script", "style", "noscript", "svg", "template", "nav", "header", "footer", "aside", "code", "pre", "head", "form", "button"}

    def __init__(self, only: str = ""):
        super().__init__(convert_charrefs=True)
        self.only, self.inside = only, 0
        self.blocks: List[Tuple[str, List[Link]]] = []
        self.text = ""
        self.links: List[Link] = []
        self.href, self.start, self.skip = None, 0, 0

    def flush(self):
        if self.text.strip():
            self.blocks.append((self.text, self.links))
        self.text, self.links = "", []
        self.start = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        if tag == self.only:
            self.inside += 1
        if tag in self.BLOCKS:
            self.flush()
        if tag == "a":
            self.href, self.start = dict(attrs).get("href"), len(self.text)

    def handle_endtag(self, tag):
        if tag in self.BLOCKS:
            self.flush()
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        if tag == self.only and self.inside:
            self.inside -= 1
        if tag == "a":
            if self.href and len(self.text) > self.start:
                self.links.append(Link(self.start, len(self.text), self.href.strip()))
            self.href = None

    def handle_data(self, data):
        if not self.skip and (not self.only or self.inside):
            self.text += re.sub(r"\s+", " ", data)


def from_html(text: str, base: str = "") -> Extracted:
    # stay inside the article when the page marks one, so menus are not checked
    only = next((t for t in ("article", "main") if re.search(rf"<{t}[\s>]", text, re.I)), "")
    p = _Html(only)
    p.feed(text)
    p.close()
    p.flush()
    cites: List[Citation] = []
    unlinked: List[str] = []
    for block, links in p.blocks:
        good = []
        for l in links:
            u = l.url if is_doi(l.url) else urljoin(base, l.url).split("#")[0]
            if _good(u) and u != base.split("#")[0]:
                good.append(Link(l.start, l.end, u))
        _collect(block, good, cites, unlinked)
    return Extracted(_merge(cites), unlinked)


def detect_and_extract(text: str, name: str = "", base: str = "") -> Extracted:
    low, head = name.lower(), text.lstrip("\ufeff \n\r\t")[:300].lower()
    if low.endswith(".csv"):
        return from_csv(text.lstrip("\ufeff"))
    if low.endswith((".html", ".htm")) or head.startswith("<!doctype html") or "<html" in head:
        return from_html(text, base)
    return from_markdown(text)
