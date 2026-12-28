"""BedrockOnLinux's server list in the game's Servers page (bol/serverbrowser.py).

The bundle tests run on a synthetic stand-in for the game's Servers tabs, in
the two bundler shapes shipped so far (bare hooks from 1.26.60 on,
``(0,r.useFacetMap)`` before) and as the 1.26.70 previews write the second
tab, with the same anchors the real bundles carry: the patch must find every
name, make every edit once, and leave a bundle it cannot fully understand
exactly as it was. Where Node is installed, the patched text is parsed and
the page's logic run for real.
"""
# SPDX-License-Identifier: MIT

import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from bol import branding
from bol import serverbrowser as sb

try:
    from PySide6.QtGui import QGuiApplication, QImage
except ImportError:
    QGuiApplication = QImage = None

NODE = shutil.which("node")

_VANILLA_TAB = (
    'const Ue=1,U=()=>T(({list:e},t)=>t?e[e.length-1].hash:l,[],'
    '[(0,t.useContext)(x),W()]);'
    'const Ki=(0,t.createContext)({translationPrefix:"hbui",'
    'translate:e=>e,locale:"en-US"});'
    'const vM=oi("vanilla.externalServerWorldList"),'
    'bD=oi("vanilla.thirdPartyWorldList"),VM=oi("vanilla.networkWorldDetails"),'
    'QM=oi("vanilla.networkWorldJoiner"),JM=oi("vanilla.notificationOptions");'
    'function Ale({label:e,value:n,image:a,subtitle:r}){const c=Q(null!=r?r:""),'
    's=Q(null!=a?a:"");return t.createElement(XJ.ListItem,{value:n},c,s)}'
    'function Mle({item:e,onSelectServer:n}){const a=Fo(VM),'
    'o=k(e=>e.label,[],[e]),i=k(e=>e.value,[],[e]),'
    'c=k(e=>null!=e.message?e.message:"",[],[e]),'
    's=k(e=>null!=e.image?e.image:"",[],[e]),'
    'd=k((e,t)=>e===t.networkDetails.id,[],[i,a]),'
    'g=()=>{n(e.value,e.type,e.label)};'
    'return t.createElement(Ale,{label:o,value:i,image:s,subtitle:c,'
    'selected:d,onSelect:g})}'
    'function Fle({loading:e,routePrefix:n="/play",showFeaturedServers:a=!0,'
    'showCreatorServers:r=!0}){const{t:l}=zu("PlayScreen.serverTab"),'
    '{t:o}=zu("PlayScreen.serverTab.narration"),i=Fo(bD),c=Fo(vM),'
    's=l(".addServer"),d=_(),g=()=>{d.push(`${n}/servers/add`)},'
    'E=(e,t)=>{d.replace(`${n}/servers/${e}`)},'
    'b=({item:e})=>t.createElement(Mle,{item:e,onSelectServer:E}),'
    'y=k(e=>Array.from(e.featuredExperiences).map(e=>({message:e.msgOfTheDay,'
    'image:e.image,label:e.name,type:kD.ThirdParty,value:e.id})),[],[i]),'
    'C=k(e=>l(".featuredServer",[e.featuredExperiences.length.toString()]),'
    '[l],[i]),P=k(e=>e.featuredExperiences.length>0&&a,[a],[i]),'
    'I=k(e=>e.externalServerWorlds.map(e=>({label:e.name,value:e.id,'
    'type:kD.External,message:e.msgOfTheDay})),[],[c]),'
    'R=k(e=>e.externalServerWorlds.length>0,[],[c]);'
    'return t.createElement(Pl,{role:m},t.createElement(of,{text:o(".context")},'
    't.createElement(XJ,{spacingAroundSideMenu:B,loading:e},'
    't.createElement(re,{when:D},t.createElement(XJ.Item,null,'
    't.createElement(Cg,{onClick:g,Icon:HL.Plus,inputLegend:s},s))),'
    't.createElement(XJ.ItemList,{items:y,renderItem:b}),'
    't.createElement(XJ.ItemList,{items:I,renderItem:b}),'
    't.createElement(Ud,{size:4}))))}'
    'const Dde=()=>{const[x,R]=nt(""),W=e=>R(e);'
    'return t.createElement(wz,{label:P(".serverNameLabel"),value:x,'
    'onChange:W})};'
    'function Poe(){const r=Fo(VM),i=k(e=>e.networkDetails.imagePath,[],[r]),'
    'c=k(e=>e.networkDetails.description,[],[r]);'
    'return t.createElement("div",null,t.createElement(Bm,{aspectRatio:'
    'Bm.AspectRatio["10:3"],src:i}),t.createElement(Zf,{focusable:!0,'
    'role:"neutral80",narrationText:c},t.createElement(ng,null,'
    'a(".ServerDescription.title")),t.createElement(Ud,{size:2}),'
    't.createElement(ag,null,c)))}'
    'function Gle(){const n=Fo(VM),a=k(e=>e.networkDetails.newsTitle,[],[n]),'
    'r=k(e=>e.networkDetails.newsDescription,[],[n]);return[a,r]}'
    'function woe(){const a=Fo(VM),'
    'r=k(e=>e.networkDetails.activities.length>0,[],[a]);return r}'
    'function koe(){const a=k(e=>e.networkDetails.activities,[],[Fo(VM)]);'
    'return a}'
    'function xoe({loading:e,scrollViewRef:n,routePrefix:a="/play"}){'
    'const l=Fo(VM),o=k(e=>e.networkDetails.type===kD.External,[],[l]);'
    'return t.createElement(qp,{loading:e,innerRef:n,floating:!1},o)}'
    'function Ooe({routePrefix:e="/play",showFeaturedServers:n=!0,'
    'showCreatorServers:a=!0}){const r=Fo(VM),o=Fo(vM),i=Fo(bD),c=(0,t.useRef)(null),'
    'd=k(e=>e.fetchThirdPartyWorldsTaskState===lU.DONE,[],[i]),g=j(),'
    'E=k(e=>null==e?void 0:e.id,[],[g]),'
    'b=k(e=>(null==e?void 0:e.type)===jU(kD.External)?kD.External:'
    'kD.ThirdParty,[],[g]),h=J(e=>(t,n)=>{e.loadNetworkWorldDetails(t,n)},'
    '[],[r]);return t.createElement(Lm,{containerRef:c,delegateFocusByAlias:'
    'Ole.SERVER_SIDE_MENU,delegateFocusFromMemory:!0},t.createElement(AR.Row,'
    '{noWrap:!0},t.createElement(Fle,{loading:d,routePrefix:e,'
    'showFeaturedServers:n,showCreatorServers:a}),t.createElement(xoe,'
    '{loading:d,scrollViewRef:c,routePrefix:e})))}'
    'function JX({onClick:e}){return t.createElement(lf,{'
    'options:{button:ye.Y,inputLegend:C(".viewXboxProfile")},onClick:e})}'
    'function Noe(){const a=ele();return t.createElement(Po,{data:a},'
    'a=>{switch(a){case"banned":return null}})}'
)


# The game's second Servers tab (1.26.63 on): the flag that picks it, its
# layout, block and picture hooks, a card's and a banner's handlers, the page
# itself and a server's page; and the world form's drop-down.
_V2 = (
    'const Ede=()=>{const e=z0("mc-servers-tab-v2");return t.createElement('
    'Po,{data:e},e=>e?t.createElement(wie,null):t.createElement(Noe,null))};'
    'function Fee(e){const t=(e=>lr("vanilla.menus.layoutQuery",e))(e);'
    'return{fabIds:t,isLoading:t,hasError:t}}'
    'const Mee=e=>lr("vanilla.menus.fabQuery",e);'
    'const Dee=e=>{const t=p(e),n=(e=>lr("vanilla.menus.imageQuery",e))'
    '(t===l?"":t);return k(e=>e.fetchStatus===Nee.Succeeded?e.localPath:"",'
    '[],[n])};'
    'function _oe(e){const t=_(),n=pB();return J(e=>()=>{const a=function(e)'
    '{var t;const n=null===(t=e.linksTo)||void 0===t?void 0:t.id;'
    'if(""!==n)return`/play/servers/experience/${e.experienceId}/${n}`}(e);'
    'null!=a&&(n({button:"SelectExperience"}),t.push(a))},[n,t],[e])}'
    'const Voe={"feature-play":function({fab:e}){const a=_(),r=pB(),'
    'l=k(e=>e.experience,[],[e]),o=J(e=>()=>{r({button:"SelectExperience",'
    'screen:"ServerTab",details:{ExperienceId:e.experienceId,'
    'ExperienceName:e.title.value}}),a.push(`/join-experience/'
    '${e.experienceId}`)},[r,a],[l]);return t.createElement(Goe,{fab:e,'
    'onAction:o})}};'
    'function Goe({fab:e}){return t.createElement(Qd,{type:"header3",'
    'variant:"stronger"},e)}'
    'function Cie(){const e=Jc(),n=Do(oK("mc-servers-tab-layout-id"),yie),'
    '{fabIds:a,isLoading:r,hasError:l}=Fee(n||yie),o=k((e,t,n)=>e||!t&&'
    '0===n.length,[],[l,r,a]);return t.createElement(qp,{floating:!0,'
    'loading:r},t.createElement(Ud,{size:7}),t.createElement(Po,{data:o},'
    'e=>e?null:t.createElement(Wee,{fabIds:a,registry:Sie})))}'
    'function Ude({experienceId:e}){const a=e,l=Wde(e);return '
    't.createElement(Gde,{layoutId:e,experienceIdFacet:a,onPlay:l})}'
    'function $de({fabId:e,experienceIdFacet:n}){const{t:r}=zu("PlayScreen.'
    'serverTab"),l=k(e=>{var t;return null==e||null===(t=e.fab)||void 0===t'
    '?void 0:t.experiencePdp},[],[Mee(e)]),i=k(e=>e.description.value,[],'
    '[l]),f=k((e,t)=>e.playerCounts.find(e=>e.experienceId===t),[],'
    '[lr("vanilla.menus.playerCountsQuery"),n]);return t.createElement(Zf,'
    '{focusable:!0,role:"neutral80"},t.createElement(ng,null,'
    'r(".ServerDescription.title")),t.createElement(Ud,{size:2}),'
    't.createElement(ag,null,i))}'
    'function Eie(o,i){return o.featuredExperiences.length||i?"content":'
    '"no-service-content"}'
    'function Mbe(e){return t.createElement($be,{label:e(".generatorTypeLabel"),'
    'options:[]})}'
)
_DIRECT = _VANILLA_TAB + _V2

# The 1.26.70 previews: the layout id read beforehand, the image query a
# function of its own, the card's route too, and a server's page that shows
# its description in a banner.
_PREVIEW = (_DIRECT
            .replace('yie),{fabIds:a,isLoading:r,hasError:l}=Fee(n||yie)',
                     'yie)||yie,{fabIds:a,isLoading:r,hasError:l}=Fee(n)')
            .replace('const Dee=e=>{const t=p(e),n=(e=>lr("vanilla.menus.'
                     'imageQuery",e))(t===l?"":t);return k(e=>e.fetchStatus'
                     '===Nee.Succeeded?e.localPath:"",[],[n])};',
                     'const n3=e=>lr("vanilla.menus.imageQuery",e),Dee=e=>{'
                     'const t=p(e);return k(e=>e.fetchStatus===Nee.Succeeded'
                     '?e.localPath:"",[],[n3(t===l?"":t)])};')
            .replace('const a=function(e){var t;const n=null===(t=e.linksTo)'
                     '||void 0===t?void 0:t.id;if(""!==n)return`/play/servers'
                     '/experience/${e.experienceId}/${n}`}(e);',
                     'const a=h9(e);')
            .replace('t.createElement(Zf,{focusable:!0,role:"neutral80"},'
                     't.createElement(ng,null,r(".ServerDescription.title")),'
                     't.createElement(Ud,{size:2}),t.createElement(ag,null,i))',
                     't.createElement(F9,{description:i})'))


