"""bol.artwork — Mojang Launcher Content artwork fetcher with local disk cache.

Fetches the official Minecraft Bedrock hero key art from Mojang's public
``launchercontent.mojang.com`` endpoints (``v2/games.json`` for the current
headline key art and ``v2/bedrockPatchNotes.json`` for per-version release art)
and caches both the JSON indices and downloaded image files under
``CACHE / "artwork"``.

All network access is best-effort and restricted strictly to
``https://launchercontent.mojang.com/``; offline or failed fetches return
``None`` so the launcher seamlessly keeps its procedural voxel backdrop.
"""
# SPDX-License-Identifier: MIT

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import urllib.request
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urlparse

from .config import CACHE, DATA


MOJANG_CONTENT_BASE = "https://launchercontent.mojang.com"
GAMES_URL = f"{MOJANG_CONTENT_BASE}/v2/games.json"
PATCH_NOTES_URL = f"{MOJANG_CONTENT_BASE}/v2/bedrockPatchNotes.json"
INDEX_TTL_SECONDS = 12 * 3600
_USER_AGENT = "BedrockOnLinux/1.0"
_MAX_IMAGE_BYTES = 15 * 1024 * 1024  # 15 MiB safety cap

# Measured default hero stage geometry: 1225px window - 184px rail = 1041px × 352px.
HERO_COVER_WIDTH = 1040
HERO_COVER_HEIGHT = 352
_CUSTOM_COVER_EDITIONS = frozenset({"release", "preview"})


def artwork_cache_dir(cache_root: Optional[Path] = None) -> Path:
    return Path(cache_root or CACHE) / "artwork"


def custom_cover_dir(data_root: Optional[Path] = None) -> Path:
    return Path(data_root or DATA) / "covers"


def custom_cover_path(edition: str, data_root: Optional[Path] = None) -> Path:
    key = "preview" if str(edition).lower() == "preview" else "release"
    if key not in _CUSTOM_COVER_EDITIONS:
        raise ValueError(f"Unsupported cover edition: {edition!r}")
    return custom_cover_dir(data_root) / f"{key}.png"


def get_custom_cover(edition: str, data_root: Optional[Path] = None) -> Optional[Path]:
    """Return the user's custom cover PNG path for ``edition`` if present."""
    path = custom_cover_path(edition, data_root=data_root)
    try:
        if path.is_file() and path.stat().st_size > 0:
            return path
    except OSError:
        return None
    return None


def remove_custom_cover(edition: str, data_root: Optional[Path] = None) -> bool:
    """Remove the user's custom cover for ``edition``. Returns True if removed."""
    path = custom_cover_path(edition, data_root=data_root)
    try:
        if path.is_file():
            path.unlink()
            return True
    except OSError:
        return False
    return False


def resolve_mojang_url(path_or_url: str) -> Optional[str]:
    """Resolve a relative Mojang CDN path and allow only launchercontent.mojang.com."""
    raw = str(path_or_url or "").strip()
    if not raw:
        return None
    if raw.startswith("/"):
        url = MOJANG_CONTENT_BASE + raw
    else:
        url = raw
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.netloc.lower() != "launchercontent.mojang.com":
        return None
    return url


def _normalize_version_tuple(version_str: str) -> Optional[tuple[int, ...]]:
    """Parse a Bedrock version string into a comparable numeric tuple.

    Bedrock switched from ``1.21.x`` to year-based ``26.x`` labels, while store
    package tags still carry a leading ``1.`` (e.g. ``1.26.65.1`` -> ``(26, 65)``).
    """
    nums = [int(n) for n in re.findall(r"\d+", str(version_str or ""))]
    if not nums:
        return None
    # Strip leading "1." for 2026+ year-numbered Bedrock releases (1.26.x -> 26.x)
    if len(nums) >= 3 and nums[0] == 1 and nums[1] >= 26:
        nums = nums[1:]
    # Compare on major.minor (for 26.x) or major.minor.patch (for 1.21.x)
    if nums[0] >= 26:
        return tuple(nums[:2]) if len(nums) >= 2 else (nums[0], 0)
    if len(nums) >= 3:
        return tuple(nums[:3])
    return tuple(nums)


