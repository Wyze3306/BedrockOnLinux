"""bol.artwork — Mojang Launcher Content artwork fetcher with version-bound cache.

Fetches the official Minecraft Bedrock hero key art from Mojang's public
``launchercontent.mojang.com`` endpoints (``v2/games.json`` for the current
headline key art and ``v2/bedrockPatchNotes.json`` for per-version release art)
and permanently binds each resolved Minecraft version to its cached image file
under ``CACHE / "artwork"``.

Because Mojang's cover art for a given version never changes, bound versions
never expire by wall-clock TTL; indices are only refreshed when a newly
selected version is not yet covered by the local cache.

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
import urllib.request
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urlparse

from .config import CACHE, DATA

MOJANG_CONTENT_BASE = "https://launchercontent.mojang.com"
GAMES_URL = f"{MOJANG_CONTENT_BASE}/v2/games.json"
PATCH_NOTES_URL = f"{MOJANG_CONTENT_BASE}/v2/bedrockPatchNotes.json"
_USER_AGENT = "BedrockOnLinux/1.0"
_MAX_IMAGE_BYTES = 15 * 1024 * 1024  # 15 MiB safety cap
_VERSION_MAP_FILE = "version_covers.json"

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


_STORE_HERO_EDITIONS = frozenset({"dungeons", "dungeons2", "legends", "education"})
_BUNDLED_EDITION_COVERS = {
    "education": Path(__file__).resolve().parent / "assets" / "hero-education.jpg",
}


def _bundled_edition_cover(edition_id: Optional[str]) -> Optional[Path]:
    if not edition_id:
        return None
    path = _BUNDLED_EDITION_COVERS.get(str(edition_id).lower())
    if path is None:
        return None
    try:
        if path.is_file() and path.stat().st_size > 0:
            return path
    except OSError:
        return None
    return None


def _version_binding_key(
    version_tag: str,
    is_beta: bool,
    edition_id: Optional[str] = None,
) -> Optional[str]:
    """Stable permanent cache key binding a normalized version to its cover."""
    vt = _normalize_version_tuple(version_tag)
    if not vt:
        return None
    if edition_id == "uwp":
        edition = "uwp"
    else:
        edition = "preview" if is_beta else "release"
    return f"{edition}:{'.'.join(str(x) for x in vt)}"


def _latest_fallback_key(is_beta: bool, edition_id: Optional[str] = None) -> str:
    if edition_id == "uwp":
        return "_latest_uwp"
    return "_latest_preview" if is_beta else "_latest_release"


def _load_cached_json(
    cache_path: Path,
    url: str,
    *,
    refresh: bool = False,
    fetcher: Callable[[str], bytes] = _default_fetch_bytes,
) -> Optional[dict]:
    cached_data = None
    if cache_path.is_file():
        try:
            parsed = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                cached_data = parsed
                if not refresh:
                    return cached_data
        except Exception:
            cached_data = None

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
    return cached_data


_INDEX_MEM_CACHE: dict[Path, dict] = {}
_BINDING_MEM_CACHE: dict[Path, dict[str, str]] = {}


def _load_bindings(root: Path) -> dict[str, str]:
    cached = _BINDING_MEM_CACHE.get(root)
    if cached is not None:
        return cached
    path = root / _VERSION_MAP_FILE
    data: dict[str, str] = {}
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                data = {str(k): str(v) for k, v in raw.items()
                        if isinstance(k, str) and isinstance(v, str)}
        except Exception:
            data = {}
    _BINDING_MEM_CACHE[root] = data
    return data


def _save_binding(root: Path, updates: dict[str, str]) -> None:
    bindings = dict(_load_bindings(root))
    changed = False
    for k, v in updates.items():
        if bindings.get(k) != v:
            bindings[k] = v
            changed = True
    _BINDING_MEM_CACHE[root] = bindings
    if not changed:
        return
    try:
        raw = json.dumps(bindings, indent=2, sort_keys=True).encode("utf-8")
        _write_atomic(root / _VERSION_MAP_FILE, raw)
    except OSError:
        pass


def _resolve_bound_image(root: Path, key: Optional[str]) -> Optional[Path]:
    if not key:
        return None
    rel = _load_bindings(root).get(key)
    if not rel:
        return None
    # Restrict resolved paths strictly inside the artwork cache directory.
    try:
        root_resolved = root.resolve()
        candidate = (root / rel).resolve()
        if not candidate.is_relative_to(root_resolved):
            return None
        if candidate.is_file() and candidate.stat().st_size > 0:
            return candidate
    except OSError:
        return None
    return None


def _java_hero_url(games: Optional[dict]) -> Optional[str]:
    """Java Edition's key art of the moment. It is bound to no version: its
    versions are picked in Mojang's launcher, not here."""
    entries = games.get("entries") if isinstance(games, dict) else None
    for entry in entries or ():
        if isinstance(entry, dict) and \
                str(entry.get("productId") or "").lower() == "java":
            return resolve_mojang_url(
                (entry.get("heroImage") or {}).get("url") or "")
    return None


def _parse_index_dicts(games: Optional[dict], notes: Optional[dict]) -> dict:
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

    return {"hero_url": hero_url, "versions": version_art,
            "java_url": _java_hero_url(games)}


