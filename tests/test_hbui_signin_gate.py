"""Regression tests for the two HBUI Play-screen patches.

Both were anchored on identifiers a Minecraft build re-minifies, so both went
quietly dead when the UI was rebundled: the Servers tab went back to "You need
a Microsoft account" and the in-game Sign-in link -- which reaches a sign-in
the engine does not implement -- came back to answer "Failed to log in"
(#227/#228/#229). The point of these tests is that the anchors survive
renaming, and that a build they cannot handle is reported instead of skipped.
"""
# SPDX-License-Identifier: MIT

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from bol import fixups

# The shape shipped by 1.26.44: module alias `r.`, component factory `n.`,
# notice component `nD`, state hook `T3`, warning component `I3`.
_GATE_NEW = (
    'function T3(){return(0,r.useFacetMap)(((e,t)=>{'
    'const{isSignedInPlatformNetwork:a,isLoggedInWithMicrosoftAccount:n,'
    'hasPremiumNetworkAccess:c}=e,l=pI(t.platform),o=dI(t.platform);'
    'return n&&!a&&l?"platform-guest-nintendo":!n&&a&&o&&!c?'
    '"msa-guest-playstation":"not-signed-in"}),[],[(0,r.useSharedFacet)(lC)])}'
)
_LINK_NEW = (
    'function I3({location:e}){const{t}=Ku("notLoggedInWarning"),a=f(),c=VT(),'
    'l=(0,n.useCallback)((()=>{c({screen:`${O3(e)}`,button:"SignIn"}),'
    'a.push(`/sign-in?signInSource=${O3(e)}_NotLoggedInWarning_OreUI`)}),'
    '[c,a,e]);return n.createElement(nD,{role:"noticeTint"},'
    'n.createElement(nD.Link,{onClick:l},t(".loginLink")))}'
)
# The shape the original needles were written for: alias `l.`, factory `r.`,
# notice component `sx`, hook `wB`, warning component `kB`.
_GATE_OLD = (
    'function wB(){return(0,l.useFacetMap)(((e,t)=>{'
    'const{isSignedInPlatformNetwork:a,isLoggedInWithMicrosoftAccount:n,'
    'hasPremiumNetworkAccess:c}=e;'
    'return!n?"msa-guest-playstation":"not-signed-in"}),[],[])}'
)
_LINK_OLD = (
    'function kB({location:e}){const l=(0,n.useCallback)((()=>{'
    'a.push(`/sign-in?signInSource=PlayScreen_NotLoggedInWarning_OreUI`)}),'
    '[a,e]);return r.createElement(sx,{role:"noticeTint"},'
    'r.createElement(sx.Link,{onClick:l},"login"))}'
)
# The shape shipped by 1.26.60: hooks are called directly (`k(` for
# useFacetMap) and a lone arrow function lost its parentheses.
_GATE_DIRECT = (
    'function mle(){return k((e,t)=>{'
    'const{isSignedInPlatformNetwork:n,isLoggedInWithMicrosoftAccount:a,'
    'hasPremiumNetworkAccess:r}=e,l=oW(t.platform),o=rW(t.platform);'
    'return a&&!n&&l?"platform-guest-nintendo":!a&&n&&o&&!r?'
    '"msa-guest-playstation":"not-signed-in"},[],[Fo(WD),Fo(ci)])}'
)
_LINK_DIRECT = (
    'function ple({location:e}){const{t:n}=zu("notLoggedInWarning"),a=_(),'
    'r=pB(),l=(0,t.useCallback)(()=>{r({screen:`${fle(e)}`,button:"SignIn"}),'
    'a.push(`/sign-in?signInSource=${fle(e)}_NotLoggedInWarning_OreUI`)},'
    '[r,a,e]);return t.createElement(SX,{role:"noticeTint"},'
    't.createElement(SX.Link,{onClick:l},n(".loginLink")))}'
)
# A zero-argument facet hook that reads none of the account state, sitting
# right before the real one: the marks leak into an unbounded look-ahead.
_DECOY = ('function p3(){return(0,r.useFacetMap)((e=>e.thirdPartyServers),'
          '[],[(0,r.useSharedFacet)(sC)])}')


def _game_dir(root, bundle, name="index-0de4683795677b1eaae4.js"):
    hbui = Path(root) / "data" / "gui" / "dist" / "hbui"
    hbui.mkdir(parents=True)
    (hbui / name).write_text(bundle)
    return Path(root)


