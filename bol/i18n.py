"""bol.i18n — Lightweight, extensible localization for BedrockOnLinux.

Supported languages:
- ``en``    — English (source language & fallback)
- ``zh_CN`` — 简体中文
- ``zh_TW`` — 繁體中文
- ``ru``    — Русский
- ``ja``    — 日本語

On first startup (when ``gui_language`` is not yet saved in ``settings.json``),
the launcher inspects the system locale (``LC_ALL``, ``LC_MESSAGES``,
``LANGUAGE``, ``LANG``, and Python's ``locale.getlocale()``) to automatically
select the best matching language and persists the choice so subsequent
launches respect any manual selection made in Settings.
"""
# SPDX-License-Identifier: MIT

from __future__ import annotations

import json
import locale
import os
from pathlib import Path
from typing import Mapping, Optional

LANGUAGES: tuple[tuple[str, str], ...] = (
    ("en", "English"),
    ("zh_CN", "简体中文"),
    ("zh_TW", "繁體中文"),
    ("ru", "Русский"),
    ("ja", "日本語"),
)

LANGUAGE_CODES: frozenset[str] = frozenset(code for code, _ in LANGUAGES)
LANGUAGE_NAMES: dict[str, str] = dict(LANGUAGES)
SETTING_KEY = "gui_language"
DEFAULT_LANGUAGE = "en"

_LOCALES_DIR = Path(__file__).resolve().parent / "locales"
_CURRENT_LANG: str = DEFAULT_LANGUAGE
_CATALOGS: dict[str, dict[str, str]] = {}


def normalize_language_tag(tag: Optional[str]) -> Optional[str]:
    """Map a POSIX/BCP-47 locale tag (e.g. ``zh_CN.UTF-8``, ``zh-Hant-HK``,
    ``ru_RU``, ``ja_JP``) to one of our supported language codes, or None."""
    raw = str(tag or "").strip()
    if not raw:
        return None
    # Strip encoding / modifier suffixes (".UTF-8", "@euro", etc.)
    base = raw.split(".", 1)[0].split("@", 1)[0].strip()
    if not base or base.upper() in ("C", "POSIX"):
        return None
    norm = base.replace("-", "_").lower()
    parts = [p for p in norm.split("_") if p]
    if not parts:
        return None

    primary = parts[0]
    rest = set(parts[1:])

    if primary == "zh":
        if rest & {"tw", "hk", "mo", "hant"}:
            return "zh_TW"
        return "zh_CN"
    if primary == "ru":
        return "ru"
    if primary in ("ja", "jp"):
        return "ja"
    if primary == "en":
        return "en"
    return None


def detect_system_language(environ: Optional[Mapping[str, str]] = None) -> str:
    """Detect the best matching supported language from the host environment."""
    env = os.environ if environ is None else environ

    # Explicit developer/session override
    override = normalize_language_tag(env.get("BOL_LANG"))
    if override:
        return override

    # Standard POSIX precedence: LC_ALL -> LC_MESSAGES -> LANGUAGE -> LANG
    candidates: list[str] = []
    for var in ("LC_ALL", "LC_MESSAGES", "LANGUAGE", "LANG"):
        val = str(env.get(var) or "").strip()
        if not val:
            continue
        if var == "LANGUAGE":
            candidates.extend(piece.strip() for piece in val.split(":") if piece.strip())
        else:
            candidates.append(val)

    for tag in candidates:
        matched = normalize_language_tag(tag)
        if matched:
            return matched

    # Fallback to Python's locale probe when env vars are absent
    if environ is None:
        try:
            loc, _enc = locale.getlocale()
            matched = normalize_language_tag(loc)
            if matched:
                return matched
        except Exception:
            pass

    return DEFAULT_LANGUAGE


def _load_catalog(code: str) -> dict[str, str]:
    if code == DEFAULT_LANGUAGE:
        return {}
    if code in _CATALOGS:
        return _CATALOGS[code]
    path = _LOCALES_DIR / f"{code}.json"
    data: dict[str, str] = {}
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                data = {str(k): str(v) for k, v in raw.items() if isinstance(v, str)}
        except Exception:
            data = {}
    _CATALOGS[code] = data
    return data


def get_language() -> str:
    """Return the active UI language code (e.g. ``'zh_CN'``)."""
    return _CURRENT_LANG


def set_language(code: str) -> str:
    """Activate ``code`` (falling back to ``'en'`` if unsupported)."""
    global _CURRENT_LANG
    resolved = code if code in LANGUAGE_CODES else (
        normalize_language_tag(code) or DEFAULT_LANGUAGE
    )
    _CURRENT_LANG = resolved
    _load_catalog(resolved)
    return resolved


def init_language(
    settings: Optional[dict] = None,
    *,
    environ: Optional[Mapping[str, str]] = None,
    save_fn=None,
) -> str:
    """Initialize UI language on launcher startup.

    - If ``BOL_LANG`` is set in the environment, use it for this session without
      overwriting ``settings.json``.
    - If ``gui_language`` is already saved in ``settings``, use it.
    - Otherwise (first startup), auto-detect from the system locale and persist
      it via ``save_fn(settings)`` when provided.
    """
    env = os.environ if environ is None else environ
    env_override = normalize_language_tag(env.get("BOL_LANG"))
    if env_override:
        return set_language(env_override)

    saved = (settings or {}).get(SETTING_KEY) if isinstance(settings, dict) else None
    if isinstance(saved, str) and saved in LANGUAGE_CODES:
        return set_language(saved)

    detected = detect_system_language(environ=env)
    set_language(detected)
    if isinstance(settings, dict) and save_fn is not None:
        settings[SETTING_KEY] = detected
        try:
            save_fn(settings)
        except Exception:
            pass
    return detected


def tr(text: str, **kwargs) -> str:
    """Translate ``text`` into the active UI language, formatting ``**kwargs``."""
    catalog = _load_catalog(_CURRENT_LANG)
    translated = catalog.get(text, text)
    if kwargs:
        try:
            return translated.format(**kwargs)
        except Exception:
            try:
                return text.format(**kwargs)
            except Exception:
                return translated
    return translated
