"""quoteproof command line.

  quoteproof article.md            check every link and the quotes beside it
  quoteproof https://site/article  fetch an article and check its citations
  quoteproof sources.csv           check a list (id,url,phrases with || between phrases)
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

from . import __version__
from .core import STATUS_ORDER, CLOSE_THRESHOLD, check_all, get_page, _request
from .extract import detect_and_extract

FAIL = {"MISSING", "CHANGED", "NOT FOUND"}

KEY = [
    ("OK", "Every quote is on the page, word for word. Case, punctuation and spacing are ignored."),
    ("OK (archived)", "The live page could not be read; the quote is in the Internet Archive copy."),
    ("CLOSE", "Nearly the same words are on the page. Read both versions."),
    ("CHANGED", "Nearly the same words, but a number differs or a \"not\" was added or dropped."),
    ("MISSING", "The page was read and the quote is not on it."),
    ("NOT FOUND", "Dead or wrong link."),
    ("BLOCKED", "The site refused, or the page shows no text without JavaScript. Check by hand."),
    ("ERROR", "Network or server problem. Run again."),
]


def load_input(src: str):
    """Return (text, name, base url)."""
    if src.startswith(("http://", "https://")):
        _, raw, final, ctype = _request(src)
        name = urlparse(final).path or "page"
        if "html" in ctype.lower() and not name.endswith((".html", ".htm")):
            name += ".html"
        return raw.decode("utf-8", errors="replace"), name, final
    with open(src, encoding="utf-8-sig", errors="replace") as f:
        return f.read(), src, ""


def write_reports(results, unlinked, src, outdir, elapsed):
    counts = {}
    for r in results:
        counts[r.status] = counts.get(r.status, 0) + 1
    summary = ", ".join(f"{k} {counts[k]}" for k in STATUS_ORDER if k in counts)
    os.makedirs(outdir, exist_ok=True)
    esc = lambda s: str(s).replace("|", "\\|")

    md = ["# Quote check", "",
          f"Source: `{src}`. Links: {len(results)} ({summary}). {elapsed:.0f} seconds, quoteproof {__version__}.", ""]
    problems = [r for r in results if r.status in FAIL or r.changed or r.missing or r.close or r.unchecked]
    if problems:
        md += ["## Read these", ""]
        for r in problems:
            md.append(f"**[{r.id}] {r.status}** {r.url}")
            md.append("")
            for m in r.missing:
                near = next((x for x in r.nearest if x["phrase"] == m), None)
                md.append(f"- Not on the page: \"{m}\"")
                if near and near["page_says"]:
                    md.append(f"  - Nearest words on the page: \"{near['page_says']}\" ({near['similarity']:.0%} alike)")
                elif near:
                    md.append(f"  - Note: {near['why']}")
            for kind, items in (("Changed", r.changed), ("Close", r.close)):
                for c in items:
                    md.append(f"- {kind}: \"{c['phrase']}\"" + (f" ({c['why']})" if c["why"] else ""))
                    md.append(f"  - Page says: \"{c['page_says']}\" ({c['similarity']:.0%} alike)")
            for u in r.unchecked:
                md.append(f"- Could not check: \"{u}\"")
            if r.note:
                md.append(f"- {r.note}")
            if r.context and len(r.found + r.missing + r.changed + r.close + r.unchecked) < 2:
                md.append(f"- In the article: {r.context}")
            md.append("")
    if unlinked:
        md += ["## Quotes with no link beside them, not checked", ""] + [f"- \"{q}\"" for q in unlinked] + [""]
    md += ["## All links", "", "| # | Result | HTTP | Quotes found | Link | Note |", "|---|---|---|---|---|---|"]
    for r in results:
        total = len(r.found) + len(r.close) + len(r.changed) + len(r.missing) + len(r.unchecked)
        md.append(f"| {esc(r.id)} | {r.status} | {r.http} | {len(r.found)} of {total} | {esc(r.url)} | {esc(r.note)} |")
    md += ["", "| Result | Meaning |", "|---|---|"] + [f"| {k} | {v} |" for k, v in KEY] + [""]
    with open(os.path.join(outdir, "quoteproof_report.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(md))

    pair = lambda xs: "; ".join(f"{c['phrase']} -> {c['page_says']}" for c in xs)
    with open(os.path.join(outdir, "quoteproof_report.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id", "status", "http", "found", "close", "changed", "missing", "unchecked", "url", "final_url", "archived_url", "note"])
        for r in results:
            w.writerow([r.id, r.status, r.http, "; ".join(r.found), pair(r.close), pair(r.changed),
                        "; ".join(r.missing), "; ".join(r.unchecked), r.url, r.final_url, r.archived_url, r.note])

    with open(os.path.join(outdir, "quoteproof_report.json"), "w", encoding="utf-8") as f:
        json.dump({"tool": "quoteproof", "version": __version__, "source": src, "summary": counts,
                   "results": [r.to_dict() for r in results], "unlinked_quotes": unlinked},
                  f, indent=2, ensure_ascii=False)
    return summary


def main(argv=None):
    ap = argparse.ArgumentParser(prog="quoteproof", description="Check that cited links work and that quoted words are really on the cited pages.")
    ap.add_argument("source", help="Article (.md, .html, .txt), a URL, or a CSV list (id,url,phrases)")
    ap.add_argument("-o", "--out", default=None, help="Folder for the reports (default: next to the source, or here for a URL)")
    ap.add_argument("-j", "--jobs", type=int, default=6, help="Pages fetched at once (default 6)")
    ap.add_argument("--no-archive", action="store_true", help="Do not read Internet Archive copies of pages that fail")
    ap.add_argument("--threshold", type=float, default=CLOSE_THRESHOLD, help="How alike counts as CLOSE, 0 to 1 (default 0.85)")
    ap.add_argument("--all-links", action="store_true", help="With a URL source, also check links that have no quote beside them")
    ap.add_argument("--list", action="store_true", help="Show what would be checked; fetch nothing else")
    ap.add_argument("--strict", action="store_true", help="Exit 1 on CLOSE too")
    ap.add_argument("--version", action="version", version=f"quoteproof {__version__}")
    a = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):       # Windows consoles cannot print every character
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")

    try:
        text, name, base = load_input(a.source)
    except Exception as e:
        print(f"Cannot read {a.source}: {e}", file=sys.stderr)
        return 2
    cites, unlinked = detect_and_extract(text, name, base)
    nq = sum(len(c.phrases) for c in cites)
    print(f"quoteproof {__version__}: links {len(cites)}, quotes beside them {nq}, quotes with no link {len(unlinked)}")
    if base and not a.all_links:
        # a web page carries menus and related posts; keep the links its quotes lean on
        near = {u for c in cites for us in c.also.values() for u in us}
        kept = [c for c in cites if c.phrases or c.url in near]
        if len(kept) < len(cites):
            print(f"Checking the {len(kept)} with quotes. Add --all-links for the rest.")
        cites = kept
    if a.list:
        for c in cites:
            print(f"[{c.id}] {c.url}")
            for p in c.phrases:
                print(f"      \"{p}\"")
        for q in unlinked:
            print(f"[no link] \"{q}\"")
    if a.list or not cites:
        return 0

    t0 = time.time()
    outdir = a.out or (os.getcwd() if base else os.path.dirname(os.path.abspath(a.source)))
    with ThreadPoolExecutor(max_workers=max(1, a.jobs)) as ex:
        fetched = ex.map(lambda c: (c.url, get_page(c.url, not a.no_archive)), cites)
        pages = dict(fetched)
    results = check_all(cites, pages, a.threshold)
    for r in results:
        print(f"[{r.id:>3}] {r.status:<13} {r.url}")
        for m in r.missing:
            print(f"        missing: \"{m}\"")
        for c in r.changed + r.close:
            print(f"        quote: \"{c['phrase']}\"\n        page:  \"{c['page_says']}\"" + (f"  <- {c['why']}" if c["why"] else ""))
    summary = write_reports(results, unlinked, a.source, outdir, time.time() - t0)
    print(f"\n{summary}\nReport: {os.path.join(outdir, 'quoteproof_report.md')} (also .csv and .json)")
    bad = FAIL | ({"CLOSE"} if a.strict else set())
    return 1 if any(r.status in bad for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
