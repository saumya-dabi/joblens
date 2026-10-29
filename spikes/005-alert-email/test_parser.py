from pathlib import Path
import unittest
from parser import parse

EXPECTED = {
    "linkedin": ("LinkedIn", "Senior Product Manager", "Acme Labs", "Mumbai, Maharashtra, India (Hybrid)"),
    "naukri": ("Naukri", "Product Manager - Payments", "FinPay", "Mumbai"),
    "indeed": ("Indeed", "Product Manager", "Example Corp", "Mumbai, Maharashtra"),
    "glassdoor": ("Glassdoor", "Associate Product Manager", "Northstar", "Mumbai"),
}

class AlertParserTests(unittest.TestCase):
    def test_synthetic_alerts(self):
        for name, expected in EXPECTED.items():
            with self.subTest(source=name):
                row = parse((Path(__file__).parent / f"{name}.eml").read_text())
                self.assertEqual((row["source"], row["title"], row["company"], row["location"]), expected)
                self.assertTrue(row["apply_url"].startswith("https://"))

if __name__ == "__main__":
    unittest.main()
