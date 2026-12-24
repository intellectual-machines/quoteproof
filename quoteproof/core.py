"""quoteproof core: fetch a cited page and check that the quoted words are on it.

Standard library only.
"""
from __future__ import annotations

import difflib
import html
import json
import re
import subprocess
import shutil
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field, asdict
from html.parser import HTMLParser
from typing import List, Optional

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36 quoteproof/1.0")
TIMEOUT = 25
MAX_BYTES = 15_000_000
CLOSE_THRESHOLD = 0.85

STATUS_ORDER = ["NOT FOUND", "MISSING", "CLOSE", "ERROR", "BLOCKED", "OK (archived)", "OK"]

BLOCK_TAGS = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "td", "th",
              "section", "article", "header", "footer", "blockquote", "pre", "ul", "ol",
              "table", "figcaption", "dd", "dt"}


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: List[str] = []
        self.skip = 0
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript", "svg", "template"):
            self.skip += 1
        if tag == "title":
            self._in_title = True
        if tag in BLOCK_TAGS:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "svg", "template") and self.skip:
            self.skip -= 1
        if tag == "title":
            self._in_title = False
        if tag in BLOCK_TAGS:
            self.parts.append(" ")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        if not self.skip:
            self.parts.append(data)


_TRANS = {
    "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'", "\u2032": "'",
    "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u2033": '"',
    "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-", "\u2212": "-",
    "\u00a0": " ", "\u2009": " ", "\u202f": " ", "\u200b": "", "\u00ad": "", "\u2026": "...",
}


def norm(s: str) -> str:
    """Normalise text so formatting differences do not cause misses."""
    s = html.unescape(s)
    for a, b in _TRANS.items():
        s = s.replace(a, b)
    s = re.sub(r"\s+", " ", s)
    return s.lower().strip()


def html_to_text(body: str):
    p = _Text()
    try:
        p.feed(body)
    except Exception:
        pass
    return norm("".join(p.parts)), re.sub(r"\s+", " ", p.title).strip()


def pdf_to_text(raw: bytes) -> Optional[str]:
    """Use pdftotext if installed. Returns None when no PDF tool is available."""
    exe = shutil.which("pdftotext")
    if not exe:
        try:
            import pypdf  # type: ignore
            import io
            r = pypdf.PdfReader(io.BytesIO(raw))
            return norm(" ".join((pg.extract_text() or "") for pg in r.pages))
        except Exception:
            return None
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
        f.write(raw)
        path = f.name
    try:
        out = subprocess.run([exe, "-q", "-layout", path, "-"], capture_output=True, timeout=60)
        return norm(out.stdout.decode("utf-8", errors="replace"))
    except Exception:
        return None


STOP = {"a", "an", "the", "of", "in", "on", "to", "and", "or", "for", "is", "was", "be", "by", "with", "as", "at", "it", "that", "this"}


def loose(s: str) -> str:
    """Looser form for near-match scoring: hyphens to spaces, punctuation dropped (numbers kept)."""
    s = norm(s).replace("-", " ")
    s = re.sub(r"(?<!\d)[.,](?!\d)", " ", s)
    s = re.sub(r"[\"'()\[\]{}:;!?*_`]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def best_match(phrase: str, text: str):
    """Find the closest passage to `phrase` in `text`. Returns (ratio, snippet).

    1.0 means the quote is on the page word for word (after normalising quotes,
    dashes and spaces). Lower values come from a fuzzy comparison over windows
    of similar length anchored on the quote's content words.
    """
    p = norm(phrase)
    if not p or not text:
        return 0.0, ""
    if p in text:
        return 1.0, p
    lp = loose(phrase)
    lt = loose(text)
    if lp and lp in lt:
        return 0.99, lp
    pw_list = lp.split(" ")
    n = len(pw_list)
    anchors = {w for w in pw_list if w not in STOP} or set(pw_list)
    words = lt.split(" ")
    best = (0.0, "")
    seen = set()
    sm = difflib.SequenceMatcher(None, autojunk=False)
    sm.set_seq2(lp)
    for i, w in enumerate(words):
        if w not in anchors and not any(a[:5] == w[:5] for a in anchors if len(a) >= 5):
            continue
        for start in range(max(0, i - n), i + 1):
            for k in (n - 1, n, n + 1, n + 2):
                if k <= 0 or (start, k) in seen:
                    continue
                seen.add((start, k))
                cand = " ".join(words[start:start + k])
                sm.set_seq1(cand)
                if sm.real_quick_ratio() <= best[0] or sm.quick_ratio() <= best[0]:
                    continue
                r = sm.ratio()
                if r > best[0]:
                    best = (r, cand)
    return best


def is_doi(s: str) -> bool:
    return bool(re.match(r"^(doi:)?10\.\d{4,9}/\S+$", s.strip(), re.I))


def doi_url(s: str) -> str:
    s = re.sub(r"^doi:", "", s.strip(), flags=re.I)
    return "https://doi.org/" + s


@dataclass
class Citation:
    id: str
    url: str
    phrases: List[str] = field(default_factory=list)
    context: str = ""


@dataclass
class Result:
    id: str
    url: str
    status: str = ""
    http: str = ""
    final_url: str = ""
    title: str = ""
    found: List[str] = field(default_factory=list)
    close: List[dict] = field(default_factory=list)
    missing: List[str] = field(default_factory=list)
    nearest: List[dict] = field(default_factory=list)
    archived_url: str = ""
    note: str = ""
    context: str = ""

    def to_dict(self):
        return asdict(self)


def _request(url: str):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/pdf,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    })
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        raw = r.read(MAX_BYTES)
        return r.status, raw, r.geturl(), r.headers.get("Content-Type", "")


