# Quoteproof

**Check that cited links work, and that the quoted words are really on the cited pages.**

A sentence can carry a working link and still quote words the page never says. AI writing tools do this, and so do people in a hurry. Quoteproof reads your article, finds each quote that sits beside a link, reads the page and shows you both versions.

`examples/misquote-demo.md` quotes RFC 1925 four times, three of them wrong on purpose:

```
$ quoteproof examples/misquote-demo.md
[  1] MISSING       https://www.rfc-editor.org/rfc/rfc1925.txt
        missing: "the network is the computer"
        quote: "no matter how hard you push and no matter what the priority, you can increase the speed of light"
        page:  "no matter how hard you push and no matter what the priority you can't increase the speed of light"  <- a negative was added or dropped
        quote: "it is far more complicated than you think"
        page:  "it is more complicated than you think"
```

## Try it in the browser

[Quoteproof demo](https://intellectual-machines.github.io/quoteproof/): paste a draft and the text of the page it cites. Nothing to install. The browser version checks pasted text only; the installed tool reads the linked pages itself.

## Install

```
pip install git+https://github.com/intellectual-machines/quoteproof
```

Python 3.8 or later, standard library only. To read cited PDFs, also install `pypdf` or poppler's `pdftotext`.

## Use

```
quoteproof article.md                 # Markdown or plain text
quoteproof page.html                  # HTML
quoteproof https://example.com/post   # a published article: checks the links that have quotes beside them
quoteproof sources.csv                # a list: id,url,phrases (|| between phrases)
quoteproof article.md --list          # show what it would check
```

It writes `quoteproof_report.md`, `.csv` and `.json` next to the source.

| Exit code | When |
|---|---|
| 0 | Nothing wrong was found, or there was nothing to check. BLOCKED and ERROR also end here, so read the report |
| 1 | A quote is MISSING or CHANGED, or a link is NOT FOUND. With `--strict`, CLOSE too |
| 2 | The source could not be read |

`examples/github-action-check-docs.yml` runs it on every pull request.

## Results

| Result | Meaning |
|---|---|
| **OK** | Every word of the quote is on the page, in order. Case, punctuation and spacing are ignored; a minus sign before a number or an amount of money is not, even with a space after it |
| **OK (archived)** | The live page could not be read; the quote is in the Internet Archive copy |
| **CLOSE** | Nearly the same words are on the page. Read both versions |
| **CHANGED** | Nearly the same words, but a number differs or a "not" was added or dropped |
| **MISSING** | The page was read and the quote is not on it |
| **NOT FOUND** | Dead or wrong link |
| **BLOCKED** | The site refused, or the page shows no text without JavaScript. Check by hand |
| **ERROR** | Network or server problem. Run again |

## How it reads your article

- A quote belongs to a link in the same sentence, or to a bracketed link straight after it.
- With several links in one sentence, each quote is tried on all of them.
- Links can be Markdown, reference style, footnotes, bare addresses, DOIs or HTML.
- A marked cut (`...`) or insert (`[the firm]`) is allowed for. The rest must be on the page, in order.
- Quotes with no link beside them are listed as not checked.

## What it does not do

- It checks that the words are on the page. It does not check that the page is right, or that the quote is fair in context.
- Swapped words such as "rose" for "fell" come out as CLOSE, not CHANGED. Read every CLOSE.
- It ignores one-word quotes, quotes in single quote marks, and block quotes without quote marks.
- A dash straight after a number or a closing bracket is read as a range or a subtraction, so in "2023 − 3%" the 3% counts as positive. A hyphen that joins a word to an amount, "growth-USD3 million", is read as a hyphen; the minus character, "growth−USD3 million", is read as a minus. A minus sign is found before every currency sign in Unicode and before the currency codes and short names listed in `core.py`; before a name that is not listed there it is missed. Names that are also words or labels, such as TRY, COP, R and BSD, count only in capitals as listed, and after a hyphen that could be a dash only before an amount such as "3 million". A point straight after a currency code is a decimal point, "PHP.5" is 0.5; after a short name such as Rs, Tk, Fr or TL it belongs to the name, so "Tk.5" is read as "Tk 5". It does not read a loss written in brackets, "(3%)", as negative.
- It cannot see behind a login.

## Tests

`python -m unittest discover -s tests` runs offline against a local web server.

`examples/ai-news-sources.csv` holds 31 links from one long article about AI model releases. On 24 Dec 2026, 29 pages could be read and held the listed words, and 2 refused (CNBC, Axios). Most entries there are one to three words, so it tests page reading more than quote matching.

## Licence

MIT. Built by [Intellectual Machines](https://intellectualmachines.ai).
