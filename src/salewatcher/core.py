# -*- coding: utf-8 -*-
"""Input parsing, price parsing, target rules and history. Pure logic."""
from __future__ import annotations

import html
import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field


class SaleError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# code, currency, minor exponent (digits after the point), locale for formatting
COUNTRIES: list[tuple[str, str, int, str]] = [
    ("US", "USD", 2, "en-US"),
    ("GB", "GBP", 2, "en-GB"),
    ("DE", "EUR", 2, "de-DE"),
    ("FR", "EUR", 2, "fr-FR"),
    ("ES", "EUR", 2, "es-ES"),
    ("NL", "EUR", 2, "nl-NL"),
    ("PL", "PLN", 2, "pl-PL"),
    ("UA", "UAH", 2, "uk-UA"),
    ("CZ", "CZK", 2, "cs-CZ"),
    ("HU", "HUF", 0, "hu-HU"),
    ("TR", "TRY", 2, "tr-TR"),
    ("AR", "ARS", 2, "es-AR"),
    ("BR", "BRL", 2, "pt-BR"),
    ("MX", "MXN", 2, "es-MX"),
    ("KZ", "KZT", 2, "kk-KZ"),
    ("CA", "CAD", 2, "en-CA"),
    ("AU", "AUD", 2, "en-AU"),
    ("NZ", "NZD", 2, "en-NZ"),
    ("JP", "JPY", 0, "ja-JP"),
    ("KR", "KRW", 0, "ko-KR"),
    ("IN", "INR", 2, "en-IN"),
    ("CN", "CNY", 2, "zh-CN"),
    ("SE", "SEK", 2, "sv-SE"),
    ("NO", "NOK", 2, "nb-NO"),
    ("CH", "CHF", 2, "de-CH"),
    ("ZA", "ZAR", 2, "en-ZA"),
]
COUNTRY_MAP = {code: (currency, exponent, locale) for code, currency, exponent, locale in COUNTRIES}


def country_info(code: str) -> tuple[str, int, str]:
    return COUNTRY_MAP.get(code, COUNTRY_MAP["US"])


def format_minor(minor: int, currency: str, exponent: int) -> str:
    """Plain amount text for Telegram: 'UAH 499.00' or 'JPY 1200'."""
    if exponent == 0:
        return f"{currency} {minor}"
    whole, fraction = divmod(abs(minor), 10**exponent)
    sign = "-" if minor < 0 else ""
    return f"{sign}{currency} {whole}.{fraction:0{exponent}d}"


# ---------------------------------------------------------------------------
# Input parsing
# ---------------------------------------------------------------------------

_ID_RE = re.compile(r"^\d{17}$")
_PROFILE_URL_RE = re.compile(
    r"^(?:https?://)?(?:www\.)?steamcommunity\.com/(?:profiles/(\d{17})|id/([\w\-]+))/?(?:[?#].*)?$",
    re.IGNORECASE,
)
_STORE_APP_RE = re.compile(
    r"^(?:https?://)?(?:www\.)?store\.steampowered\.com/(?:agecheck/)?app/(\d+)(?:[/?#].*)?$",
    re.IGNORECASE,
)
_VANITY_RE = re.compile(r"^[\w\-]{2,32}$")


def parse_profile_input(text: str) -> tuple[str, str]:
    value = (text or "").strip()
    if _ID_RE.match(value):
        return "steamid64", value
    match = _PROFILE_URL_RE.match(value)
    if match:
        if match.group(1):
            return "steamid64", match.group(1)
        return "vanity", match.group(2)
    if value.lower().startswith(("http://", "https://")) or "steamcommunity.com" in value.lower():
        raise SaleError("profile_url_unsupported")
    if _VANITY_RE.match(value):
        return "vanity", value
    raise SaleError("profile_input_invalid")


