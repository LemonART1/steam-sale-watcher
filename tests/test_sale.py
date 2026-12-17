import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from salewatcher.core import (
    HistoryPoint,
    PriceInfo,
    SaleError,
    WatchedGame,
    evaluate,
    lowest_seen,
    parse_app_input,
    parse_basic,
    parse_price_overview,
    parse_profile_input,
    parse_wishlist,
    should_notify,
)
from salewatcher.client import SteamTelegramClient
from salewatcher.store import Store, atomic_write_json

WISHLIST = b'{"response":{"items":[{"appid":4000,"priority":1,"date_added":100},{"appid":4001,"priority":0,"date_added":200}]}}'
WISHLIST_PRIVATE = b'{"response":{}}'
PRICES = {
    "4000": {"success": True, "data": {"price_overview": {"currency": "UAH", "initial": 99900, "final": 49900, "discount_percent": 50}}},
    "4001": {"success": True, "data": []},
    "4002": {"success": True, "data": {}},
}


def prices_body(appids):
    payload = {str(a): PRICES.get(str(a), {"success": False, "data": {}}) for a in appids}
    # Free games have no price_overview data even on success.
    for key in ("4001", "4002"):
        if key in payload:
            payload[key] = {"success": True, "data": {}}
    return json.dumps(payload).encode()


class ParsingTests(unittest.TestCase):
    def test_profile_inputs(self):
        self.assertEqual(parse_profile_input("76561198000000001"), ("steamid64", "76561198000000001"))
        self.assertEqual(parse_profile_input("steamcommunity.com/id/demo-user"), ("vanity", "demo-user"))
        with self.assertRaises(SaleError):
            parse_profile_input("https://example.com/id/x")
        with self.assertRaises(SaleError):
            parse_profile_input("?")

    def test_app_inputs(self):
        self.assertEqual(parse_app_input("730"), 730)
        self.assertEqual(parse_app_input("https://store.steampowered.com/app/730/CS/"), 730)
        self.assertEqual(parse_app_input("store.steampowered.com/agecheck/app/440/"), 440)
        self.assertEqual(parse_app_input("steam://run/570"), 570)
        with self.assertRaises(SaleError):
            parse_app_input("https://example.com/app/730")
        with self.assertRaises(SaleError):
            parse_app_input("not a game")

    def test_wishlist_fixture_and_private(self):
        entries = parse_wishlist(WISHLIST)
        self.assertEqual([e.appid for e in entries], [4000, 4001])
        with self.assertRaises(SaleError) as caught:
            parse_wishlist(WISHLIST_PRIVATE)
        self.assertEqual(caught.exception.code, "wishlist_private")

    def test_price_and_basic_parsing(self):
        price = parse_price_overview(prices_body([4000]), 4000)
        self.assertEqual((price.currency, price.final_minor, price.discount_percent), ("UAH", 49900, 50))
        self.assertIsNone(parse_price_overview(prices_body([4001]), 4001))
        self.assertIsNone(parse_price_overview(prices_body([4002]), 4002))
        basic = parse_basic(b'{"4000":{"success":true,"data":{"name":"Demo Game","header_image":"https://x/h.jpg","type":"game"}}}', 4000)
        self.assertEqual(basic.name, "Demo Game")
        self.assertIsNone(parse_basic(b'{"4000":{"success":false}}', 4000))


class ClientTests(unittest.TestCase):
    def test_price_batches_of_40(self):
        urls = []

        def fetch(method, url, body=None):
            urls.append(url)
            ids = url.split("appids=")[1].split("&")[0].split(",")
            return 200, prices_body([int(x) for x in ids]), url

        client = SteamTelegramClient(fetch=fetch, sleep=lambda s: None, monotonic=lambda: 0.0)
        appids = list(range(4000, 4000 + 85))
        result = client.prices(appids, "UA")
        self.assertEqual(len(urls), 3)
        self.assertIn("filters=price_overview", urls[0])
        self.assertEqual(len(result), 85)
        self.assertEqual(result[4000].final_minor, 49900)
        self.assertIsNone(result[4001])  # free / no price data is a normal case

    def test_rate_limit_with_fake_clock(self):
        clock = {"now": 0.0}
        sleeps = []

        def sleep(seconds):
            sleeps.append(seconds)
            clock["now"] += seconds

        def fetch(method, url, body=None):
            return 200, prices_body([4000]), url

        client = SteamTelegramClient(fetch=fetch, sleep=sleep, monotonic=lambda: clock["now"])
        client.prices([4000], "UA")
        client.prices([4000], "UA")
        self.assertEqual(sleeps, [1.5])

    def test_429_retry(self):
        calls = {"n": 0}
        sleeps = []

        def fetch(method, url, body=None):
            calls["n"] += 1
            if calls["n"] == 1:
                return 429, b"", url
            return 200, prices_body([4000]), url

        client = SteamTelegramClient(fetch=fetch, sleep=lambda s: sleeps.append(s), monotonic=lambda: 0.0)
        result = client.prices([4000], "UA")
        self.assertEqual(result[4000].final_minor, 49900)
        self.assertTrue(any(s >= 6 for s in sleeps))


