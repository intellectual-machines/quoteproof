import contextlib
import http.server
import io
import json
import os
import socketserver
import tempfile
import threading
import unittest

from quoteproof import cli
from quoteproof.core import Citation, best_match, check, meaning_shift, norm, tokens
from quoteproof.extract import detect_and_extract, from_csv, from_html, from_markdown

SHELL = "<html><body><div id=app></div><script>" + "x" * 6000 + "</script></body></html>"
PAGES = {
    "/a": "<html><head><title>Report A</title></head><body><p>Revenue rose \u201c38 per cent\u201d in the quarter.</p>"
          "<p>The chief executive said the launch was a step change in capabilities.</p><script>var x='hidden quote';</script></body></html>",
    "/b": "<html><body><p>We expect modest growth next year.</p></body></html>",
    "/shell": SHELL,
}


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        body = PAGES.get(self.path)
        code = 403 if self.path == "/blocked" else 200 if body else 404
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write((body or "").encode())


def verdict(quote, page):
    r, says, shift = best_match(quote, norm(page))
    return "OK" if r == 1 else "MISSING" if r < 0.85 else "CHANGED" if shift else "CLOSE"


def pairs(ex):
    return {c.url: c.phrases for c in ex.citations}


class Matching(unittest.TestCase):
    def test_same_words(self):
        for q, p in [("step change in capabilities", "a step change in capabilities."),
                     ("a step-change in \u2018AI\u2019", "It is a step change in 'AI' work"),
                     ("we won, and they paid", "We won \u2014 and they paid"),
                     ("costs \u20b9500 a month", "It costs \u20b9500 a month")]:
            self.assertEqual(verdict(q, p), "OK", (q, p))

    def test_number_inside_a_longer_number(self):
        self.assertNotEqual(verdict("38 per cent", "Revenue rose 138 per cent."), "OK")
        self.assertNotEqual(verdict("20%", "It rose 120%"), "OK")
        self.assertNotEqual(verdict("3.8 Flash", "The 13.8 Flash model"), "OK")
        self.assertNotEqual(verdict("a cat sat", "a cat sattva"), "OK")

    def test_changed_number(self):
        self.assertEqual(verdict("revenue rose 38 per cent in the quarter", "The firm said revenue rose 83 per cent in the quarter."), "CHANGED")

    def test_changed_negative(self):
        self.assertEqual(verdict("the drug is safe for young children", "They said the drug is not safe for young children."), "CHANGED")
        self.assertEqual(verdict("we did not approve the merger plan", "We did approve the merger plan"), "CHANGED")

    def test_reworded(self):
        self.assertEqual(verdict("a step-change in capability", "said it was a step change in capabilities today"), "CLOSE")

    def test_invented(self):
        self.assertEqual(verdict("record growth of 40 per cent", "We expect modest growth next year."), "MISSING")

    def test_cut_and_insert(self):
        page = "We won the case after two years in court, and they paid us in full. It will repay every customer."
        self.assertEqual(verdict("we won the case ... and they paid us in full", page), "OK")
        self.assertEqual(verdict("We won the case [\u2026] they paid us in full", page), "OK")
        self.assertEqual(verdict("[The company] will repay every customer", page), "OK")
        self.assertEqual(verdict("[w]e won the case", page), "OK")
        self.assertEqual(verdict("they paid us in full ... we won the case", page), "MISSING")
        self.assertEqual(verdict("we won the case ... and the judge apologised to everyone", page), "MISSING")

    def test_other_scripts(self):
        self.assertEqual(verdict("\u0939\u092e \u091c\u0940\u0924 \u0917\u090f", "\u0906\u091c \u0939\u092e \u091c\u0940\u0924 \u0917\u090f \u0939\u0948\u0902"), "OK")
        self.assertEqual(verdict("\u6211\u4eec\u8d62\u4e86", "\u4eca\u5929\u6211\u4eec\u8d62\u4e86\u6bd4\u8d5b"), "OK")

    def test_empty(self):
        self.assertEqual(best_match("", "x")[0], 0)
        self.assertEqual(best_match("a b", "")[0], 0)


