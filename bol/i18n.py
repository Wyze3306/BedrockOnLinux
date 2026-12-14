"""bol.i18n — Lightweight, extensible localization for BedrockOnLinux.

Supported languages: see ``LANGUAGES``. English is the source language and
the fallback; every other language has a ``locales/<code>.json`` catalog that
maps each English text handed to ``tr()`` to its translation.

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
    ("ar", "العربية"),
    ("cs", "Čeština"),
    ("da", "Dansk"),
    ("de", "Deutsch"),
    ("el", "Ελληνικά"),
    ("es", "Español"),
    ("fi", "Suomi"),
    ("fr", "Français"),
    ("hu", "Magyar"),
    ("id", "Bahasa Indonesia"),
    ("it", "Italiano"),
    ("ja", "日本語"),
    ("ko", "한국어"),
    ("nb", "Norsk bokmål"),
    ("nl", "Nederlands"),
    ("pl", "Polski"),
    ("pt_BR", "Português (Brasil)"),
    ("pt_PT", "Português (Portugal)"),
    ("ro", "Română"),
    ("ru", "Русский"),
    ("sv", "Svenska"),
    ("th", "ไทย"),
    ("tr", "Türkçe"),
    ("uk", "Українська"),
    ("vi", "Tiếng Việt"),
    ("zh_CN", "简体中文"),
    ("zh_TW", "繁體中文"),
)

# Languages written right to left: the whole window is mirrored for them.
RTL_LANGUAGES: frozenset[str] = frozenset({"ar"})

# Locale primary tags that name one of our languages under another code.
_ALIASES: dict[str, str] = {
    "jp": "ja",
    "in": "id",  # the pre-1989 ISO 639 code, still seen in some locales
    "no": "nb",
    "nn": "nb",  # Nynorsk readers get the closest written standard
}

LANGUAGE_CODES: frozenset[str] = frozenset(code for code, _ in LANGUAGES)
LANGUAGE_NAMES: dict[str, str] = dict(LANGUAGES)
SETTING_KEY = "gui_language"
DEFAULT_LANGUAGE = "en"

_LOCALES_DIR = Path(__file__).resolve().parent / "locales"
_CURRENT_LANG: str = DEFAULT_LANGUAGE
_CATALOGS: dict[str, dict[str, str]] = {}


def normalize_language_tag(tag: Optional[str]) -> Optional[str]:
    """Map a POSIX/BCP-47 locale tag (e.g. ``zh_CN.UTF-8``, ``zh-Hant-HK``,
    ``pt_BR``, ``fr_CA``) to one of our supported language codes, or None."""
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
    if primary == "pt":
        # European and African Portuguese follow Portugal's spelling.
        if rest & {"pt", "ao", "mz", "cv", "gw", "st", "tl"}:
            return "pt_PT"
        return "pt_BR"
    primary = _ALIASES.get(primary, primary)
    if primary in LANGUAGE_CODES:
        return primary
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


def is_rtl(code: Optional[str] = None) -> bool:
    """True when ``code`` (default: the active language) reads right to left."""
    return (code or _CURRENT_LANG) in RTL_LANGUAGES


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


# The plural forms a language gives a whole number, in the order its catalog
# writes them for a text handed to trn(): CLDR's categories (zero, one, two,
# few, many, other), keeping only those a whole number can fall in. A
# language not listed has one form, whatever the number.
PLURAL_FORMS: dict[str, tuple[str, ...]] = {
    "ar": ("zero", "one", "two", "few", "many", "other"),
    "cs": ("one", "few", "other"),
    "pl": ("one", "few", "many"),
    "ro": ("one", "few", "other"),
    "ru": ("one", "few", "many"),
    "uk": ("one", "few", "many"),
    **{code: ("one", "other") for code in (
        "da", "de", "el", "en", "es", "fi", "fr", "hu", "it", "nb", "nl",
        "pt_BR", "pt_PT", "sv", "tr")},
}

# Between two forms of one text in a catalog.
PLURAL_SEPARATOR = "|"


def plural_category(n: int, code: Optional[str] = None) -> str:
    """The CLDR plural category of the whole number ``n`` in ``code``."""
    code = code or _CURRENT_LANG
    n = abs(int(n))
    tens, units = n % 100, n % 10
    if code == "ar":
        if n in (0, 1, 2):
            return ("zero", "one", "two")[n]
        if 3 <= tens <= 10:
            return "few"
        return "many" if 11 <= tens <= 99 else "other"
    if code in ("ru", "uk", "pl"):
        if n == 1 or (code != "pl" and units == 1 and tens != 11):
            return "one"
        if 2 <= units <= 4 and not 12 <= tens <= 14:
            return "few"
        return "many"
    if code == "cs":
        return "one" if n == 1 else "few" if 2 <= n <= 4 else "other"
    if code == "ro":
        if n == 1:
            return "one"
        return "few" if n == 0 or 1 <= tens <= 19 else "other"
    forms = PLURAL_FORMS.get(code, ("other",))
    if "one" in forms and (n == 1 or (code in ("fr", "pt_BR") and n == 0)):
        return "one"
    return "other"


def trn(one: str, other: str, count: int, **kwargs) -> str:
    """Translate a text that counts ``count`` things, in the form the active
    language gives that number, formatting ``{n}`` (``count`` unless given,
    e.g. with its thousands grouped) and ``**kwargs``.

    ``one`` and ``other`` are the English text for one thing and for any
    other number. A catalog keys the text by ``other`` and writes each of its
    language's ``PLURAL_FORMS`` in turn, ``PLURAL_SEPARATOR`` between them:
    ``"il y a {n} jour|il y a {n} jours"``.
    """
    kwargs.setdefault("n", count)
    code = _CURRENT_LANG
    english = one if abs(int(count)) == 1 else other
    translated = _load_catalog(code).get(other)
    if translated is None:
        text = english
    else:
        forms = translated.split(PLURAL_SEPARATOR)
        wanted = PLURAL_FORMS.get(code, ("other",))
        category = plural_category(count, code)
        if len(forms) == len(wanted) and category in wanted:
            text = forms[wanted.index(category)]
        else:
            text = forms[-1]
    try:
        return text.format(**kwargs)
    except Exception:
        try:
            return english.format(**kwargs)
        except Exception:
            return text
