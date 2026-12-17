# -*- coding: utf-8 -*-
"""Sale Watcher server: watch list, price checks, Telegram alerts."""
from __future__ import annotations

import argparse
import tempfile
import threading
import time
import webbrowser
import zlib
from pathlib import Path

from . import shell
from .client import SteamTelegramClient
from .core import (
    COUNTRIES,
    BasicInfo,
    HistoryPoint,
    PriceInfo,
    SaleError,
    WatchedGame,
    country_info,
    evaluate,
    format_minor,
    lowest_seen,
    parse_app_input,
    should_notify,
)
from .store import Store, app_dir

APP_TITLE = "Sale Watcher"
DEMO_GAMES = [
    # appid, name, initial, final, discount, target_price_minor, target_discount
    (3100001, "Ironpetal Odyssey", 99900, 49900, 50, 60000, None),
    (3100002, "The Clockwork Ear", 149900, 59900, 60, None, 40),
    (3100003, "Paper Lanterns", 79900, 69900, 13, None, 50),
    (3100004, "Deep Signal", 249900, 124900, 50, 99900, None),
    (3100005, "Cinder Reef", 49900, 49900, 0, None, None),
    (3100006, "The Ninth Orchard", 89900, 26900, 70, 2000, None),
    (3100007, "Velvet Meridian", 119900, 89900, 25, None, 75),
    (3100008, "Hollow Circuit", 59900, 11900, 80, None, 60),
]


def _png_rgb(width: int, height: int, rows: list[bytes]) -> bytes:
    import struct

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + row for row in rows)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 6))
        + chunk(b"IEND", b"")
    )


def fallback_cover_png(name: str, width: int = 460, height: int = 215) -> bytes:
    import colorsys

    digest = 0
    for char in name:
        digest = (digest * 31 + ord(char)) & 0xFFFFFFFF
    hue = digest % 360
    r1, g1, b1 = colorsys.hsv_to_rgb(hue / 360, 0.5, 0.5)
    r2, g2, b2 = colorsys.hsv_to_rgb(((hue + 70) % 360) / 360, 0.6, 0.3)
    rows: list[bytes] = []
    for y in range(height):
        t = y / max(1, height - 1)
        row = bytearray()
        for x in range(width):
            u = x / max(1, width - 1)
            blend = (t + u) / 2
            row += bytes(
                (
                    int(255 * (r1 + (r2 - r1) * blend)),
                    int(255 * (g1 + (g2 - g1) * blend)),
                    int(255 * (b1 + (b2 - b1) * blend)),
                )
            )
        rows.append(bytes(row))
    return _png_rgb(width, height, rows)


