"""Persistence for Pomodoro Sequence: last sequence, presets, settings, runtime state.

One small JSON file, written atomically. Every load goes through sanitising, so a
hand-edited or corrupt file can never crash the app: bad parts fall back to
defaults, and an unreadable file is moved aside as ``state.json.corrupt``.

Default location: ~/Library/Application Support/Pomodoro Sequence/state.json
"""

from __future__ import annotations

import copy
import json
import logging
import os
import tempfile
from typing import Any, Dict, List, Optional

from pomodoro_engine import MAX_BLOCKS, MAX_CYCLES, clean_name, valid_minutes

log = logging.getLogger(__name__)

APP_DIR_NAME = "Pomodoro Sequence"
STATE_VERSION = 1
MAX_PRESETS = 50
THEMES = ("auto", "light", "dark")

DEFAULT_PRESETS: List[Dict[str, Any]] = [
    {"name": "Two + Break", "cycles": 0,
     "blocks": [{"name": "Work 1", "minutes": 25}, {"name": "Work 2", "minutes": 25}, {"name": "Break", "minutes": 5}]},
    {"name": "Classic", "cycles": 0,
     "blocks": [{"name": "Work", "minutes": 25}, {"name": "Break", "minutes": 5}]},
    {"name": "Deep work", "cycles": 0,
     "blocks": [{"name": "Focus", "minutes": 50}, {"name": "Break", "minutes": 10}]},
]

DEFAULT_SETTINGS: Dict[str, Any] = {
    "theme": "auto",
    "dock_icon": True,
    "sound": True,
    "notifications": True,
    "open_window": True,  # open the window when the app launches
    "keep_on_top": False,  # float the window above other apps' windows
}
BOOL_SETTINGS = ("dock_icon", "sound", "notifications", "open_window", "keep_on_top")


def default_state_path() -> str:
    return os.path.join(os.path.expanduser("~/Library/Application Support"), APP_DIR_NAME, "state.json")


def default_state() -> Dict[str, Any]:
    first = DEFAULT_PRESETS[0]
    return {
        "version": STATE_VERSION,
        "sequence": {"blocks": copy.deepcopy(first["blocks"]), "cycles": first["cycles"]},
        "presets": copy.deepcopy(DEFAULT_PRESETS),
        "settings": dict(DEFAULT_SETTINGS),
        "runtime": None,
    }


# ---------------------------------------------------------------- sanitising

def sanitize_blocks(raw: Any) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not isinstance(raw, list):
        return out
    for item in raw[:MAX_BLOCKS]:
        if not isinstance(item, dict):
            continue
        name = clean_name(item.get("name"))
        minutes = item.get("minutes")
        if name and valid_minutes(minutes):
            out.append({"name": name, "minutes": float(minutes)})
    return out


def _cycles(value: Any) -> int:
    try:
        return max(0, min(int(value), MAX_CYCLES))
    except (TypeError, ValueError, OverflowError):
        return 0


def sanitize_presets(raw: Any) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    seen = set()
    if not isinstance(raw, list):
        return out
    for item in raw[:MAX_PRESETS]:
        if not isinstance(item, dict):
            continue
        name = clean_name(item.get("name"))
        blocks = sanitize_blocks(item.get("blocks"))
        if not name or not blocks or name.lower() in seen:
            continue
        seen.add(name.lower())
        out.append({"name": name, "blocks": blocks, "cycles": _cycles(item.get("cycles"))})
    return out


def upsert_preset(presets: List[Dict[str, Any]], entry: Any) -> Optional[List[Dict[str, Any]]]:
    """Add a preset, or replace the one with the same name in place. None if invalid or full."""
    clean = sanitize_presets([entry])
    if not clean:
        return None
    new = clean[0]
    out = list(presets)
    for i, preset in enumerate(out):
        if preset["name"].lower() == new["name"].lower():
            out[i] = new
            return out
    return out + [new] if len(out) < MAX_PRESETS else None


def sanitize_settings(raw: Any) -> Dict[str, Any]:
    settings = dict(DEFAULT_SETTINGS)
    if isinstance(raw, dict):
        if raw.get("theme") in THEMES:
            settings["theme"] = raw["theme"]
        for key in BOOL_SETTINGS:
            if isinstance(raw.get(key), bool):
                settings[key] = raw[key]
    return settings


def sanitize_state(raw: Any) -> Dict[str, Any]:
    state = default_state()
    if not isinstance(raw, dict):
        return state
    seq = raw.get("sequence")
    if isinstance(seq, dict):
        blocks = sanitize_blocks(seq.get("blocks"))
        if blocks:
            state["sequence"] = {"blocks": blocks, "cycles": _cycles(seq.get("cycles"))}
    if "presets" in raw:  # an explicit empty list is respected (user deleted them all)
        state["presets"] = sanitize_presets(raw.get("presets"))
    state["settings"] = sanitize_settings(raw.get("settings"))
    runtime = raw.get("runtime")
    state["runtime"] = runtime if isinstance(runtime, dict) else None
    return state


# ---------------------------------------------------------------- disk

def load_state(path: str) -> Dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except FileNotFoundError:
        return default_state()
    except (OSError, ValueError) as exc:
        log.warning("state file unreadable (%s); starting fresh", exc)
        try:
            os.replace(path, path + ".corrupt")
        except OSError:
            pass
        return default_state()
    return sanitize_state(raw)


def save_state(path: str, data: Dict[str, Any]) -> bool:
    """Atomic write (temp file + rename). Returns False instead of raising."""
    payload = dict(data)
    payload["version"] = STATE_VERSION
    directory = os.path.dirname(path) or "."
    tmp_path = None
    try:
        os.makedirs(directory, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix=".state-", suffix=".tmp", dir=directory)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, ensure_ascii=False)
        os.replace(tmp_path, path)
        return True
    except (OSError, TypeError, ValueError) as exc:
        log.error("could not save state: %s", exc)
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        return False
