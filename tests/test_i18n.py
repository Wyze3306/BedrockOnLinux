"""Every UI language: how it is picked, and that each catalog is whole.

A catalog maps the English text handed to ``tr()`` to its translation. Each
one must cover every such text, carry the same ``{placeholders}``, HTML tags
and ``&`` accelerators as the English, and hold nothing the launcher no
longer asks for.
"""
# SPDX-License-Identifier: MIT

import ast
import json
import re
import unittest
from pathlib import Path

from bol import catalog, i18n, netpolicy

ROOT = Path(__file__).resolve().parent.parent
LOCALES = ROOT / "bol" / "locales"

# Calls whose first argument is English text that ends up in tr().
_TRANSLATED_CALLS = {"tr", "_format_login_failure"}

_PLACEHOLDER = re.compile(r"\{[^{}]*\}")
_TAG = re.compile(r"</?([a-zA-Z][a-zA-Z0-9]*)\b[^>]*>")
_ACCEL = re.compile(r"&(?=[^&\s;])(?![a-zA-Z]+;|#\d+;)")


def _called_name(func):
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def literal_sources():
    """English text passed literally to tr() anywhere in bol/."""
    found = {}
    for path in sorted((ROOT / "bol").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and node.args
                    and _called_name(node.func) in _TRANSLATED_CALLS):
                continue
            try:
                value = ast.literal_eval(node.args[0])
            except ValueError:
                continue
            if isinstance(value, str):
                found.setdefault(value, f"{path.relative_to(ROOT)}:{node.lineno}")
    return found


def dynamic_sources():
    """English text that reaches tr() through a table rather than a literal."""
    from bol import gui, mc_style, xodus  # noqa: PLC0415 - Qt import

    texts = set()
    for title, desc, tags, _installs in gui.MainWindow._EDITION_INFO_META.values():
        texts.update((title, desc, *tags))
    for entry in xodus.list_editions():
        texts.add(entry.get("short") or entry["name"])
    texts.update(msg for _needle, msg in gui.MainWindow._FRIENDLY if msg)
    texts.add(gui.DLL_SETTINGS_TIP)
    texts.update(gui.NAMED_PROGRESS.values())
    texts.update(what for _key, what in gui.NAV_LEGEND)
    texts.update(netpolicy.MODE_LABELS.values())
    texts.update(netpolicy.MODE_HELP.values())
    texts.add(netpolicy.NO_TELEMETRY)
    texts.update(label for label, _api in catalog.SORTS.values())
    texts.update(label for label, _type, _cf in catalog.KINDS.values())
    texts.update(label + "s" for label in catalog.LIBRARY_KINDS.values())
    texts.update(mc_style.OreMessageBox._KIND_LABELS.values())
    return texts


def source_strings():
    """Every English text a catalog has to translate."""
    return set(literal_sources()) | dynamic_sources()


def _accelerators(text):
    return len(_ACCEL.findall(text.replace("&&", "")))


def _tags(text):
    return sorted(m.group(1).lower() for m in _TAG.finditer(text))


class LanguagePickTest(unittest.TestCase):
    def test_every_language_has_a_catalog(self):
        for code, name in i18n.LANGUAGES:
            self.assertTrue(name)
            if code != i18n.DEFAULT_LANGUAGE:
                self.assertTrue((LOCALES / f"{code}.json").is_file(), code)

    def test_no_stray_catalog(self):
        on_disk = {p.stem for p in LOCALES.glob("*.json")}
        self.assertEqual(on_disk, set(i18n.LANGUAGE_CODES) - {"en"})

    def test_system_locale_maps_to_its_language(self):
        cases = {
            "fr_FR.UTF-8": "fr", "fr_CA": "fr", "es_MX.UTF-8": "es",
            "de_AT": "de", "pt_BR.UTF-8": "pt_BR", "pt_PT.UTF-8": "pt_PT",
            "pt": "pt_BR", "it_IT": "it", "pl_PL": "pl", "uk_UA": "uk",
            "tr_TR": "tr", "ko_KR": "ko", "nl_BE": "nl", "cs_CZ": "cs",
            "sv_SE": "sv", "id_ID": "id", "in_ID": "id", "vi_VN": "vi",
            "ar_EG.UTF-8": "ar", "hu_HU": "hu", "ro_RO": "ro", "el_GR": "el",
            "fi_FI": "fi", "da_DK": "da", "nb_NO": "nb", "no_NO": "nb",
            "nn_NO": "nb", "th_TH": "th", "zh-Hant-HK": "zh_TW",
            "zh_SG": "zh_CN", "ja_JP": "ja", "ru_RU": "ru", "en_GB": "en",
            "C": None, "xx_YY": None,
        }
        for tag, want in cases.items():
            self.assertEqual(i18n.normalize_language_tag(tag), want, tag)

    def test_language_list_follows_environment(self):
        env = {"LANGUAGE": "xx:pt_PT:fr", "LANG": "de_DE.UTF-8"}
        self.assertEqual(i18n.detect_system_language(env), "pt_PT")

    def test_only_arabic_reads_right_to_left(self):
        rtl = {code for code, _ in i18n.LANGUAGES if i18n.is_rtl(code)}
        self.assertEqual(rtl, {"ar"})

    def tearDown(self):
        i18n.set_language("en")

    def test_tr_uses_the_catalog_and_formats(self):
        i18n.set_language("fr")
        self.assertEqual(i18n.tr("Settings"), "Paramètres")
        i18n.set_language("en")
        self.assertEqual(i18n.tr("Settings"), "Settings")


class CatalogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sources = source_strings()
        cls.catalogs = {}
        for path in sorted(LOCALES.glob("*.json")):
            with path.open(encoding="utf-8") as fh:
                cls.catalogs[path.stem] = json.load(fh)

    def test_catalogs_are_string_maps(self):
        for code, data in self.catalogs.items():
            self.assertIsInstance(data, dict, code)
            for key, value in data.items():
                self.assertIsInstance(value, str, f"{code}: {key!r}")
                self.assertTrue(value.strip(), f"{code}: empty for {key!r}")

    def test_every_text_is_translated(self):
        for code, data in self.catalogs.items():
            missing = sorted(self.sources - set(data))
            self.assertFalse(missing, f"{code} lacks {len(missing)}: {missing[:5]}")

    def test_no_unknown_keys(self):
        for code, data in self.catalogs.items():
            unknown = sorted(set(data) - self.sources)
            self.assertFalse(unknown, f"{code} has unused keys: {unknown[:5]}")

    def test_placeholders_tags_and_accelerators_kept(self):
        for code, data in self.catalogs.items():
            for key, value in data.items():
                where = f"{code}: {key!r}"
                self.assertEqual(sorted(_PLACEHOLDER.findall(value)),
                                 sorted(_PLACEHOLDER.findall(key)), where)
                self.assertEqual(_tags(value), _tags(key), where)
                self.assertEqual(_accelerators(value), _accelerators(key), where)
                self.assertEqual(value.count("\n"), key.count("\n"), where)

    def test_formatting_never_fails(self):
        for code, data in self.catalogs.items():
            for key, value in data.items():
                names = {m[1:-1].split(":")[0].split("!")[0]
                         for m in _PLACEHOLDER.findall(key)}
                if not names or any(not n or n.isdigit() for n in names):
                    continue
                args = dict.fromkeys(names, "1")
                value.format(**args)


if __name__ == "__main__":
    unittest.main()
