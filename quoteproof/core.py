"""quoteproof core: fetch a cited page and check that the quoted words are on it.

Standard library only.
"""
from __future__ import annotations

import difflib
import html
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field, asdict
from collections import Counter
from html.parser import HTMLParser
from typing import Dict, List, Optional, Tuple

UA = "quoteproof/1.1 (+https://github.com/intellectual-machines/quoteproof)"
TIMEOUT = 25
MAX_BYTES = 15_000_000
CLOSE_THRESHOLD = 0.85

STATUS_ORDER = ["NOT FOUND", "MISSING", "CHANGED", "CLOSE", "ERROR", "BLOCKED", "OK (archived)", "OK"]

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
    "\u2010": "-", "\u2011": "-", "\ufe63": "-", "\uff0d": "-", "\u2012": "-", "\u2013": "-", "\u2014": " \u2014 ",
    "\u00a0": " ", "\u2009": " ", "\u202f": " ", "\u200b": "", "\u200c": "", "\u200d": "", "\u00ad": "", "\u2026": "...",
    # invisible: word joiner, byte order mark, text direction marks
    **dict.fromkeys("\u2060\ufeff\u200e\u200f\u061c\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069", ""),
    "\uff04": "$", "\ufe69": "$", "\uffe0": "\u00a2", "\uffe1": "\u00a3", "\uffe5": "\u00a5", "\uffe6": "\u20a9", "\uff05": "%",
}


# Which dashes are minus signs. A minus belongs to the number after it, also with a space
# after it or before a currency ("\u2212 3%", "- $ 3", "\u2212 Rs 3"). After a number or a closing
# bracket it is a range or a subtraction ("5 - 10%", "8 \u2212 3").
# Every currency sign in Unicode (category Sc). A test compares this list with Python's own table.
_SYMBOLS = ("$\u00a2-\u00a5\u058f\u060b\u07fe\u07ff\u09f2\u09f3\u09fb\u0af1\u0bf9\u0e3f\u17db\u20a0-\u20cf\ua838\ufdfc\ufe69"
            "\uff04\uffe0\uffe1\uffe5\uffe6\U00011fdd-\U00011fe0\U0001e2ff\U0001ecb0")
_CUR = f"[{_SYMBOLS}]"
# Currency codes and short names that are not also common words or labels.
_CODES = ("aed afn aoa ars aud awg azn bbd bdt bgn bhd bif bmd bnd brl btn bwp byn bzd cad cdf chf clp cny czk djf dkk dzd "
          "egp etb eur fjd fkp gbp ghs gmd gnf gtq gyd hkd hnl htg huf idr ils inr iqd irr isk jmd jod jpy kes kgs khr kmf kpw "
          "krw kwd kyd kzt lbp lkr lrd lsl lyd mga mkd mmk mnt mru mvr mwk mxn myr mzn ngn nok npr nzd omr pab pgk pkr pln pyg "
          "qar rmb rsd rwf sar sbd sek sgd shp srd syp szl thb tjs tmt tnd ttd twd tzs uah ugx usd uyu uzs vnd vuv wst xaf xcd "
          "xof xpf yer zar zmw").split()
# "Rs", a currency code, or the letters before "$" as in "US$" and "HK$". A number may follow at once: "USD3".
_WORD_CUR = (rf"(?:(?:rs|kr|rp|z\u0142|k\u010d|fcfa|\u5143|{'|'.join(_CODES)})(?![^\W\d_])\.?"
             rf"|us(?= ?\$)|[a-z]{{1,3}}(?={_CUR}))")
# Names that are also words or labels ("all 3", "top-3", "CVE-2024", "SDG 3"). They count only as written here,
# in capitals, and a hyphen that could be a dash counts only before an amount such as "3 million".
_LOOSE_CODES = ("ALL AMD ANG BAM BOB BSD CFA COP CRC CUP CVE DOP ERN GEL GIP LAK MAD MDL MOP MUR NAD NIO PEN PHP Php RON RUB SCR "
                "SDG SLE SOS SSP STN SVC TOP TRY VES ZWL RM R").split()
_LOOSE_CUR = (rf"(?:(?:{'|'.join(_LOOSE_CODES)}|TL|Bs|DH|Dhs?|Fr|SFr|Ft|Kc|Ksh|KSh|Lei|LEI|QR|SR|Tk)(?![^\W\d_])\.?|S/\.?)")
_BIG = r"(?=\.?\d[\d.,]* ?(?:hundred|thousand|million|billion|trillion|lakh|crore|mn|bn|tn|cr|[mbk])\b)"
_LOOSE_BEFORE = re.compile(rf"(?<![\d%)\]])(?<![\d%)\]] )(?:(?<!\d[A-Za-z])(?<!\d[A-Za-z][A-Za-z])\u2212 ?({_LOOSE_CUR}) ?(?=\.?\d)"
                           rf"|(?<![\w/\-])-({_LOOSE_CUR}) ?(?=\.?\d)|(?<![\w/\-])- ({_LOOSE_CUR}) ?{_BIG})")