def _wrapped(text):
    """The same tab as the 1.26.52 bundler wrote it."""
    for bare, wrapped in (("k(", "(0,r.useFacetMap)("),
                          ("Fo(", "(0,r.useSharedFacet)("),
                          ("J(", "(0,r.useFacetCallback)("),
                          ("nt(", "(0,r.useFacetState)("),
                          ("Q(", "(0,r.useFacetWrap)("),
                          ("oi(", "(0,r.sharedFacet)("),
                          ("t.createElement(", "n.createElement("),
                          ("(0,t.useRef)", "(0,n.useRef)"),
                          ("(Po,", "(r.Unwrap,")):
        if not bare[0].isalnum():
            text = text.replace(bare, wrapped)
            continue
        text = re.sub(r"(?<![\w$.])" + re.escape(bare),
                      lambda _m, w=wrapped: w, text)
    return text


def _entries():
    common = ["Survival", "PvP", "Economy"]
    out = []
    for i in range(30):
        out.append({"id": f"srv-{i}", "name": f"Server {i}",
                    "ip": f"play{i}.example.org", "port": 19132,
                    "lang": "fr" if i % 3 == 0 else "en",
                    "description": f"Number {i}", "tags": common + (
                        ["Skyblock"] if i % 2 else ["Factions"])})
    out.append({"id": "linesia", "name": "Linesia", "ip": "play.linesia.net",
                "port": 19132, "lang": "fr", "description": "x" * 5000,
                "tags": common + ["Factions"], "country": "France",
                "website": "https://linesia.net", "discord": "javascript:x"})
    out.append({"name": "", "ip": "nameless.example.org"})
    out.append("not a server")
    return out


class Payload(unittest.TestCase):
    def setUp(self):
        self.entries = sb._valid_entries(_entries())

    def test_tags_every_server_carries_are_not_categories(self):
        p = sb.build_payload(self.entries)
        cats = dict(p["cats"])
        self.assertEqual(set(cats), {"Skyblock", "Factions"})
        for s in p["servers"]:
            self.assertNotIn("Survival", s["t"])

    def test_invalid_entries_are_dropped_and_ids_are_prefixed(self):
        p = sb.build_payload(self.entries)
        self.assertEqual(len(p["servers"]), 31)
        self.assertTrue(all(s["i"].startswith("bol-") for s in p["servers"]))

    def test_partner_flag_links_and_description_length(self):
        p = sb.build_payload(self.entries, partner_hosts=["play.linesia.net"])
        lin = next(s for s in p["servers"] if s["n"] == "Linesia")
        self.assertEqual(lin["pt"], 1)
        self.assertEqual(lin["w"], "https://linesia.net")
        self.assertNotIn("dc", lin)  # not a web address
        self.assertLessEqual(len(lin["d"]), sb._DESCRIPTION_CHARS + 1)

    def test_language_names_and_strings_follow_the_game(self):
        p = sb.build_payload(self.entries, ui=sb.ui_language("fr_FR"))
        self.assertEqual(p["strings"]["play"], "Jouer")
        self.assertIn(["fr", 11, "Français", "français"], p["langs"])
        p = sb.build_payload(self.entries, ui=sb.ui_language("es_MX"))
        self.assertEqual(p["strings"]["play"], "Jugar")
        self.assertIn(["fr", 11, "Francés", "francés"], p["langs"])
        p = sb.build_payload(self.entries, ui=sb.ui_language("de_DE"))
        self.assertIn(["fr", 11, "Französisch", "Französisch"], p["langs"])
        # A language without a translation reads English.
        p = sb.build_payload(self.entries, ui=sb.ui_language("ar_SA"))
        self.assertEqual(p["strings"]["play"], "Play")
        self.assertIn(["fr", 11, "French", "French"], p["langs"])

    def test_every_language_says_everything_english_says(self):
        for code, table in sb.STRINGS.items():
            self.assertEqual(set(table), set(sb.STRINGS["en"]), code)
            for key, text in table.items():
                # The same placeholders as the English text.
                self.assertEqual(sorted(re.findall(r"\{\d\}", text)),
                                 sorted(re.findall(r"\{\d\}",
                                                   sb.STRINGS["en"][key])),
                                 (code, key))
        for code in sb.STRINGS:
            if code != "en":
                self.assertIn(code, sb.LANGUAGE_NAMES, code)

    def test_runtime_is_one_line(self):
        p = sb.build_payload(self.entries)
        p["servers"][0]["d"] = "a\nb c"
        line = sb.runtime_line(p)
        self.assertNotIn("\n", line)
        self.assertNotIn(" ", line)
        self.assertTrue(line.startswith("var __bolServerBrowser={"))

    def test_off_still_defines_the_global(self):
        p = sb.build_payload([], on=False)
        self.assertFalse(p["on"])
        self.assertEqual(p["servers"], [])


class ListCache(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        self.calls = 0

    def _getter(self, blob=None, fail=False):
        def get(url, limit, timeout):
            self.calls += 1
            self.assertEqual(url, sb.LIST_URL)
            if fail:
                raise OSError("offline")
            return blob
        return get

    def test_first_download_is_cached(self):
        blob = json.dumps(_entries()).encode()
        got = sb.fetch_list(self.dir, getter=self._getter(blob))
        self.assertEqual(len(got), 31)
        self.assertTrue((self.dir / "servers.json").is_file())

    def test_a_fresh_cache_does_not_connect(self):
        (self.dir / "servers.json").write_text(json.dumps(_entries()))
        got = sb.fetch_list(self.dir, getter=self._getter(fail=True))
        self.assertEqual((len(got), self.calls), (31, 0))

    def test_a_stale_cache_survives_a_failed_refresh(self):
        path = self.dir / "servers.json"
        path.write_text(json.dumps(_entries()))
        old = time.time() - 2 * sb._LIST_TTL
        os.utime(path, (old, old))
        got = sb.fetch_list(self.dir, getter=self._getter(fail=True))
        self.assertEqual((len(got), self.calls), (31, 1))
        # ... and is not retried at every launch.
        sb.fetch_list(self.dir, getter=self._getter(fail=True))
        self.assertEqual(self.calls, 1)

    def test_an_offline_computer_is_told_so_in_plain_words(self):
        """Offline with no list ever downloaded, every PLAY logged "The
        community server list could not be downloaded: <urlopen error
        [Errno -3] Temporary failure in name resolution>"."""
        def offline(url, limit, timeout):
            raise urllib.error.URLError(socket.gaierror(
                -3, "Temporary failure in name resolution"))

        with mock.patch.object(sb, "warn") as warned:
            self.assertEqual(sb.fetch_list(self.dir, getter=offline), [])
        warned.assert_called_once_with(
            "The community server list could not be downloaded: "
            "raw.githubusercontent.com could not be found, so this computer "
            "looks offline.")

    def test_nothing_at_all_is_an_empty_list(self):
        self.assertEqual(sb.fetch_list(self.dir, getter=self._getter(
            fail=True)), [])
        self.assertEqual(sb.fetch_list(self.dir, getter=self._getter(
            b"[]")), [])


class Images(unittest.TestCase):
    PNG = (b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR"
           + (468).to_bytes(4, "big") + (60).to_bytes(4, "big") + b"\0" * 20)
    GIF = b"GIF89a" + (400).to_bytes(2, "little") + (100).to_bytes(
        2, "little") + b"\0" * 20

    def test_dimensions(self):
        self.assertEqual(sb._image_dims(self.PNG), (468, 60))
        self.assertEqual(sb._image_dims(self.GIF), (400, 100))
        self.assertIsNone(sb._image_dims(b"<html>"))

    def test_only_https_from_known_hosts(self):
        self.assertTrue(sb._image_allowed(
            "https://minecraftpocket-servers.com/server/1/banner.gif"))
        self.assertFalse(sb._image_allowed(
            "http://minecraftpocket-servers.com/server/1/banner.gif"))
        self.assertFalse(sb._image_allowed("https://evil.example/b.png"))

    def test_download_then_install(self):
        cache = Path(tempfile.mkdtemp())
        hbui = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, cache)
        self.addCleanup(shutil.rmtree, hbui)
        (hbui / "assets").mkdir()
        entries = [{"id": "a", "name": "A", "ip": "a.example.org",
                    "image": "https://minecraftpocket-servers.com/a.png"},
                   {"id": "b", "name": "B", "ip": "b.example.org",
                    "image": "https://minecraftpocket-servers.com/b.gif"},
                   {"id": "c", "name": "C", "ip": "c.example.org",
                    "image": "https://minecraftpocket-servers.com/c.png",
                    "logo": "https://raw.githubusercontent.com/l/c-logo.gif",
                    "cover": "https://raw.githubusercontent.com/l/c-cover.png"},
                   {"id": "d", "name": "D", "ip": "d.example.org",
                    "logo": "https://evil.example/d.png"}]
        blobs = {"a.png": self.PNG, "b.gif": self.GIF, "c.png": b"<html>",
                 "c-logo.gif": self.GIF, "c-cover.png": self.PNG}
        asked = []

        def get(url, limit, timeout):
            asked.append(url)
            return blobs[url.rsplit("/", 1)[1]]
        self.assertEqual(sb.download_images(entries, cache, getter=get), 4)
        self.assertFalse([u for u in asked if "evil" in u])
        images = sb.install_images(hbui, entries, cache)
        self.assertEqual(images["a"], {"img": ("assets/bol-srv-a.png", 12.82)})
        self.assertEqual(images["b"], {"img": ("assets/bol-srv-b.gif", 25.0)})
        self.assertEqual(images["c"], {
            "lg": ("assets/bol-srv-lg-c.gif", 25.0),
            "cv": ("assets/bol-srv-cv-c.png", 12.82)})
        self.assertNotIn("d", images)
        self.assertTrue((hbui / "assets" / "bol-srv-a.png").is_file())
        payload = sb.build_payload(entries, images=images)
        c = [x for x in payload["servers"] if x["n"] == "C"][0]
        self.assertEqual((c["lg"], c["lh"], c["cv"], c["ch"]),
                         ("assets/bol-srv-lg-c.gif", 25.0,
                          "assets/bol-srv-cv-c.png", 12.82))
        self.assertNotIn("img", c)

    def test_a_gallery_is_cached_installed_and_listed_in_order(self):
        cache = Path(tempfile.mkdtemp())
        hbui = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, cache)
        self.addCleanup(shutil.rmtree, hbui)
        (hbui / "assets").mkdir()
        raw = "https://raw.githubusercontent.com/l/"
        entries = [{"id": "g", "name": "G", "ip": "g.example.org",
                    "logo": raw + "g-logo.gif",
                    "gallery": [raw + "g-0.png", "https://evil.example/x.png",
                                raw + "g-1.gif", 7, raw + "g-2.png",
                                raw + "g-3.png", raw + "g-4.png"]}]
        asked = []

        def get(url, limit, timeout):
            asked.append(url.rsplit("/", 1)[1])
            return self.GIF if url.endswith(".gif") else self.PNG
        self.assertEqual(sb.download_images(entries, cache, getter=get), 5)
        # The logo before any gallery picture; four pictures at most.
        self.assertEqual(asked, ["g-logo.gif", "g-0.png", "g-1.gif",
                                 "g-2.png", "g-3.png"])
        self.assertEqual(sb.download_images(entries, cache, getter=get), 0)
        images = sb.install_images(hbui, entries, cache)
        self.assertEqual(images["g"]["g1"], ("assets/bol-srv-gl-g-1.gif",
                                             25.0))
        self.assertTrue((hbui / "assets" / "bol-srv-gl-g-3.png").is_file())
        g = sb.build_payload(entries, images=images)["servers"][0]
        self.assertEqual(g["gl"], [["assets/bol-srv-gl-g-0.png", 12.82],
                                   ["assets/bol-srv-gl-g-1.gif", 25.0],
                                   ["assets/bol-srv-gl-g-2.png", 12.82],
                                   ["assets/bol-srv-gl-g-3.png", 12.82]])
        self.assertEqual(g["lg"], "assets/bol-srv-lg-g.gif")


