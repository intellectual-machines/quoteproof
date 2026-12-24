"""A lost minus sign or vowel sign must not come out as OK."""
import unittest

from quoteproof.core import best_match, norm


def verdict(quote, page):
    r, _, shift = best_match(quote, norm(page))
    return "OK" if r == 1 else "MISSING" if r < 0.85 else "CHANGED" if shift else "CLOSE"


class Signs(unittest.TestCase):
    def test_minus_sign(self):
        for q, p in [("returned 3%", "it returned -3% net"), ("returned 3%", "it returned \u22123% net"),
                     ("returned -3%", "it returned 3% net"), ("a result of $5 million", "a result of -$5 million")]:
            self.assertNotEqual(verdict(q, p), "OK", (q, p))
        self.assertEqual(verdict("the fund returned 3 per cent", "the fund returned -3 per cent"), "CHANGED")
        for q, p in [("returned \u22123%", "it returned -3% net"), ("5-10 units", "about 5\u201310 units"),
                     ("we sold 3 of them", "we sold \u2014 3 of them"), ("a step - 3 of them", "a step\u20143 of them")]:
            self.assertEqual(verdict(q, p), "OK", (q, p))

    def test_minus_sign_with_a_space_after_it(self):
        for minus in ("\u2212 ", "\u2212\u00a0", "\u2212\u2009", "- ", "-\u00a0", "\u2013 "):
            page = f"net growth was {minus}3% this year"
            self.assertEqual(verdict("net growth was 3% this year", page), "CHANGED", repr(page))
            self.assertEqual(verdict("net growth was -3% this year", page), "OK", repr(page))
        for q, p in [("a loss of 3 points", "a loss of \u2212 3 points"), ("a result of $5 million", "a result of - $5 million"),
                     ("moved 3 per cent", "moved - 3 per cent"), ("change (3%)", "change (\u2212 3%)")]:
            self.assertNotEqual(verdict(q, p), "OK", (q, p))
        # dashes, ranges and subtraction are not minus signs
        for q, p in [("we sold 3 of them", "we sold \u2013 3 of them"), ("the rate 3% a year", "the rate \u2014 3% a year"),
                     ("5-10% off", "5 \u2013 10% off"), ("5-10% off", "5 \u2212 10% off"), ("8 - 3 is five", "8 \u2212 3 is five")]:
            self.assertEqual(verdict(q, p), "OK", (q, p))

    def test_vowel_signs_and_accents(self):
        # Hindi and Tamil vowel signs are part of the word
        for q, p in [("\u0926\u093f\u0928 \u0925\u093e", "\u0926\u0940\u0928 \u0925\u093e"),
                     ("\u0b95\u0bbe\u0bb2\u0bc8 \u0bb5\u0ba8\u0bcd\u0ba4\u0ba4\u0bc1", "\u0b95\u0bcb\u0bb2\u0bc8 \u0bb5\u0ba8\u0bcd\u0ba4\u0ba4\u0bc1"),
                     ("cafe\u0301 is open", "cafe is open")]:
            self.assertNotEqual(verdict(q, p), "OK", (q, p))
        self.assertEqual(verdict("\u0926\u093f\u0928 \u0925\u093e", "\u0935\u0939 \u0926\u093f\u0928 \u0925\u093e\u0964"), "OK")
        # the same accent stored in two ways
        self.assertEqual(verdict("cafe\u0301 is open", "the caf\u00e9 is open"), "OK")


if __name__ == "__main__":
    unittest.main()