class AppState:
    def __init__(self, demo: bool = False, data_dir: Path | None = None, client=None, opener=None):
        self.demo = demo
        self.store = Store(Path(data_dir) if data_dir else None)
        self.client = client or SteamTelegramClient()
        self.opener = opener or (lambda url: webbrowser.open(url))
        self.work_dir = Path(tempfile.mkdtemp(prefix="sale-watcher-"))
        self.fallback_dir = self.work_dir / "fallback-covers"
        self.fallback_dir.mkdir(parents=True, exist_ok=True)
        self.selected_appid: int | None = None
        self.last_error = ""
        self.job = {"running": False, "progress": 0, "error_code": "", "done": True}
        self.lock = threading.Lock()
        self._generation = 0
        if demo:
            self._install_demo()

    # -- demo -------------------------------------------------------------------
    def _install_demo(self) -> None:
        now = int(time.time())
        games: list[WatchedGame] = []
        history: dict[str, list[HistoryPoint]] = {}
        for appid, name, initial, final, discount, target_price, target_discount in DEMO_GAMES:
            # Demo prices are dollars, one tenth of the table values, in minor units.
            initial, final = initial // 10, final // 10
            if target_price and appid != 3100006:
                target_price //= 10
            game = WatchedGame(
                appid=appid,
                name=name,
                source="wishlist",
                target_price_minor=target_price,
                target_currency="EUR" if appid == 3100006 else ("USD" if target_price else ""),
                target_discount=target_discount,
                last_price=PriceInfo("USD", initial, final, discount),
                last_checked_ts=now - 3600,
            )
            games.append(game)
            points = []
            for index, days_ago in enumerate((21, 14, 9, 5, 2, 0)):
                frac = index / 5
                point_final = int(initial - (initial - final) * frac)
                points.append(
                    HistoryPoint(
                        ts=now - days_ago * 86400,
                        final_minor=point_final,
                        initial_minor=initial,
                        discount_percent=max(0, round(100 * (initial - point_final) / initial)) if initial else 0,
                        currency="USD",
                    )
                )
            history[str(appid)] = points
        self.store.data["games"] = [game.to_dict() for game in games]
        self.store.data["country"] = "US"
        self.store.data["global_discount"] = 45
        self.store.data["last_check_ts"] = now - 3600
        self.store.data["profile_label"] = "Demo Player"
        self.store.history = history
        self.selected_appid = games[0].appid

    # -- checking -----------------------------------------------------------------
    def run_check(self, job: dict | None = None) -> dict:
        """One full pass. Returns a summary dict; never raises for one bad game."""
        summary = {"checked": 0, "deals": 0, "notified": 0, "telegram_error": False, "failed_batches": 0}
        now = int(time.time())
        currency, _exp, _locale = country_info(self.store.country)
        with self.lock:
            games = self.store.games()
            steamid = str(self.store.data.get("steamid") or "")
        if self.demo:
            summary["checked"] = len(games)
            for game in games:
                if evaluate(game, currency, self.store.global_discount).matched:
                    summary["deals"] += 1
            return summary

        if steamid:
            try:
                entries = self.client.wishlist(steamid, self.store.api_key)
                by_appid = {g.appid: g for g in games}
                merged: list[WatchedGame] = []
                for entry in entries:
                    existing = by_appid.get(entry.appid)
                    if existing:
                        existing.source = "wishlist"
                        existing.priority = entry.priority
                        merged.append(existing)
                    else:
                        merged.append(WatchedGame(appid=entry.appid, source="wishlist", priority=entry.priority))
                for game in games:
                    if game.source == "manual" and game.appid not in {e.appid for e in entries}:
                        merged.append(game)
                games = merged
            except SaleError as error:
                self.last_error = error.code
                summary["failed_batches"] += 1

        appids = [game.appid for game in games]
        try:
            prices = self.client.prices(appids, self.store.country)
        except SaleError as error:
            self.last_error = error.code
            summary["failed_batches"] += 1
            prices = {}
        if job is not None:
            job["progress"] = 40

        for game in games:
            price = prices.get(game.appid)
            if price is not None:
                game.last_price = price
                self.store.append_history(
                    game.appid,
                    HistoryPoint(now, price.final_minor, price.initial_minor, price.discount_percent, price.currency),
                )
            game.last_checked_ts = now
            summary["checked"] += 1

        # Names and covers for games that do not have them yet.
        for game in games:
            if game.name and self.store.cover_path(game.appid) is not None:
                continue
            cached = self.store.get_basic(game.appid, self.store.country, "en")
            basic: BasicInfo | None = None
            if cached:
                basic = BasicInfo(cached.get("name", ""), cached.get("header_image", ""), cached.get("game_type", "game"), bool(cached.get("is_free")))
            elif not game.name or self.store.cover_path(game.appid) is None:
                try:
                    basic = self.client.basic(game.appid, self.store.country, "en")
                except SaleError:
                    basic = None
                if basic is not None:
                    self.store.put_basic(
                        game.appid,
                        self.store.country,
                        "en",
                        {
                            "name": basic.name,
                            "header_image": basic.header_image,
                            "game_type": basic.game_type,
                            "is_free": basic.is_free,
                        },
                    )
            if basic is not None:
                if not game.name:
                    game.name = basic.name
                if basic.header_image and self.store.cover_path(game.appid) is None:
                    cover = self.client.download_cover(basic.header_image)
                    if cover:
                        self.store.put_cover(game.appid, cover)
        if job is not None:
            job["progress"] = 75

        token = self.store.telegram_token
        chat_id = self.store.telegram_chat_id
        for game in games:
            evaluation = evaluate(game, currency, self.store.global_discount)
            if evaluation.matched:
                summary["deals"] += 1
            if not should_notify(game, evaluation):
                continue
            if not token or not chat_id:
                continue
            price = game.last_price
            assert price is not None
            _cur, exponent, _loc = country_info(self.store.country)
            text = (
                f"{game.name or 'App ' + str(game.appid)}\n"
                f"{format_minor(price.final_minor, price.currency, exponent)} "
                f"(was {format_minor(price.initial_minor, price.currency, exponent)}, -{price.discount_percent}%)\n"
                f"https://store.steampowered.com/app/{game.appid}/"
            )
            try:
                self.client.telegram_send(token, chat_id, text)
                game.notified_minor = price.final_minor
                game.notified_currency = price.currency
                summary["notified"] += 1
            except SaleError:
                summary["telegram_error"] = True
                self.last_error = "telegram_failed"

        with self.lock:
            self.store.set_games(games)
            self.store.data["last_check_ts"] = now
            self.store.save_config()
            self.store.save_history()
        if job is not None:
            job["progress"] = 100
        return summary

    def start_check(self) -> None:
        with self.lock:
            if self.job["running"]:
                raise ValueError("job_busy")
            self.job = {"running": True, "progress": 5, "error_code": "", "done": False}

        def target() -> None:
            try:
                self.run_check(self.job)
                with self.lock:
                    self.job.update({"running": False, "done": True, "progress": 100})
            except Exception:
                with self.lock:
                    self.job.update({"running": False, "done": True, "error_code": "job_failed"})
                    self.last_error = "job_failed"

        threading.Thread(target=target, daemon=True).start()

    def scheduler_loop(self) -> None:
        while True:
            time.sleep(30)
            if self.demo:
                continue
            due = int(time.time()) - int(self.store.data.get("last_check_ts") or 0)
            if due >= self.store.interval_hours * 3600 and not self.job["running"]:
                if self.store.games() or self.store.data.get("steamid"):
                    try:
                        self.start_check()
                    except ValueError:
                        pass

    # -- view -----------------------------------------------------------------------
    def view(self) -> dict:
        with self.lock:
            games = self.store.games()
            currency, exponent, locale = country_info(self.store.country)
            payload_games = []
            below = 0
            for game in games:
                evaluation = evaluate(game, currency, self.store.global_discount)
                if evaluation.matched:
                    below += 1
                points = self.store.points(game.appid)
                lowest = lowest_seen(points, currency) if points else None
                price = game.last_price
                payload_games.append(
                    {
                        "appid": game.appid,
                        "name": game.name or f"App {game.appid}",
                        "source": game.source,
                        "priority": game.priority,
                        "price": (
                            {
                                "currency": price.currency,
                                "initial_minor": price.initial_minor,
                                "final_minor": price.final_minor,
                                "discount_percent": price.discount_percent,
                            }
                            if price
                            else None
                        ),
                        "below_target": evaluation.matched,
                        "reasons": evaluation.reasons,
                        "wrong_currency": evaluation.wrong_currency,
                        "effective_discount": evaluation.effective_discount,
                        "target_price_minor": game.target_price_minor,
                        "target_currency": game.target_currency,
                        "target_discount": game.target_discount,
                        "lowest_seen_minor": lowest,
                        "history": [
                            {"ts": p.ts, "final_minor": p.final_minor, "discount_percent": p.discount_percent}
                            for p in points
                            if p.currency == currency
                        ],
                        "cover": f"cover{game.appid}",
                        "last_checked_ts": game.last_checked_ts,
                    }
                )
            selected = None
            if self.selected_appid is not None:
                selected = next((g for g in payload_games if g["appid"] == self.selected_appid), None)
            if selected is None and payload_games:
                selected = payload_games[0]
                self.selected_appid = selected["appid"]
            deals = [g for g in payload_games if g["below_target"]]
            deals.sort(
                key=lambda g: (
                    -(g["price"]["discount_percent"] if g["price"] else 0),
                    -((g["price"]["initial_minor"] - g["price"]["final_minor"]) if g["price"] else 0),
                    g["name"],
                )
            )
            return {
                "settings": {
                    "country": self.store.country,
                    "currency": currency,
                    "exponent": exponent,
                    "locale": locale,
                    "interval_hours": self.store.interval_hours,
                    "global_discount": self.store.global_discount,
                    "has_api_key": bool(self.store.api_key),
                    "has_telegram": bool(self.store.telegram_token and self.store.telegram_chat_id),
                    "profile_label": str(self.store.data.get("profile_label") or ""),
                    "has_profile": bool(self.store.data.get("steamid")),
                },
                "countries": [
                    {"code": code, "currency": curr, "exponent": exp, "locale": loc}
                    for code, curr, exp, loc in COUNTRIES
                ],
                "stats": {
                    "total": len(payload_games),
                    "below_target": below,
                    "last_check_ts": int(self.store.data.get("last_check_ts") or 0),
                },
                "games": payload_games,
                "deals": deals,
                "selected": selected,
                "job": dict(self.job),
                "load_error": self.last_error,
                "is_demo": self.demo,
            }

    def cover_path(self, appid: int) -> Path:
        cached = self.store.cover_path(appid)
        if cached is not None:
            return cached
        fallback = self.fallback_dir / f"cover_{appid}.png"
        if not fallback.is_file():
            game = next((g for g in self.store.games() if g.appid == appid), None)
            name = game.name if game and game.name else f"App {appid}"
            fallback.write_bytes(fallback_cover_png(name))
        return fallback