class RuleTests(unittest.TestCase):
    def watched(self, **kwargs):
        defaults = dict(appid=1, name="G", source="wishlist", last_price=PriceInfo("UAH", 100000, 40000, 60))
        defaults.update(kwargs)
        return WatchedGame(**defaults)

    def test_price_rule(self):
        game = self.watched(target_price_minor=50000, target_currency="UAH")
        self.assertTrue(evaluate(game, "UAH", 0).matched)
        game.last_price = PriceInfo("UAH", 100000, 60000, 40)
        self.assertFalse(evaluate(game, "UAH", 0).matched)

    def test_discount_rule_and_both(self):
        game = self.watched(target_discount=50)
        self.assertTrue(evaluate(game, "UAH", 0).matched)
        game.target_discount = 70
        game.target_price_minor = 50000
        game.target_currency = "UAH"
        self.assertTrue(evaluate(game, "UAH", 0).matched)  # price side still matches

    def test_global_rule_only_for_wishlist(self):
        wishlist_game = self.watched(source="wishlist")
        self.assertTrue(evaluate(wishlist_game, "UAH", 50).matched)
        manual_game = self.watched(source="manual", appid=2)
        self.assertFalse(evaluate(manual_game, "UAH", 50).matched)

    def test_currency_change_no_false_match(self):
        game = self.watched(target_price_minor=1000, target_currency="USD")
        result = evaluate(game, "UAH", 0)
        self.assertFalse(result.matched)
        self.assertTrue(result.wrong_currency)
        # The same target in the current currency matches a cheap price.
        game.target_currency = "UAH"
        game.target_price_minor = 500000
        self.assertTrue(evaluate(game, "UAH", 0).matched)

    def test_history_lowest_is_currency_aware(self):
        points = [
            HistoryPoint(1, 50000, 90000, 40, "UAH"),
            HistoryPoint(2, 30000, 90000, 60, "UAH"),
            HistoryPoint(3, 100, 90000, 99, "USD"),
        ]
        self.assertEqual(lowest_seen(points, "UAH"), 30000)
        self.assertEqual(lowest_seen(points, "USD"), 100)
        self.assertIsNone(lowest_seen(points, "EUR"))

    def test_notification_suppression(self):
        game = self.watched(target_discount=50)
        evaluation = evaluate(game, "UAH", 50)
        self.assertTrue(should_notify(game, evaluation))
        game.notified_minor = 40000
        game.notified_currency = "UAH"
        self.assertFalse(should_notify(game, evaluation))  # same level again
        game.last_price = PriceInfo("UAH", 100000, 39000, 61)
        self.assertTrue(should_notify(game, evaluate(game, "UAH", 50)))  # lower again
        game.last_price = PriceInfo("UAH", 100000, 45000, 55)
        self.assertFalse(should_notify(game, evaluate(game, "UAH", 50)))  # higher than notified


