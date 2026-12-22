"""Tests for bol.artwork Mojang Launcher Content fetching and disk caching."""
# SPDX-License-Identifier: MIT

import json
import tempfile
import unittest
from pathlib import Path

from bol import artwork

_GAMES_JSON = json.dumps({
    "entries": [
        {
            "productId": "bedrock",
            "heroImage": {
                "url": "/v2/images/HeadlineHero.png",
                "title": "bedrock hero image",
            },
        },
        {
            "productId": "java",
            "heroImage": {
                "url": "/v2/images/JavaHero.png",
                "title": "java hero image",
            },
        },
    ]
}).encode("utf-8")

_PATCH_NOTES_JSON = json.dumps({
    "entries": [
        {"version": "26.60", "image": {"url": "/v2/images/26.60.jpg"}},
        {"version": "26.50", "image": {"url": "/v2/images/26.50.jpg"}},
        {"version": "26.40", "image": {"url": "/v2/images/26.40.jpg"}},
        {"version": "1.21.90", "image": {"url": "/v2/images/1.21.90.jpg"}},
    ]
}).encode("utf-8")


class ArtworkResolverTests(unittest.TestCase):
    def test_only_official_mojang_https_urls_are_accepted(self):
        self.assertEqual(
            artwork.resolve_mojang_url("/v2/images/26.60.jpg"),
            "https://launchercontent.mojang.com/v2/images/26.60.jpg",
        )
        self.assertIsNone(artwork.resolve_mojang_url("http://launchercontent.mojang.com/v2/x.jpg"))
        self.assertIsNone(artwork.resolve_mojang_url("https://evil.example/v2/x.jpg"))
        self.assertIsNone(artwork.resolve_mojang_url("file:///etc/passwd"))

    def test_version_matching_picks_headline_for_latest_and_release_art_for_older(self):
        index = {
            "hero_url": "https://launchercontent.mojang.com/v2/images/HeadlineHero.png",
            "versions": [
                ((26, 60), "https://launchercontent.mojang.com/v2/images/26.60.jpg"),
                ((26, 50), "https://launchercontent.mojang.com/v2/images/26.50.jpg"),
                ((26, 40), "https://launchercontent.mojang.com/v2/images/26.40.jpg"),
                ((1, 21, 90), "https://launchercontent.mojang.com/v2/images/1.21.90.jpg"),
            ],
        }
        # Latest / newer build and Preview builds use flagship widescreen key art
        self.assertEqual(
            artwork.pick_artwork_url("1.26.65.1", is_beta=False, index=index),
            index["hero_url"],
        )
        self.assertEqual(
            artwork.pick_artwork_url("1.26.50.20", is_beta=True, index=index),
            index["hero_url"],
        )
        # Specific older builds switch to their matching release artwork
        self.assertEqual(
            artwork.pick_artwork_url("1.26.50.1", is_beta=False, index=index),
            "https://launchercontent.mojang.com/v2/images/26.50.jpg",
        )
        self.assertEqual(
            artwork.pick_artwork_url("1.26.52.3", is_beta=False, index=index),
            "https://launchercontent.mojang.com/v2/images/26.50.jpg",
        )
        self.assertEqual(
            artwork.pick_artwork_url("1.21.92.1", is_beta=False, index=index),
            "https://launchercontent.mojang.com/v2/images/1.21.90.jpg",
        )

    def test_version_bound_cache_never_expires_and_refreshes_only_on_new_versions(self):
        calls = []
        payloads = {
            artwork.GAMES_URL: _GAMES_JSON,
            artwork.PATCH_NOTES_URL: _PATCH_NOTES_JSON,
            "https://launchercontent.mojang.com/v2/images/26.50.jpg": b"FAKEJPEG-2650",
            "https://launchercontent.mojang.com/v2/images/26.40.jpg": b"FAKEJPEG-2640",
            "https://launchercontent.mojang.com/v2/images/HeadlineHero.png": b"FAKEPNG-HERO",
        }

        def fake_fetch(url):
            calls.append(url)
            return payloads[url]

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 1. Cold start fetches index + matching cover once and binds release:26.52.
            first = artwork.get_cached_artwork(
                "1.26.52.1", is_beta=False, cache_root=root,
                fetcher=fake_fetch, now=1000.0,
            )
            self.assertIsNotNone(first)
            self.assertEqual(first.read_bytes(), b"FAKEJPEG-2650")
            self.assertEqual(len(calls), 3)

            # 2. Same version a full year later hits permanent version binding:
            #    zero network requests (even if offline!).
            calls.clear()

            def offline_fetch(_url):
                raise OSError("network unreachable")

            second = artwork.get_cached_artwork(
                "1.26.52.1", is_beta=False, cache_root=root,
                fetcher=offline_fetch, now=1000.0 + 365 * 86400,
            )
            self.assertEqual(second, first)
            self.assertEqual(
                artwork.get_memory_cached_artwork_path(
                    "1.26.52.1", is_beta=False, cache_root=root),
                first,
            )

            # 3. Switching to another older build already covered by local index
            #    fetches ONLY its image (no redundant games.json / patchNotes fetch).
            calls.clear()
            older = artwork.get_cached_artwork(
                "1.26.40.1", is_beta=False, cache_root=root,
                fetcher=fake_fetch,
            )
            self.assertIsNotNone(older)
            self.assertEqual(older.read_bytes(), b"FAKEJPEG-2640")
            self.assertEqual(
                calls,
                ["https://launchercontent.mojang.com/v2/images/26.40.jpg"],
            )

            # 4. Selecting a brand-new version newer than local index refreshes
            #    index once, downloads the new cover, and binds release:26.80 forever.
            calls.clear()
            newer = artwork.get_cached_artwork(
                "1.26.80.1", is_beta=False, cache_root=root,
                fetcher=fake_fetch,
            )
            self.assertIsNotNone(newer)
            self.assertEqual(newer.read_bytes(), b"FAKEPNG-HERO")
            self.assertEqual(len(calls), 3)

            calls.clear()
            newer_again = artwork.get_cached_artwork(
                "1.26.80.1", is_beta=False, cache_root=root,
                fetcher=offline_fetch,
            )
            self.assertEqual(newer_again, newer)
            self.assertEqual(calls, [])

    def test_java_edition_has_its_own_art_and_binds_it_to_no_version(self):
        """Its versions are picked in Mojang's launcher (#460): the page
        shows the art of the moment, and never Bedrock's in its place."""
        java = "https://launchercontent.mojang.com/v2/images/JavaHero.png"
        payloads = {
            artwork.GAMES_URL: _GAMES_JSON,
            artwork.PATCH_NOTES_URL: _PATCH_NOTES_JSON,
            java: b"FAKEPNG-JAVA",
            "https://launchercontent.mojang.com/v2/images/HeadlineHero.png":
                b"FAKEPNG-HERO",
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def cover(edition_id, version, fetcher=payloads.__getitem__):
                return artwork.get_cached_artwork(
                    version, edition_id=edition_id, cache_root=root,
                    fetcher=fetcher)

            bedrock = cover("release", "1.26.65.1")
            self.assertEqual(bedrock.read_bytes(), b"FAKEPNG-HERO")
            shown = cover("java", None)
            self.assertEqual(shown.read_bytes(), b"FAKEPNG-JAVA")

            def offline(_url):
                raise OSError("network unreachable")

            self.assertEqual(cover("java", None, offline), shown)
            self.assertEqual(artwork.get_memory_cached_artwork_path(
                None, edition_id="java", cache_root=root), shown)
            # Bedrock's page is not left with Java's.
            self.assertEqual(cover("release", None, offline), bedrock)


if __name__ == "__main__":
    unittest.main()