def build_handlers(state: AppState) -> dict:
    def get_view(body: dict) -> dict:
        if isinstance(body.get("appid"), int):
            state.selected_appid = body["appid"]
        return state.view()

    def connect_wishlist(body: dict) -> dict:
        if state.demo:
            raise SaleError("demo_no_network")
        steamid = state.client.resolve(str(body.get("input") or ""))
        label = str(body.get("label") or "").strip() or str(body.get("input") or "")
        # Validate the wishlist right away so the page can show the steps screen.
        state.client.wishlist(steamid, state.store.api_key)
        with state.lock:
            state.store.data["steamid"] = steamid
            state.store.data["profile_label"] = label
            state.store.save_config()
            state.last_error = ""
        state.start_check()
        return {}

    def add_game(body: dict) -> dict:
        appid = parse_app_input(str(body.get("input") or ""))
        with state.lock:
            games = state.store.games()
            if any(g.appid == appid for g in games):
                state.selected_appid = appid
                return {"exists": True}
            name = ""
            if state.demo:
                name = f"Demo game {appid}"
                game = WatchedGame(appid=appid, name=name, source="manual")
            else:
                game = WatchedGame(appid=appid, source="manual")
                cached = state.store.get_basic(appid, state.store.country, "en")
                if cached:
                    game.name = str(cached.get("name") or "")
                else:
                    basic = state.client.basic(appid, state.store.country, "en")
                    if basic is not None:
                        game.name = basic.name
                        state.store.put_basic(
                            appid,
                            state.store.country,
                            "en",
                            {"name": basic.name, "header_image": basic.header_image, "game_type": basic.game_type, "is_free": basic.is_free},
                        )
                        if basic.header_image:
                            cover = state.client.download_cover(basic.header_image)
                            if cover:
                                state.store.put_cover(appid, cover)
            games.append(game)
            state.store.set_games(games)
            state.store.save_config()
            state.selected_appid = appid
        if not state.demo:
            state.start_check()
        return {}

    def remove_game(body: dict) -> dict:
        appid = int(body.get("appid"))
        with state.lock:
            games = [g for g in state.store.games() if g.appid != appid]
            state.store.set_games(games)
            state.store.save_config()
            if state.selected_appid == appid:
                state.selected_appid = games[0].appid if games else None
        return {}

    def set_target(body: dict) -> dict:
        appid = int(body.get("appid"))
        _currency, exponent, _locale = country_info(state.store.country)
        price_raw = str(body.get("price") or "").strip()
        discount_raw = str(body.get("discount") or "").strip()
        with state.lock:
            games = state.store.games()
            game = next((g for g in games if g.appid == appid), None)
            if game is None:
                raise SaleError("game_not_found")
            if price_raw:
                try:
                    value = float(price_raw.replace(",", "."))
                except ValueError:
                    raise SaleError("bad_target")
                if value < 0:
                    raise SaleError("bad_target")
                game.target_price_minor = int(round(value * (10**exponent)))
                game.target_currency = country_info(state.store.country)[0]
            else:
                game.target_price_minor = None
                game.target_currency = ""
            if discount_raw:
                try:
                    discount = int(float(discount_raw))
                except ValueError:
                    raise SaleError("bad_target")
                if not 0 <= discount <= 100:
                    raise SaleError("bad_target")
                game.target_discount = discount
            else:
                game.target_discount = None
            state.store.set_games(games)
            state.store.save_config()
        return {}

    def set_settings(body: dict) -> dict:
        with state.lock:
            if str(body.get("country") or "") in {code for code, _c, _e, _l in COUNTRIES}:
                state.store.data["country"] = str(body["country"])
            if "interval_hours" in body:
                try:
                    state.store.data["interval_hours"] = max(1, min(24, int(body["interval_hours"])))
                except (TypeError, ValueError):
                    pass
            if "global_discount" in body:
                try:
                    state.store.data["global_discount"] = max(0, min(100, int(body["global_discount"])))
                except (TypeError, ValueError):
                    pass
            if isinstance(body.get("api_key"), str) and body["api_key"] != "":
                state.store.data["api_key"] = body["api_key"].strip()
            state.store.save_config()
        return {}

    def set_telegram(body: dict) -> dict:
        with state.lock:
            token = str(body.get("token") or "").strip()
            chat_id = str(body.get("chat_id") or "").strip()
            if token:
                state.store.data["telegram_token"] = token
            if "chat_id" in body:
                state.store.data["telegram_chat_id"] = chat_id
            state.store.save_config()
        return {}

    def clear_telegram(body: dict) -> dict:
        with state.lock:
            state.store.data["telegram_token"] = ""
            state.store.data["telegram_chat_id"] = ""
            state.store.save_config()
        return {}

    def test_telegram(body: dict) -> dict:
        lang = str(body.get("lang") or "en")
        text = "Sale Watcher: test message, alerts work." if lang != "ru" else "Sale Watcher: тестовое сообщение, уведомления работают."
        state.client.telegram_send(state.store.telegram_token, state.store.telegram_chat_id, text)
        return {"ok": True}

    def check_now(body: dict) -> dict:
        if state.demo:
            state.run_check()
            return {}
        state.start_check()
        return {}

    def open_store(body: dict) -> dict:
        appid = body.get("appid")
        if not isinstance(appid, int) or isinstance(appid, bool):
            raise SaleError("bad_appid")
        if appid not in {g.appid for g in state.store.games()}:
            raise SaleError("bad_appid")
        state.opener(f"https://store.steampowered.com/app/{appid}/")
        return {"ok": True}

    def media(body: dict) -> dict:
        media_id = str(body.get("id") or "")
        if not media_id.startswith("cover"):
            raise SaleError("media_not_found")
        suffix = media_id.removeprefix("cover")
        if not suffix.isdigit():
            raise SaleError("media_not_found")
        return {"path": str(state.cover_path(int(suffix)))}

    return {
        "view": get_view,
        "connect_wishlist": connect_wishlist,
        "add_game": add_game,
        "remove_game": remove_game,
        "set_target": set_target,
        "set_settings": set_settings,
        "set_telegram": set_telegram,
        "clear_telegram": clear_telegram,
        "test_telegram": test_telegram,
        "check_now": check_now,
        "open_store": open_store,
        "media": media,
    }


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(prog="salewatcher")
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--serve-only", action="store_true")
    parser.add_argument("--check", action="store_true", help="one check pass without a window")
    parser.add_argument("--data-dir", default="", help="override the config directory (used by tests)")
    args = parser.parse_args(argv)

    data_dir = Path(args.data_dir) if args.data_dir else None
    state = AppState(demo=args.demo, data_dir=data_dir)
    handlers = build_handlers(state)

    if args.check:
        summary = state.run_check()
        print(
            f"checked={summary['checked']} deals={summary['deals']} "
            f"notified={summary['notified']} telegram_error={summary['telegram_error']}"
        )
        return

    web_dir = Path(__file__).resolve().parent / "web"
    threading.Thread(target=state.scheduler_loop, daemon=True).start()
    if args.serve_only:
        import secrets

        settings_path = app_dir() / "lang.txt"
        full_handlers = {"lang": shell.language_handler(settings_path), **handlers}
        token = secrets.token_urlsafe(24)
        server = shell.make_server(web_dir, full_handlers, token)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        print(f"http://127.0.0.1:{server.server_port}/?t={token}", flush=True)
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
        finally:
            server.shutdown()
    else:
        shell.run(web_dir, handlers, title=APP_TITLE)


if __name__ == "__main__":
    main()