class CheckFlowTests(unittest.TestCase):
    def _state(self, folder, fetch, telegram_token="TOKENSECRET"):
        from salewatcher.app import AppState

        client = SteamTelegramClient(fetch=fetch, sleep=lambda s: None, monotonic=lambda: 0.0)
        state = AppState(data_dir=Path(folder), client=client)
        state.store.data["telegram_token"] = telegram_token
        state.store.data["telegram_chat_id"] = "4242"
        game = WatchedGame(
            appid=4000,
            name="Demo Game",
            source="wishlist",
            target_discount=40,
            last_price=PriceInfo("UAH", 99900, 49900, 50),
        )
        state.store.set_games([game])
        state.store.save_config()
        return state

    def test_check_mode_on_fixtures_sends_once(self):
        folder = tempfile.mkdtemp()
        sent = []

        def fetch(method, url, body=None):
            if "api.telegram.org" in url:
                sent.append(body.decode("utf-8"))
                self.assertNotIn("TOKENSECRET", sent[-1])
                return 200, b'{"ok":true}', url
            if "appdetails" in url and "price_overview" in url:
                return 200, prices_body([4000]), url
            if "appdetails" in url:
                return 200, b'{"4000":{"success":true,"data":{"name":"Demo Game","header_image":""}}}', url
            return 404, b"", url

        state = self._state(folder, fetch)
        summary = state.run_check()
        self.assertEqual(summary["checked"], 1)
        self.assertEqual(summary["deals"], 1)
        self.assertEqual(summary["notified"], 1)
        self.assertEqual(len(sent), 1)
        self.assertIn("Demo Game", sent[0])
        self.assertIn("store.steampowered.com/app/4000", sent[0])
        # Second pass at the same price must not notify again.
        summary2 = state.run_check()
        self.assertEqual(summary2["notified"], 0)
        self.assertEqual(len(sent), 1)
        # History was recorded.
        self.assertEqual(len(state.store.points(4000)), 2)

    def test_telegram_failure_does_not_crash_check(self):
        folder = tempfile.mkdtemp()

        def fetch(method, url, body=None):
            if "api.telegram.org" in url:
                return 500, b'{"ok":false}', url
            if "price_overview" in url:
                return 200, prices_body([4000]), url
            return 200, b'{"4000":{"success":true,"data":{"name":"Demo Game"}}}', url

        state = self._state(folder, fetch)
        summary = state.run_check()
        self.assertTrue(summary["telegram_error"])
        self.assertEqual(summary["notified"], 0)
        # The failure text shown to the user must not contain the token.
        self.assertNotIn("TOKENSECRET", state.last_error)

    def test_check_cli_demo_no_window(self):
        import io
        from contextlib import redirect_stdout

        from salewatcher.app import main

        folder = tempfile.mkdtemp()
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            main(["--check", "--demo", "--data-dir", folder])
        output = buffer.getvalue()
        self.assertIn("checked=", output)
        self.assertIn("deals=", output)

    def test_atomic_config_write(self):
        folder = Path(tempfile.mkdtemp())
        path = folder / "config.json"
        atomic_write_json(path, {"a": 1})
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"a": 1})
        leftovers = [p.name for p in folder.iterdir() if ".tmp-" in p.name]
        self.assertEqual(leftovers, [])

    def test_store_roundtrip_history(self):
        folder = Path(tempfile.mkdtemp())
        store = Store(folder)
        store.append_history(4000, HistoryPoint(10, 50000, 90000, 44, "UAH"))
        store.save_history()
        reloaded = Store(folder)
        self.assertEqual(reloaded.points(4000)[0].final_minor, 50000)

    def test_secrets_not_in_view(self):
        from salewatcher.app import AppState

        folder = tempfile.mkdtemp()
        state = AppState(data_dir=Path(folder))
        state.store.data["telegram_token"] = "TOKENSECRET"
        state.store.data["telegram_chat_id"] = "4242"
        state.store.data["api_key"] = "APISECRET"
        state.store.data["steamid"] = "76561198000000001"
        state.store.set_games([WatchedGame(appid=4000, name="Demo Game", source="manual")])
        payload = state.view()
        rendered = str(payload)
        self.assertNotIn("TOKENSECRET", rendered)
        self.assertNotIn("APISECRET", rendered)
        self.assertNotIn("76561198000000001", rendered)
        self.assertNotIn("4242", rendered)
        self.assertTrue(payload["settings"]["has_telegram"])

    def test_strings_parity(self):
        import re

        text = (Path(__file__).resolve().parents[1] / "src" / "salewatcher" / "web" / "strings.js").read_text(encoding="utf-8")
        en_block = text.split("en: {", 1)[1].split("\n  },", 1)[0]
        ru_block = text.split("ru: {", 1)[1].split("\n  },", 1)[0]
        keys = lambda block: re.findall(r"^\s{4}(\w+):", block, re.M)
        values = lambda block: re.findall(r'^\s{4}\w+: "(.*)",?$', block, re.M)
        self.assertEqual(sorted(keys(en_block)), sorted(keys(ru_block)))
        self.assertGreater(len(keys(en_block)), 50)
        for value in values(en_block) + values(ru_block):
            self.assertTrue(value.strip())

    def test_server_without_token_is_403(self):
        from salewatcher import shell

        web = Path(__file__).resolve().parents[1] / "src" / "salewatcher" / "web"
        server = shell.make_server(web, {}, "tok")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            request = urllib.request.Request(
                f"http://127.0.0.1:{server.server_port}/api/view",
                data=b"{}",
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(request, timeout=5)
            self.assertEqual(caught.exception.code, 403)
        finally:
            server.shutdown()


if __name__ == "__main__":
    unittest.main()
