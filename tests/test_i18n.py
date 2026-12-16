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
from unittest import mock

from bol import catalog, i18n, netpolicy

ROOT = Path(__file__).resolve().parent.parent
LOCALES = ROOT / "bol" / "locales"

# Calls whose first argument is English text that ends up in tr().
_TRANSLATED_CALLS = {"tr", "_format_login_failure"}
# trn(one, other, n): a catalog keys it by its second argument, the English
# for any number but one, and writes each plural form of its language.
_PLURAL_CALLS = {"trn"}

_PLACEHOLDER = re.compile(r"\{[^{}]*\}")
_TAG = re.compile(r"</?([a-zA-Z][a-zA-Z0-9]*)\b[^>]*>")
_ACCEL = re.compile(r"&(?=[^&\s;])(?![a-zA-Z]+;|#\d+;)")


def _called_name(func):
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _literal_calls(names, position):
    """English text passed literally, as argument ``position``, to one of
    ``names`` anywhere in bol/."""
    found = {}
    for path in sorted((ROOT / "bol").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call)
                    and len(node.args) > position
                    and _called_name(node.func) in names):
                continue
            try:
                value = ast.literal_eval(node.args[position])
            except ValueError:
                continue
            if isinstance(value, str):
                found.setdefault(value, f"{path.relative_to(ROOT)}:{node.lineno}")
    return found


def literal_sources():
    """English text passed literally to tr() anywhere in bol/."""
    found = _literal_calls(_TRANSLATED_CALLS, 0)
    for key, where in plural_sources().items():
        found.setdefault(key, where)
    return found


def plural_sources():
    """The English plural of every text that counts, passed to trn()."""
    return _literal_calls(_PLURAL_CALLS, 1)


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
    texts.update(catalog.LIBRARY_KINDS.values())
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


class PluralTest(unittest.TestCase):
    """"1 months ago": a count took the English plural whatever the number,
    and a catalog had one translation for every number."""

    def tearDown(self):
        i18n.set_language("en")

    def test_each_language_names_the_form_of_a_number(self):
        cases = {
            "en": {0: "other", 1: "one", 2: "other", 11: "other"},
            "fr": {0: "one", 1: "one", 2: "other", 100: "other"},
            "pt_BR": {0: "one", 1: "one", 2: "other"},
            "pt_PT": {0: "other", 1: "one", 2: "other"},
            "ja": {0: "other", 1: "other", 5: "other"},
            "ru": {1: "one", 21: "one", 11: "many", 2: "few", 24: "few",
                   12: "many", 5: "many", 0: "many", 101: "one"},
            "uk": {1: "one", 3: "few", 14: "many", 22: "few"},
            "pl": {1: "one", 21: "many", 2: "few", 22: "few", 12: "many",
                   5: "many"},
            "cs": {1: "one", 2: "few", 4: "few", 5: "other", 0: "other"},
            "ro": {0: "few", 1: "one", 2: "few", 19: "few", 20: "other",
                   101: "few", 120: "other"},
            "ar": {0: "zero", 1: "one", 2: "two", 3: "few", 10: "few",
                   11: "many", 99: "many", 100: "other", 103: "few"},
        }
        for code, numbers in cases.items():
            for n, want in numbers.items():
                self.assertEqual(i18n.plural_category(n, code), want,
                                 f"{code} {n}")

    def test_every_category_named_is_a_form_its_catalog_writes(self):
        for code, _name in i18n.LANGUAGES:
            forms = i18n.PLURAL_FORMS.get(code, ("other",))
            for n in range(0, 230):
                self.assertIn(i18n.plural_category(n, code), forms,
                              f"{code} {n}")

    def test_english_says_one_thing_and_many(self):
        for n, want in ((1, "1 month ago"), (2, "2 months ago"),
                        (0, "0 months ago")):
            self.assertEqual(
                i18n.trn("{n} month ago", "{n} months ago", n), want)

    def test_a_language_takes_the_form_of_its_number(self):
        catalog = {"{n} months ago": "{n} месяц назад|{n} месяца назад|"
                                     "{n} месяцев назад"}
        with mock.patch.dict(i18n._CATALOGS, {"ru": catalog}):
            i18n.set_language("ru")
            said = [i18n.trn("{n} month ago", "{n} months ago", n)
                    for n in (1, 3, 5, 21)]
        self.assertEqual(said, ["1 месяц назад", "3 месяца назад",
                                "5 месяцев назад", "21 месяц назад"])

    def test_a_catalog_short_of_forms_falls_back_to_its_last(self):
        with mock.patch.dict(i18n._CATALOGS,
                             {"ru": {"{n} days": "{n} дн."}}):
            i18n.set_language("ru")
            self.assertEqual(i18n.trn("{n} day", "{n} days", 2), "2 дн.")

    def test_more_than_the_count_is_formatted(self):
        self.assertEqual(
            i18n.trn("{n} mod in {build}", "{n} mods in {build}", 1,
                     build="1.26"), "1 mod in 1.26")

    def test_the_number_can_be_said_with_its_thousands_grouped(self):
        self.assertEqual(i18n.trn("{n} map", "{n} maps", 1234, n="1,234"),
                         "1,234 maps")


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
        plurals = plural_sources()
        for code, data in self.catalogs.items():
            for key, value in data.items():
                where = f"{code}: {key!r}"
                if key in plurals:
                    self._check_forms(code, key, value)
                    continue
                self.assertEqual(sorted(_PLACEHOLDER.findall(value)),
                                 sorted(_PLACEHOLDER.findall(key)), where)
                self.assertEqual(_tags(value), _tags(key), where)
                self.assertEqual(_accelerators(value), _accelerators(key), where)
                self.assertEqual(value.count("\n"), key.count("\n"), where)

    def _check_forms(self, code, key, value):
        """One form for each plural category of the language, each with the
        English's placeholders; ``{n}`` may go where the form is for one
        number only and says it in words (the Arabic dual)."""
        where = f"{code}: {key!r}"
        forms = value.split(i18n.PLURAL_SEPARATOR)
        categories = i18n.PLURAL_FORMS.get(code, ("other",))
        self.assertEqual(len(forms), len(categories), where)
        wanted = sorted(_PLACEHOLDER.findall(key))
        for form, category in zip(forms, categories):
            self.assertTrue(form.strip(), where)
            have = sorted(_PLACEHOLDER.findall(form))
            numbers = [n for n in range(200)
                       if i18n.plural_category(n, code) == category]
            allowed = [wanted]
            if len(numbers) == 1:
                allowed.append([p for p in wanted if p != "{n}"])
            self.assertIn(have, allowed, f"{where} [{category}]")
            self.assertEqual(_tags(form), _tags(key), where)
            self.assertEqual(_accelerators(form), _accelerators(key), where)
            self.assertEqual(form.count("\n"), key.count("\n"), where)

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
