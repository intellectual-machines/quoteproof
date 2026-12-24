import http.server, threading, os, json, socketserver, tempfile, unittest, functools
from quoteproof.core import Citation, check, best_match, norm
from quoteproof.extract import from_markdown, from_html, from_csv, detect_and_extract
from quoteproof import cli

PAGES = {
    "/a": "<html><head><title>Report A</title></head><body><p>Revenue rose \u201c38 per cent\u201d in the quarter.</p>"
          "<p>The chief executive said the launch was a step change in capabilities.</p><script>var x='hidden quote';</script></body></html>",
    "/b": "<html><body><p>We expect modest growth next year.</p></body></html>",
}

class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        if self.path == "/blocked":
            self.send_response(403); self.end_headers(); return
        body = PAGES.get(self.path)
        if body is None:
            self.send_response(404); self.end_headers(); return
        self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.end_headers()
        self.wfile.write(body.encode())

class T(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = socketserver.TCPServer(("127.0.0.1", 0), H)
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
    @classmethod
    def tearDownClass(cls): cls.srv.shutdown()

    def test_norm(self):
        self.assertEqual(norm("\u201cHello\u201d \u2014  world\u00a0"), '"hello" - world')

    def test_ok(self):
        r = check(Citation("1", self.base + "/a", ["step change in capabilities", "38 per cent"]), use_archive=False)
        self.assertEqual(r.status, "OK"); self.assertEqual(r.title, "Report A")

    def test_close(self):
        r = check(Citation("1", self.base + "/a", ["a step-change in capability"]), use_archive=False)
        self.assertEqual(r.status, "CLOSE"); self.assertIn("step change in capabilities", r.close[0]["page_says"])

    def test_missing(self):
        r = check(Citation("1", self.base + "/b", ["record growth of 40 per cent"]), use_archive=False)
        self.assertEqual(r.status, "MISSING")

    def test_script_text_ignored(self):
        r = check(Citation("1", self.base + "/a", ["hidden quote"]), use_archive=False)
        self.assertEqual(r.status, "MISSING")

    def test_not_found_and_blocked(self):
        self.assertEqual(check(Citation("1", self.base + "/nope"), use_archive=False).status, "NOT FOUND")
        self.assertEqual(check(Citation("1", self.base + "/blocked"), use_archive=False).status, "BLOCKED")

    def test_markdown_extract(self):
        md = ('Sales jumped "38 per cent" last quarter, per [the filing](https://ex.com/a). '
              'Another line with no link "should not count".\n\n'
              'The CEO called it "a step change" [1].\n\n[1]: https://ex.com/b\n')
        cs = from_markdown(md)
        urls = {c.url: c.phrases for c in cs}
        self.assertEqual(urls["https://ex.com/a"], ["38 per cent"])
        self.assertEqual(urls["https://ex.com/b"], ["a step change"])

    def test_html_extract(self):
        h = '<p>Sales rose "38 per cent" says <a href="https://ex.com/a">the report</a>. Unrelated "other words here".</p>'
        cs = from_html(h)
        self.assertEqual(cs[0].url, "https://ex.com/a"); self.assertEqual(cs[0].phrases, ["38 per cent"])

    def test_csv(self):
        cs = from_csv("id,url,phrases\n7,https://ex.com,\"a b || c d\"\n")
        self.assertEqual((cs[0].id, cs[0].phrases), ("7", ["a b", "c d"]))

    def test_cli_end_to_end(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "art.md")
            open(p, "w").write(f'It was "a step change in capabilities" ([source]({self.base}/a)). '
                               f'Growth hit "record growth of 40 per cent" ([data]({self.base}/b)).\n')
            code = cli.main([p, "--no-archive", "-j", "2"])
            self.assertEqual(code, 1)
            rep = json.load(open(os.path.join(d, "quoteproof_report.json")))
            st = {r["url"].rsplit("/", 1)[1]: r["status"] for r in rep["results"]}
            self.assertEqual(st, {"a": "OK", "b": "MISSING"})

if __name__ == "__main__":
    unittest.main()