class BundlePatch(unittest.TestCase):
    def _patched(self, bundle):
        out, status = sb.patch_body(bundle)
        self.assertEqual(status, "applied")
        return out

    def test_direct_shape_names(self):
        names = sb._discover(_DIRECT)
        expect = {"R": "t", "UFM": "k", "UFC": "J", "JU": "jU", "KD": "kD",
                  "EXT": "vM", "TP": "bD", "DET": "VM", "JOINER": "QM",
                  "NOTIF": "JM", "USF": "Fo", "UNWRAP": "Po", "BUTTON": "Cg",
                  "ROUTER": "_", "TEXTFIELD": "wz", "UFS": "nt",
                  "DROPDOWN": "$be", "TEXT": "Qd", "SPACER": "Ud",
                  "SIZE": "Jc", "LOCALE": "Ki", "SHOWN": "W",
                  "LAYOUT": "Fee", "BLOCK": "Mee"}
        self.assertEqual({k: names[k] for k in expect}, expect)

    def test_wrapped_shape_names(self):
        names = sb._discover(_wrapped(_DIRECT))
        self.assertEqual(names["UFM"], "(0,r.useFacetMap)")
        self.assertEqual(names["USF"], "(0,r.useSharedFacet)")
        self.assertEqual(names["UNWRAP"], "r.Unwrap")
        self.assertEqual(names["R"], "n")

    def test_the_second_tab_draws_our_layout_while_the_global_says_so(self):
        out = self._patched(_DIRECT)
        for edit in (
                'e=>(bol_full()||e)?t.createElement(wie,null)',
                'Fee(bol_on()?bol_hubOf(n||yie):n||yie)',
                'registry:bol_on()?bol_registry(Sie):Sie})',
                'function Fee(e){if(bol_on()&&bol_is(e))return bol_layout(e);'
                'const t=(e=>lr("vanilla.menus.layoutQuery",e))(e);',
                'const Mee=e=>bol_on()&&bol_is(e)?bol_fab(e):'
                'lr("vanilla.menus.fabQuery",e);',
                'bol_still(e,lr("vanilla.menus.imageQuery",'
                'bol_img(e)!=null?"":e))',
                'J(e=>()=>{if(bol_tap(e))return;const a=function(e)',
                'J(e=>()=>{if(bol_tap(e,1))return;r({button:',
                'onPlay:bol_pdpPlay(e,l)})',
                'bol_counts(e.playerCounts,t).find(e=>e.experienceId===t)',
                '||i||bol_on()?"content":"no-service-content"',
                'bol_on()?t.createElement(bol_Paras,{text:i,as:ag})'
                ':t.createElement(ag,null,i)'):
            self.assertEqual(out.count(edit), 1, edit)
        # The old tab's own description pane is the game's.
        self.assertIn("t.createElement(ag,null,c)))}", out)

    def test_the_previews_second_tab(self):
        out = self._patched(_PREVIEW)
        self.assertIn('Fee(bol_on()?bol_hubOf(n):n)', out)
        self.assertIn('n3=e=>bol_still(e,lr("vanilla.menus.imageQuery",'
                      'bol_img(e)!=null?"":e))', out)
        self.assertIn("J(e=>()=>{if(bol_tap(e))return;const a=h9(e);", out)
        self.assertNotIn("bol_Paras,{", out)  # optional, and not there

    # A server's page in 1.26.71: the description cut after a line, under
    # the name; then the details, the news and the banner.
    _PDP = (
        'function rse({fabId:e,experienceIdFacet:n,onPlay:a}){const{t:r}=zu('
        '"PlayScreen.serverTab"),l=k(e=>e.fab.experiencePdp,[],[Mee(e)]);'
        'return t.createElement(rw,null,t.createElement(F9,{description:c}),'
        't.createElement(lse,{experiencePdpFacet:l,experienceIdFacet:n}),'
        't.createElement(Ud,{size:7}),t.createElement(ose,'
        '{experiencePdpFacet:l}),t.createElement(Ud,{size:4}))}'
        'function ose({experiencePdpFacet:e}){const{t:n}=zu('
        '"PlayScreen.serverTab"),a=n(".newsTitle");return t.createElement('
        'oe,{when:l},t.createElement("div",null,t.createElement(YO,{title:a}'
        '),t.createElement(Ud,{size:1}),t.createElement(Zd,{className:"c40b",'
        'classNameFocused:km,narrationText:c,inputLegend:!1},'
        't.createElement(Qd,{type:"header5B",variant:"dimmer"},o),'
        't.createElement(Qd,{type:"paragraphs",variant:"dimmer"},i),'
        't.createElement(Tm,{interactive:!1}))))}'
        'function tnt(x){return dr("vanilla.menus.imageBackgroundColorQuery",'
        'x)}')

    def test_a_page_that_cuts_descriptions_gets_a_section_for_them(self):
        names = sb._discover(_PREVIEW + self._PDP)
        expect = {"ABOUT": "true", "HEADING": "YO", "FOCUS": "Zd",
                  "FOCUSCLASS": '"c40b"', "FOCUSED": "km", "OUTLINE": "Tm",
                  "TRANSLATE": "zu"}
        self.assertEqual({k: names[k] for k in expect}, expect)
        out = self._patched(_PREVIEW + self._PDP)
        self.assertIn("t.createElement(Ud,{size:7}),bol_about&&"
                      "t.createElement(bol_About,{pdp:l}),"
                      "t.createElement(ose,{experiencePdpFacet:l})", out)
        self.assertIn('("vanilla.menus.imageBackgroundColorQuery",'
                      'bol_tint(x))', out)
        self.assertIn("var bol_about = true && bol_on();", out)
        # The pages that show a description whole need none.
        self.assertIn("var bol_about = false && bol_on();",
                      self._patched(_DIRECT))

    def test_the_code_goes_next_to_the_tab_once(self):
        for bundle in (_DIRECT, _wrapped(_DIRECT)):
            out = self._patched(bundle)
            self.assertEqual(out.count("function bol_registry("), 1)
            # Pasted next to the tab, in its scope; no placeholder left.
            self.assertLess(out.index("function bol_registry("),
                            out.index("function Ooe("))
            self.assertNotRegex(out, r"__[A-Z]+__")
            self.assertNotIn("// ", out[out.index("var bol_ROW"):
                                        out.index("function Ooe(")])

    def test_already_and_missing(self):
        out = self._patched(_DIRECT)
        self.assertEqual(sb.patch_body(out), (out, "already"))
        self.assertEqual(sb.patch_body("function x(){}"),
                         ("function x(){}", "missing"))

    def test_an_earlier_page_is_not_patched_over(self):
        old = _DIRECT + "function bol_HubView(){}"
        self.assertTrue(sb.outdated(old))
        self.assertEqual(sb.patch_body(old), (old, "lost"))
        self.assertFalse(sb.outdated(_DIRECT))
        self.assertFalse(sb.outdated(self._patched(_DIRECT)))
        # An earlier launcher run since added its page next to this one.
        both = self._patched(_DIRECT) + "function bol_HubView(){}"
        self.assertTrue(sb.outdated(both))
        self.assertEqual(sb.patch_body(both), (both, "lost"))

    def test_a_half_matching_tab_is_not_touched(self):
        for broken in (_DIRECT.replace("Icon:HL.Plus", "Icon:HL.Add"),
                       _DIRECT.replace('"vanilla.thirdPartyWorldList"',
                                       '"vanilla.thirdPartyWorlds"'),
                       _DIRECT.replace(".serverNameLabel", ".nameLabel"),
                       _DIRECT.replace(".generatorTypeLabel", ".typeLabel"),
                       _DIRECT.replace('"mc-servers-tab-v2"', '"tab-v3"'),
                       _DIRECT.replace('"vanilla.menus.fabQuery"',
                                       '"vanilla.menus.blockQuery"'),
                       _DIRECT.replace("experienceIdFacet:a,onPlay:l",
                                       "experienceIdFacet:a,play:l")):
            self.assertEqual(sb.patch_body(broken), (broken, "lost"))

    @unittest.skipUnless(NODE, "node is not installed")
    def test_the_patched_bundle_parses(self):
        for bundle in (_DIRECT, _wrapped(_DIRECT), _PREVIEW):
            out = self._patched(bundle)
            r = subprocess.run([NODE, "--check", "-"], input=out,
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)


class Ping(unittest.TestCase):
    @staticmethod
    def _pong(text):
        body = text.encode()
        return (b"\x1c" + b"\0" * 16 + sb._RAKNET_MAGIC
                + len(body).to_bytes(2, "big") + body)

    def test_a_pong_gives_the_player_counts(self):
        self.assertEqual(sb.parse_pong(self._pong(
            "MCPE;My server;800;1.26.60;17;100;123;Sub;Survival;1;19132;")),
            {"o": 17, "m": 100})
        self.assertIsNone(sb.parse_pong(self._pong("MCPE;broken")))
        self.assertIsNone(sb.parse_pong(b"\x1c" + b"\0" * 40))
        self.assertIsNone(sb.parse_pong(self._pong(
            "MCPE;x;1;1;many;100")))

    def test_answers_are_matched_to_every_name_of_an_address(self):
        pong = self._pong("MCPE;m;800;1.26;3;20;1;s;Survival;")

        class Sock:
            def __init__(self):
                self.sent, self.inbox = [], []
            def setblocking(self, flag):
                pass
            def sendto(self, packet, address):
                self.sent.append(address)
                if address == ("10.0.0.1", 19132):
                    self.inbox.append((pong, address))
            def recvfrom(self, size):
                self._r.recv(1)
                return self.inbox.pop(0)
            def fileno(self):
                return self._r.fileno()
        sock = Sock()
        import socket as real
        a, b = real.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        sock._r = a
        b.send(b"x")  # select() then sees the fake socket readable once
        names = {"a.example.org": "10.0.0.1", "b.example.org": "10.0.0.1",
                 "down.example.org": "10.0.0.2", "gone.example.org": None}
        got = sb.ping_servers(
            [("A.example.org", 19132), ("b.example.org", 19132),
             ("down.example.org", 19132), ("gone.example.org", 19132)],
            timeout=0.5, resolve=names.get, sock=sock)
        self.assertEqual(got, {"a.example.org:19132": {"o": 3, "m": 20},
                               "b.example.org:19132": {"o": 3, "m": 20}})
        self.assertEqual(sorted(sock.sent), [("10.0.0.1", 19132),
                                             ("10.0.0.2", 19132)])

    def test_status_reaches_the_payload_and_its_cache_expires(self):
        cache = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, cache)
        sb.save_status({"play1.example.org:19132": {"o": 5, "m": 50}},
                       cache, now=1000)
        status = sb.cached_status(cache, now=1000 + 60)
        self.assertIsNone(sb.cached_status(cache, now=1000 + 2 * 86400))
        p = sb.build_payload(sb._valid_entries(_entries()), status=status)
        by = {s["n"]: s for s in p["servers"]}
        self.assertEqual((by["Server 1"]["on"], by["Server 1"]["mx"]),
                         (5, 50))
        self.assertEqual(by["Server 2"]["off"], 1)
        self.assertTrue(p["pinged"])
        p = sb.build_payload(sb._valid_entries(_entries()))
        self.assertFalse(any("off" in s for s in p["servers"]))
        self.assertFalse(p["pinged"])