_LOOSE_AFTER = re.compile(rf"(?<!\w)({_LOOSE_CUR}) ?(?:\u2212 ?(?=\.?\d)|- ?{_BIG})")
# "USD.5" is "USD 0.5". After a short name such as Rs, Tk or Fr the point belongs to the name: "Rs.5" is "Rs 5".
_CODE_POINT = re.compile(rf"\b({'|'.join(_CODES)}|fcfa|\u5143)\.(?=\d)")
_LOOSE_POINT = re.compile(rf"\b({'|'.join(_LOOSE_CODES)})\.(?=\d)")
_MONEY = rf"(?:{_WORD_CUR} ?)?{_CUR}? ?"
_AMOUNT = rf"(?=(?:{_WORD_CUR} ?{_CUR}?|{_CUR}) ?\d|\d[\d.,]* ?(?:%|per ?cent))"
_NOT_RANGE = r"(?<![\d%)\]])(?<![\d%)\]] )"
# The real minus character. Joined to a word on both sides it needs money or a percentage: "covid\u221219".
_MINUS_CHAR = re.compile(rf"{_NOT_RANGE}(?:(?<!\w)\u2212 ?(?={_MONEY}\d)|\u2212 (?={_MONEY}\d)"
                         rf"|(?<!\d[a-z])(?<!\d[a-z][a-z])\u2212{_AMOUNT})")
# A hyphen or short dash with a space after it counts only before money or a percentage;
# "we sold - 3 of them" is a dash, and so are "word- 3%" and "-- 3%".
_HYPHEN_GAP = re.compile(rf"{_NOT_RANGE}(?<![\w/\-])- {_AMOUNT}")
# "USD-3 million", "Rs.-3": a sign between the currency and the number.
_AFTER_CODE = re.compile(rf"(?<![\w])({_WORD_CUR})[-\u2212] ?(?=\d)")
_BEFORE_MONEY = re.compile(rf"(?<![\w)\]%.\-])-((?:{_WORD_CUR} ?{_CUR}?|{_CUR}) ?)(?=\d)")


def norm(s: str) -> str:
    """Normalise text so formatting differences do not cause misses."""
    s = unicodedata.normalize("NFC", html.unescape(s))
    for a, b in _TRANS.items():
        s = s.replace(a, b)
    s = re.sub(r"\s+", " ", s)
    s = _LOOSE_POINT.sub(r"\1 0.", s)
    s = _LOOSE_BEFORE.sub(lambda m: f" {m.group(1) or m.group(2) or m.group(3)} -", s)
    s = _LOOSE_AFTER.sub(r"\1 -", s)
    s = _CODE_POINT.sub(r"\1 0.", s.lower().strip())
    s = re.sub(r"(?:(?<![\w.])|(?<=\brs\.))\.(?=\d)", "0.", s)      # ".5" is "0.5", "Rs..5" is "Rs.0.5"
    s = _AFTER_CODE.sub(r"\1 -", s)
    s = _MINUS_CHAR.sub(" -", s).replace("\u2212", "-")
    s = _HYPHEN_GAP.sub(" -", s)
    s = _BEFORE_MONEY.sub(r"\1 -", s)               # "-$3" is "$ -3": the sign stays with the number
    return re.sub(r" {2,}", " ", s).strip()


def html_to_text(body: str):
    p = _Text()
    try:
        p.feed(body)
    except Exception:
        pass
    return norm("".join(p.parts)), re.sub(r"\s+", " ", p.title).strip()


def _pdf_norm(t: str) -> str:
    """PDF text, plus a copy with words rejoined where a line break split them."""
    joined = re.sub(r"(\w)-[ \t]*\n\s*(\w)", r"\1\2", t)
    return norm(t) if joined == t else norm(t + "\n\n" + joined)


def pdf_to_text(raw: bytes) -> Optional[str]:
    """Use pdftotext or pypdf, whichever is installed. None when neither works."""
    exe = shutil.which("pdftotext")
    if exe:
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
            f.write(raw)
            path = f.name
        try:
            out = subprocess.run([exe, "-q", path, "-"], capture_output=True, timeout=60)
            return _pdf_norm(out.stdout.decode("utf-8", errors="replace"))
        except Exception:
            return None
        finally:
            os.unlink(path)
    try:
        import io
        import pypdf  # type: ignore
        r = pypdf.PdfReader(io.BytesIO(raw))
        return _pdf_norm("\n".join((pg.extract_text() or "") for pg in r.pages))
    except Exception:
        return None