class HbuiPatchTests(unittest.TestCase):
    def _run(self, bundle):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        gd = _game_dir(tmp.name, bundle)
        with mock.patch.object(fixups, "ok"), mock.patch.object(fixups, "warn"):
            applied = fixups._patch_hbui_signin_gate(gd)
        js = next(gd.glob("data/gui/dist/hbui/index-*.js"))
        return applied, gd, js, js.read_text()

    def test_patches_the_bundle_shape_that_broke_them(self):
        applied, _gd, js, out = self._run(_GATE_NEW + _LINK_NEW)
        self.assertTrue(applied)
        self.assertIn('function T3(){return(0,r.useFacetMap)(((e,t)=>{return"";', out)
        self.assertIn('[c,a,e]);return null;return n.createElement(nD,', out)
        self.assertTrue(Path(str(js) + ".bol-orig").exists())

    def test_still_patches_the_shape_the_needles_were_written_for(self):
        applied, _gd, _js, out = self._run(_GATE_OLD + _LINK_OLD)
        self.assertTrue(applied)
        self.assertIn('function wB(){return(0,l.useFacetMap)(((e,t)=>{return"";', out)
        self.assertIn('[a,e]);return null;return r.createElement(sx,', out)

    def test_patches_the_directly_called_hooks_of_1_26_60(self):
        applied, gd, _js, out = self._run(_GATE_DIRECT + _LINK_DIRECT)
        self.assertTrue(applied)
        self.assertIn('function mle(){return k((e,t)=>{return"";', out)
        self.assertIn('[r,a,e]);return null;return t.createElement(SX,', out)
        with mock.patch.object(fixups, "ok"), mock.patch.object(fixups, "warn"):
            self.assertTrue(fixups._patch_hbui_signin_gate(gd))
        self.assertEqual(
            fixups.hbui_signin_gate_status(str(gd))[0],
            "OK (gate + link patched)")

    def test_the_hook_still_returns_a_facet(self):
        # #337: the Realms pages pass this hook's result to another facet
        # map. A bare string there threw, and the title screen's Realms
        # button answered "An error has occurred".
        _applied, _gd, _js, out = self._run(_GATE_DIRECT + _LINK_DIRECT)
        self.assertNotIn('(){return"";', out)
        self.assertIn('function mle(){return k(', out)

    def test_a_bundle_patched_by_2_3_0_is_brought_to_the_new_form(self):
        old = (_GATE_DIRECT + _LINK_DIRECT).replace(
            "function mle(){return k(", 'function mle(){return"";return k(')
        self.assertNotEqual(old, _GATE_DIRECT + _LINK_DIRECT)
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        gd = _game_dir(tmp.name, old)
        self.assertEqual(fixups.hbui_signin_gate_status(str(gd))[0],
                         "not applied yet")
        with mock.patch.object(fixups, "ok"), mock.patch.object(fixups, "warn"):
            self.assertTrue(fixups._patch_hbui_signin_gate(gd))
        out = next(gd.glob("data/gui/dist/hbui/index-*.js")).read_text()
        self.assertNotIn('(){return"";', out)
        self.assertIn('function mle(){return k((e,t)=>{return"";', out)
        self.assertEqual(fixups.hbui_signin_gate_status(str(gd))[0],
                         "OK (gate + link patched)")

    def test_is_idempotent(self):
        _applied, gd, js, once = self._run(_GATE_NEW + _LINK_NEW)
        with mock.patch.object(fixups, "ok"), mock.patch.object(fixups, "warn"):
            self.assertTrue(fixups._patch_hbui_signin_gate(gd))
        self.assertEqual(js.read_text(), once)
        self.assertEqual(once.count('=>{return"";'), 1)
        self.assertEqual(once.count("return null;return "), 1)

    def test_leaves_a_neighbouring_facet_hook_alone(self):
        _applied, _gd, _js, out = self._run(_DECOY + _GATE_NEW + _LINK_NEW)
        self.assertIn('function p3(){return(0,r.useFacetMap)', out)
        self.assertIn('function T3(){return(0,r.useFacetMap)(((e,t)=>{return"";', out)
        self.assertEqual(out.count('=>{return"";'), 1)

    def test_a_rebundled_ui_is_reported_not_skipped(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        gd = _game_dir(tmp.name, 'function q1(){return 42}')
        with mock.patch.object(fixups, "ok") as said_ok, \
                mock.patch.object(fixups, "warn") as warned:
            self.assertFalse(fixups._patch_hbui_signin_gate(gd))
        said_ok.assert_not_called()
        warned.assert_called_once()
        message = warned.call_args[0][0]
        self.assertIn("Microsoft-account gate", message)
        self.assertIn("Sign-in link", message)

    def test_a_missing_bundle_is_reported(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        (Path(tmp.name) / "data").mkdir()
        with mock.patch.object(fixups, "warn") as warned:
            self.assertFalse(fixups._patch_hbui_signin_gate(Path(tmp.name)))
        warned.assert_called_once()

    def test_one_dead_anchor_still_writes_the_other_and_warns(self):
        applied, _gd, _js, out = self._run(_GATE_NEW)
        self.assertFalse(applied)
        self.assertIn('(((e,t)=>{return"";', out)


class HbuiStatusTests(unittest.TestCase):
    def _status(self, bundle):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        gd = _game_dir(tmp.name, bundle)
        return gd, fixups.hbui_signin_gate_status(str(gd))

    def test_reports_an_unpatched_build_as_pending(self):
        _gd, (summary, problem) = self._status(_GATE_NEW + _LINK_NEW)
        self.assertEqual(summary, "not applied yet")
        self.assertIn("Install / Update", problem)

    def test_reports_a_patched_build_as_healthy(self):
        gd, _ = self._status(_GATE_NEW + _LINK_NEW)
        with mock.patch.object(fixups, "ok"), mock.patch.object(fixups, "warn"):
            fixups._patch_hbui_signin_gate(gd)
        summary, problem = fixups.hbui_signin_gate_status(str(gd))
        self.assertIsNone(problem)
        self.assertIn("patched", summary)

    def test_reports_a_rebundled_ui_as_a_problem(self):
        _gd, (summary, problem) = self._status('function q1(){return 42}')
        self.assertIn("NOT PATCHED", summary)
        self.assertIn("rebundled", problem)

    def test_says_nothing_without_a_game(self):
        self.assertEqual(fixups.hbui_signin_gate_status(""),
                         ("no game installed", None))


def _damage(text, at=None):
    """``text`` as UTF-8 with the byte #517 found in a bundle put in it."""
    raw = text.encode("utf-8")
    at = len(raw) // 2 if at is None else at
    return raw[:at] + b"\xf5" + raw[at + 1:]


class HbuiDamagedBundleTests(unittest.TestCase):
    """A bundle that is not UTF-8 any more ended the whole setup with
    "'utf-8' codec can't decode byte 0xf5 in position 299538" (#517)."""

    def _patch(self, gd):
        with mock.patch.object(fixups, "ok") as said_ok, \
                mock.patch.object(fixups, "warn") as warned:
            applied = fixups._patch_hbui_signin_gate(gd)
        return applied, said_ok, [c.args[0] for c in warned.call_args_list]

    def _game(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        gd = _game_dir(tmp.name, _GATE_NEW + _LINK_NEW)
        return gd, next(gd.glob("data/gui/dist/hbui/index-*.js"))

    def test_a_damaged_bundle_is_put_back_from_its_kept_copy(self):
        gd, js = self._game()
        self.assertTrue(self._patch(gd)[0])
        patched = js.read_bytes()
        js.write_bytes(_damage(patched.decode("utf-8")))

        applied, said_ok, warned = self._patch(gd)

        self.assertTrue(applied)
        said_ok.assert_called_once()
        self.assertEqual(js.read_bytes(), patched)
        self.assertEqual(len(warned), 1)
        self.assertIn(f"{js.name}, one of this Minecraft build's menu files, "
                      "was damaged on disk", warned[0])
        self.assertIn("the copy kept beside it was put back", warned[0])
        self.assertEqual(fixups.hbui_signin_gate_status(str(gd)),
                         ("OK (gate + link patched)", None))

    def test_a_damaged_bundle_without_a_good_copy_is_left_as_it_is(self):
        gd, js = self._game()
        damaged = _damage(_GATE_NEW + _LINK_NEW, at=40)
        js.write_bytes(damaged)

        applied, said_ok, warned = self._patch(gd)

        self.assertFalse(applied)
        said_ok.assert_not_called()
        self.assertEqual(js.read_bytes(), damaged)
        self.assertFalse(Path(str(js) + ".bol-orig").exists())
        self.assertEqual(warned, [
            "Part of this Minecraft build is damaged on disk: its menu file "
            f"{js.name} (byte 40) is not text any more, and no copy of it "
            "that reads is kept, so it was left as it is. If the game's "
            "menus misbehave, remove this version in Installations, then "
            "press PLAY to download it again."])
        # A kept copy that is damaged too is no copy to put back.
        Path(str(js) + ".bol-orig").write_bytes(damaged)
        self.assertFalse(self._patch(gd)[0])
        self.assertEqual(js.read_bytes(), damaged)

    def test_the_play_screen_is_still_patched_beside_a_damaged_bundle(self):
        gd, js = self._game()
        other = js.with_name("index-ffffffffffffffffffff.js")
        other.write_bytes(_damage(_DECOY, at=3))

        applied, said_ok, warned = self._patch(gd)

        self.assertTrue(applied)
        said_ok.assert_called_once()
        self.assertIn('=>{return"";', js.read_text())
        self.assertEqual(len(warned), 1)
        self.assertIn(f"{other.name} (byte 3) is not text", warned[0])

    def test_doctor_says_damaged_instead_of_failing(self):
        gd, js = self._game()
        js.write_bytes(_damage(_GATE_NEW + _LINK_NEW, at=7))
        summary, problem = fixups.hbui_signin_gate_status(str(gd))
        self.assertEqual(summary, f"DAMAGED ({js.name})")
        self.assertIn(f"{js.name} (byte 7) is not text", problem)

    def test_doctor_reads_a_damaged_bundle_by_the_copy_play_puts_back(self):
        gd, js = self._game()
        self.assertTrue(self._patch(gd)[0])
        js.write_bytes(_damage(js.read_text()))
        self.assertEqual(fixups.hbui_signin_gate_status(str(gd))[0],
                         "not applied yet")


if __name__ == "__main__":
    unittest.main()