def fetch_text(url: str):
    """Return (http_status, final_url, title, normalised_text or None, kind)."""
    code, raw, final, ctype = _request(url)
    if "pdf" in ctype.lower() or raw[:5] == b"%PDF-":
        t = pdf_to_text(raw)
        return code, final, "", t, "pdf"
    enc = "utf-8"
    m = re.search(r"charset=([\w-]+)", ctype)
    if m:
        enc = m.group(1)
    try:
        body = raw.decode(enc, errors="replace")
    except LookupError:
        body = raw.decode("utf-8", errors="replace")
    text, title = html_to_text(body)
    return code, final, title, text, "html"


def wayback_lookup(url: str) -> Optional[str]:
    """Closest archived copy from the Internet Archive, or None."""
    api = "https://archive.org/wayback/available?url=" + urllib.parse.quote(url, safe="")
    for attempt in range(3):
        try:
            code, raw, _, _ = _request(api)
            data = json.loads(raw.decode("utf-8", errors="replace"))
            snap = data.get("archived_snapshots", {}).get("closest")
            if snap and snap.get("available"):
                u = snap["url"].replace("http://", "https://", 1)
                # id_ gives the original page without the archive toolbar
                return re.sub(r"(/web/\d+)/", r"\1id_/", u, count=1)
            return None
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(2 + attempt * 3)
                continue
            return None
        except Exception:
            return None
    return None


def _score(res: Result, phrases: List[str], text: str, threshold: float):
    for ph in phrases:
        ratio, snip = best_match(ph, text)
        if ratio >= 0.999:
            res.found.append(ph)
        elif ratio >= threshold:
            res.close.append({"phrase": ph, "page_says": snip, "similarity": round(ratio, 3)})
        else:
            res.missing.append(ph)
            if ratio >= 0.6 and len(snip.split()) >= max(2, len(ph.split()) // 2):
                res.nearest.append({"phrase": ph, "page_says": snip, "similarity": round(ratio, 3)})


def _verdict(res: Result) -> str:
    if res.missing:
        return "MISSING"
    if res.close:
        return "CLOSE"
    return "OK"


def check(c: Citation, use_archive: bool = True, threshold: float = CLOSE_THRESHOLD) -> Result:
    url = doi_url(c.url) if is_doi(c.url) else c.url.strip()
    res = Result(id=c.id, url=c.url.strip(), context=c.context)
    blocked = False
    try:
        code, final, title, text, kind = fetch_text(url)
        res.http, res.final_url, res.title = str(code), final, title
        if text is None:
            res.status = "ERROR"
            res.note = "PDF found but no PDF reader installed (install poppler-utils or pypdf)"
            return res
        _score(res, c.phrases, text, threshold)
        res.status = _verdict(res)
        if not c.phrases:
            res.note = "no quote supplied; link checked only"
        if kind == "pdf":
            res.note = (res.note + "; " if res.note else "") + "PDF"
        return res
    except urllib.error.HTTPError as e:
        res.http = str(e.code)
        if e.code in (401, 403, 429, 451) or e.code >= 500:
            blocked = True
            res.status, res.note = "BLOCKED", f"HTTP {e.code}"
        elif e.code in (404, 410):
            res.status, res.note = "NOT FOUND", f"HTTP {e.code}"
        else:
            res.status, res.note = "ERROR", f"HTTP {e.code}"
    except Exception as e:  # network, TLS, timeout
        res.status, res.note = "ERROR", f"{type(e).__name__}: {str(e)[:100]}"
        blocked = True

    if use_archive and (blocked or res.status == "NOT FOUND"):
        snap = wayback_lookup(url)
        if snap:
            try:
                code, final, title, text, kind = fetch_text(snap)
                if text:
                    res.archived_url = snap
                    res.title = res.title or title
                    live = res.status
                    res.found, res.close, res.missing, res.nearest = [], [], [], []
                    _score(res, c.phrases, text, threshold)
                    v = _verdict(res)
                    res.status = "OK (archived)" if v == "OK" else v
                    res.note = f"live page {live} ({res.http}); checked archived copy"
            except Exception:
                pass
    return res