class JoinStatus(unittest.TestCase):
    """The players of the servers that only speak NetherNet."""

    def test_the_answer_gives_the_player_counts(self):
        self.assertEqual(sb.parse_join(
            b'{"name":"My server","protocol":1000,"players":32,'
            b'"maxPlayers":1300,"gameType":"Survival"}'),
            {"o": 32, "m": 1300})
        self.assertEqual(sb.parse_join(b'{"players":3}'), {"o": 3, "m": 0})
        for odd in (b"", b"<html>", b"[]", b"7", b'{"players":"many"}',
                    b'{"players":-1}', b'{"players":null}'):
            with self.subTest(answer=odd):
                self.assertIsNone(sb.parse_join(odd))

    def _server(self, status, body):
        import http.server
        import threading
        asked = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                asked.append(self.path)
                self.send_response(status)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                pass
        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_address[1], asked

    def test_a_server_on_plain_http_is_asked_too(self):
        port, asked = self._server(200, b'{"players":5,"maxPlayers":20}')
        self.assertEqual(sb._ask_join("127.0.0.1", port, 5),
                         {"o": 5, "m": 20})
        self.assertEqual(asked, ["/v1/join"])

    def test_another_page_or_nobody_is_no_answer(self):
        port, _asked = self._server(404, b'{"players":5}')
        self.assertIsNone(sb._ask_join("127.0.0.1", port, 5))
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            free = s.getsockname()[1]
        self.assertIsNone(sb._ask_join("127.0.0.1", free, 5))

    def test_every_server_is_asked_once_and_a_bad_one_hurts_no_other(self):
        asked = []

        def ask(host, port):
            asked.append((host, port))
            if host == "odd.example.org":
                raise RuntimeError("odd")
            return {"o": 1, "m": 2} if host == "up.example.org" else None
        got = sb.join_status(
            [("UP.example.org", 19132), ("up.example.org", 19132),
             ("odd.example.org", 19132), ("down.example.org", 1)], ask=ask)
        self.assertEqual(got, {"up.example.org:19132": {"o": 1, "m": 2}})
        self.assertEqual(sorted(asked), [("down.example.org", 1),
                                         ("odd.example.org", 19132),
                                         ("up.example.org", 19132)])

    def test_a_slow_server_does_not_hold_the_others(self):
        import threading
        release = threading.Event()
        self.addCleanup(release.set)

        def ask(host, _port):
            if host == "slow.example.org":
                release.wait(20)
            return {"o": 1, "m": 2}
        began = time.monotonic()
        got = sb.join_status([("slow.example.org", 1), ("b.example.org", 1)],
                             budget=0.5, ask=ask)
        self.assertEqual(got, {"b.example.org:1": {"o": 1, "m": 2}})
        self.assertLess(time.monotonic() - began, 5)

    def test_only_the_servers_silent_to_the_ping_are_asked(self):
        cache = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, cache)
        asked, got = [], []

        def join(targets):
            asked.extend(targets)
            return {"b.example.org:1": {"o": 2, "m": 3}}
        with mock.patch.object(sb, "ping_servers", return_value={
                "a.example.org:1": {"o": 1, "m": 1}}), \
                mock.patch.object(sb, "join_status", side_effect=join):
            sb.refresh_status([("a.example.org", 1), ("b.example.org", 1)],
                              on_done=got.append, cache=cache).join()
        self.assertEqual(asked, [("b.example.org", 1)])
        self.assertEqual(got, [{"a.example.org:1": {"o": 1, "m": 1},
                                "b.example.org:1": {"o": 2, "m": 3}}])

    def test_the_partners_are_asked_first(self):
        got = sb.ping_targets([{"ip": "a.example.org"}],
                              {"mine.example.org:7": "Mine"},
                              first=[("play.linesia.net", 19132)])
        self.assertEqual(got, [("play.linesia.net", 19132),
                               ("a.example.org", 19132),
                               ("mine.example.org", 7)])


@unittest.skipIf(QImage is None, "needs PySide6")
class Cards(unittest.TestCase):
    """The wide pictures drawn for the servers that have none."""

    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def setUp(self):
        self.cache = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.cache)
        self.hbui = self.cache / "hbui"
        (self.hbui / "assets").mkdir(parents=True)

    def _picture(self, path, width, height, color):
        path.parent.mkdir(parents=True, exist_ok=True)
        image = QImage(width, height, QImage.Format_RGB32)
        image.fill(color)
        self.assertTrue(image.save(str(path)))

    def _entries(self):
        return [{"id": k, "name": k.upper(), "ip": k + ".example.org"}
                for k in ("logo", "cover", "name")]

    def test_the_whole_logo_is_on_a_wide_card(self):
        self._picture(self.cache / "logos" / "logo.png", 200, 200, 0xff0000)
        self._picture(self.cache / "covers" / "cover.png", 640, 360, 0xff00)
        self.assertEqual(sb.draw_cards(self._entries(), self.cache), 1)
        cards = sb.cached_images(self.cache, sb.CARD_DIR)
        # The one with a cover needs none; the one with no picture at all
        # waits for a game whose landscapes to write its name on.
        self.assertEqual([k.rsplit("-", 1)[0] for k in cards], ["logo"])
        card = QImage(str(next(iter(cards.values()))))
        self.assertEqual((card.width(), card.height()), (640, 360))

        def red(x, y):
            return card.pixelColor(x, y).red()
        # Bright from its top to its bottom, on its own colours darkened.
        self.assertGreater(min(red(320, 40), red(320, 320), red(190, 180),
                               red(450, 180)), 240)
        self.assertLess(max(red(20, 180), red(620, 180), red(320, 6)), 200)
        self.assertEqual(sb.draw_cards(self._entries(), self.cache), 0)

    def test_a_new_logo_makes_a_new_card(self):
        logo = self.cache / "logos" / "logo.png"
        self._picture(logo, 200, 200, 0xff0000)
        entries = self._entries()[:1]
        sb.draw_cards(entries, self.cache)
        old = set(sb.cached_images(self.cache, sb.CARD_DIR))
        logo.write_bytes(logo.read_bytes() + b"\0")
        self.assertEqual(sb.draw_cards(entries, self.cache), 1)
        new = set(sb.cached_images(self.cache, sb.CARD_DIR))
        self.assertEqual(len(new), 1)
        self.assertNotEqual(old, new)

    def test_a_card_never_comes_without_its_name(self):
        self._picture(self.hbui / "assets" / "screenshot_1.jpg", 320, 180,
                      0x204080)
        with mock.patch.object(sb.servercards, "_font_family",
                               return_value=""), \
                mock.patch("PySide6.QtGui.QFontDatabase.families",
                           return_value=[]):
            self.assertEqual(sb.draw_cards(self._entries(), self.cache,
                                           self.hbui), 0)

    def test_the_players_own_cards_outlive_a_round_without_them(self):
        self.cache.joinpath(sb.CARD_DIR).mkdir()
        own = sb.own_entries({"a.example.org:1": "Elsewhere"})
        stem = next(sb._cards_of(own, self.cache))[3]
        self._picture(self.cache / sb.CARD_DIR / (stem + ".jpg"), 64, 36, 7)
        sb.draw_cards(self._entries(), self.cache)
        self.assertIn(stem, sb.cached_images(self.cache, sb.CARD_DIR))
        # Renamed: the old name's goes.
        sb.draw_cards(sb.own_entries({"a.example.org:1": "Other"}),
                      self.cache)
        self.assertNotIn(stem, sb.cached_images(self.cache, sb.CARD_DIR))

    def test_the_page_gets_the_cards(self):
        self._picture(self.cache / "logos" / "logo.png", 200, 200, 0xff0000)
        entries = self._entries()
        sb.draw_cards(entries, self.cache)
        images = sb.install_images(self.hbui, entries, self.cache)
        name = images["logo"]["cd"][0]
        self.assertTrue((self.hbui / name).is_file())
        by = {s["n"]: s for s in sb.build_payload(
            entries, images=images)["servers"]}
        self.assertEqual(by["LOGO"]["cd"], name)
        self.assertNotIn("cd", by["NAME"])


class WarmUp(unittest.TestCase):
    def test_nothing_is_fetched_for_a_page_that_is_off(self):
        with mock.patch.object(sb, "fetch_list") as fetch:
            self.assertIsNone(sb.warm_up({"server_browser": False}))
        fetch.assert_not_called()

    def test_the_counts_come_before_the_pictures(self):
        cache = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, cache)
        done, thread = [], mock.Mock()
        entries = [{"id": "a", "name": "A", "ip": "a.example.org"}]
        with mock.patch.object(sb, "fetch_list", return_value=entries), \
                mock.patch.object(sb, "refresh_status", side_effect=(
                    lambda *a, **k: done.append("counts") or thread)), \
                mock.patch.object(sb, "prefetch_images", side_effect=(
                    lambda *a, **k: done.append("pictures") or thread)):
            sb.warm_up({}, cache).join()
            self.assertEqual(done, ["counts", "pictures"])
            # Counted earlier today: PLAY asks again by itself.
            sb.save_status({"a.example.org:19132": {"o": 1, "m": 2}}, cache)
            sb.warm_up({}, cache).join()
        self.assertEqual(done, ["counts", "pictures", "pictures"])


