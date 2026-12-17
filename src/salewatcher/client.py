# -*- coding: utf-8 -*-
"""Steam and Telegram client: whitelisted hosts, throttling, batching.

Only the Python standard library. fetch(method, url, body_bytes) is
injectable: it returns (status, body, final_url) and tests use it offline.
Error messages never embed URLs, so a Telegram token in a URL path cannot
leak into text shown in the window.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from urllib.parse import quote, urlencode, urlparse

from .core import (
    BasicInfo,
    PriceInfo,
    SaleError,
    WishlistEntry,
    parse_basic,
    parse_price_overview,
    parse_profile_input,
    parse_wishlist,
    vanity_from_xml,
)

ALLOWED_HOSTS = {
    "steamcommunity.com",
    "api.steampowered.com",
    "store.steampowered.com",
    "cdn.cloudflare.steamstatic.com",
    "shared.cloudflare.steamstatic.com",
    "api.telegram.org",
}
PRICE_BATCH_SIZE = 40
MIN_INTERVAL_SECONDS = 1.5


def host_allowed(host: str, allowed: set[str] | None = None) -> bool:
    host = (host or "").lower()
    if allowed is not None:
        return host in allowed
    return host in ALLOWED_HOSTS or host.endswith(".steamstatic.com")


def check_url(url: str, allowed: set[str] | None = None) -> None:
    if not host_allowed(urlparse(url).hostname or "", allowed):
        raise SaleError("host_not_allowed")


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    """Redirects may only lead to allowed hosts, so keys never travel elsewhere."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_SafeRedirect)


def default_fetch(method: str, url: str, body: bytes | None = None):
    check_url(url)
    request = urllib.request.Request(
        url,
        data=body,
        method=method,
        headers={"User-Agent": "SaleWatcher/1.0", "Content-Type": "application/json"},
    )
    try:
        with _OPENER.open(request, timeout=20) as response:
            return response.status, response.read(), response.geturl()
    except urllib.error.HTTPError as error:
        return error.code, error.read(), error.geturl()
    except urllib.error.URLError as error:
        raise SaleError("network_error") from error


class SteamTelegramClient:
    def __init__(self, fetch=default_fetch, sleep=time.sleep, monotonic=time.monotonic):
        self._fetch = fetch
        self._sleep = sleep
        self._monotonic = monotonic
        self._last_request_at = 0.0
        self.request_count = 0

    def _throttle(self) -> None:
        if self.request_count == 0:
            return
        wait = MIN_INTERVAL_SECONDS - (self._monotonic() - self._last_request_at)
        if wait > 0:
            self._sleep(wait)

    def request(self, method: str, url: str, body: bytes | None = None, throttle: bool = True, retries: int = 3):
        check_url(url)
        for attempt in range(retries + 1):
            if throttle:
                self._throttle()
            self._last_request_at = self._monotonic()
            self.request_count += 1
            try:
                status, payload, final_url = self._fetch(method, url, body)
            except SaleError:
                raise
            except Exception as error:
                raise SaleError("network_error") from error
            if status == 429 and attempt < retries:
                self._sleep(MIN_INTERVAL_SECONDS * (attempt + 1) * 4)
                continue
            return status, payload, final_url
        return 429, b"", url  # pragma: no cover

    def resolve(self, text: str) -> str:
        kind, value = parse_profile_input(text)
        if kind == "steamid64":
            return value
        _status, body, _final = self.request(
            "GET", f"https://steamcommunity.com/id/{quote(value)}?xml=1", throttle=False
        )
        return vanity_from_xml(body)

    def wishlist(self, steamid: str, api_key: str = "") -> list[WishlistEntry]:
        params = {"steamid": steamid}
        if api_key:
            params["key"] = api_key
        url = "https://api.steampowered.com/IWishlistService/GetWishlist/v1?" + urlencode(params)
        status, body, _final = self.request("GET", url, throttle=False)
        if status != 200:
            raise SaleError("wishlist_private")
        return parse_wishlist(body)

    def prices(self, appids: list[int], country: str) -> dict[int, PriceInfo | None]:
        """Price overview in batches of 40. Missing entries map to None."""
        result: dict[int, PriceInfo | None] = {}
        for start in range(0, len(appids), PRICE_BATCH_SIZE):
            chunk = appids[start : start + PRICE_BATCH_SIZE]
            url = (
                "https://store.steampowered.com/api/appdetails?appids="
                + ",".join(str(a) for a in chunk)
                + f"&cc={quote(country)}&filters=price_overview"
            )
            status, body, _final = self.request("GET", url)
            for appid in chunk:
                result[appid] = parse_price_overview(body, appid) if status == 200 else None
        return result

    def basic(self, appid: int, country: str, language: str) -> BasicInfo | None:
        lang = "russian" if language == "ru" else "english"
        url = f"https://store.steampowered.com/api/appdetails?appids={appid}&cc={quote(country)}&l={lang}&filters=basic"
        status, body, _final = self.request("GET", url)
        if status != 200:
            return None
        return parse_basic(body, appid)

    def download_cover(self, url: str) -> bytes | None:
        if not url:
            return None
        try:
            check_url(url)
        except SaleError:
            return None
        status, body, _final = self.request("GET", url, retries=1)
        if status != 200 or not body:
            return None
        return body

    def telegram_send(self, token: str, chat_id: str, text: str) -> bool:
        """Plain text message. False or SaleError('telegram_failed') on any problem."""
        if not token or not chat_id:
            raise SaleError("telegram_not_configured")
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        payload = json.dumps({"chat_id": chat_id, "text": text}, ensure_ascii=False).encode("utf-8")
        try:
            check_url(url, {"api.telegram.org"})
        except SaleError:
            raise SaleError("host_not_allowed")
        try:
            status, body, _final = self._fetch("POST", url, payload)
        except SaleError:
            raise SaleError("telegram_failed")
        except Exception:
            raise SaleError("telegram_failed")
        if status != 200:
            raise SaleError("telegram_failed")
        try:
            answer = json.loads(body.decode("utf-8", "replace"))
        except (ValueError, UnicodeDecodeError):
            raise SaleError("telegram_failed")
        if not answer.get("ok"):
            raise SaleError("telegram_failed")
        return True
