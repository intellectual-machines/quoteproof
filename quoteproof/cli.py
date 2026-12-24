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
from .core import STATUS_ORDER, CLOSE_THRESHOLD, check, fetch_text, _request
from .extract import detect_and_extract

SYMBOL = {"OK": "ok", "OK (archived)": "ok*", "CLOSE": "~", "MISSING": "x", "NOT FOUND": "x",
          "BLOCKED": "!", "ERROR": "!"}

KEY = ("OK = page fetched, every quote found word for word. "
       "OK (archived) = live page unreachable, quote found in the Internet Archive copy. "
       "CLOSE = a near match is on the page; the quote is reworded or misquoted (see what the page says). "
       "MISSING = page fetched, the quote is not on it. "
       "NOT FOUND = dead or wrong link. "
       "BLOCKED = site refused automated access and no archived copy had the quote; check by hand. "
       "ERROR = network problem; retry.")


def load_input(src: str):
    if src.startswith(("http://", "https://")):
        code, raw, final, ctype = _request(src)
        text = raw.decode("utf-8", errors="replace")
        name = urlparse(final).path or "page.html"
        if "html" in ctype.lower() and not name.endswith((".html", ".htm")):
            name += ".html"
        return text, name
    with open(src, encoding="utf-8", errors="replace") as f:
        return f.read(), src


def write_reports(results, src, outdir, elapsed):
    counts = {}
    for r in results:
        counts[r.status] = counts.get(r.status, 0) + 1
    summary = ", ".join(f"{k} {counts[k]}" for k in STATUS_ORDER if k in counts)
    os.makedirs(outdir, exist_ok=True)

    md = ["# Citation check", "",
          f"Source: `{src}`  ·  {len(results)} citations  ·  {summary}  ·  {elapsed:.0f}s  ·  quoteproof {__version__}", ""]
    problems = [r for r in results if r.status in ("MISSING", "CLOSE", "NOT FOUND")]
    if problems:
        md += ["## Needs attention", ""]
        for r in problems:
            md.append(f"**[{r.id}] {r.status}**: {r.url}")
            for c in r.close:
                md.append(f"- Quote: \"{c['phrase']}\"  \n  Page says: \"{c['page_says']}\" (similarity {c['similarity']:.0%})")
            near = {x["phrase"]: x for x in r.nearest}
            for m in r.missing:
                line = f"- Not on the page: \"{m}\""
                if m in near:
                    line += f"  \n  Nearest text on the page: \"{near[m]['page_says']}\" ({near[m]['similarity']:.0%})"
                md.append(line)
            if r.status == "NOT FOUND":
                md.append(f"- Link is dead ({r.note})")
            if r.context:
                md.append(f"- In the article: _{r.context}_")
            md.append("")
    md += ["## All citations", "",
           "| # | Status | HTTP | Found | Close | Missing | URL | Note |",
           "|---|---|---|---|---|---|---|---|"]
    esc = lambda s: str(s).replace("|", "\\|")
    for r in results:
        close = "; ".join(f"{c['phrase']} → {c['page_says']}" for c in r.close)
        md.append(f"| {r.id} | {r.status} | {r.http} | {esc('; '.join(r.found))} | {esc(close)} | "
                  f"{esc('; '.join(r.missing))} | {r.url} | {esc(r.note)} |")
    md += ["", KEY, ""]
    with open(os.path.join(outdir, "quoteproof_report.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(md))

    with open(os.path.join(outdir, "quoteproof_report.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id", "status", "http", "found", "close", "missing", "url", "final_url", "archived_url", "note"])
        for r in results:
            w.writerow([r.id, r.status, r.http, "; ".join(r.found),
                        "; ".join(f"{c['phrase']} -> {c['page_says']}" for c in r.close),
                        "; ".join(r.missing), r.url, r.final_url, r.archived_url, r.note])

    with open(os.path.join(outdir, "quoteproof_report.json"), "w", encoding="utf-8") as f:
        json.dump({"tool": "quoteproof", "version": __version__, "source": src,
                   "summary": counts, "results": [r.to_dict() for r in results]}, f, indent=2, ensure_ascii=False)
    return summary


def main(argv=None):
    ap = argparse.ArgumentParser(prog="quoteproof", description="Check that cited links work and that quoted words are really on the cited pages.")
    ap.add_argument("source", help="Article (.md, .html, .txt), a URL, or a CSV list (id,url,phrases)")
    ap.add_argument("-o", "--out", default=None, help="Folder for the reports (default: next to the source, or ./ for a URL)")
    ap.add_argument("-j", "--jobs", type=int, default=6, help="Pages fetched at once (default 6)")
    ap.add_argument("--no-archive", action="store_true", help="Do not try Internet Archive copies of blocked or dead pages")
    ap.add_argument("--threshold", type=float, default=CLOSE_THRESHOLD, help="Similarity for CLOSE (default 0.85)")
    ap.add_argument("--list", action="store_true", help="Only list the citations found; fetch nothing")
    ap.add_argument("--strict", action="store_true", help="Exit 1 on CLOSE too (default: only MISSING / NOT FOUND)")
    ap.add_argument("--version", action="version", version=f"quoteproof {__version__}")
    a = ap.parse_args(argv)

    text, name = load_input(a.source)
    cites = detect_and_extract(text, name)
    if not cites:
        print("No citations found.", file=sys.stderr)
        return 2
    if a.list:
        for c in cites:
            print(f"[{c.id}] {c.url}" + (f"  quotes: {c.phrases}" if c.phrases else ""))
        return 0

    outdir = a.out or (os.path.dirname(os.path.abspath(a.source)) if not a.source.startswith("http") else os.getcwd())
    t0 = time.time()
    print(f"quoteproof {__version__}: {len(cites)} citations, {sum(len(c.phrases) for c in cites)} quotes")
    results = [None] * len(cites)

    def run(i):
        r = check(cites[i], use_archive=not a.no_archive, threshold=a.threshold)
        results[i] = r
        extra = ""
        if r.missing:
            extra = f"  missing: {r.missing}"
        elif r.close:
            extra = f"  close: {[c['phrase'] for c in r.close]}"
        print(f"[{r.id:>3}] {SYMBOL.get(r.status, '?'):>3} {r.status:<13} {r.url}{extra}", flush=True)

    with ThreadPoolExecutor(max_workers=max(1, a.jobs)) as ex:
        list(ex.map(run, range(len(cites))))

    summary = write_reports(results, a.source, outdir, time.time() - t0)
    print(f"\nDone. {summary}\nReports: {os.path.join(outdir, 'quoteproof_report.md')} (+ .csv, .json)")
    bad = {"MISSING", "NOT FOUND"} | ({"CLOSE"} if a.strict else set())
    return 1 if any(r.status in bad for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