class StatusRounds(unittest.TestCase):
    def test_a_round_that_lost_most_answers_keeps_the_last_counts(self):
        cache = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, cache)
        last = {f"s{i}:19132": {"o": i, "m": 99} for i in range(10)}
        sb.save_status(last, cache)
        rounds = [{"s1:19132": {"o": 50, "m": 99}},
                  *({f"s{i}:19132": {"o": 7, "m": 99} for i in range(1, 7)}
                    for _ in range(2))]
        got = []
        with mock.patch.object(sb, "ping_servers",
                               side_effect=lambda t: rounds.pop(0)):
            for _ in range(3):
                sb.refresh_status([], on_done=got.append, cache=cache).join()
        self.assertEqual(len(got[0]), 10)  # 1 answer of 10: a lost round
        self.assertEqual(got[0]["s1:19132"]["o"], 50)
        self.assertEqual(got[0]["s4:19132"]["o"], 4)
        # 6 of 10: the others may only have lost their answer, once.
        self.assertEqual(len(got[1]), 10)
        self.assertEqual((got[1]["s4:19132"]["o"], got[1]["s8:19132"]["o"]),
                         (7, 8))
        self.assertEqual(len(got[2]), 6)  # silent twice: they are down
        self.assertEqual(sb.cached_status(cache), got[2])

    def test_the_silent_ones_are_pinged_a_second_time(self):
        cache = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, cache)
        pinged, got = [], []

        def ping(targets):
            pinged.append(list(targets))
            return ({"big.example.org:1": {"o": 9000, "m": 9999}}
                    if len(pinged) == 2 else
                    {"a.example.org:1": {"o": 1, "m": 2}})
        with mock.patch.object(sb, "ping_servers", side_effect=ping), \
                mock.patch.object(sb, "join_status", return_value={}):
            sb.refresh_status([("a.example.org", 1), ("big.example.org", 1)],
                              on_done=got.append, cache=cache).join()
        self.assertEqual(pinged[1], [("big.example.org", 1)])
        self.assertEqual(got[0]["big.example.org:1"]["o"], 9000)


class PlayerServers(unittest.TestCase):
    def test_every_account_list_is_read_by_address(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        one, two = root / "1", root / "2"
        one.mkdir()
        two.mkdir()
        (one / "external_servers.txt").write_text(
            "1:Linesia SkyFaction:play.linesia.net:19132:1791021913\n"
            "2:Odd: name:Play.Example.org:19133:1\nbroken line\n")
        (two / "external_servers.txt").write_text("")
        self.assertEqual(sb.player_servers([one, two, root / "none"]), {
            "play.linesia.net:19132": "Linesia SkyFaction",
            "play.example.org:19133": "Odd: name"})

    def test_the_language_falls_back_to_the_locale(self):
        self.assertEqual(sb.ui_language("", {"LANG": "fr_FR.UTF-8"}), "fr")
        self.assertEqual(sb.ui_language("", {"LC_ALL": "C",
                                             "LANG": "fr_CA.UTF-8"}), "fr")
        self.assertEqual(sb.ui_language("en_US", {"LANG": "fr_FR"}), "en")
        self.assertEqual(sb.ui_language("", {}), "en")

    def test_the_games_languages_pick_their_own_text(self):
        self.assertEqual(sb.ui_language("pt_BR"), "pt")
        self.assertEqual(sb.ui_language("zh_CN"), "zh")
        self.assertEqual(sb.ui_language("zh_TW"), "zh-TW")
        self.assertEqual(sb.ui_language("", {"LANG": "zh_HK.UTF-8"}), "zh-TW")
        self.assertEqual(sb.ui_language("ru_RU"), "ru")
        self.assertEqual(sb.ui_language("bg_BG"), "en")


class Branding(unittest.TestCase):
    """The browser rides on the partner patch's first line."""

    def _game(self, bundle):
        game = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, game)
        hbui = game / branding.HBUI_REL
        (hbui / "assets").mkdir(parents=True)
        js = hbui / "index-0123.js"
        js.write_text(bundle, encoding="utf-8")
        return game, js

    def test_switching_off_rewrites_the_first_line_only(self):
        game, js = self._game(_DIRECT)
        on = sb.build_payload(sb._valid_entries(_entries()))
        self.assertTrue(branding.feature_partner_servers(game, browser=on))
        first = js.read_text(encoding="utf-8")
        head, _, body = first.partition("\n")
        self.assertTrue(head.startswith("var __bolPartnerList="))
        self.assertIn('var __bolServerBrowser={"on":true', head)
        self.assertIn("function bol_registry(", body)
        self.assertTrue((js.parent / (js.name + ".bol-orig")).is_file())

        off = sb.build_payload([], on=False)
        self.assertTrue(branding.feature_partner_servers(game, browser=off))
        second = js.read_text(encoding="utf-8")
        head2, _, body2 = second.partition("\n")
        self.assertEqual(body2, body)
        self.assertIn('var __bolServerBrowser={"on":false', head2)
        self.assertEqual(head2.count("__bolServerBrowser="), 1)

    def test_switched_off_the_partner_goes_in_and_nobody_is_asked(self):
        game, js = self._game(_DIRECT)
        with mock.patch.object(sb, "fetch_list") as fetch, \
                mock.patch.object(sb, "prefetch_images") as pictures, \
                mock.patch.object(sb, "refresh_status") as ping:
            payload = branding.server_browser_payload(
                game, {"server_browser": False})
            branding.feature_partner_servers(game, browser=payload)
        for asked in (fetch, pictures, ping):
            asked.assert_not_called()
        self.assertEqual([p["n"] for p in payload["partners"]], ["Linesia"])
        self.assertIn('var __bolServerBrowser={"on":false',
                      js.read_text(encoding="utf-8").partition("\n")[0])

    def test_no_payload_keeps_the_partner_patch_alone(self):
        game, js = self._game(_DIRECT)
        self.assertTrue(branding.feature_partner_servers(game))
        self.assertNotIn("bol_registry", js.read_text(encoding="utf-8"))

    def test_the_ping_rewrites_the_global_alone(self):
        game, js = self._game(_DIRECT)
        entries = sb._valid_entries(_entries())
        branding.feature_partner_servers(game,
                                         browser=sb.build_payload(entries))
        before = js.read_text(encoding="utf-8").partition("\n")
        live = sb.build_payload(entries, status={
            "play1.example.org:19132": {"o": 9, "m": 10}})
        self.assertTrue(sb.rewrite_runtime(js, live))
        after = js.read_text(encoding="utf-8").partition("\n")
        self.assertEqual(after[2], before[2])
        self.assertTrue(after[0].startswith("var __bolPartnerList="))
        self.assertIn('"on":9', after[0])
        self.assertEqual(after[0].count("__bolServerBrowser="), 1)

    def test_an_earlier_page_is_patched_afresh_from_the_games_copy(self):
        game, js = self._game("var __bolPartnerList=[];\n" + _DIRECT
                              + "function bol_HubView(){}")
        js.with_name(js.name + ".bol-orig").write_text(_DIRECT,
                                                       encoding="utf-8")
        on = sb.build_payload(sb._valid_entries(_entries()))
        with mock.patch("bol.fixups.hbui_signin_patched",
                        side_effect=lambda text: text + "/*signin*/"):
            self.assertTrue(branding.feature_partner_servers(game,
                                                             browser=on))
        text = js.read_text(encoding="utf-8")
        self.assertNotIn("bol_HubView", text)
        self.assertIn("function bol_registry(", text)
        self.assertIn("/*signin*/", text)  # the sign-in patches, again
        self.assertIn("__bolPartnerOf", text)
        self.assertEqual(js.with_name(js.name + ".bol-orig").read_text(
            encoding="utf-8"), _DIRECT)

    def test_another_versions_page_is_brought_up_to_date(self):
        # A fix to the page's code reached nobody whose game was patched
        # before it: the page was there already.
        game, js = self._game(_DIRECT)
        on = sb.build_payload(sb._valid_entries(_entries()))
        self.assertTrue(branding.feature_partner_servers(game, browser=on))
        fresh = js.read_text(encoding="utf-8")
        self.assertFalse(sb.stale(fresh))
        old = re.sub(r'var bol_rev="\w+";\n', "", fresh).replace(
            "var bol_PAGE = 24;", "var bol_PAGE = 12;")
        js.write_text(old, encoding="utf-8")
        self.assertTrue(sb.stale(old))
        with mock.patch("bol.fixups.hbui_signin_patched",
                        side_effect=lambda text: text):
            self.assertTrue(branding.feature_partner_servers(game,
                                                             browser=on))
        self.assertEqual(js.read_text(encoding="utf-8"), fresh)
        # Without the game's own copy, that version's page stays as it is.
        js.write_text(old, encoding="utf-8")
        js.with_name(js.name + ".bol-orig").unlink()
        self.assertTrue(branding.feature_partner_servers(game, browser=on))
        self.assertEqual(js.read_text(encoding="utf-8"), old)

    def test_a_tab_the_browser_cannot_read_keeps_the_partners(self):
        game, js = self._game(_DIRECT.replace(".serverNameLabel", ".x"))
        on = sb.build_payload(sb._valid_entries(_entries()))
        self.assertTrue(branding.feature_partner_servers(game, browser=on))
        text = js.read_text(encoding="utf-8")
        self.assertIn("__bolPartnerOf", text)
        self.assertNotIn("__bolServerBrowser", text)