class Finding(unittest.TestCase):
    def test_inline_and_unlinked(self):
        ex = from_markdown('Sales jumped "38 per cent" last quarter, per [the filing](https://ex.com/a). Another line says "not beside a link".')
        self.assertEqual(pairs(ex), {"https://ex.com/a": ["38 per cent"]})
        self.assertEqual(ex.unlinked, ["not beside a link"])

    def test_reference_and_footnote(self):
        ex = from_markdown('The CEO called it "a step change" [1]. She said "we are ready"[^2].\n\n[1]: https://ex.com/b\n[^2]: Report, https://ex.com/c\n')
        self.assertEqual(pairs(ex), {"https://ex.com/b": ["a step change"], "https://ex.com/c": ["we are ready"]})

    def test_quote_with_two_sentences(self):
        ex = from_markdown('He said "We won the case. They lost it all." ([a](https://x.com/a)).')
        self.assertEqual(pairs(ex), {"https://x.com/a": ["We won the case. They lost it all."]})

    def test_link_after_the_full_stop(self):
        ex = from_markdown('"It was a big year," he said. ([Source](https://x.com/a)) The next year was "very quiet indeed."')
        self.assertEqual(pairs(ex), {"https://x.com/a": ["It was a big year,"]})
        self.assertEqual(ex.unlinked, ["very quiet indeed."])

    def test_two_links_in_a_sentence(self):
        ex = from_markdown('One said "profits rose sharply" ([a](https://x.com/a)), the other said "costs fell slightly" ([b](https://x.com/b)).')
        self.assertEqual(pairs(ex), {"https://x.com/a": ["profits rose sharply"], "https://x.com/b": ["costs fell slightly"]})
        self.assertEqual(ex.citations[0].also, {"profits rose sharply": ["https://x.com/b"]})

    def test_brackets_in_url(self):
        ex = from_markdown('She called it "a big day" ([wiki](https://en.wikipedia.org/wiki/Foo_(bar))).')
        self.assertEqual(pairs(ex), {"https://en.wikipedia.org/wiki/Foo_(bar)": ["a big day"]})

    def test_bare_url_and_doi(self):
        ex = from_markdown('They found "no clear effect" https://ex.com/p. Others saw "a small effect" doi:10.1234/ab.c-9.')
        self.assertEqual(pairs(ex), {"https://ex.com/p": ["no clear effect"], "10.1234/ab.c-9": ["a small effect"]})

    def test_code_and_images_ignored(self):
        ex = from_markdown('```\nsay "hello there" https://no.com\n```\n![alt "text here"](https://img.com/x.png)\n\nUse `"a b" https://no2.com`.')
        self.assertEqual(ex.citations, [])

    def test_html(self):
        h = ('<html><nav><a href="https://menu.com">Menu</a></nav><article><p>Sales rose "38 per cent" says '
             '<a href="/a">the report</a>. Unrelated "other words here".</p></article><footer><a href="https://f.com">f</a></footer></html>')
        ex = from_html(h, "https://ex.com/post")
        self.assertEqual(pairs(ex), {"https://ex.com/a": ["38 per cent"]})
        self.assertEqual(ex.unlinked, ["other words here"])

    def test_csv(self):
        ex = detect_and_extract('\ufeffid,url,phrases\n7,https://ex.com,"a b || c d"\n', "x.csv")
        self.assertEqual((ex.citations[0].id, ex.citations[0].phrases), ("7", ["a b", "c d"]))


class Fetching(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        socketserver.ThreadingTCPServer.daemon_threads = True
        cls.srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), H)
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def one(self, path, *phrases):
        return check(Citation("1", self.base + path, list(phrases)), use_archive=False)

    def test_statuses(self):
        r = self.one("/a", "step change in capabilities", "38 per cent")
        self.assertEqual((r.status, r.title), ("OK", "Report A"))
        self.assertEqual(self.one("/a", "hidden quote").status, "MISSING")
        self.assertEqual(self.one("/nope").status, "NOT FOUND")
        self.assertEqual(self.one("/blocked", "a b").status, "BLOCKED")
        self.assertEqual(self.one("/shell", "a b").status, "BLOCKED")
        self.assertEqual(self.one("/shell", "a b").unchecked, ["a b"])

    def run_cli(self, text, *args):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "art.md")
            with open(p, "w", encoding="utf-8") as f:
                f.write(text.replace("BASE", self.base))
            with contextlib.redirect_stdout(io.StringIO()):
                code = cli.main([p, "--no-archive", *args])
            rp = os.path.join(d, "quoteproof_report.json")
            rep = None
            if os.path.exists(rp):
                with open(rp, encoding="utf-8") as f:
                    rep = json.load(f)
            return code, rep

    def test_end_to_end(self):
        code, rep = self.run_cli('It was "a step change in capabilities" ([s](BASE/a)). Growth hit "record growth of 40 per cent" ([d](BASE/b)). He "said nothing".\n')
        self.assertEqual(code, 1)
        self.assertEqual([r["status"] for r in rep["results"]], ["OK", "MISSING"])
        self.assertEqual(rep["unlinked_quotes"], ["said nothing"])

    def test_quote_belongs_to_the_other_link(self):
        code, rep = self.run_cli('According to [A](BASE/a) it was "a step change in capabilities", though [B](BASE/b) disagreed.')
        self.assertEqual(code, 0)
        self.assertEqual({r["url"][-1]: r["found"] for r in rep["results"]}, {"a": ["a step change in capabilities"], "b": []})

    def test_web_page_checks_only_quoted_links(self):
        PAGES["/post"] = ('<html><body><main><p>It was "a step change in capabilities" says <a href="/a">A</a>.</p>'
                          '<p>See <a href="/nope">another page</a>.</p></main></body></html>')
        for extra, want in (([], ["OK"]), (["--all-links"], ["OK", "NOT FOUND"])):
            with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()):
                cli.main([self.base + "/post", "--no-archive", "-o", d] + extra)
                with open(os.path.join(d, "quoteproof_report.json"), encoding="utf-8") as f:
                    self.assertEqual([r["status"] for r in json.load(f)["results"]], want)

    def test_exit_codes(self):
        self.assertEqual(self.run_cli("No links here.")[0], 0)
        self.assertEqual(self.run_cli('It was "a step change in capability" ([s](BASE/a)).')[0], 0)
        self.assertEqual(self.run_cli('It was "a step change in capability" ([s](BASE/a)).', "--strict")[0], 1)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(["/no/such/file.md"]), 2)


if __name__ == "__main__":
    unittest.main()