# Accents and vowel signs (Hindi, Tamil and others). Python's \w leaves them out.
_MARK = "".join(chr(c) for c in range(0x300, 0xFE30) if unicodedata.category(chr(c))[0] == "M")
_LETTERS = rf"[^\W\d_](?:[^\W\d_]|[{_MARK}])*"
# A minus sign belongs to the number after it; the hyphen in "5-10" or "covid-19" does not.
_MINUS = r"(?:(?<![\w)\]%.\-])-(?=\d))?"
# Words, numbers and money/percent signs. Whole tokens only, so "38" never matches inside "138".
_TOKEN = re.compile(rf"{_MINUS}\d+(?:[.,:]\d+)*|[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]"
                    rf"|{_LETTERS}(?:'{_LETTERS})*|[%{_SYMBOLS}]")
_NEG = {"not", "no", "never", "none", "nor", "neither", "without", "cannot"}
_GAP = re.compile(r"\[?\s*(?:\.\s?\.\s?\.|\u2026)\s*\]?|\[[^\]]*\]")


def tokens(s: str) -> List[str]:
    return _TOKEN.findall(norm(s))


def quote_parts(phrase: str) -> List[List[str]]:
    """Split a quote where the writer marked a cut ("...") or an insert ("[the firm]")."""
    p = re.sub(r"\[(\w)\](?=\w)", r"\1", phrase)      # "[T]he" -> "The"
    return [t for t in (tokens(x) for x in _GAP.split(p)) if t]


def _find(part: List[str], page: str, start: int) -> int:
    return page.find(" " + " ".join(part) + " ", start)


def _nearest(part: List[str], words: List[str]) -> Tuple[float, str]:
    """Closest passage of about the same length, by shared words and then by letters."""
    n = len(part)
    if not words:
        return 0.0, ""
    stem = lambda w: w[:5]
    want = Counter(map(stem, part))
    have: Counter = Counter()
    shared = 0
    scores = []
    for i, w in enumerate(words):
        k = stem(w)
        have[k] += 1
        if have[k] <= want.get(k, 0):
            shared += 1
        if i >= n:
            o = stem(words[i - n])
            if have[o] <= want.get(o, 0):
                shared -= 1
            have[o] -= 1
        if shared:
            scores.append((shared, -max(0, i - n + 1)))
    target = " ".join(part)
    sm = difflib.SequenceMatcher(None, autojunk=False)
    sm.set_seq2(target)
    best = (0.0, "")
    seen = set()
    for _, neg in sorted(scores, reverse=True)[:40]:
        for start in range(max(0, -neg - 2), -neg + 3):
            for size in range(max(1, n - 2), n + 3):
                if (start, size) in seen:
                    continue
                seen.add((start, size))
                cand = " ".join(words[start:start + size])
                sm.set_seq1(cand)
                if sm.real_quick_ratio() <= best[0] or sm.quick_ratio() <= best[0]:
                    continue
                r = sm.ratio()
                if r > best[0]:
                    best = (r, cand)
    return best


def meaning_shift(quote: List[str], page: List[str]) -> str:
    """Name a difference that can reverse a quote: another number, or a "not" added or lost."""
    num = lambda ws: Counter(w for w in ws if w.lstrip("-")[0].isdigit() or w == "%" or unicodedata.category(w[0]) == "Sc")
    neg = lambda ws: sum(1 for w in ws if w in _NEG or w.endswith("n't"))
    out = []
    if num(quote) != num(page):
        out.append("numbers differ")
    if neg(quote) != neg(page):
        out.append("a negative was added or dropped")
    return "; ".join(out)


def best_match(phrase: str, text: str) -> Tuple[float, str, str]:
    """Return (similarity, what the page says, shift).

    1.0 means every word of the quote is on the page in order. Case, punctuation
    and spacing are ignored. A quote with a marked cut must have all its parts,
    in the order given.
    """
    parts = quote_parts(phrase)
    words = tokens(text)
    if not parts or not words:
        return 0.0, "", ""
    page = " " + " ".join(words) + " "
    pos, ok = 0, True
    for part in parts:
        at = _find(part, page, pos)
        if at < 0:
            ok = False
            break
        pos = at + len(" ".join(part)) + 1
    if ok:
        return 1.0, " ... ".join(" ".join(p) for p in parts), ""
    worst = (2.0, "", "")
    for part in parts:
        if _find(part, page, 0) >= 0:
            continue
        r, snip = _nearest(part, words)
        r = min(r, 0.999)
        if r < worst[0]:
            worst = (r, snip, meaning_shift(part, snip.split()))
    if worst[0] > 1:        # every part is there, but not in this order
        return 0.0, "", "the parts are on the page in a different order"
    return worst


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
    # other links in the same sentence that a quote may belong to
    also: Dict[str, List[str]] = field(default_factory=dict)


