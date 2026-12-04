"""bol.storeart — each edition's own logo, as the Microsoft Store shows it.

The launcher's edition picker shows the game's real icon rather than one
drawn here. The Store's public catalogue (displaycatalog.mp.microsoft.com,
the one the Store app and xodus read) lists a product's pictures; the
largest "Logo" is fetched once, scaled down by the CDN, and kept in the
cache for a month. Offline, or for a product the catalogue does not know,
there is simply no logo and the picker draws a neutral tile.
"""
# SPDX-License-Identifier: MIT

from __future__ import annotations

import json
import os
import tempfile
import time
import urllib.parse
import urllib.request

from .config import APP, CACHE, VERSION

CATALOG = "https://displaycatalog.mp.microsoft.com/v7.0/products"
ART_CACHE = CACHE / "store-art"
_TTL = 30 * 86400
_MAX_BYTES = 1 << 20
_MAX_HERO_BYTES = 8 << 20
_SIZE = 128
_HERO_WIDTH = 1600
_HERO_HEIGHT = 900
_ALLOWED_HOSTS = ("store-images.s-microsoft.com",)
_HERO_PURPOSES = ("SuperHeroArt", "BrandedKeyArt", "TitledHeroArt")


def _has_proxy_env():
    return any(
        os.environ.get(k)
        for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY",
                  "all_proxy", "ALL_PROXY")
    )


def _get(url, timeout=15, max_bytes=_MAX_BYTES):
    request = urllib.request.Request(
        url, headers={"User-Agent": f"{APP}/{VERSION}"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read(max_bytes + 1)
    except Exception:
        if not _has_proxy_env():
            raise
        direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with direct.open(request, timeout=timeout) as response:
            return response.read(max_bytes + 1)


def _product_images(product):
    query = urllib.parse.urlencode({"bigIds": product, "market": "US",
                                    "languages": "en-us"})
    data = json.loads(_get(f"{CATALOG}?{query}").decode("utf-8"))
    products = data.get("Products") or []
    if not products:
        return []
    images = []
    for props in products[0].get("LocalizedProperties") or []:
        images += [i for i in props.get("Images") or [] if i.get("Uri")]
    return images


def _validate_store_uri(uri):
    url = "https:" + uri if uri.startswith("//") else uri
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in _ALLOWED_HOSTS:
        return None
    return url


def logo_url(product):
    """The address of a product's largest Store logo, or None."""
    images = [i for i in _product_images(product)
              if i.get("ImagePurpose") == "Logo"]
    if not images:
        return None
    best = max(images, key=lambda i: int(i.get("Width") or 0))
    url = _validate_store_uri(best["Uri"])
    if not url:
        return None
    return f"{url}?w={_SIZE}&h={_SIZE}"


def hero_url(product, w=_HERO_WIDTH, h=_HERO_HEIGHT):
    """The address of a product's official Store widescreen hero art, or None."""
    images = _product_images(product)
    if not images:
        return None
    for purpose in _HERO_PURPOSES:
        candidates = [i for i in images if i.get("ImagePurpose") == purpose]
        if not candidates:
            continue
        # Prefer wide 16:9 art closest to or above target resolution.
        wide = [i for i in candidates
                if int(i.get("Width") or 0) > int(i.get("Height") or 0)]
        pool = wide or candidates
        best = max(pool, key=lambda i: int(i.get("Width") or 0))
        url = _validate_store_uri(best["Uri"])
        if url:
            return f"{url}?w={int(w)}&h={int(h)}"
    return None


def cached_hero_path(product):
    """Fast O(1) disk check for an already-cached Store hero cover."""
    if not product:
        return None
    path = ART_CACHE / f"{product}-hero.img"
    try:
        if path.is_file() and path.stat().st_size > 0:
            return path
    except OSError:
        return None
    return None


def hero_path(product, refresh=False):
    """Fetch and permanently cache the Store widescreen hero art for ``product``."""
    if not product:
        return None
    path = ART_CACHE / f"{product}-hero.img"
    if not refresh:
        existing = cached_hero_path(product)
        if existing is not None:
            return existing
    try:
        url = hero_url(product)
        data = _get(url, max_bytes=_MAX_HERO_BYTES) if url else None
    except Exception:  # noqa: BLE001 - offline: keep fallback backdrop
        data = None
    if not data or len(data) > _MAX_HERO_BYTES:
        return cached_hero_path(product)
    try:
        ART_CACHE.mkdir(parents=True, exist_ok=True)
        fd, staged = tempfile.mkstemp(dir=ART_CACHE, prefix=".hero-")
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        os.replace(staged, path)
        return path
    except OSError:
        return cached_hero_path(product)


def logo_bytes(product, refresh=False):
    """The picture bytes of a product's logo, cached; None when unknown."""
    if not product:
        return None
    path = ART_CACHE / f"{product}.img"
    try:
        fresh = time.time() - path.stat().st_mtime < _TTL
    except OSError:
        fresh = False
    if fresh and not refresh:
        try:
            return path.read_bytes()
        except OSError:
            pass
    try:
        url = logo_url(product)
        data = _get(url) if url else None
    except Exception:  # noqa: BLE001 - offline: last copy, or no logo
        data = None
    if not data or len(data) > _MAX_BYTES:
        try:
            return path.read_bytes()
        except OSError:
            return None
    try:
        ART_CACHE.mkdir(parents=True, exist_ok=True)
        fd, staged = tempfile.mkstemp(dir=ART_CACHE, prefix=".art-")
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        os.replace(staged, path)
    except OSError:
        pass
    return data


def logos(editions):
    """``{edition id: bytes}`` for every edition with a logo."""
    out = {}
    for entry in editions:
        data = logo_bytes(entry.get("product"))
        if data:
            out[entry["id"]] = data
    return out
