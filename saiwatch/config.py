# Copyright (C) 2026 Miguel González Oreiro <mgoreiro@gmail.com>
# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

import configparser
import os
from dataclasses import dataclass, field
from pathlib import Path

SEARCH_PATHS = [
    Path("config.ini"),
    Path.home() / ".config" / "saiwatch" / "config.ini",
    Path("/etc/saiwatch.ini"),
]


@dataclass
class Config:
    token: str = ""
    chat_ids: set = field(default_factory=set)
    backend: str = "auto"
    ups_name: str = ""
    poll_interval: int = 10
    low_percent: int = 30
    fail_threshold: int = 3  # lecturas fallidas seguidas antes de avisar
    db_path: str = ""
    retention_days: int = 30
    sample_interval: int = 60
    shutdown_enabled: bool = False
    shutdown_percent: int = 10
    shutdown_on_low_battery: bool = True
    shutdown_grace: int = 60
    shutdown_dry_run: bool = False


def _bool(v) -> bool:
    return str(v).strip().lower() in ("1", "true", "yes", "si", "sí", "on")


def default_db_path() -> str:
    state = os.environ.get("STATE_DIRECTORY")  # lo define systemd con StateDirectory=
    if state:
        return str(Path(state.split(":")[0]) / "saiwatch.db")
    return str(Path.home() / ".local" / "share" / "saiwatch" / "saiwatch.db")


def load_config(path: str | None = None) -> Config:
    cp = configparser.ConfigParser()
    candidates = [Path(path)] if path else SEARCH_PATHS
    found = [p for p in candidates if p.is_file()]
    if path and not found:
        raise SystemExit(f"No existe el fichero de configuración: {path}")
    if found:
        cp.read(found[0])
    tg, ups = cp["telegram"] if "telegram" in cp else {}, cp["ups"] if "ups" in cp else {}

    cfg = Config()
    cfg.token = os.environ.get("SAIWATCH_TOKEN") or tg.get("token", "").strip()
    ids = os.environ.get("SAIWATCH_CHAT_IDS") or tg.get("allowed_chat_ids", "")
    cfg.chat_ids = {int(x) for x in ids.replace(";", ",").split(",") if x.strip().lstrip("-").isdigit()}
    cfg.backend = ups.get("backend", "auto").strip() or "auto"
    cfg.ups_name = ups.get("name", "").strip()
    cfg.poll_interval = max(2, int(ups.get("poll_interval", 10)))
    cfg.low_percent = int(ups.get("low_battery_percent", 30))
    cfg.fail_threshold = max(1, int(ups.get("fail_threshold", 3)))
    hist = cp["history"] if "history" in cp else {}
    cfg.db_path = hist.get("db_path", "").strip() or default_db_path()
    cfg.retention_days = max(1, int(hist.get("retention_days", 30)))
    cfg.sample_interval = max(10, int(hist.get("sample_interval", 60)))
    sd = cp["shutdown"] if "shutdown" in cp else {}
    cfg.shutdown_enabled = _bool(sd.get("enabled", "false"))
    cfg.shutdown_percent = max(0, min(100, int(sd.get("battery_percent", 10))))
    cfg.shutdown_on_low_battery = _bool(sd.get("on_low_battery", "true"))
    cfg.shutdown_grace = max(10, int(sd.get("grace_seconds", 60)))
    cfg.shutdown_dry_run = _bool(sd.get("dry_run", "false"))
    return cfg
