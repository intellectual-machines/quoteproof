# Quoteproof

**Check that cited links work, and that the quoted words are really on the cited pages.**

AI writing tools and busy humans both produce sentences like *the CEO called it "a step-change in capability" [link]*, where the link works but the page never says that. quoteproof reads your article, finds every quote that sits next to a link, fetches the page and tells you which quotes are word for word, which are reworded, and which are not there at all.

```
$ quoteproof examples/misquote-demo.md
quoteproof 1.0.0: 3 citations, 3 quotes
[  1]   ~ CLOSE         https://fortune.com/2026/03/26/...  close: ['a step-change in capability']
[  2]   x MISSING       https://huggingface.co/blog/agent-intrusion-technical-timeline  missing: ['17,600 repositories']
[  3]   x MISSING       https://www.anthropic.com/news/claude-text-watermark  missing: ['impossible to remove']
```

And in the report:

> **[1] CLOSE**
> Quote: "a step-change in capability"
> Page says: "step change in capabilities" (similarity 89%)

## Install

```
pip install git+https://github.com/intellectual-machines/quoteproof   # standard library only, Python 3.8+
pip install pypdf                                                     # optional: read cited PDFs (or install poppler's pdftotext)
```

Or run without installing: `python -m quoteproof article.md` from this folder.

## Use

```
quoteproof article.md                 # Markdown or plain text
quoteproof page.html                  # HTML
quoteproof https://example.com/post   # fetch an article from the web
quoteproof sources.csv                # a list: id,url,phrases (separate phrases with ||)
quoteproof article.md --list          # show what it will check, fetch nothing
```

Reports land next to the source: `quoteproof_report.md`, `.csv` and `.json`.

Exit code is 1 when any quote is MISSING or a link is NOT FOUND (add `--strict` to fail on CLOSE too), so it drops straight into CI. See `examples/github-action-check-docs.yml`.

## Verdicts

| Verdict | Meaning |
|---|---|
| **OK** | Page fetched; every quote is there word for word (curly quotes, dashes and spacing don't count as differences) |
| **OK (archived)** | Live page refused or gone; the quote was found in the Internet Archive's copy |
| **CLOSE** | A near match is on the page: the quote is reworded or misquoted. The report shows what the page actually says |
| **MISSING** | Page fetched; the quote is not on it. The report shows the nearest text when there is any |
| **NOT FOUND** | Dead or wrong link (404/410) and no archived copy |
| **BLOCKED** | Site refused automated access and no archived copy had the quote; check by hand |
| **ERROR** | Network problem; run again |

## How it finds citations

A quote (`"..."` or `“...”`) in the **same sentence** as a link is treated as words the writer says that page contains. It understands Markdown inline links, reference links (`[text][1]` with `[1]: url`), footnote-style links, bare URLs, DOIs (`10.1234/abc`), and `<a href>` in HTML. Run with `--list` to see exactly what it picked up. If you need full control, write a CSV.

## What it doesn't do

- It checks that the words are on the page, not that the page is right.
- Pages that need a login or render only with JavaScript can come back BLOCKED or MISSING; the archive fallback catches some of these.
- Paraphrases without quote marks are not checked. Put the claim in quotes, or list it in a CSV.

## Tested on

The `examples/ai-news-sources.csv` list: 31 citations from a long-form feature about AI model releases. quoteproof verified 29 automatically; the 2 BLOCKED sites (CNBC, Axios) need a manual look.

## Licence

MIT. Built by [Intellectual Machines](https://intellectualmachines.ai).
