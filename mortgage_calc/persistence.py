"""JSON config next to the project root (same folder as the legacy single-file script)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from mortgage_calc.constants import CONFIG_NAME


def config_path() -> Path:
    return Path(__file__).resolve().parent.parent / CONFIG_NAME


def load_config_file(path: Path | None = None) -> dict[str, Any] | None:
    p = path or config_path()
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    return data if isinstance(data, dict) else None


def save_config_file(data: dict[str, Any], path: Path | None = None) -> None:
    p = path or config_path()
    try:
        p.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError:
        pass


def parse_extra_rules_from_config(rules: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not isinstance(rules, list):
        return out
    for item in rules:
        if not isinstance(item, dict):
            continue
        try:
            start_v = int(item["start"])
            amt_v = float(item["amount"])
        except (KeyError, TypeError, ValueError):
            continue
        end_item = item.get("end")
        if end_item is None:
            end_v: int | None = None
        else:
            try:
                end_v = int(end_item)
            except (TypeError, ValueError):
                continue
        out.append({"start": start_v, "end": end_v, "amount": amt_v})
    return out
