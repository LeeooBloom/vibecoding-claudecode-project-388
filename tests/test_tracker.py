import importlib.util
from pathlib import Path
import unittest


def load(relative_path):
    path = Path(__file__).resolve().parents[1] / relative_path
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


parser = load(".claude/skills/extract-price/scripts/parse_price.py")
tracker = load(".claude/skills/tracker/scripts/diff.py")


class PriceTests(unittest.TestCase):
    def test_text_fallback_ignores_cashback_and_similar_items(self):
        page = "<p>Кешбэк 300 ₽</p><p>Билет 3694 ₽</p><h2>Похожие</h2><p>Цена 800 ₽</p>"
        self.assertEqual(parser.parse(page)["regular_price"], 3694)
        self.assertIsNotNone(parser.parse("<h2>Похожие</h2><p>Цена 500 ₽</p>")["error"])
        self.assertIsNotNone(parser.parse("<p>Кешбэк 300 ₽</p><p>3694 ₽</p>")["error"])

    def test_metadata_attribute_order_and_currency(self):
        page = "<meta content='3694' property='product:price:amount'>"
        page += "<meta content='RUB' property='product:price:currency'>"
        self.assertEqual(parser.parse(page)["regular_price"], 3694)
        foreign = ('<script type="application/ld+json">'
                   '{"@type":"Product","offers":{"price":"100","priceCurrency":"USD"}}'
                   '</script>')
        parsed = parser.parse(foreign)
        self.assertEqual(parsed["currency"], "USD")
        self.assertIsNone(parsed["regular_price"])
        self.assertIn("USD", parsed["error"])

    def test_installments_need_payment_context(self):
        page = "<p>Билет 3694 ₽</p><p>Сплит-система в подарок</p><footer>Рассрочка</footer>"
        self.assertFalse(parser.parse(page)["has_credit"])
        payment = ("<h2>Способы оплаты</h2><p>Окончательный список доступен при оплате</p>"
                   "<p>Visa</p><p>MasterCard</p><p>Мир</p><p>СБП</p>"
                   "<p>Ozon Банк</p><p>Кредитная Ozon Карта</p><p>Ozon Рассрочка</p>")
        self.assertTrue(parser.parse(page + payment)["has_credit"])


def row(price, sale=None, credit=True, error=None):
    return {"url": "https://example.test/ticket", "regular_price": price,
            "sale_price": sale, "has_credit": credit, "error": error}


class HistoryTests(unittest.TestCase):
    def test_failure_retains_last_price_and_credit(self):
        ok = row(3200, 3000)
        failed = row(None, credit=False, error="HTTP 503")
        previous = [ok]
        for _ in range(2):
            result = tracker.diff(previous, [failed])
            self.assertEqual(result["changes"], [])
            self.assertEqual(result["technical"][0]["reason"], "HTTP 503")
            previous = result["run"]
            self.assertIsNone(previous[0]["has_credit"])
            self.assertEqual(previous[0]["last_success"]["regular_price"], 3200)
        recovered = tracker.diff(previous, [ok])
        self.assertEqual(recovered["changes"], [])
        self.assertEqual(recovered["technical"][0]["kind"], "price_back")
        changed = tracker.diff(previous, [row(3450)])
        self.assertEqual(
            [ev["kind"] for ev in changed["significant"][0]["fields"]],
            ["price_up", "sale_ended"],
        )

    def test_legacy_gap_with_and_without_history(self):
        legacy = {"url": "https://example.test/ticket", "regular_price": None,
                  "sale_price": None, "has_credit": False}
        current = [row(3300)]
        self.assertEqual(tracker.diff([legacy], current)["changes"], [])
        result = tracker.diff([legacy], current, [[row(3200)]])
        self.assertEqual(result["significant"][0]["fields"][0]["old"], 3200)
        self.assertEqual(tracker.diff([legacy], current, [[], [row(3200)]])["changes"], [])

    def test_first_run_and_removed_item(self):
        first = tracker.diff(None, [row(None, error="HTTP 503")])
        self.assertTrue(first["first_run"])
        self.assertEqual(first["technical"][0]["kind"], "price_missing")
        removed = tracker.diff([row(3300)], [])
        self.assertEqual(removed["significant"][0]["kind"], "removed_item")


if __name__ == "__main__":
    unittest.main()
