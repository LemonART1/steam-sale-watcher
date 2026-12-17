import json
import unittest

from salewatcher.client import check_url
from salewatcher.core import SaleError, parse_basic, parse_price_overview


class LiveShapeTests(unittest.TestCase):
    def test_price_numbers_are_nested_under_price_overview(self):
        body = json.dumps({"620": {"success": True, "data": {"price_overview": {
            "currency": "UAH", "initial": 24000, "final": 24000, "discount_percent": 0}}}}).encode()
        price = parse_price_overview(body, 620)
        self.assertEqual((price.currency, price.final_minor), ("UAH", 24000))

    def test_free_game_has_an_empty_list_instead_of_data(self):
        body = json.dumps({"570": {"success": True, "data": []}}).encode()
        self.assertIsNone(parse_price_overview(body, 570))

    def test_names_are_decoded(self):
        body = json.dumps({"1": {"success": True, "data": {"name": "Tom &amp; Jerry", "type": "game"}}}).encode()
        self.assertEqual(parse_basic(body, 1).name, "Tom & Jerry")

    def test_image_hosts_and_lookalikes(self):
        check_url("https://shared.akamai.steamstatic.com/x.jpg")
        with self.assertRaises(SaleError):
            check_url("https://steamstatic.com.evil.example/x.jpg")


if __name__ == "__main__":
    unittest.main()