def parse_app_input(text: str) -> int:
    """A bare appid or a store page link (optionally a steam://run link)."""
    value = (text or "").strip()
    if value.isdigit():
        return int(value)
    match = _STORE_APP_RE.match(value)
    if match:
        return int(match.group(1))
    run_match = re.match(r"^steam://run/(\d+)/?$", value, re.IGNORECASE)
    if run_match:
        return int(run_match.group(1))
    raise SaleError("app_input_invalid")


def vanity_from_xml(body: bytes) -> str:
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        raise SaleError("vanity_not_found")
    node = root.find("steamID64")
    if node is None or not _ID_RE.match((node.text or "").strip()):
        raise SaleError("vanity_not_found")
    return node.text.strip()


@dataclass
class WishlistEntry:
    appid: int
    priority: int = 0
    date_added: int = 0


def parse_wishlist(body: bytes) -> list[WishlistEntry]:
    try:
        payload = json.loads(body.decode("utf-8", "replace"))
    except (ValueError, UnicodeDecodeError):
        raise SaleError("wishlist_private")
    response = payload.get("response")
    if not isinstance(response, dict) or not response.get("items"):
        raise SaleError("wishlist_private")
    entries = []
    for item in response["items"]:
        appid = item.get("appid")
        if isinstance(appid, int):
            entries.append(
                WishlistEntry(appid, int(item.get("priority") or 0), int(item.get("date_added") or 0))
            )
    if not entries:
        raise SaleError("wishlist_private")
    return entries


# ---------------------------------------------------------------------------
# Prices and basic info
# ---------------------------------------------------------------------------


@dataclass
class PriceInfo:
    currency: str
    initial_minor: int
    final_minor: int
    discount_percent: int


@dataclass
class BasicInfo:
    name: str
    header_image: str = ""
    game_type: str = "game"
    is_free: bool = False


def parse_price_overview(body: bytes, appid: int) -> PriceInfo | None:
    """Price entry for one appid. None for free, unreleased or region-blocked."""
    try:
        payload = json.loads(body.decode("utf-8", "replace"))
    except (ValueError, UnicodeDecodeError):
        return None
    entry = payload.get(str(appid))
    if not entry or not entry.get("success"):
        return None
    data = entry.get("data")
    # Steam nests the numbers under price_overview; free and unreleased games send an empty list.
    data = data.get("price_overview") if isinstance(data, dict) else None
    if not isinstance(data, dict) or not isinstance(data.get("final"), int) or not data.get("currency"):
        return None
    return PriceInfo(
        currency=str(data["currency"]),
        initial_minor=int(data.get("initial") or data["final"]),
        final_minor=int(data["final"]),
        discount_percent=int(data.get("discount_percent") or 0),
    )


def parse_basic(body: bytes, appid: int) -> BasicInfo | None:
    try:
        payload = json.loads(body.decode("utf-8", "replace"))
    except (ValueError, UnicodeDecodeError):
        return None
    entry = payload.get(str(appid))
    if not entry or not entry.get("success"):
        return None
    data = entry.get("data") or {}
    name = html.unescape(str(data.get("name") or "")).strip()
    if not name:
        return None
    return BasicInfo(
        name=name,
        header_image=str(data.get("header_image") or ""),
        game_type=str(data.get("type") or "game"),
        is_free=bool(data.get("is_free")),
    )


# ---------------------------------------------------------------------------
# Watched games, rules, notify suppression, history
# ---------------------------------------------------------------------------


