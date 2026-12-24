"""Pull citations (link + the quoted words beside it) out of an article.

Supports a CSV list, Markdown, HTML and plain text. The rule is simple and
predictable: a quote ("...") in the same sentence as a link is treated as words
the writer says the linked page contains.
"""
from __future__ import annotations

import csv
import io
import re
from html.parser import HTMLParser
from typing import List

from .core import Citation, is_doi

QUOTE_RE = re.compile(r'["\u201c]([^"\u201c\u201d]{6,400})["\u201d]')
URL_RE = re.compile(r'https?://[^\s<>()\[\]"\'\u201c\u201d]+[^\s<>()\[\]"\'\u201c\u201d.,;:!?]')
DOI_RE = re.compile(r'\b(10\.\d{4,9}/[^\s"<>]+[^\s"<>.,;:])')
MD_INLINE = re.compile(r'\[([^\]]*)\]\((\S+?)(?:\s+"[^"]*")?\)')
MD_REFDEF = re.compile(r'^\s*\[([^\]]+)\]:\s*(\S+)', re.M)
MD_REFUSE = re.compile(r'\[([^\]]+)\]\[([^\]]*)\]')
FOOTNOTE_DEF = re.compile(r'^\s*\[\^?(\d+)\]:?\s+.*?(https?://\S+)', re.M)
FOOTNOTE_USE = re.compile(r'\[\^?(\d+)\]')
SENT_SPLIT = re.compile(r'(?<=[.!?])\s+(?=[A-Z"\u201c(\[])')


def _quotes(s: str) -> List[str]:
    return [q.strip() for q in QUOTE_RE.findall(s) if len(q.split()) >= 2]


def from_csv(text: str) -> List[Citation]:
    out = []
    for i, row in enumerate(csv.DictReader(io.StringIO(text)), 1):
        url = (row.get("url") or "").strip()
        if not url:
            continue
        phrases = [x.strip() for x in (row.get("phrases") or "").split("||") if x.strip()]
        out.append(Citation(id=(row.get("id") or str(i)).strip(), url=url, phrases=phrases))
    return out


def _merge(cites: List[Citation]) -> List[Citation]:
    """One entry per URL; phrases combined, order kept."""
    seen = {}
    order = []
    for c in cites:
        key = c.url.rstrip("/")
        if key not in seen:
            seen[key] = c
            order.append(key)
        else:
            for p in c.phrases:
                if p not in seen[key].phrases:
                    seen[key].phrases.append(p)
    res = []
    for i, k in enumerate(order, 1):
        c = seen[k]
        c.id = str(i)
        res.append(c)
    return res


def _sentences(par: str) -> List[str]:
    return [s for s in SENT_SPLIT.split(par) if s.strip()]


def from_markdown(text: str) -> List[Citation]:
    refs = {k.lower(): v for k, v in MD_REFDEF.findall(text)}
    foot = {k: v for k, v in FOOTNOTE_DEF.findall(text)}
    body = MD_REFDEF.sub("", text)
    cites: List[Citation] = []
    for par in re.split(r"\n\s*\n", body):
        par = par.replace("\n", " ")
        for sent in _sentences(par):
            urls = []
            for _, u in MD_INLINE.findall(sent):
                urls.append(u)
            for label, ref in MD_REFUSE.findall(sent):
                u = refs.get((ref or label).lower())
                if u:
                    urls.append(u)
            for n in FOOTNOTE_USE.findall(sent):
                if n in foot:
                    urls.append(foot[n])
            stripped = MD_INLINE.sub(" ", sent)
            for u in URL_RE.findall(stripped):
                urls.append(u)
            for d in DOI_RE.findall(stripped):
                if not any(d in u for u in urls):
                    urls.append(d)
            urls = [u for u in urls if u.startswith("http") or is_doi(u)]
            if not urls:
                continue
            qs = _quotes(MD_INLINE.sub(lambda m: m.group(1), sent))
            for u in urls:
                cites.append(Citation(id="", url=u, phrases=list(qs), context=sent.strip()[:300]))
    return _merge(cites)


class _HtmlCites(HTMLParser):
    BLOCKS = {"p", "li", "blockquote", "td", "dd", "h1", "h2", "h3", "h4", "figcaption", "div"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks = []        # list of (text, [(href, start, end)])
        self._text = []
        self._links = []
        self._href = None
        self._start = 0
        self.skip = 0

    def _flush(self):
        t = "".join(self._text)
        if t.strip() and self._links:
            self.blocks.append((t, list(self._links)))
        self._text, self._links = [], []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self.skip += 1
        if tag in self.BLOCKS:
            self._flush()
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._start = len("".join(self._text))

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript") and self.skip:
            self.skip -= 1
        if tag == "a" and self._href:
            self._links.append((self._href, self._start, len("".join(self._text))))
            self._href = None
        if tag in self.BLOCKS:
            self._flush()

    def handle_data(self, data):
        if not self.skip:
            self._text.append(data)

    def close(self):
        super().close()
        self._flush()


def from_html(text: str) -> List[Citation]:
    p = _HtmlCites()
    p.feed(text)
    p.close()
    cites = []
    for block, links in p.blocks:
        block_n = re.sub(r"\s+", " ", block)
        # map each link to the sentence that contains it
        pos = 0
        spans = []
        for s in _sentences(block):
            start = block.find(s, pos)
            spans.append((start, start + len(s), s))
            pos = start + len(s)
        for href, a, b in links:
            if not href or not (href.startswith("http") or is_doi(href)):
                continue
            sent = next((s for (x, y, s) in spans if x <= a < y + 1), block_n)
            cites.append(Citation(id="", url=href, phrases=_quotes(sent),
                                  context=re.sub(r"\s+", " ", sent).strip()[:300]))
    return _merge(cites)


def from_text(text: str) -> List[Citation]:
    return from_markdown(text)


def detect_and_extract(text: str, name: str = "") -> List[Citation]:
    low = name.lower()
    head = text.lstrip()[:200].lower()
    if low.endswith(".csv") or head.startswith("id,url") or head.startswith("url,"):
        return from_csv(text)
    if low.endswith((".html", ".htm")) or head.startswith("<!doctype html") or "<html" in head or "<p" in head:
        return from_html(text)
    return from_markdown(text)