@unittest.skipUnless(NODE, "node is not installed")
class TabLogic(unittest.TestCase):
    """The page's cards, rows and search, run in Node on the real template."""

    def _run(self, payload, expr, shown=False, extra=()):
        names = {k: "S_" + k for k in sb._PLACEHOLDERS}
        names.update(extra)
        if shown:
            names["SHOWN"] = "S_SHOWN"
        code = sb._render(sb._template(), names)
        script = ("var S_KD={External:1,ThirdParty:2},S_LAYOUT={},"
                  "S_BLOCK={};"
                  "var S_JU=function(k){return k===1?'external'"
                  ":'third-party'};"
                  "var S_R={memo:function(f){return f;}};"
                  + sb.runtime_line(payload) + code
                  + ";process.stdout.write(JSON.stringify(" + expr + "))")
        r = subprocess.run([NODE, "-"], input=script, capture_output=True,
                           text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def setUp(self):
        entries = sb._valid_entries(_entries())
        entries[4]["description"] = "Un serveur Créatif très calme"
        status = {f"play{i}.example.org:19132": {"o": i * 10, "m": 500}
                  for i in range(0, 30, 2)}
        status["play.linesia.net:19132"] = {"o": 1000, "m": 2000}
        self.payload = sb.build_payload(
            entries, ui="fr", partner_hosts=["play.linesia.net"],
            status=status,
            mine={"play3.example.org:19132": "My third"})
        self.snap = ('{favs:[{id:5,name:"My third"},{id:6,name:"Elsewhere",'
                     'motd:"progressScreen.message.locating"}],'
                     'partners:[],featured:[{id:"h",name:"Hive",'
                     'image:"hive.png"}],creators:[]}')

    def rows(self, query="", lang="", mode=""):
        return self._run(self.payload, (
            'bol_rowsFor(bol_cards(%s),bol_words(%s),%s,%s).map(function(r){'
            'return [r.key,r.title,r.cards.map(function(c){return c.n})]})'
            % (self.snap, json.dumps(query), json.dumps(lang),
               json.dumps(mode))))

    def test_rows_in_order_with_the_most_played_first(self):
        rows = self.rows()
        keys = [r[0] for r in rows]
        self.assertEqual(keys, ["mine", "featured", "local", "popular"])
        mine = rows[0][2]
        self.assertEqual(mine, ["Server 3", "Elsewhere"])
        self.assertEqual(rows[1][2], ["Hive"])
        self.assertEqual(rows[2][1], "Les plus joués en français")
        self.assertEqual(rows[2][2][:3], ["Linesia", "Server 24",
                                          "Server 18"])
        self.assertEqual(rows[3][1], "Les plus joués \u00b7 31 serveurs")
        every = rows[3][2]
        self.assertEqual(every[:2], ["Linesia", "Server 28"])
        self.assertEqual(len(every), 31)
        self.assertEqual(every[-1], "Server 29")  # down ones last

    def test_search_by_address_category_and_folded_keyword(self):
        def names(q):
            return self.rows(q)[0][2]
        self.assertEqual(names("play7.example"), ["Server 7"])
        self.assertEqual(names("creatif"), ["Server 4"])
        self.assertEqual(names("elsew"), ["Elsewhere"])
        self.assertEqual(self.rows("nothing at all"), [])
        # Equally relevant: the ones that answered the ping first.
        found = names("number")
        self.assertEqual(found[:2], ["Server 28", "Server 26"])
        self.assertEqual(found[-1], "Server 29")

    def test_silent_servers_stay_in_the_language_row(self):
        # Odd servers never answered; many real networks never do.
        rows = {r[0]: r[2] for r in self.rows()}
        self.assertEqual(rows["local"][-5:], ["Server 3", "Server 9",
                                              "Server 15", "Server 21",
                                              "Server 27"])

    def test_mode_filter(self):
        rows = self.rows(lang="fr", mode="Skyblock")
        self.assertEqual([r[0] for r in rows], ["mine", "popular"])
        self.assertEqual(rows[0][2], ["Server 3"])
        self.assertEqual(rows[1][1], "Les plus joués en français \u00b7 "
                         "Skyblock \u00b7 5 serveurs")
        self.assertEqual(rows[1][2], ["Server 3", "Server 9", "Server 15",
                                      "Server 21", "Server 27"])
        rows = {r[0]: r for r in self.rows(mode="Factions")}
        self.assertNotIn("partners", rows)
        self.assertEqual(rows["popular"][2][:2], ["Linesia", "Server 28"])

    def test_a_description_loses_the_markdown_and_emoji_the_font_lacks(self):
        got = self._run(self.payload, (
            '["> \\ud83d\\udd25 - Voici **Motaz KitMap**",'
            '"<:pvp:123> Un PvP __fluide__ \\u2694\\ufe0f","-5% en boutique",'
            '"  ---  ","Célestia"].map(bol_plain)'))
        self.assertEqual(got, ["Voici Motaz KitMap", "Un PvP fluide",
                               "-5% en boutique", "", "Célestia"])

    def test_language_filter(self):
        rows = {r[0]: r for r in self.rows(lang="en")}
        self.assertNotIn("featured", rows)
        self.assertNotIn("mine", rows)  # both of the player's are not English
        self.assertTrue(rows["popular"][1].startswith(
            "Les plus joués en anglais \u00b7 "), rows["popular"][1])
        for _, _, names in rows.values():
            for n in names:
                self.assertNotEqual(int(n.split()[1]) % 3, 0, n)

    def test_cards_know_the_players_servers(self):
        got = self._run(self.payload, (
            'bol_cards(%s).cat.filter(function(c){return c.fav})'
            '.map(function(c){return [c.n,c.id,c.kind]})' % self.snap))
        self.assertEqual(got, [["Server 3", 5, "mine"]])
        got = self._run(self.payload, (
            'bol_cards(%s).mine.map(function(c){return c.motd||""})'
            % self.snap))
        self.assertEqual(got[1], "")  # an untranslated key is not shown

    def test_featured_walk_reads_each_servers_details_once(self):
        # Two featured servers: the first answers its details and its ping,
        # the second never loads; both end up tried, the first enriched.
        got = self._run(self.payload, (
            '(function(){var asked=[];bol_ctx.load=function(i,k){'
            'asked.push([i,k])};var ids=["h","g"],t=0,steps=[];'
            'steps.push(bol_featStep({ok:false},ids,t));'
            'steps.push(bol_featStep({ok:true,id:"h",kd:2,img:"b.png",on:12,'
            'mx:99,ping:0},ids,t+=100));'
            'steps.push(bol_featStep({ok:true,id:"h",kd:2,img:"b.png",on:12,'
            'mx:99,ping:2},ids,t+=300));'
            'steps.push(bol_featStep({ok:true,id:"h",kd:2},ids,t+=7000));'
            'steps.push(bol_featStep({ok:true,id:"h",kd:2},ids,t+=100));'
            'var c=bol_withDetails(bol_cards(%s).featured[0]);'
            'return [asked,steps,c.wide,c.wh,c.on]})()' % self.snap))
        asked, steps, wide, wh, on = got
        self.assertEqual(asked, [["h", 2], ["g", 2]])
        self.assertEqual(steps, [400, 400, 400, 0, 0])
        self.assertEqual((wide, wh, on), ("b.png", 30, 12))

    # The page mounted, with the game's shared details slot, what it loads
    # into it and the timers run by hand.
    _PAGE = (
        '(function(){var log=[],timers=[],net=[],fx=[],now=0,'
        'shown=bol_facet(true),'
        'slot=bol_facet({hasLoadedDetails:false,networkDetails:{}});'
        'setTimeout=function(f){timers.push(f);return timers.length};'
        'clearTimeout=function(n){if(n)timers[n-1]=null};'
        'Date.now=function(){return now};'
        # A turn: what was asked last arrives, then the timers run.
        'function tick(){var a=net.pop(),n=timers;net=[];timers=[];now+=400;'
        'n.forEach(function(f){if(f)f()});if(a)slot.set(a)}'
        'function load(id,kind){log.push(kind+":"+id);'
        'net.push({hasLoadedDetails:true,networkDetails:{id:id,type:kind,'
        'pingStatus:1,playerCount:3,capacity:9,name:"N"+id}})}'
        'S_R.useRef=function(v){return {current:v}};'
        'S_R.useEffect=function(f){fx.push(f)};'
        'S_USF=function(f){return f};'
        'S_EXT=bol_facet({externalServerWorlds:[{id:"5",name:"My third"}]});'
        'S_TP=bol_facet({featuredExperiences:[{id:"5",name:"Hive"},'
        '{id:"g",name:"Galaxite"},{id:"m",name:"Mineville"}],'
        'creatorExperiences:[]});'
        'slot.get().loadNetworkWorldDetails=load;S_DET={observe:slot.observe,'
        'get:function(){return {loadNetworkWorldDetails:load,'
        'networkDetails:slot.get().networkDetails}}};'
        'S_JOINER=bol_facet({joinExternalServer:function(id){'
        'log.push("join:"+id)},joinThirdPartyServer:function(id){'
        'log.push("join3:"+id)}});'
        'S_NOTIF=bol_facet({doNotShowMultiplayerIpSafetyWarning:true,'
        'doNotShowMultiplayerOnlineSafetyWarning:true});'
        'S_UFM=function(f,d,fs){return {observe:function(cb){'
        'fs.forEach(function(x){x.observe(function(){'
        'if(fs.every(function(y){return y.get()!=null}))'
        'cb(f.apply(null,fs.map(function(y){return y===S_DET?slot.get()'
        ':y.get()})))})})}}};'
        'S_UFC=function(f,d,fs){return function(){return f.apply(null,'
        'fs.map(function(x){return x.get()})).apply(null,arguments)}};'
        'S_ROUTER=function(){return {push:function(p){log.push(p)}}};'
        'S_SHOWN=function(){return shown};'
        'bol_layout("bol.hub");fx.forEach(function(f){f()});')

    def _page(self, steps):
        return self._run(self.payload, self._PAGE + steps + "return log})()",
                         shown=True)

    def test_a_page_behind_another_leaves_the_details_alone(self):
        # The game's "My servers" page opens over this one, which stays
        # alive: it shows, joins and edits the server the details name.
        log = self._page('tick();shown.set(false);load("5",1);'
                         'for(var i=0;i<40;i++)tick();'
                         'log.push(slot.get().networkDetails.type+":"'
                         '+slot.get().networkDetails.id);')
        after = log[log.index("1:5") + 1:]
        self.assertEqual(after, ["1:5"], log)

    def test_the_walk_goes_on_once_the_page_is_back(self):
        log = self._page('tick();shown.set(false);load("5",1);tick();'
                         'shown.set(true);for(var i=0;i<40;i++)tick();')
        self.assertEqual(sorted(set(log[log.index("1:5") + 1:])
                                | set(log[:log.index("1:5")])),
                         ["2:5", "2:g", "2:m"], log)

    def test_joining_ends_the_walk(self):
        log = self._page('tick();bol_play(bol_sb.all.mine[0]);'
                         'for(var i=0;i<40;i++)tick();')
        self.assertEqual(log[log.index("join:5") - 1:], ["1:5", "join:5"],
                         log)

    def test_a_direct_join_waits_for_the_servers_details(self):
        # The slot still holds the featured server the walk asked for.
        log = self._page('tick();net=[];bol_play(bol_sb.all.mine[0]);'
                         'log.push("pressed");bol_play(bol_sb.all.mine[0]);'
                         'slot.set({hasLoadedDetails:true,networkDetails:'
                         '{id:"5",type:2}});log.push("another\'s");tick();'
                         'for(var i=0;i<9;i++)tick();')
        self.assertEqual(log[log.index("1:5"):],
                         ["1:5", "pressed", "another's", "join:5"], log)

    def test_a_server_that_never_answers_is_joined_all_the_same(self):
        log = self._page('tick();bol_play(bol_sb.all.mine[0]);net=[];'
                         'log.push("pressed");tick();for(var i=0;i<9;i++)'
                         'tick();')
        self.assertEqual(log[-3:], ["1:5", "pressed", "join:5"], log)

    def test_the_games_warning_comes_first_when_it_is_on(self):
        log = self._page(
            'S_NOTIF.set({});tick();bol_play(bol_sb.all.mine[0]);'
            'for(var i=0;i<9;i++)tick();')
        self.assertEqual(log[-2:], ["1:5", "/online-play-warning/external/5"],
                         log)

    def test_a_server_page_shows_its_own_details_only(self):
        # The player's servers and the featured ones are numbered apart.
        got = self._run(self.payload, (
            '(function(){bol_sb.det={ok:true,id:"5",kd:2,name:"Hive",'
            'desc:"A featured server"};return [bol_detOf({kind:"mine",id:5})'
            ',(bol_detOf({kind:"tp",id:"5"})||{}).name]})()'))
        self.assertEqual(got, [None, "Hive"])

    def test_catalogue_cards_carry_their_art(self):
        entries = [{"id": k, "name": k.upper(), "ip": k + ".example.org",
                    "description": "x", "lang": "en"} for k in "abcde"]
        payload = sb.build_payload(entries, images={
            "a": {"lg": ("assets/l.png", 100.0), "cv": ("assets/c.jpg", 56.25),
                  "g0": ("assets/g.jpg", 56.25)},
            "b": {"lg": ("assets/lb.png", 100.0),
                  "g0": ("assets/gb.jpg", 50.0)},
            "c": {"lg": ("assets/lc.png", 100.0),
                  "img": ("assets/thin.gif", 12.82)},
            "d": {"lg": ("assets/ld.png", 100.0),
                  "cd": ("assets/card.jpg", 56.25),
                  "g0": ("assets/gd.jpg", 50.0)}},
            stock=["assets/screenshot_1.jpg"])
        got = self._run(payload, (
            'bol_cards({favs:[],partners:[],featured:[],creators:[]}).cat'
            '.map(function(c){return [c.logo,c.wide,c.shot,bol_cover(c),'
            'bol_pdpOf(c).experiencePdp.banner.url]})'))
        # A card shows its cover, else the one the launcher drew, else a
        # screenshot, else its logo; a server's page a wide picture only,
        # never the thin list banner.
        self.assertEqual(got, [
            ["assets/l.png", "assets/c.jpg", "assets/g.jpg", "assets/c.jpg",
             "bol:assets/c.jpg"],
            ["assets/lb.png", "", "assets/gb.jpg", "assets/gb.jpg",
             "bol:assets/gb.jpg"],
            ["assets/lc.png", "", "", "assets/lc.png",
             "bol:assets/screenshot_1.jpg"],
            ["assets/ld.png", "", "assets/gd.jpg", "assets/card.jpg",
             "bol:assets/gd.jpg"],
            ["", "", "", "assets/screenshot_1.jpg",
             "bol:assets/screenshot_1.jpg"]])

    def _with_partner(self, snap_partners="[]"):
        """The payload with Linesia as a partner, silent to the ping."""
        payload = dict(self.payload)
        payload["partners"] = branding.browser_partners()
        payload["servers"] = [dict(x) for x in payload["servers"]]
        for x in payload["servers"]:
            if x["a"] == "play.linesia.net":
                x.pop("on", None)
                x["off"] = 1
        snap = self.snap.replace("partners:[]",
                                 "partners:" + snap_partners)
        return payload, snap

    def test_the_page_follows_the_games_language_live(self):
        payload, snap = self._with_partner()
        got = self._run(payload, (
            '(function(){var out=[bol_uiOf("zh_TW"),bol_uiOf("pt_BR"),'
            'bol_uiOf("bg_BG"),bol_uiOf(""),bol_t("play")];'
            'var pt=bol_data().partners[0],d=JSON.stringify(pt);'
            'bol_localize("de");out.push(bol_t("play"),bol_t("popularIn",'
            '[bol_langName("fr",true)]),JSON.stringify(pt)===d);'
            'bol_localize("es");out.push(bol_t("popularIn",'
            '[bol_langName("fr",true)]));return out})()'))
        self.assertEqual(got[:5], ["zh-TW", "pt", "en", "fr", "Jouer"])
        self.assertEqual(got[5:7], ["Spielen", "Meistgespielt: Französisch"])
        self.assertTrue(got[7])  # a partner's text is the partner's
        self.assertEqual(got[8], "Los más jugados en francés")

    def test_the_partners_come_first(self):
        payload, snap = self._with_partner()
        got = self._run(payload, (
            '(function(){var a=bol_cards(%s);'
            'var r=bol_rowsFor(a,[],"");var p=a.partners[0];'
            'return [r.map(function(x){return x.key}),p.n,p.kind,p.id,'
            'p.wide,p.logo,!!p.s.off,p.s.i,p.pt.acts.length,p.pt.d]})()'
            % snap))
        keys, name, kind, pid, wide, logo, off, sid, acts, desc = got
        self.assertEqual(keys[:3], ["partners", "mine", "featured"])
        self.assertEqual((name, kind, pid), ("Linesia", "cat", None))
        self.assertEqual(wide, "assets/bol-partner-linesia-banner.jpg")
        self.assertEqual(logo, "assets/bol-partner-linesia-icon.png")
        self.assertFalse(off)  # silent to the ping is not offline
        self.assertEqual(sid, "bol-linesia")  # the catalogue's entry
        self.assertEqual(acts, 4)
        self.assertTrue(desc.startswith("Linesia is a Minecraft Bedrock"))

    def test_a_partner_shows_its_players(self):
        # Counted by the launcher even when the list has no such server.
        entries = sb._valid_entries(_entries())
        status = {"play.linesia.net:19132": {"o": 1234, "m": 1300}}
        payload = sb.build_payload(
            [e for e in entries if e["ip"] != "play.linesia.net"], ui="fr",
            partner_hosts=["play.linesia.net"], status=status,
            partners=branding.browser_partners())
        got = self._run(payload, (
            '(function(){var c=bol_cards(%s).partners[0];bol_sb.all='
            'bol_cards(%s);return [bol_count(c),bol_exp(c).listing.motd.value,'
            'bol_counts([],"bol."+c.k)]})()' % (self.snap, self.snap)))
        self.assertEqual(got[:2], [1234, "1.2k en ligne"])
        self.assertEqual(got[2], [{"experienceId": "bol.pt-linesia",
                                   "playerCount": 1234}])

    def test_an_open_page_shows_the_players_once_they_are_known(self):
        got = self._run(self.payload, (
            '(function(){var theirs=bol_facet({playerCounts:[]}),seen=0,'
            'f=bol_pulse(theirs);var same=f===bol_pulse(theirs);'
            'var stop=f.observe(function(){seen++});var first=seen;'
            'bol_beat.set(bol_beat.get()+1);var then=seen;stop();'
            'bol_beat.set(bol_beat.get()+1);'
            'return [same,then>first,seen===then]})()'))
        self.assertEqual(got, [True, True, True])

    def test_a_servers_page_shows_its_logo_whole(self):
        entries = [{"id": "a", "name": "A", "ip": "a.example.org"}]
        payload = sb.build_payload(entries, images={
            "a": {"lg": ("assets/l.png", 100.0),
                  "cd": ("assets/card.jpg", 56.25)}})
        got = self._run(payload, (
            '(function(){var p=bol_pdpOf(bol_cards({favs:[],partners:[],'
            'featured:[],creators:[]}).cat[0]).experiencePdp;'
            'return [p.logoImage.url,p.creatorImage.url]})()'))
        self.assertEqual(got, ["bol:assets/card.jpg", "bol:assets/l.png"])

    def test_the_players_own_servers_show_theirs_and_a_card(self):
        entries = sb._valid_entries(_entries())
        slug = sb.own_entries({"a.example.org:19132": "Elsewhere"})[0]["id"]
        payload = sb.build_payload(
            entries, ui="fr", mine={"a.example.org:19132": "Elsewhere"},
            status={"a.example.org:19132": {"o": 7, "m": 20}},
            images={slug: {"cd": ("assets/own.jpg", 56.25)}})
        got = self._run(payload, (
            '(function(){var c=bol_cards(%s).mine[1];return [c.n,'
            'bol_count(c),bol_cover(c)]})()' % self.snap))
        self.assertEqual(got, ["Elsewhere", 7, "assets/own.jpg"])

    def test_a_partner_in_the_players_list_is_theirs(self):
        payload, snap = self._with_partner('[{id:9,name:"Linesia"}]')
        got = self._run(payload, (
            '(function(){var a=bol_cards(%s);var c=a.cat.filter(function(c)'
            '{return c.n==="Linesia"})[0];return [a.partners[0].kind,'
            'a.partners[0].id,c.kind,c.id]})()' % snap))
        self.assertEqual(got, ["mine", 9, "mine", 9])

    def test_a_partner_is_one_server_wherever_it_is_listed(self):
        # The catalogue has its own entry for it, with another text.
        payload, snap = self._with_partner()
        got = self._run(payload, (
            '(function(){var a=bol_cards(%s),p=a.partners[0];'
            'var hits=bol_rowsFor(a,bol_words("linesia"),"","")[0].cards;'
            'var x=bol_exp(hits[0]),d=bol_pdpOf(hits[0]).experiencePdp;'
            'return [hits.length,hits[0]===p,a.cat.indexOf(p)>=0,'
            'a.cat.length,x.listing.displayImage.url,x.listing.motd.value,'
            'd.description.value.indexOf(p.pt.d),d.logoImage.url,'
            'd.backgroundImage.url,d.banner.url]})()' % snap))
        self.assertEqual(got, [
            1, True, True, len(payload["servers"]),
            "bol:assets/bol-partner-linesia-cover.jpg",
            branding.PARTNERS[0]["message"], 0,
            "bol:assets/bol-partner-linesia-logo.png",
            "bol:assets/bol-partner-linesia-backdrop.jpg",
            "bol:assets/bol-partner-linesia-banner.jpg"])

    def test_the_partners_banner_fits_the_games(self):
        payload, snap = self._with_partner()
        got = self._run(payload, (
            '(function(){var c=bol_cards(%s).partners[0],out={};'
            'Object.keys(bol_data().i18n).forEach(function(l){'
            'bol_localize(l);var x=bol_heroOf(c).experience;out[l]=['
            'x.listing.motd.value,x.description.value,x.logoImage.url,'
            'x.backgroundImage.url]});return out})()' % snap))
        self.assertEqual(set(got), set(sb.STRINGS))
        for lang, (caption, text, logo, backdrop) in got.items():
            with self.subTest(language=lang):
                # Where the game cuts them.
                self.assertLessEqual(len(caption), 50)
                self.assertLessEqual(len(text), 90)
                self.assertEqual((caption, text), (
                    branding.PARTNERS[0]["message"],
                    branding.PARTNERS[0]["short"]))
                self.assertTrue(logo.endswith("-logo.png"))
                self.assertTrue(backdrop.endswith("-backdrop.jpg"))

    def test_a_long_description_leads_with_its_first_line(self):
        entries = sb._valid_entries(_entries())
        entries[1]["description"] = "**First** line\nsecond\n\n\nThird"
        got = self._run(sb.build_payload(entries, ui="fr"), (
            '(function(){bol_about=true;var a=bol_cards({favs:[],partners:[],'
            'featured:[],creators:[]}).cat;bol_sb.all=a;'
            'return [0,1].map(function(i){var p=bol_pdpOf(a[i])'
            '.experiencePdp;return [p.description.value,p.bolAbout]})})()'))
        self.assertEqual(got[1][0], "First line")
        self.assertTrue(got[1][1].startswith("First line\nsecond\n\nThird"))
        self.assertIn("Adresse : play1.example.org", got[1][1])
        self.assertEqual(got[0][0], "Number 0")

    # Microsoft's own layout: an event's banner and a list with the Hive.
    _MS = (
        'function x(id,n){return {experienceId:id,title:{value:n},'
        'listing:{motd:{value:""},displayImage:{url:"u"}},'
        'backgroundImage:{url:"http://theirs"}}}'
        'function give(){bol_ms.busy=false;bol_ms.ids=["ev","li","odd"];'
        'bol_ms.fabs={ev:{fetchStatus:2,fab:{type:"ExperienceFab",'
        'variant:"feature-more",experience:x("snow","Snowball Showdown")}},'
        'li:{fetchStatus:2,fab:{type:"ExperienceListFab",variant:"tile-grid",'
        'pagedExperiences:{experiences:[x("h2","HIVE"),x("cc","CubeCraft")'
        ']}}},odd:{fetchStatus:3,fab:null}};bol_msNews()}'
        'function ids(){return bol_sb.ids.get().slice()}')

    def _ms(self, body, payload=None, snap=None):
        payload, snap = payload or self.payload, snap or self.snap
        snap = snap.replace('creators:[]',
                            'creators:[{id:"mm",name:"Mob Maze"}]')
        return self._run(payload, '(function(){' + self._MS
                         + 'var timers=[];setTimeout=function(f,ms){'
                         'timers.push([f,ms]);return timers.length};'
                         'clearTimeout=function(n){if(n)timers[n-1]=null};'
                         'bol_sb.snap=%s;' % snap + body + '})()',
                         extra={"LAYOUT": "S_LAYOUT", "BLOCK": "S_BLOCK"})

    def test_microsofts_event_and_lists_stay_on_the_page(self):
        payload, snap = self._with_partner()
        before, after, featured = self._ms(
            'bol_msNews();bol_rebuild();var b=ids();give();'
            'timers.forEach(function(t){if(t)t[0]()});'
            'return [b,ids(),bol_sb.vals["bol.f.l.featured"]||null]',
            payload, snap)
        # Until they are in, what is certain to stay where it is.
        self.assertEqual(before, ["bol.f.bar", "bol.f.hero.pt-linesia"])
        # Theirs, a list first: never one banner under another. Their lists
        # have every featured server, so ours stays away.
        self.assertEqual(after[:6], [
            "bol.f.bar", "bol.f.hero.pt-linesia", "bol.f.l.mine",
            "bol.f.more.mine", "li", "ev"])
        self.assertIsNone(featured)

    def test_switched_off_the_page_is_microsofts_with_the_partner(self):
        payload, snap = self._with_partner()
        off = dict(payload, on=False, servers=[], stock=[])
        state = 'function page(){return [ids(),bol_busy.get(),bol_bad.get()]}'
        loading, loaded, order = self._ms(
            state + 'bol_msNews();var b=page();give();'
            'timers.forEach(function(t){if(t)t[0]()});'
            'return [b,page(),bol_ms.ids]', off, snap)
        self.assertEqual(loading, [[], True, False])
        # Theirs in their own order, down to the block that did not come.
        self.assertEqual(loaded, [["bol.f.hero.pt-linesia"] + order, False,
                                  False])
        # Nothing of theirs: the game's own notice, not a page of ours.
        for how in ("bol_ms.failed=true;", "bol_ms.ids=[];"):
            with self.subTest(how=how):
                self.assertEqual(self._ms(
                    state + 'bol_ms.busy=false;' + how
                    + 'bol_msNews();return page()', off, snap),
                    [[], False, True])

    def test_switched_off_nothing_of_microsofts_is_touched(self):
        payload, snap = self._with_partner()
        off = dict(payload, on=False, servers=[], stock=[])
        # Its second tab only where the game picks it, its banners with
        # their own background, and no featured server loaded behind it.
        self.assertEqual(self._ms(
            'give();var b={ExperienceFab:1};bol_sb.shown=true;bol_sb.hubs=1;'
            'bol_walk();return [bol_full(),bol_on(),'
            'bol_registry(b).ExperienceFab,bol_feat.pending]', off, snap),
            [False, True, 1, None])
        # The partner's page opens and joins as on ours.
        self.assertEqual(self._ms(
            'give();var x=bol_sb.vals["bol.f.hero.pt-linesia"].experience;'
            'return [x.experienceId,bol_pdpOf(bol_cardOf(x.experienceId))'
            '.experiencePdp.title.value]', off, snap),
            ["bol.pt-linesia", "Linesia"])
        # With no partner either, this file has nothing to do.
        self.assertFalse(self._run(dict(off, partners=[]), "bol_on()"))

    def test_without_microsofts_blocks_the_featured_row_is_ours(self):
        for how in ("bol_ms.busy=false;bol_ms.failed=true;bol_msNews();",
                    # Never answered: the page stops waiting.
                    "bol_msNews();timers.filter(function(t){"
                    "return t&&t[1]===bol_MS_WAIT})[0][0]();"):
            with self.subTest(how=how):
                got, names = self._ms(
                    how + 'timers.forEach(function(t){if(t)t[0]()});'
                    'return [ids(),bol_sb.vals["bol.f.l.featured"]'
                    '.pagedExperiences.experiences.map(function(e){'
                    'return e.title.value})]')
                self.assertEqual(got[:4], ["bol.f.bar", "bol.f.l.mine",
                                           "bol.f.more.mine",
                                           "bol.f.l.featured"])
                self.assertEqual(names, ["Hive", "Mob Maze"])

    def test_a_search_finds_microsofts_servers_too(self):
        got = self._ms(
            'give();return ["snow","hive"].map(function(q){'
            'return bol_rowsFor(bol_sb.all,bol_words(q),"","")[0].cards'
            '.map(function(c){return [bol_exp(c).experienceId,'
            'bol_tap(bol_exp(c))]})})')
        # Theirs, opened by the game's own page.
        self.assertEqual(got, [[["snow", False]], [["h2", False]]])

    def test_the_partners_backdrop_is_the_pages(self):
        body = ('S_UFM=function(f,d,fs){return {get:function(){'
                'return f.apply(null,fs.map(function(x){return x.get()}))}}};'
                'S_R.createElement=function(c,p){return p};'
                'bol_registry({ExperienceFab:1});give();'
                'return ["ev","bol.f.hero.pt-linesia"].map(function(i){'
                'var f=(bol_ms.fabs[i]||{}).fab||bol_sb.vals[i];'
                'return f?bol_Banner({fab:bol_facet(f)}).fab.get()'
                '.experience.backgroundImage.url:null})')
        payload, snap = self._with_partner()
        self.assertEqual(self._ms(body, payload, snap), [
            "", "bol:assets/bol-partner-linesia-backdrop.jpg"])
        # With no partner on the page an event keeps its own.
        self.assertEqual(self._ms(body)[0], "http://theirs")

    def test_a_hash_names_the_card_its_page_shows(self):
        payload, snap = self._with_partner('[{id:9,name:"Linesia"}]')
        got = self._run(payload, (
            '(function(){var a=bol_cards(%s);function k(r){'
            'var c=bol_findCard(a,r);return c?[c.k,c.kind,c.id]:null}'
            'return [k("pt-linesia"),k("bol-srv-7"),k("bol-srv-3"),'
            'k("tph"),k("tpzz"),k("zz"),k("tp"),k("")]})()' % snap))
        self.assertEqual(got, [["pt-linesia", "mine", 9],
                               ["bol-srv-7", "cat", None],
                               ["bol-srv-3", "mine", 5],
                               ["tph", "tp", "h"], ["tpzz", "tp", "zz"],
                               None, None, None])

    def test_a_card_opens_the_games_server_page(self):
        got = self._run(self.payload, (
            '(function(){var to=[];bol_ctx.router={push:function(r)'
            '{to.push(r)}};bol_sb.snap=%s;bol_rebuild();var e=bol_sb.vals['
            '"bol.f.l.popular"].pagedExperiences.experiences[1];'
            'return [e.experienceId,e.linksTo.id,bol_tap(e),'
            'bol_tap({experienceId:"theirs"}),bol_pdpPlay("theirs",7),'
            'typeof bol_pdpPlay(e.experienceId,7),to]})()' % self.snap))
        eid, lid, ours, theirs, their_play, our_play, to = got
        self.assertEqual((eid, lid), ("bol.bol-srv-28", "bol.bol-srv-28"))
        self.assertEqual((ours, theirs, their_play, our_play),
                         (True, False, 7, "function"))
        self.assertEqual(to, ["/play/servers/experience/bol.bol-srv-28/"
                              "bol.bol-srv-28"])

    def test_the_pages_blocks(self):
        got = self._run(self.payload, (
            '(function(){bol_sb.snap=%s;bol_rebuild();var v=bol_sb.vals,'
            'ids=bol_sb.ids.get(),p=v["bol.f.l.popular"],'
            'm=v["bol.f.more.popular"],e=p.pagedExperiences.experiences[0];'
            'bol_sb.open.popular=24;bol_rebuild();return [ids,p.type,'
            'p.variant,p.title.value,p.pagedExperiences.experiences.length,'
            'm,e.title.value,e.listing.motd.value,'
            'bol_sb.vals["bol.f.l.popular"].pagedExperiences.experiences'
            '.length,bol_fab("bol.f.l.mine").get().fetchStatus,'
            'bol_fab("bol.nope").get().fetchStatus]})()' % self.snap))
        (ids, kind, variant, title, shown, more, name, motd, after,
         ours, unknown) = got
        self.assertEqual(ids, ["bol.f.bar", "bol.f.l.mine",
                               "bol.f.more.mine", "bol.f.l.featured",
                               "bol.f.l.local", "bol.f.more.local",
                               "bol.f.l.popular", "bol.f.more.popular"])
        self.assertEqual((kind, variant, title, shown), (
            "ExperienceListFab", "grid",
            "Les plus joués \u00b7 31 serveurs", 10))
        self.assertEqual(more, {"type": "bol:more", "list": "popular",
                                "shown": 10, "left": 21})
        self.assertEqual((name, motd), ("Linesia", "1k en ligne"))
        self.assertEqual(after, 24)  # "Show more" opened the rest
        self.assertEqual((ours, unknown), (2, 3))

    def test_a_search_takes_the_old_blocks_away_first(self):
        # The game draws block n where block n was: a block that changes
        # goes away for a frame, or the game draws it with the old one's
        # component.
        got = self._run(self.payload, (
            '(function(){var seen=[];bol_sb.ids.observe(function(v)'
            '{seen.push(v.slice())});bol_show(["bol.f.bar","bol.f.l.a",'
            '"bol.f.l.b"]);bol_show(["bol.f.bar","bol.f.l.a","bol.f.l.b",'
            '"bol.f.l.c"]);bol_show(["bol.f.bar","bol.f.l.results"]);'
            'return seen})()'))
        self.assertEqual(got, [["bol.f.bar"],
                               ["bol.f.bar", "bol.f.l.a", "bol.f.l.b"],
                               ["bol.f.bar", "bol.f.l.a", "bol.f.l.b",
                                "bol.f.l.c"],
                               ["bol.f.bar"]])

    def test_a_servers_page(self):
        entries = sb._valid_entries(_entries())
        entries[0]["description"] = ("No description provided.")
        entries[1]["description"] = "**First** line\nsecond\n\n\nThird"
        payload = sb.build_payload(entries, ui="fr")
        got = self._run(payload, (
            '(function(){var a=bol_cards({favs:[],partners:[],featured:[],'
            'creators:[]}).cat;bol_sb.all=a;return [0,1].map(function(i){'
            'var p=bol_pdpOf(a[i]).experiencePdp;return [p.title.value,'
            'p.description.value,p.creatorName,p.motds]})})()'))
        # The listing site's stand-in for nothing is nothing; the tags every
        # server carries are not categories.
        self.assertEqual(got[0], ["Server 0", "Adresse : play0.example.org\n"
                                  "Factions · Français", "Server 0", []])
        self.assertEqual(got[1][1].split("\n")[:4],
                         ["First line", "second", "", "Third"])

    def test_our_pictures_answer_the_games_image_query(self):
        got = self._run(self.payload, (
            '(function(){var theirs={get:function(){return 1}};var a=bol_still('
            '"bol:assets/x.png",theirs);return [a.get(),a===bol_still('
            '"bol:assets/x.png",theirs),bol_still("https://y/z.png",theirs)'
            '===theirs,bol_still("",theirs)===theirs]})()'))
        self.assertEqual(got, [{"fetchStatus": 2, "localPath": "assets/x.png"},
                               True, True, True])

    def test_strings_and_counts(self):
        got = self._run(self.payload, '[bol_t("online",[bol_compact(1234)]),'
                        'bol_compact(20452),bol_langName("fr"),'
                        'bol_langName("fr",true),bol_langName("")]')
        self.assertEqual(got, ["1.2k en ligne", "20k", "Français",
                               "français", "Toutes"])


if __name__ == "__main__":
    unittest.main()