@dataclass
class WatchedGame:
    appid: int
    name: str = ""
    source: str = "manual"  # wishlist or manual
    priority: int = 0
    target_price_minor: int | None = None
    target_currency: str = ""
    target_discount: int | None = None
    notified_minor: int | None = None
    notified_currency: str = ""
    last_price: PriceInfo | None = None
    last_checked_ts: int = 0

    def to_dict(self) -> dict:
        return {
            "appid": self.appid,
            "name": self.name,
            "source": self.source,
            "priority": self.priority,
            "target_price_minor": self.target_price_minor,
            "target_currency": self.target_currency,
            "target_discount": self.target_discount,
            "notified_minor": self.notified_minor,
            "notified_currency": self.notified_currency,
            "last_price": (
                {
                    "currency": self.last_price.currency,
                    "initial_minor": self.last_price.initial_minor,
                    "final_minor": self.last_price.final_minor,
                    "discount_percent": self.last_price.discount_percent,
                }
                if self.last_price
                else None
            ),
            "last_checked_ts": self.last_checked_ts,
        }

    @classmethod
    def from_dict(cls, raw: dict) -> "WatchedGame":
        last = raw.get("last_price") or None
        price = None
        if isinstance(last, dict) and isinstance(last.get("final_minor"), int):
            price = PriceInfo(
                str(last.get("currency") or ""),
                int(last.get("initial_minor") or 0),
                int(last["final_minor"]),
                int(last.get("discount_percent") or 0),
            )
        return cls(
            appid=int(raw["appid"]),
            name=str(raw.get("name") or ""),
            source=str(raw.get("source") or "manual"),
            priority=int(raw.get("priority") or 0),
            target_price_minor=raw.get("target_price_minor"),
            target_currency=str(raw.get("target_currency") or ""),
            target_discount=raw.get("target_discount"),
            notified_minor=raw.get("notified_minor"),
            notified_currency=str(raw.get("notified_currency") or ""),
            last_price=price,
            last_checked_ts=int(raw.get("last_checked_ts") or 0),
        )


@dataclass
class Evaluation:
    matched: bool
    reasons: list[str] = field(default_factory=list)
    wrong_currency: bool = False
    effective_discount: int | None = None


def evaluate(game: WatchedGame, current_currency: str, global_discount: int) -> Evaluation:
    """Does the current price satisfy the game's rules (or the global one)?"""
    price = game.last_price
    if price is None:
        return Evaluation(False)
    wrong_currency = bool(
        game.target_price_minor is not None
        and game.target_currency
        and game.target_currency != current_currency
    )
    discount_rule = game.target_discount
    if discount_rule is None and game.source == "wishlist":
        discount_rule = global_discount if global_discount and global_discount > 0 else None
    reasons: list[str] = []
    if not wrong_currency and game.target_price_minor is not None and price.currency == current_currency:
        if price.final_minor <= game.target_price_minor:
            reasons.append("price_target")
    if discount_rule is not None and price.discount_percent >= discount_rule:
        reasons.append("discount_target")
    return Evaluation(
        matched=bool(reasons),
        reasons=reasons,
        wrong_currency=wrong_currency,
        effective_discount=discount_rule,
    )


def should_notify(game: WatchedGame, evaluation: Evaluation) -> bool:
    """Same price level never notifies twice; a lower price does."""
    if not evaluation.matched or game.last_price is None:
        return False
    price = game.last_price
    if game.notified_minor is None or game.notified_currency != price.currency:
        return True
    return price.final_minor < game.notified_minor


@dataclass
class HistoryPoint:
    ts: int
    final_minor: int
    initial_minor: int
    discount_percent: int
    currency: str

    def to_dict(self) -> dict:
        return {
            "ts": self.ts,
            "final_minor": self.final_minor,
            "initial_minor": self.initial_minor,
            "discount_percent": self.discount_percent,
            "currency": self.currency,
        }

    @classmethod
    def from_dict(cls, raw: dict) -> "HistoryPoint":
        return cls(
            ts=int(raw.get("ts") or 0),
            final_minor=int(raw.get("final_minor") or 0),
            initial_minor=int(raw.get("initial_minor") or 0),
            discount_percent=int(raw.get("discount_percent") or 0),
            currency=str(raw.get("currency") or ""),
        )


def lowest_seen(points: list[HistoryPoint], currency: str) -> int | None:
    """Lowest price ever recorded, in one currency only."""
    values = [p.final_minor for p in points if p.currency == currency]
    return min(values) if values else None