def load_artwork_index(
    cache_root: Optional[Path] = None,
    *,
    fetcher: Callable[[str], bytes] = _default_fetch_bytes,
    refresh: bool = False,
    now: Optional[float] = None,  # noqa: ARG001 - kept for backward compatibility
) -> dict:
    """Return ``{"hero_url": str|None, "versions": [(ver_tuple, url), ...],
    "java_url": str|None}``.

    Reuses the cached local JSON index indefinitely unless ``refresh=True`` or
    no local index exists yet.
    """
    root = artwork_cache_dir(cache_root)
    if not refresh and fetcher is _default_fetch_bytes:
        cached = _INDEX_MEM_CACHE.get(root)
        if cached is not None:
            return cached
    games = _load_cached_json(
        root / "games.json", GAMES_URL, refresh=refresh, fetcher=fetcher
    )
    notes = _load_cached_json(
        root / "bedrockPatchNotes.json", PATCH_NOTES_URL, refresh=refresh, fetcher=fetcher
    )
    result = _parse_index_dicts(games, notes)
    if result["hero_url"] or result["versions"]:
        _INDEX_MEM_CACHE[root] = result
    return result


def get_memory_cached_artwork_path(
    version_tag: str = "",
    *,
    is_beta: bool = False,
    edition_id: Optional[str] = None,
    product_id: Optional[str] = None,
    cache_root: Optional[Path] = None,
) -> Optional[Path]:
    """Fast O(1) non-blocking lookup of an already-cached version-bound cover."""
    bundled = _bundled_edition_cover(edition_id)
    if bundled is not None:
        return bundled
    if edition_id in _STORE_HERO_EDITIONS and product_id:
        from . import storeart  # noqa: PLC0415
        return storeart.cached_hero_path(product_id)
    root = artwork_cache_dir(cache_root)
    bind_key = _version_binding_key(version_tag, is_beta, edition_id=edition_id)
    bound = _resolve_bound_image(root, bind_key)
    if bound is not None:
        return bound
    if bind_key is None and edition_id != "java":
        fallback = _resolve_bound_image(
            root, _latest_fallback_key(is_beta, edition_id=edition_id)
        )
        if fallback is not None:
            return fallback
    cached = _INDEX_MEM_CACHE.get(root)
    if cached is None:
        return None
    url = pick_artwork_url(version_tag, is_beta=is_beta, index=cached,
                           edition_id=edition_id)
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
    edition_id: Optional[str] = None,
) -> Optional[str]:
    """Select the best official artwork URL for ``version_tag``.

    - Latest / current release and Preview builds use the headline Bedrock key
      art from ``games.json`` (1640x758).
    - Older specific builds match the corresponding release artwork from
      ``bedrockPatchNotes.json`` (exact match first, then closest release <=
      selected build) so switching versions switches the backdrop artwork.
    - Java Edition has a headline key art of its own in ``games.json``.
    """
    if not index:
        return None
    if edition_id == "java":
        return index.get("java_url")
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
    edition_id: Optional[str] = None,
    product_id: Optional[str] = None,
    cache_root: Optional[Path] = None,
    fetcher: Callable[[str], bytes] = _default_fetch_bytes,
    now: Optional[float] = None,  # noqa: ARG001 - kept for backward compatibility
) -> Optional[Path]:
    """Resolve and permanently cache the official cover bound to ``version_tag``.

    Once a version is bound to a cached image file on disk, future lookups for
    that version return immediately without any network traffic or time expiry.
    The Mojang JSON index is only fetched when no local cache exists yet or
    when a newly selected version is newer than the cached index.
    """
    bundled = _bundled_edition_cover(edition_id)
    if bundled is not None:
        return bundled
    if edition_id in _STORE_HERO_EDITIONS and product_id:
        from . import storeart  # noqa: PLC0415
        return storeart.hero_path(product_id)

    root = artwork_cache_dir(cache_root)
    bind_key = _version_binding_key(version_tag, is_beta, edition_id=edition_id)

    # 1. Permanent version-bound hit (never expires by TTL).
    bound = _resolve_bound_image(root, bind_key)
    if bound is not None:
        return bound

    # Early-boot empty version_tag: reuse last cached cover without network.
    if bind_key is None and edition_id != "java":
        fallback = _resolve_bound_image(
            root, _latest_fallback_key(is_beta, edition_id=edition_id)
        )
        if fallback is not None:
            return fallback

    # 2. Try existing local index first; only refresh from Mojang when the
    #    requested version is not yet covered by local metadata.
    had_local_index = (
        (root / "games.json").is_file()
        or (root / "bedrockPatchNotes.json").is_file()
    )
    index = load_artwork_index(cache_root=cache_root, fetcher=fetcher, refresh=False)
    target = _normalize_version_tuple(version_tag)
    versions = index.get("versions") or []
    needs_refresh = False
    if had_local_index:
        if not (index.get("hero_url") or versions):
            needs_refresh = True
        elif target is not None:
            if is_beta:
                # New preview minor not bound yet: check games.json once for updated key art.
                needs_refresh = True
            elif not versions or target > versions[0][0]:
                # New stable release newer than our local patch-notes index.
                needs_refresh = True

    if needs_refresh:
        index = load_artwork_index(cache_root=cache_root, fetcher=fetcher, refresh=True)

    url = pick_artwork_url(version_tag, is_beta=is_beta, index=index,
                           edition_id=edition_id)
    if not url:
        return None
    dest = image_cache_path(url, cache_root=cache_root)
    if not (dest.is_file() and dest.stat().st_size > 0):
        try:
            blob = fetcher(url)
            if not blob:
                return None
            _write_atomic(dest, blob)
        except Exception:
            return None

    if edition_id == "java":
        return dest
    try:
        rel = dest.relative_to(root).as_posix()
    except ValueError:
        rel = str(dest)
    updates = {_latest_fallback_key(is_beta, edition_id=edition_id): rel}
    if bind_key is not None:
        updates[bind_key] = rel
    _save_binding(root, updates)
    return dest