@dataclass
class Result:
    id: str
    url: str
    status: str = ""
    http: str = ""
    final_url: str = ""
    title: str = ""
    found: List[str] = field(default_factory=list)
    changed: List[dict] = field(default_factory=list)
    close: List[dict] = field(default_factory=list)
    missing: List[str] = field(default_factory=list)
    nearest: List[dict] = field(default_factory=list)
    unchecked: List[str] = field(default_factory=list)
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
    if not m:
        m = re.search(r"charset=[\"']?([\w-]+)", raw[:3000].decode("ascii", errors="ignore"), re.I)
    if m:
        enc = m.group(1)
    try:
        body = raw.decode(enc, errors="replace")
    except LookupError:
        body = raw.decode("utf-8", errors="replace")
    text, title = html_to_text(body)
    kind = "empty" if len(body) > 5000 and len(tokens(text)) < 50 else "html"
    return code, final, title, text, kind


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


@dataclass
class Page:
    """One fetched link. `status` is empty when its text could be read."""
    url: str
    status: str = ""
    http: str = ""
    final_url: str = ""
    title: str = ""
    text: str = ""
    archived_url: str = ""
    note: str = ""


def get_page(link: str, use_archive: bool = True) -> Page:
    url = doi_url(link) if is_doi(link) else link.strip()
    pg = Page(url=link)
    try:
        code, final, title, text, kind = fetch_text(url)
        pg.http, pg.final_url, pg.title = str(code), final, title
        if text is None:
            pg.status, pg.note = "ERROR", "PDF, and no PDF reader works here (install poppler-utils or pypdf)"
            return pg
        pg.text = text
        if kind != "empty":
            pg.note = "PDF" if kind == "pdf" else ""
            return pg
        pg.status, pg.note = "BLOCKED", "page has almost no text without JavaScript"
    except urllib.error.HTTPError as e:
        pg.http, pg.note = str(e.code), f"HTTP {e.code}"
        if e.code in (404, 410):
            pg.status = "NOT FOUND"
        elif e.code in (401, 403, 429, 451):
            pg.status = "BLOCKED"
        else:
            pg.status = "ERROR"
    except Exception as e:  # network, TLS, timeout
        pg.status, pg.note = "ERROR", f"{type(e).__name__}: {str(e)[:100]}"
    if use_archive:
        snap = wayback_lookup(url)
        if snap:
            try:
                _, _, title, text, kind = fetch_text(snap)
                if text and kind != "empty":
                    pg.note = f"live page: {pg.status}, {pg.note}; read the archived copy"
                    pg.status, pg.text, pg.archived_url = "", text, snap
                    pg.title = pg.title or title
            except Exception:
                pass
    return pg


def check_all(cites: List[Citation], pages: Dict[str, Page], threshold: float = CLOSE_THRESHOLD) -> List[Result]:
    """Score every quote. A quote beside several links goes to the one that has it."""
    res = {}
    for c in cites:
        pg = pages[c.url]
        res[c.url] = Result(id=c.id, url=c.url, http=pg.http, final_url=pg.final_url, title=pg.title,
                            archived_url=pg.archived_url, note=pg.note, context=c.context)
    for c in cites:
        for ph in c.phrases:
            options = [u for u in [c.url] + c.also.get(ph, []) if u in pages]
            scored = [(best_match(ph, pages[u].text), u) for u in options if not pages[u].status]
            top = max(scored, key=lambda x: x[0][0]) if scored else None
            blind = [u for u in options if pages[u].status]
            if top is None or (top[0][0] < threshold and blind):
                # not found where we could look, and a page beside it could not be read
                for u in blind:
                    res[u].unchecked.append(ph)
                continue
            (ratio, snip, shift), u = top
            r = res[u]
            item = {"phrase": ph, "page_says": snip, "similarity": round(ratio, 3), "why": shift}
            if ratio == 1.0:
                r.found.append(ph)
            elif ratio >= threshold:
                (r.changed if shift else r.close).append(item)
            else:
                r.missing.append(ph)
                if shift.startswith("the parts") or (ratio >= 0.6 and len(snip.split()) >= 2):
                    r.nearest.append(item)
    out = []
    for c in cites:
        r, pg = res[c.url], pages[c.url]
        if pg.status:
            r.status = pg.status
        elif r.missing:
            r.status = "MISSING"
        elif r.changed:
            r.status = "CHANGED"
        elif r.close:
            r.status = "CLOSE"
        else:
            r.status = "OK (archived)" if pg.archived_url else "OK"
        if not c.phrases and not (r.found or r.close or r.changed or r.missing):
            r.note = (r.note + "; " if r.note else "") + "no quote beside this link; link checked only"
        out.append(r)
    return out


def check(c: Citation, use_archive: bool = True, threshold: float = CLOSE_THRESHOLD) -> Result:
    """Check one citation."""
    return check_all([c], {c.url: get_page(c.url, use_archive)}, threshold)[0]
