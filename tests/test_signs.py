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

    def test_minus_sign_after_punctuation_or_before_a_spaced_currency(self):
        for q, p in [("3%", "net growth:\u2212 3% this year"), ("$ 3 million", "net growth was \u2212 $ 3 million"),
                     ("$ 3 million", "it was -$ 3 million"), ("$3 million", "it was - $ 3 million"), ("3%", "net growth:- 3% this year"),
                     ("3%", "net growth, \u2212 3%"), ("3%", "net growth\u2212 3%"), ("3%", "net growth\u22123%"), ("3%", "growth.\u22123%"),
                     ("3%", "[\u2212 3%]"), ("3%", "\u201c\u2212 3%\u201d"), ("3%", "up 5%;\u2212 3% next"), ("3%", "it was \uff0d3%"),
                     ("Rs 3 crore", "it was \u2212Rs 3 crore"), ("Rs 3 crore", "it was - Rs. 3 crore"), ("US$3m", "it was -US$3m"),
                     ("$3m", "it was -US$3m"), ("3 million", "it was \u2212$3 million"), ("3 crore", "it was \u2212 Rs 3 crore")]:
            self.assertNotEqual(verdict(q, p), "OK", (q, p))
        self.assertEqual(verdict("net growth was $ 3 million this year", "net growth was \u2212 $ 3 million this year"), "CHANGED")
        self.assertEqual(verdict("net growth was Rs 3 crore this year", "net growth was \u2212 Rs 3 crore this year"), "CHANGED")
        for q, p in [("growth: -3%", "net growth:\u2212 3% this year"), ("was -$3 million", "it was \u2212 $ 3 million"),
                     ("was -Rs 3 crore", "it was \u2212 Rs. 3 crore"), ("$5m-$10m", "about $5m\u2212$10m"), ("$5bn-$10bn", "about $5bn\u2013$10bn"),
                     ("$-3 million", "it was -$3 million"), ("covid-19 cases", "covid\u221219 cases"), ("the rate 3% a year", "the rate -- 3% a year"), ("Rs 500/- only", "Rs 500/- only")]:
            self.assertEqual(verdict(q, p), "OK", (q, p))

    def test_minus_sign_beside_a_currency_code(self):
        for money in ("USD3 million", "INR3 million", "Rs3 million", "Rs.3 million", "US $3 million", "US$ 3 million", "EUR 3 million",
                      "A$3 million", "HK$3 million", "JPY3 million", "CHF 3 million", "\u00a53 million", "\u20a93 million"):
            for minus in ("\u2212", "\u2212 ", "-", "- "):
                page = f"net growth:{minus}{money} this year"
                for q in (f"net growth:{money} this year", money, "3 million"):
                    self.assertNotEqual(verdict(q, page), "OK", (q, page))
                self.assertEqual(verdict(page, page), "OK", page)
                self.assertEqual(verdict(f"net growth: -{money}", page), "OK", page)
            self.assertEqual(verdict(money, f"net growth: {money} this year"), "OK", money)
        self.assertNotEqual(verdict("Rs..5 crore", "it was -Rs..5 crore"), "OK")
        # the sign between the code and the number
        for page in ("it was USD-3 million", "it was USD\u22123 million", "it was USD \u22123 million", "it was Rs-3 million", "it was Rs.-3 million", "it was \u00a5-3 million"):
            self.assertNotEqual(verdict("3 million", page), "OK", page)
        for q, p in [("USD5m-USD10m", "about USD5m\u2212USD10m"), ("USD5-USD10", "about USD5\u2013USD10"), ("Rs5 - Rs10", "about Rs5 \u2212 Rs10")]:
            self.assertEqual(verdict(q, p), "OK", (q, p))

    def test_another_currency_is_not_ok(self):
        for q, p in [("\u00a53 million", "it cost \u20ac3 million"), ("\u20a93 million", "it cost $3 million")]:
            self.assertNotEqual(verdict(q, p), "OK", (q, p))

    def test_decimal_without_a_leading_zero(self):
        for q, p in [("5%", "it was .5%"), ("0.5%", "it was -.5%"), ("0.5%", "it was \u2212 .5%")]:
            self.assertNotEqual(verdict(q, p), "OK", (q, p))
        for q, p in [("0.5%", "it was .5%"), ("-0.5%", "it was \u2212.5%"), ("and then 5 people", "and then ...5 people")]:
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