def _default_fetch_bytes(url: str, timeout: float = 10.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read(_MAX_IMAGE_BYTES + 1)
    if len(data) > _MAX_IMAGE_BYTES:
        raise ValueError("artwork exceeds size limit")
    return data


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def _load_cached_json(
    cache_path: Path,
    url: str,
    *,
    ttl: float = INDEX_TTL_SECONDS,
    fetcher: Callable[[str], bytes] = _default_fetch_bytes,
    now: Optional[float] = None,
) -> Optional[dict]:
    ts = time.time() if now is None else now
    stale_data = None
    if cache_path.is_file():
        try:
            age = ts - cache_path.stat().st_mtime
            stale_data = json.loads(cache_path.read_text(encoding="utf-8"))
            if age < ttl:
                return stale_data
        except Exception:
            stale_data = None

    try:
        raw = fetcher(url)
        parsed = json.loads(raw.decode("utf-8"))
        if isinstance(parsed, dict):
            try:
                _write_atomic(cache_path, raw)
            except OSError:
                pass
            return parsed
    except Exception:
        pass
    return stale_data


_INDEX_MEM_CACHE: dict[Path, tuple[float, dict]] = {}


def load_artwork_index(
    cache_root: Optional[Path] = None,
    *,
    fetcher: Callable[[str], bytes] = _default_fetch_bytes,
    now: Optional[float] = None,
) -> dict:
    """Return ``{"hero_url": str|None, "versions": [(ver_tuple, url), ...]}``."""
    root = artwork_cache_dir(cache_root)
    ts = time.time() if now is None else now
    if fetcher is _default_fetch_bytes and now is None:
        cached = _INDEX_MEM_CACHE.get(root)
        if cached is not None and (ts - cached[0]) < INDEX_TTL_SECONDS:
            return cached[1]
    games = _load_cached_json(root / "games.json", GAMES_URL, fetcher=fetcher, now=now)
    notes = _load_cached_json(
        root / "bedrockPatchNotes.json", PATCH_NOTES_URL, fetcher=fetcher, now=now
    )

    hero_url = None
    if isinstance(games, dict):
        for entry in games.get("entries") or ():
            if not isinstance(entry, dict):
                continue
            pid = str(entry.get("productId") or "").lower()
            hero = entry.get("heroImage") or {}
            title = str(hero.get("title") or "").lower()
            if pid == "bedrock" or "bedrock" in title:
                hero_url = resolve_mojang_url(hero.get("url") or "")
                if hero_url:
                    break

    version_art: list[tuple[tuple[int, ...], str]] = []
    if isinstance(notes, dict):
        for entry in notes.get("entries") or ():
            if not isinstance(entry, dict):
                continue
            vt = _normalize_version_tuple(entry.get("version") or entry.get("title") or "")
            img = entry.get("image") or {}
            url = resolve_mojang_url(img.get("url") or "")
            if vt and url:
                version_art.append((vt, url))
        version_art.sort(key=lambda item: item[0], reverse=True)

    result = {"hero_url": hero_url, "versions": version_art}
    if fetcher is _default_fetch_bytes and now is None and (hero_url or version_art):
        _INDEX_MEM_CACHE[root] = (ts, result)
    return result


def get_memory_cached_artwork_path(
    version_tag: str = "",
    *,
    is_beta: bool = False,
    cache_root: Optional[Path] = None,
) -> Optional[Path]:
    """Fast O(1) non-blocking lookup of an already-cached artwork image on disk."""
    root = artwork_cache_dir(cache_root)
    cached = _INDEX_MEM_CACHE.get(root)
    if cached is None:
        return None
    url = pick_artwork_url(version_tag, is_beta=is_beta, index=cached[1])
    if not url:
        return None
    dest = image_cache_path(url, cache_root=cache_root)
    try:
        if dest.is_file() and dest.stat().st_size > 0:
            return dest
    except OSError:
        return None
    return None


def pick_artwork_url(
    version_tag: str = "",
    *,
    is_beta: bool = False,
    index: Optional[dict] = None,
) -> Optional[str]:
    """Select the best official artwork URL for ``version_tag``.

    - Latest / current release and Preview builds use the headline Bedrock key
      art from ``games.json`` (1640x758).
    - Older specific builds match the corresponding release artwork from
      ``bedrockPatchNotes.json`` (exact match first, then closest release <=
      selected build) so switching versions switches the backdrop artwork.
    """
    if not index:
        return None
    hero_url = index.get("hero_url")
    versions = index.get("versions") or []
    target = _normalize_version_tuple(version_tag)

    if not target or is_beta or not versions:
        return hero_url or (versions[0][1] if versions else None)

    newest_ver = versions[0][0]
    # Current/latest release line uses the flagship widescreen hero key art
    if target >= newest_ver and hero_url:
        return hero_url

    # Exact match in patch notes
    for vt, url in versions:
        if vt == target:
            return url

    # Closest earlier patch note in the same era (e.g. 26.52 -> 26.50)
    for vt, url in versions:
        if len(vt) == len(target) and vt <= target:
            return url

    return hero_url or versions[0][1]


def image_cache_path(url: str, cache_root: Optional[Path] = None) -> Path:
    parsed = urlparse(url)
    ext = Path(parsed.path).suffix.lower()
    if ext not in (".png", ".jpg", ".jpeg", ".webp"):
        ext = ".img"
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]
    return artwork_cache_dir(cache_root) / "images" / f"{digest}{ext}"


def get_cached_artwork(
    version_tag: str = "",
    *,
    is_beta: bool = False,
    cache_root: Optional[Path] = None,
    fetcher: Callable[[str], bytes] = _default_fetch_bytes,
    now: Optional[float] = None,
) -> Optional[Path]:
    """Resolve and cache the artwork image for ``version_tag``; return local Path."""
    index = load_artwork_index(cache_root=cache_root, fetcher=fetcher, now=now)
    url = pick_artwork_url(version_tag, is_beta=is_beta, index=index)
    if not url:
        return None
    dest = image_cache_path(url, cache_root=cache_root)
    if dest.is_file() and dest.stat().st_size > 0:
        return dest
    try:
        blob = fetcher(url)
        if not blob:
            return None
        _write_atomic(dest, blob)
        return dest
    except Exception:
        return None
