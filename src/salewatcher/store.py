# -*- coding: utf-8 -*-
"""Config and price history storage. Atomic writes via temp file plus replace.

Tokens, chat id, the Steam API key and the SteamID live only in
%LOCALAPPDATA%\\sale-watcher\\config.json and are never returned to the page
(payloads expose booleans such as has_token instead).
"""
from __future__ import annotations

import json
import os
import secrets
from pathlib import Path

from .core import HistoryPoint, WatchedGame


def app_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    root = Path(base) / "sale-watcher" if base else Path.home() / ".sale-watcher"
    root.mkdir(parents=True, exist_ok=True)
    return root


def atomic_write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{secrets.token_hex(4)}")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


class Store:
    def __init__(self, directory: Path | None = None):
        self.dir = Path(directory) if directory else app_dir()
        self.dir.mkdir(parents=True, exist_ok=True)
        self.config_path = self.dir / "config.json"
        self.history_path = self.dir / "history.json"
        self.covers_dir = self.dir / "covers"
        self.covers_dir.mkdir(parents=True, exist_ok=True)
        self.basic_path = self.dir / "basic-cache.json"
        self.data: dict = {
            "country": "US",
            "interval_hours": 6,
            "global_discount": 50,
            "steamid": "",
            "profile_label": "",
            "api_key": "",
            "telegram_token": "",
            "telegram_chat_id": "",
            "games": [],
            "last_check_ts": 0,
        }
        if self.config_path.is_file():
            try:
                loaded = json.loads(self.config_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self.data = {**self.data, **loaded}
            except (ValueError, OSError):
                pass
        self.history: dict[str, list[HistoryPoint]] = {}
        if self.history_path.is_file():
            try:
                raw = json.loads(self.history_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self.history = {
                        str(appid): [HistoryPoint.from_dict(p) for p in points if isinstance(p, dict)]
                        for appid, points in raw.items()
                        if isinstance(points, list)
                    }
            except (ValueError, OSError):
                self.history = {}
        self.basic_cache: dict[str, dict] = {}
        if self.basic_path.is_file():
            try:
                loaded = json.loads(self.basic_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self.basic_cache = loaded
            except (ValueError, OSError):
                self.basic_cache = {}

    # -- config ---------------------------------------------------------------
    def save_config(self) -> None:
        atomic_write_json(self.config_path, self.data)

    @property
    def country(self) -> str:
        return str(self.data.get("country") or "US")

    @property
    def interval_hours(self) -> int:
        return max(1, min(24, int(self.data.get("interval_hours") or 6)))

    @property
    def global_discount(self) -> int:
        return int(self.data.get("global_discount") or 0)

    @property
    def api_key(self) -> str:
        return str(self.data.get("api_key") or "")

    @property
    def telegram_token(self) -> str:
        return str(self.data.get("telegram_token") or "")

    @property
    def telegram_chat_id(self) -> str:
        return str(self.data.get("telegram_chat_id") or "")

    def games(self) -> list[WatchedGame]:
        return [WatchedGame.from_dict(raw) for raw in self.data.get("games") or [] if isinstance(raw, dict)]

    def set_games(self, games: list[WatchedGame]) -> None:
        self.data["games"] = [game.to_dict() for game in games]

    # -- history ---------------------------------------------------------------
    def append_history(self, appid: int, point: HistoryPoint) -> None:
        self.history.setdefault(str(appid), []).append(point)
        # Keep only the newest 400 points per game to bound file size.
        self.history[str(appid)] = self.history[str(appid)][-400:]

    def save_history(self) -> None:
        payload = {
            appid: [point.to_dict() for point in points] for appid, points in self.history.items()
        }
        atomic_write_json(self.history_path, payload)

    def points(self, appid: int) -> list[HistoryPoint]:
        return list(self.history.get(str(appid), []))

    # -- basic info cache ---------------------------------------------------------
    def basic_key(self, appid: int, country: str, language: str) -> str:
        return f"{appid}:{country}:{language}"

    def get_basic(self, appid: int, country: str, language: str) -> dict | None:
        entry = self.basic_cache.get(self.basic_key(appid, country, language))
        return entry if isinstance(entry, dict) else None

    def put_basic(self, appid: int, country: str, language: str, entry: dict) -> None:
        self.basic_cache[self.basic_key(appid, country, language)] = entry
        atomic_write_json(self.basic_path, self.basic_cache)

    # -- covers ---------------------------------------------------------------------
    def cover_path(self, appid: int) -> Path | None:
        for candidate in sorted(self.covers_dir.glob(f"cover_{appid}.*")):
            if candidate.is_file():
                return candidate
        return None

    def put_cover(self, appid: int, data: bytes) -> Path:
        target = self.covers_dir / f"cover_{appid}.jpg"
        target.write_bytes(data)
        return target
