"""A minus sign before any currency must not come out as OK when the quote drops it."""
import re
import sys
import unicodedata
import unittest

from quoteproof.core import _CODES, _CUR, _LOOSE_CODES, best_match, norm


def verdict(quote, page):
    r, _, shift = best_match(quote, norm(page))
    return "OK" if r == 1 else "MISSING" if r < 0.85 else "CHANGED" if shift else "CLOSE"


class CurrencySigns(unittest.TestCase):
    def test_minus_sign_before_every_currency_sign(self):
        signs = [chr(c) for c in range(sys.maxunicode + 1) if unicodedata.category(chr(c)) == "Sc"]
        self.assertGreater(len(signs), 55)
        for cur in signs:
            self.assertTrue(re.fullmatch(_CUR, cur), hex(ord(cur)))
            for minus in ("\u2212", "\u2212 ", "-", "- ", "\u2013"):
                for gap in ("", " "):
                    page = f"we made {minus}{cur}{gap}3 million"
                    for q in (f"we made {cur}{gap}3 million", f"{cur}3 million", "3 million"):
                        self.assertNotEqual(verdict(q, page), "OK", (q, page))
                    self.assertEqual(verdict(f"we made -{cur}3 million", page), "OK", page)
            self.assertEqual(verdict(f"we made {cur}3 million", f"we made {cur} 3 million"), "OK", hex(ord(cur)))

    def test_minus_sign_before_other_currency_names(self):
        for cur in ("THB", "BDT", "PLN", "SEK", "IDR", "MXN", "VND", "NGN", "PKR", "TWD", "z\u0142", "kr", "kr.", "Rp", "\u5143", "E\u00a3",
                    "TRY", "BSD", "PHP", "COP", "MAD", "RON", "PEN", "ALL", "R", "RM", "CFA", "S/", "Bs", "Fr.", "Tk", "Lei"):
            for minus in ("\u2212", "\u2212 ", "-", "- ", "\u2013"):
                for gap in ("", " "):
                    page = f"we made {minus}{cur}{gap}3 million"
                    for q in (f"we made {cur}{gap}3 million", "3 million"):
                        self.assertNotEqual(verdict(q, page), "OK", (q, page))
                    self.assertEqual(verdict(page, page), "OK", page)
            self.assertNotEqual(verdict("3 million", f"we made {cur}\u22123 million"), "OK", cur)
            self.assertNotEqual(verdict("3 million", f"we made {cur}-3 million"), "OK", cur)
            self.assertEqual(verdict(f"{cur}5m-{cur}10m", f"about {cur}5m\u2212{cur}10m"), "OK", cur)
        self.assertNotEqual(verdict("USD5 million", "it was USD.5 million"), "OK")

    def test_a_decimal_point_straight_after_a_currency_code(self):
        codes = [c.upper() for c in _CODES] + _LOOSE_CODES + ["FCFA", "Php", "\u5143"]
        for cur in codes:
            for page in (f"we made {cur}.5 million", f"we made ({cur}.5 million)", f"we made -{cur}.5 million", f"we made {cur}-.5 million"):
                for q in (f"we made {cur}5 million", f"we made {cur} 5 million", "5 million"):
                    self.assertNotEqual(verdict(q, page), "OK", (q, page))
            self.assertEqual(verdict(f"we made {cur}0.5 million", f"we made {cur}.5 million"), "OK", cur)
            self.assertEqual(verdict(f"we made -{cur}0.5 million", f"we made \u2212{cur}.5 million"), "OK", cur)
        self.assertNotEqual(verdict("we made Php5 million", "we made \u2212Php5 million"), "OK")
        # after a short name the point belongs to the name: "Rs.5" is "Rs 5"
        for cur in ("Rs", "Rp", "kr", "Fr", "Tk", "Dhs", "Bs"):
            self.assertEqual(verdict(f"we made {cur} 5 million", f"we made {cur}.5 million"), "OK", cur)
        for q, p in [("version 5 of it", "version.5 of it"), ("see No. 5 there", "see No.5 there"), ("try 5 times", "try.5 times")]:
            self.assertEqual(verdict(q, p), "OK", (q, p))

    def test_words_that_look_like_a_currency(self):
        for q, p in [("we sold all 3 of them", "we sold - all 3 of them"), ("the top 3 teams", "the top-3 teams"),
                     ("the TOP 3 teams", "the TOP-3 teams"), ("CVE 2024 list", "CVE-2024 list"), ("COP 28 in Dubai", "COP-28 in Dubai"),
                     ("SDG 3 is health", "goals - SDG 3 is health"), ("R3 router", "parts - R3 router"), ("try 3 times", "then - try 3 times"),
                     ("CRC 32 check", "CRC-32 check"), ("BSD 3 clause", "the BSD-3-Clause licence"), ("PHP 8 is out", "PHP-8 is out")]:
            self.assertEqual(verdict(q, p), "OK", (q, p))

    def test_invisible_characters_do_not_hide_a_minus_sign(self):
        for ch in "\u2060\u200e\u200f\ufeff\u202a\u202c\u2066\u2069\u200b":
            for page in (f"it was \u2212{ch}3% net", f"it was -{ch}3% net", f"it was {ch}-{ch}$3 net"):
                self.assertNotEqual(verdict("3%" if "%" in page else "$3", page), "OK", repr(page))

    def test_two_currency_signs_are_not_equal(self):
        self.assertNotEqual(verdict("\u0e3f3 million", "it cost \u09f33 million"), "OK")


if __name__ == "__main__":
    unittest.main()
