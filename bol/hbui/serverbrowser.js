// BedrockOnLinux's server list in the game's own Servers page, injected
// into the game's HBUI bundle by bol/serverbrowser.py.
// SPDX-License-Identifier: MIT
//
// This is not a module: the launcher pastes it into the bundle's own scope,
// right before the vanilla Servers-tab component, after replacing every
// __NAME__ placeholder with the minified name that build gives the matching
// React component or hook (see serverbrowser._discover). It may therefore
// only use those placeholders, its own bol_* names and plain JavaScript:
// every local starts with bol_ so it can never shadow a minified name.
//
// The data (catalogue, live player counts, settings, strings) is the
// __bolServerBrowser global the launcher writes on the bundle's first line.
// With it missing, the game's own tab shows. With the page switched off, that
// tab shows too, and where the game draws its second one, the partners'
// banner is the only thing added to Microsoft's page.
//
// The game's second Servers tab draws a "layout": a list of blocks it
// fetches from Microsoft, each a big banner or a list of servers, drawn in
// the game's own cards, grids and pages. The launcher points that page at
// this file instead. Its layout becomes "bol.hub": a search bar, the
// partners' banner, the player's own servers, Microsoft's page as it is,
// then the catalogue's most played servers. Microsoft's blocks are the
// game's own, read from its layout and drawn as they are; the others come
// from bol_layout and bol_fab rather than from the game's queries. A card
// opens the game's own server page, its layout "bol.<card key>" served from
// here the same way, and Play there joins the server. Only the search bar
// and the "Show more" buttons are ours, made of the game's text field and
// buttons; every image is the launcher's own file, which the game's image
// hook takes as it is.
//
// A catalogue server is first added to the player's own list, since the
// game only joins servers it knows, then joined the way the game's own
// details pane does: straight away when the player has turned the safety
// warning off, through the game's warning screen otherwise.

var bol_ROW = 10;
var bol_PAGE = 24;
var bol_ctx = {act: null, load: null, direct: null, router: null};
var bol_ctxs = [];
var bol_toast = null;

function bol_data() {
  return typeof __bolServerBrowser !== "undefined" && __bolServerBrowser
    ? __bolServerBrowser : null;
}
// Whether the page is ours: the setting is on.
function bol_full() {
  var bol_d = bol_data();
  return !!(bol_d && bol_d.on);
}
// Whether this file has anything to show: the page, or the partners alone.
function bol_on() {
  var bol_d = bol_data();
  return bol_full() || !!(bol_d && (bol_d.partners || []).length);
}
// The game's current language, as the tab's text code ("fr", "zh-TW"):
// the one it was launched in until the game's locale says otherwise.
var bol_cur = "";
function bol_uiNow() {
  return bol_cur || (bol_data() || {}).ui || "en";
}
// A locale of the game ("fr_FR", "zh_TW") as one of the tab's languages.
function bol_uiOf(bol_locale) {
  var bol_d = bol_data() || {}, bol_all = bol_d.i18n || {};
  if (!bol_locale) return bol_d.ui || "en";
  var bol_parts = String(bol_locale).replace("-", "_").split("_");
  var bol_code = bol_parts[0].toLowerCase();
  var bol_region = (bol_parts[1] || "").toUpperCase();
  if (bol_code === "zh" && /^(TW|HK|MO)$/.test(bol_region))
    bol_code = "zh-TW";
  return bol_all[bol_code] ? bol_code : "en";
}
// Switch the page's text to another language. A partner's own stays as it
// wrote it, like every server's on Microsoft's page.
function bol_localize(bol_code) {
  bol_cur = bol_code;
}
function bol_t(bol_key, bol_args) {
  var bol_d = bol_data() || {}, bol_all = bol_d.i18n || {};
  var bol_s = bol_all[bol_uiNow()] || bol_d.strings || {};
  var bol_en = bol_all.en || {};
  var bol_out = String(bol_s[bol_key] != null ? bol_s[bol_key]
                       : bol_en[bol_key] != null ? bol_en[bol_key] : bol_key);
  (bol_args || []).forEach(function (bol_a, bol_i) {
    bol_out = bol_out.split("{" + bol_i + "}").join(String(bol_a));
  });
  return bol_out;
}
function bol_fold(bol_s) {
  bol_s = String(bol_s == null ? "" : bol_s).toLowerCase();
  try {
    bol_s = bol_s.normalize("NFD").replace(/[̀-ͯ]/g, "");
  } catch (bol_e) {}
  return bol_s;
}
function bol_words(bol_q) {
  return bol_fold(bol_q).split(/\s+/).filter(function (bol_w) {
    return bol_w.length > 0;
  });
}
function bol_servers() {
  var bol_d = bol_data();
  return bol_d && bol_d.servers || [];
}
// How well a catalogue server answers a search: the name weighs most, then
// the address and categories, then the description. 0 = no match.
function bol_score(bol_s, bol_ws) {
  if (!bol_ws.length) return 1;
  var bol_name = bol_fold(bol_s.n), bol_addr = bol_fold(bol_s.a);
  var bol_tags = bol_fold((bol_s.t || []).join(" ") + " " + (bol_s.ln || "")
                          + " " + (bol_s.l || "") + " " + (bol_s.c || ""));
  var bol_desc = bol_fold(bol_s.d), bol_total = 0;
  for (var bol_i = 0; bol_i < bol_ws.length; bol_i++) {
    var bol_w = bol_ws[bol_i], bol_best = 0;
    if (bol_name.indexOf(bol_w) === 0) bol_best = 8;
    else if (bol_name.indexOf(bol_w) >= 0) bol_best = 6;
    else if (bol_addr.indexOf(bol_w) >= 0) bol_best = 4;
    else if (bol_tags.indexOf(bol_w) >= 0) bol_best = 3;
    else if (bol_desc.indexOf(bol_w) >= 0) bol_best = 1;
    if (!bol_best) return 0;
    bol_total += bol_best;
  }
  return bol_total;
}
function bol_nameMatches(bol_name, bol_ws) {
  var bol_n = bol_fold(bol_name);
  return bol_ws.every(function (bol_w) { return bol_n.indexOf(bol_w) >= 0; });
}
function bol_compact(bol_n) {
  if (bol_n >= 10000) return Math.round(bol_n / 1000) + "k";
  if (bol_n >= 1000) return (Math.round(bol_n / 100) / 10) + "k";
  return String(bol_n);
}
// Most played first; servers that did not answer the last ping last.
function bol_byPlayers(bol_a, bol_b) {
  var bol_x = bol_a.s, bol_y = bol_b.s;
  var bol_ox = bol_x && bol_x.off ? 1 : 0, bol_oy = bol_y && bol_y.off ? 1 : 0;
  if (bol_ox !== bol_oy) return bol_ox - bol_oy;
  var bol_px = bol_x && bol_x.on || 0, bol_py = bol_y && bol_y.on || 0;
  if (bol_px !== bol_py) return bol_py - bol_px;
  return bol_a.o - bol_b.o;
}


// --------------------------------------------------------------------------
// Cards: one shape for a catalogue server, one of the player's own and a
// featured one of the game, so every row draws and joins them alike.

function bol_favIndex(bol_favs) {
  var bol_out = {};
  bol_favs.forEach(function (bol_f) {
    bol_out[bol_fold(bol_f.name)] = bol_f.id;
  });
  return bol_out;
}
// The game's id of a catalogue server already in the player's list: the
// launcher read that list's addresses (the game only hands out names).
function bol_favIdOf(bol_s, bol_byName) {
  var bol_d = bol_data(), bol_mine = bol_d && bol_d.mine || {};
  var bol_name = bol_mine[String(bol_s.a).toLowerCase() + ":" + bol_s.p];
  if (bol_name != null && bol_byName[bol_fold(bol_name)] != null)
    return bol_byName[bol_fold(bol_name)];
  var bol_id = bol_byName[bol_fold(bol_s.n)];
  return bol_id != null ? bol_id : null;
}
// A server's message of the day, unless it is a game string key the UI
// never translated ("progressScreen.message.locating").
function bol_motd(bol_m) {
  bol_m = String(bol_m == null ? "" : bol_m);
  return /^[A-Za-z0-9_]+(\.[A-Za-z0-9_]+)+$/.test(bol_m) ? "" : bol_m;
}
// The partners' own card: their banner, icon and text from the launcher,
// the catalogue's entry (and its player count) when the list has them, and
// the player's own entry when they added it, which the partner patch takes
// out of their list.
function bol_partnerCards(bol_snap, bol_catByHost) {
  var bol_d = bol_data();
  return (bol_d && bol_d.partners || []).map(function (bol_p, bol_i) {
    var bol_own = bol_snap.partners.filter(function (bol_e) {
      return bol_fold(bol_e.name) === bol_fold(bol_p.n);
    })[0];
    var bol_cat = bol_catByHost[String(bol_p.a).toLowerCase()];
    var bol_id = bol_own ? bol_own.id : bol_cat ? bol_cat.id : null;
    // A partner that stayed silent is not called offline.
    var bol_s = bol_cat ? bol_cat.s : null;
    if (bol_s && bol_s.off) {
      bol_s = bol_merge({}, bol_s);
      delete bol_s.off;
    }
    return {k: bol_p.k, kind: bol_id != null ? "mine" : "cat", id: bol_id,
            n: bol_p.n, o: bol_cat ? bol_cat.o : bol_i, fav: bol_id != null,
            pt: bol_p,
            s: bol_s || {i: bol_p.k, n: bol_p.n, a: bol_p.a, p: bol_p.p,
                         d: bol_p.d, t: [], l: "", on: bol_p.on,
                         mx: bol_p.mx},
            wide: bol_p.bn, wh: bol_p.bh || 30, logo: bol_p.lg, banner: ""};
  });
}
function bol_cards(bol_snap) {
  var bol_byName = bol_favIndex(bol_snap.favs), bol_catById = {};
  var bol_ptId = {}, bol_catByHost = {};
  bol_snap.partners.forEach(function (bol_e) {
    bol_ptId[bol_fold(bol_e.name)] = bol_e.id;
  });
  var bol_cat = bol_servers().map(function (bol_s, bol_i) {
    var bol_id = bol_favIdOf(bol_s, bol_byName);
    if (bol_id == null && bol_s.pt && bol_ptId[bol_fold(bol_s.n)] != null)
      bol_id = bol_ptId[bol_fold(bol_s.n)];
    // A partner that stayed silent is not called silent either.
    if (bol_s.pt && bol_s.off) {
      bol_s = bol_merge({}, bol_s);
      delete bol_s.off;
    }
    var bol_c = {k: bol_s.i, kind: bol_id != null ? "mine" : "cat",
                 id: bol_id, n: bol_s.n, s: bol_s, o: bol_i,
                 wide: bol_s.cv || "", wh: bol_s.ch || 56.25,
                 logo: bol_s.lg || "", card: bol_s.cd || "",
                 shot: (bol_s.gl || [[""]])[0][0],
                 fav: bol_id != null};
    if (bol_id != null) bol_catById[bol_id] = bol_c;
    if (bol_s.pt) bol_catByHost[String(bol_s.a).toLowerCase()] = bol_c;
    return bol_c;
  });
  var bol_own = (bol_data() || {}).own || {};
  var bol_mine = bol_snap.favs.map(function (bol_f, bol_i) {
    var bol_o = bol_own[String(bol_f.name).toLowerCase()] || {};
    return bol_catById[bol_f.id] || {
      k: "x" + bol_f.id, kind: "mine", id: bol_f.id, n: bol_f.name,
      motd: bol_motd(bol_f.motd), o: bol_i, fav: true, s: null,
      card: bol_o.cd || "", on: bol_o.on != null ? bol_o.on : null};
  });
  function bol_game(bol_list, bol_kind) {
    return bol_list.map(function (bol_e, bol_i) {
      return {k: bol_kind + bol_e.id, kind: bol_kind, id: bol_e.id,
              n: bol_e.name, motd: bol_motd(bol_e.motd),
              logo: bol_e.image || "", wide: bol_e.banner || "", wh: 30,
              o: bol_i, s: null, fav: bol_kind === "mine"};
    });
  }
  // A partner is one server: wherever the catalogue lists it, its own card,
  // with its own text and pictures.
  var bol_partners = bol_partnerCards(bol_snap, bol_catByHost);
  return {cat: bol_cat.map(function (bol_c) {
            return bol_partners.filter(function (bol_p) {
              return bol_catByHost[String(bol_p.pt.a).toLowerCase()] === bol_c;
            })[0] || bol_c;
          }),
          mine: bol_mine, partners: bol_partners,
          featured: bol_game(bol_snap.featured, "tp")
            .concat(bol_game(bol_snap.creators, "tp"))};
}

// --------------------------------------------------------------------------
// Joining and the player's list.

function bol_say(bol_text) {
  if (bol_toast) bol_toast(bol_text);
}
// Joining as the game's own details pane does: straight away when the
// player has turned the safety warning off, through the game's warning
// screen otherwise, which loads the server's details itself. The game only
// lets anyone press Play once those details are in, so a direct join waits
// for them too: until then they may still be another server's.
var bol_JOIN_WAIT = 2500;
var bol_joining = null;
function bol_join(bol_kind, bol_id) {
  bol_id = String(bol_id);
  if (bol_joining && bol_joining.id === bol_id && bol_joining.kd === bol_kind)
    return;
  bol_stay();
  bol_feat.hold = true;
  bol_walk();
  if (bol_ctx.load) bol_ctx.load(bol_id, bol_kind);
  if (!bol_ctx.quiet || !bol_ctx.quiet(bol_kind)) {
    bol_ctx.router.push("/online-play-warning/" + __JU__(bol_kind) + "/"
                        + bol_id);
    return;
  }
  bol_joining = {id: bol_id, kd: bol_kind,
                 timer: setTimeout(bol_go, bol_JOIN_WAIT)};
  bol_arrived();
}
// The details of the server being joined are in, or it never answered.
function bol_arrived() {
  var bol_d = bol_sb.det, bol_j = bol_joining;
  if (bol_j && bol_d && bol_d.ok && bol_d.id === bol_j.id
      && bol_d.kd === bol_j.kd) bol_go();
}
function bol_go() {
  var bol_j = bol_joining;
  bol_stay();
  if (bol_j && bol_ctx.direct) bol_ctx.direct(bol_j.kd, bol_j.id);
}
// The player left, or picked another server.
function bol_stay() {
  if (bol_joining) clearTimeout(bol_joining.timer);
  bol_joining = null;
}
function bol_add(bol_s) {
  var bol_r = bol_ctx.act("add", bol_s);
  if (bol_r && bol_r.error == null && bol_r.id != null) return bol_r.id;
  bol_say(bol_r && bol_r.error === 6 ? bol_t("alreadyAdded")
                                     : bol_t("addFailed"));
  return null;
}
function bol_play(bol_c) {
  if (!bol_c || !bol_ctx.router) return;
  if (bol_c.kind === "tp") {
    bol_join(__KD__.ThirdParty, bol_c.id);
    return;
  }
  var bol_id = bol_c.id;
  if (bol_id == null && bol_c.s) bol_id = bol_add(bol_c.s);
  if (bol_id != null) bol_join(__KD__.External, bol_id);
}
// The card a page's key names: a partner first, then the catalogue, the
// player's own servers and the game's featured ones.
function bol_findCard(bol_all, bol_key) {
  if (!bol_key) return null;
  var bol_lists = [bol_all.partners, bol_all.cat, bol_all.mine,
                   bol_all.featured];
  for (var bol_i = 0; bol_i < bol_lists.length; bol_i++) {
    for (var bol_j = 0; bol_j < bol_lists[bol_i].length; bol_j++) {
      if (String(bol_lists[bol_i][bol_j].k) === bol_key)
        return bol_lists[bol_i][bol_j];
    }
  }
  // A featured server of the game's layout, not in its featured list.
  return bol_key.slice(0, 2) === "tp" && bol_key.length > 2
    ? {k: bol_key, kind: "tp", id: bol_key.slice(2), n: "", s: null, o: 0,
       logo: "", wide: "", fav: false}
    : null;
}


// --------------------------------------------------------------------------
// The game's featured servers come with an icon only; their banner, player
// count and description are in their details, which the game loads one
// server at a time. Walked through once per session, in the background,
// one by one, only while this page is the one on screen: the game holds a
// single server's details, and a page left open behind another one is still
// alive. The game's "My servers" page joins and edits whatever server those
// details name, so a featured one loaded behind it took the place of the
// player's own.

var bol_feat = {info: {}, tried: {}, pending: null, at: 0, hold: false};
var bol_FEAT_WAIT = 6000, bol_PING_WAIT = 2500;

// A featured card with what its details told.
function bol_withDetails(bol_c) {
  var bol_i = bol_c.kind === "tp" ? bol_feat.info[bol_c.id] : null;
  if (!bol_i) return bol_c;
  var bol_out = bol_merge({}, bol_c);
  if (bol_i.img) { bol_out.wide = bol_i.img; bol_out.wh = 30; }
  if (bol_i.on != null) { bol_out.on = bol_i.on; bol_out.mx = bol_i.mx; }
  return bol_out;
}

// One step of the walk, from the details as they stand: records the server
// being loaded once its details (and ping) are in, then loads the next.
// Returns how long to wait before looking again, or 0 when done.
function bol_featStep(bol_det, bol_ids, bol_now) {
  var bol_f = bol_feat;
  if (bol_f.pending != null) {
    var bol_mine = bol_det && bol_det.ok && bol_det.id === bol_f.pending
      && bol_det.kd === __KD__.ThirdParty;
    var bol_age = bol_now - bol_f.at;
    if (bol_mine) {
      var bol_pinged = bol_det.ping > 0 || bol_age > bol_PING_WAIT;
      bol_f.info[bol_f.pending] = {
        img: bol_det.img || "",
        on: bol_det.ping > 0 && bol_det.on >= 0 ? bol_det.on : null,
        mx: bol_det.mx, desc: bol_det.desc, news: bol_det.news,
        acts: bol_det.acts};
      if (!bol_pinged) return 400;
    } else if (bol_age < bol_FEAT_WAIT) {
      return 400;
    }
    bol_f.pending = null;
  }
  for (var bol_i = 0; bol_i < bol_ids.length; bol_i++) {
    var bol_id = String(bol_ids[bol_i]);
    if (bol_f.tried[bol_id]) continue;
    if (!bol_ctx.load) return 0;
    bol_f.tried[bol_id] = 1;
    bol_f.pending = bol_id;
    bol_f.at = bol_now;
    bol_ctx.load(bol_id, __KD__.ThirdParty);
    return 400;
  }
  return 0;
}

// The details belong to someone else now: the server being loaded is left
// for the next walk.
function bol_yield() {
  if (bol_feat.pending != null) delete bol_feat.tried[bol_feat.pending];
  bol_feat.pending = null;
}
var bol_walkTimer = null;
function bol_walk() {
  clearTimeout(bol_walkTimer);
  bol_walkTimer = null;
  if (!bol_sb.shown || bol_feat.hold || bol_sb.pages) return bol_yield();
  if (!bol_full() || !bol_sb.hubs || !bol_sb.base) return;
  // Only for a row of ours: Microsoft's lists come with their pictures.
  if (!bol_msDone() || bol_sb.ms && bol_sb.ms.lists) return;
  var bol_ids = bol_left(bol_sb.base.featured).map(function (bol_c) {
    return String(bol_c.id);
  });
  var bol_before = JSON.stringify(bol_feat.info);
  var bol_wait = bol_featStep(bol_sb.det, bol_ids, Date.now());
  if (JSON.stringify(bol_feat.info) !== bol_before) bol_rebuild();
  if (bol_wait) bol_walkTimer = setTimeout(bol_walk, bol_wait);
}

// --------------------------------------------------------------------------
// Microsoft's own blocks for this page: its event banners, then its lists
// of partner and creator servers. They are the game's, drawn, opened and
// joined by it; all this file does is ask for them (bol_Reader), to know
// which there are and which servers they hold. The page waits for them a
// moment, so nothing moves under the player's pointer once it shows; without
// them (offline, or a build this cannot read them from) the game's featured
// servers get a row of ours.

var bol_MS_WAIT = 3000;
var bol_ms = {id: "ServerTab", ids: null, busy: true, failed: false,
              fabs: {}, late: false, timer: null};

// The game's id for the page: remembered, and answered with ours. A build
// whose layouts cannot be read keeps Microsoft's page when ours is off.
function bol_hubOf(bol_id) {
  if (!bol_full() && !__LAYOUT__) return bol_id;
  if (bol_id && !bol_is(bol_id)) bol_ms.id = String(bol_id);
  return bol_HUB;
}
function bol_msDone() {
  if (!__LAYOUT__ || bol_ms.failed || bol_ms.late) return true;
  if (bol_ms.busy || !bol_ms.ids || !bol_ms.ids.length) return false;
  return bol_ms.ids.every(function (bol_id) {
    var bol_v = bol_ms.fabs[bol_id];
    return bol_v && bol_v.fetchStatus >= 2;
  });
}
function bol_msList(bol_f) {
  var bol_l = bol_f.pagedExperiences && bol_f.pagedExperiences.experiences;
  return bol_l ? Array.from(bol_l) : [];
}
// The blocks that came, as {ids, lists, cards}: theirs in the order of
// their page, the first list before the event banners so that no two banners
// stand one under the other, how many lists, and a card for each server.
function bol_msBlocks() {
  var bol_out = {ids: [], lists: 0, cards: []}, bol_seen = {}, bol_list = -1;
  function bol_card(bol_x) {
    var bol_id = String(bol_x && bol_x.experienceId || "");
    if (!bol_id || bol_seen[bol_id]) return;
    bol_seen[bol_id] = 1;
    bol_out.cards.push({k: "ms" + bol_id, kind: "ms", id: bol_id, raw: bol_x,
                        n: String(bol_x.title && bol_x.title.value || ""),
                        s: null, o: bol_out.cards.length});
  }
  if (bol_ms.failed) return bol_out;
  (bol_ms.ids || []).forEach(function (bol_id) {
    var bol_v = bol_ms.fabs[bol_id];
    var bol_f = bol_v && bol_v.fetchStatus === 2 ? bol_v.fab : null;
    if (!bol_f) return;
    if (bol_f.type === "ExperienceFab") {
      if (!bol_f.experience) return;
      bol_card(bol_f.experience);
    } else {
      if (bol_list < 0) bol_list = bol_out.ids.length;
      bol_out.lists++;
      bol_msList(bol_f).forEach(bol_card);
    }
    bol_out.ids.push(bol_id);
  });
  if (bol_list > 0)
    bol_out.ids.unshift(bol_out.ids.splice(bol_list, 1)[0]);
  return bol_out;
}
// The game's featured servers no block of Microsoft's shows.
function bol_left(bol_cards_) {
  var bol_has = {};
  (bol_sb.ms ? bol_sb.ms.cards : []).forEach(function (bol_c) {
    bol_has[bol_c.id] = bol_has["n:" + bol_fold(bol_c.n)] = 1;
  });
  return bol_cards_.filter(function (bol_c) {
    return !bol_has[String(bol_c.id)] && !bol_has["n:" + bol_fold(bol_c.n)];
  });
}
// One block of Microsoft's, read and not drawn.
function bol_Reader(bol_p) {
  var bol_f = __BLOCK__ ? __BLOCK__(bol_p.id) : null;
  __R__.useEffect(function () {
    if (!bol_f) return undefined;
    return bol_f.observe(function (bol_v) {
      bol_ms.fabs[bol_p.id] = bol_v;
      bol_msNews();
    });
  }, [bol_f]);
  return null;
}
// Something of theirs came: the page is drawn anew once all of it is in.
function bol_msNews() {
  if (!bol_full()) return bol_rebuild();
  if (bol_msDone()) {
    clearTimeout(bol_ms.timer);
    // From here on whatever changes is drawn as it comes.
    bol_ms.late = true;
    bol_rebuild();
    bol_walk();
  } else if (!bol_ms.timer) {
    bol_ms.timer = setTimeout(function () {
      bol_ms.late = true;
      bol_msNews();
    }, bol_MS_WAIT);
  }
}

// --------------------------------------------------------------------------
// The player's lists, as the game gives them.

function bol_snapshot(bol_x, bol_tp) {
  var bol_ext = Array.from(bol_x.externalServerWorlds);
  var bol_partners = [];
  if (typeof __bolPromoted === "function") {
    bol_partners = __bolPromoted(bol_x).map(function (bol_e) {
      return {id: bol_e.s.id, name: bol_e.p.label, motd: bol_e.p.message,
              image: bol_e.p.icon, banner: bol_e.p.banner};
    });
    if (typeof __bolRest === "function") bol_ext = __bolRest(bol_ext);
  }
  function bol_expList(bol_list) {
    return Array.from(bol_list || []).map(function (bol_e) {
      return {id: bol_e.id, name: bol_e.name, motd: bol_e.msgOfTheDay,
              image: bol_e.image};
    });
  }
  return {
    favs: bol_ext.map(function (bol_e) {
      return {id: bol_e.id, name: bol_e.name, motd: bol_e.msgOfTheDay};
    }),
    partners: bol_partners,
    featured: bol_expList(bol_tp.featuredExperiences),
    creators: bol_expList(bol_tp.creatorExperiences)
  };
}

// The languages and game modes to pick from, as the game's dropdown takes
// them: the commonest first.
function bol_langChoices() {
  var bol_d = bol_data(), bol_out = [{value: "", label: bol_t("allLanguages")}];
  (bol_d && bol_d.langs || []).slice(0, 24).forEach(function (bol_l) {
    bol_out.push({value: bol_l[0], label: bol_langName(bol_l[0])});
  });
  return bol_out;
}
function bol_modeChoices() {
  var bol_d = bol_data(), bol_out = [{value: "", label: bol_t("allModes")}];
  (bol_d && bol_d.cats || []).slice(0, 24).forEach(function (bol_c) {
    bol_out.push({value: bol_c[0], label: bol_c[0]});
  });
  return bol_out;
}
// A language's name, alone ("French") or inside a sentence ("français").
function bol_langName(bol_code, bol_inSentence) {
  if (!bol_code) return bol_t("allLanguages");
  var bol_d = bol_data(), bol_l = (bol_d && bol_d.langs || []).filter(
    function (bol_x) { return bol_x[0] === bol_code; })[0];
  var bol_ui = bol_uiNow(), bol_names = (bol_d && bol_d.names || {})[bol_ui];
  if (!bol_l && !(bol_names && bol_names[bol_code]))
    return bol_code.toUpperCase();
  if (bol_names && bol_names[bol_code]) {
    var bol_name = bol_names[bol_code];
    return bol_inSentence && (bol_d.lower || []).indexOf(bol_ui) >= 0
      ? bol_name.toLowerCase() : bol_name;
  }
  return bol_inSentence && bol_l[3] ? bol_l[3] : bol_l[2];
}

// --------------------------------------------------------------------------
// The rows, from the cards and the search, language and mode filters: each
// with the game's list style it is drawn in, and how many it shows before
// "Show more" (0: all of them).

function bol_rowsFor(bol_all, bol_ws, bol_lg, bol_md) {
  var bol_d = bol_data() || {}, bol_out = [];
  var bol_theirs = bol_all.ms || {ids: [], lists: 0, cards: []};
  function bol_row(bol_key, bol_title, bol_cards, bol_variant, bol_limit) {
    if (bol_cards.length)
      bol_out.push({key: bol_key, title: bol_title, cards: bol_cards,
                    variant: bol_variant, limit: bol_limit || 0});
  }
  var bol_inLang = function (bol_c) {
    return (!bol_lg || (bol_c.s && bol_c.s.l === bol_lg))
      && (!bol_md || (bol_c.s && (bol_c.s.t || []).indexOf(bol_md) >= 0));
  };
  var bol_cat = bol_all.cat.filter(bol_inLang);
  var bol_any = !!(bol_lg || bol_md);
  if (bol_ws.length) {
    var bol_hits = [];
    bol_all.mine.concat(bol_theirs.cards, bol_all.featured)
      .forEach(function (bol_c) {
      if (!bol_c.s && bol_nameMatches(bol_c.n, bol_ws))
        bol_hits.push({c: bol_c, sc: 9});
    });
    // A partner the catalogue lacks; the others are among its cards.
    bol_all.partners.forEach(function (bol_c) {
      if (bol_c.s.i === bol_c.k && bol_score(bol_c.s, bol_ws) > 0)
        bol_hits.push({c: bol_c, sc: 9});
    });
    bol_cat.forEach(function (bol_c) {
      var bol_sc = bol_score(bol_c.s, bol_ws);
      if (bol_sc > 0) bol_hits.push({c: bol_c, sc: bol_sc});
    });
    // Relevance first, but a server that is down never above one that is up.
    bol_hits.sort(function (bol_a, bol_b) {
      var bol_da = bol_a.c.s && bol_a.c.s.off ? 1 : 0;
      var bol_db = bol_b.c.s && bol_b.c.s.off ? 1 : 0;
      return bol_da - bol_db || bol_b.sc - bol_a.sc
        || bol_byPlayers(bol_a.c, bol_b.c);
    });
    var bol_found = bol_hits.map(function (bol_x) { return bol_x.c; });
    bol_row("results", bol_t("results") + " · " + bol_found.length,
            bol_found, "grid", bol_PAGE);
    return bol_out;
  }
  // Every server, the ones that answered first.
  var bol_ranked = bol_cat.slice().sort(bol_byPlayers);
  if (!bol_any && bol_all.partners.length)
    bol_out.push({key: "partners", partner: true, cards: bol_all.partners});
  // Microsoft's blocks are still on their way.
  if (!bol_any && bol_all.wait) return bol_out;
  bol_row("mine", bol_t("myServers"), bol_all.mine.filter(bol_inLang),
          "grid", bol_ROW);
  if (!bol_any && bol_theirs.ids.length)
    bol_out.push({key: "theirs", theirs: bol_theirs.ids});
  // Microsoft's lists hold all of its servers: only without them.
  if (!bol_any && !bol_theirs.lists)
    bol_row("featured", bol_t("featured"), bol_all.featured, "tile-grid");
  // The game's language, Brazilian servers for Portuguese included.
  var bol_ui = bol_uiNow().split("-")[0];
  var bol_own = (bol_d.langs || []).filter(function (bol_l) {
    return bol_l[0].split("-")[0] === bol_ui;
  })[0];
  if (!bol_any && bol_ui !== "en" && bol_own)
    bol_row("local", bol_t("popularIn", [bol_langName(bol_own[0], true)]),
            bol_ranked.filter(function (bol_c) {
              return String(bol_c.s.l).split("-")[0] === bol_ui;
            }), "hero-motd", 5);
  if (bol_any) {
    var bol_title = bol_lg ? bol_t("popularIn", [bol_langName(bol_lg, true)])
                           : bol_t("popular");
    if (bol_md) bol_title += " · " + bol_md;
    bol_row("popular", bol_title + " · "
            + bol_t("count", [bol_ranked.length]), bol_ranked, "grid",
            bol_PAGE);
    return bol_out;
  }
  // One list of all of them, the most played first: "All servers" is also
  // the title of one of Microsoft's.
  bol_row("popular", bol_t("popular") + " · "
          + bol_t("count", [bol_ranked.length]), bol_ranked, "grid", bol_ROW);
  return bol_out;
}

// --------------------------------------------------------------------------
// Facets: the game's page reads every value through one, an object with
// get() and observe(); these are set from here.

function bol_facet(bol_v) {
  var bol_ls = [];
  return {
    get: function () { return bol_v; },
    observe: function (bol_f) {
      bol_ls.push(bol_f);
      bol_f(bol_v);
      return function () {
        var bol_i = bol_ls.indexOf(bol_f);
        if (bol_i >= 0) bol_ls.splice(bol_i, 1);
      };
    },
    set: function (bol_n) {
      bol_v = bol_n;
      bol_ls.slice().forEach(function (bol_f) { bol_f(bol_n); });
    }
  };
}

// The game's player counts, told again each time ours change: a page open
// when a server answers shows its players then.
var bol_beat = bol_facet(0), bol_lives = [];
function bol_pulse(bol_f) {
  if (!bol_on()) return bol_f;
  for (var bol_i = 0; bol_i < bol_lives.length; bol_i++)
    if (bol_lives[bol_i][0] === bol_f) return bol_lives[bol_i][1];
  var bol_w = {
    get: function () { return bol_f.get(); },
    observe: function (bol_cb) {
      var bol_last = null;
      var bol_offs = [
        bol_f.observe(function (bol_v) { bol_last = bol_v; bol_cb(bol_v); }),
        bol_beat.observe(function () {
          if (bol_last) bol_cb(bol_merge({}, bol_last));
        })];
      return function () {
        bol_offs.forEach(function (bol_off) { bol_off(); });
      };
    }};
  bol_lives = bol_lives.slice(-3).concat([[bol_f, bol_w]]);
  return bol_w;
}

var bol_HUB = "bol.hub";
// Whether a server's page has our "Description" section.
var bol_about = __ABOUT__ && bol_on();
var bol_NO = bol_facet(false);
// Microsoft's page as it stands, when it is the one shown.
var bol_busy = bol_facet(true), bol_bad = bol_facet(false);
// What the page shows: the filters, how far each row is opened, the
// player's lists as the game last gave them, and the blocks published.
var bol_sb = {query: "", lang: "", mode: "", open: {}, snap: null,
              used: null, base: null, all: null, det: null, hubs: 0,
              shown: false, pages: 0, ms: null, readers: null,
              ids: bol_facet(bol_full() ? ["bol.f.bar"] : []), fabs: {},
              vals: {"bol.f.bar": {type: "bol:bar"}}, sigs: {}, lays: {}};

// Ids of this file's layouts, blocks and servers ("bol.hub", "bol.f.bar",
// "bol.bol-cubecraft"), never one of the game's.
function bol_is(bol_id) {
  return typeof bol_id === "string" && bol_id.slice(0, 4) === "bol.";
}
// Pictures: the launcher's files (and those the game handed the list),
// shown as they are; the game's image hook only fetches Microsoft's.
function bol_pic(bol_path) {
  return bol_path ? "bol:" + bol_path : "";
}
function bol_img(bol_url) {
  return typeof bol_url === "string" && bol_url.slice(0, 4) === "bol:"
    ? bol_url.slice(4) : null;
}
// The game's image query's answer for one of ours, the game's otherwise:
// it answers the files it fetched, never ours, so ours is answered here
// as a fetched file. The game's query is still asked (for nothing), so
// the hooks a picture runs stay the same whoever's picture it shows.
var bol_stills = {};
function bol_still(bol_url, bol_theirs) {
  var bol_path = bol_img(bol_url);
  if (bol_path == null) return bol_theirs;
  return bol_stills[bol_path] || (bol_stills[bol_path] =
    bol_facet({fetchStatus: 2, localPath: bol_path}));
}
// The picture the game asks a color for: none of ours, it has not seen them.
function bol_tint(bol_url) {
  return __UFM__(function (bol_v) {
    return bol_img(bol_v) != null ? "" : bol_v;
  }, [], [bol_url]);
}
// One of the game's own landscapes, for a server that has no picture:
// always the same one for the same server.
function bol_stock(bol_key) {
  var bol_all = (bol_data() || {}).stock || [];
  if (!bol_all.length) return "";
  var bol_h = 0;
  String(bol_key).split("").forEach(function (bol_ch) {
    bol_h = (bol_h * 31 + bol_ch.charCodeAt(0)) % 1000003;
  });
  return bol_all[bol_h % bol_all.length];
}
function bol_merge(bol_a, bol_b) {
  for (var bol_k in bol_b || {}) bol_a[bol_k] = bol_b[bol_k];
  return bol_a;
}

// --------------------------------------------------------------------------
// Experiences: a card as the game's cards read a server.

// Players online, or null when the server did not say: what the game itself
// read once it has the server's details, else the launcher's own count.
function bol_count(bol_c) {
  var bol_d = bol_detOf(bol_c);
  if (bol_d && bol_d.ping > 0 && bol_d.on > 0) return bol_d.on;
  if (bol_c.on != null) return bol_c.on;
  var bol_s = bol_c.s;
  return bol_s && !bol_s.off && bol_s.on != null ? bol_s.on : null;
}
// A card's picture: its cover, else the card the launcher drew from its
// logo or its name, else a screenshot of it, else one of the game's own. A
// bare logo comes last: the card's wide frame cuts its top and bottom. Never
// the thin 468x60 banners of the server lists, which no frame of the game's
// shows whole.
function bol_cover(bol_c) {
  return bol_c.pt && bol_c.pt.cv || bol_c.wide || bol_c.card || bol_c.shot
    || bol_c.logo || bol_stock(bol_c.k);
}
// The line under a server's name: its categories and language, as many as
// the card has room for (the game cuts the line where the card ends).
var bol_NARROW = 27, bol_WIDE = 34;
function bol_kinds(bol_c, bol_room) {
  if (bol_c.pt) return bol_t("partners");
  var bol_s = bol_c.s;
  if (!bol_s) return "";
  var bol_ln = bol_s.l ? bol_langName(bol_s.l) : "", bol_k = [];
  (bol_s.t || []).slice(0, 3).forEach(function (bol_tag) {
    if (bol_k.concat([bol_tag], bol_ln ? [bol_ln] : []).join(", ").length
        <= bol_room) bol_k.push(bol_tag);
  });
  if (bol_ln) bol_k.push(bol_ln);
  return bol_k.join(", ");
}
function bol_exp(bol_c, bol_room) {
  if (bol_c.raw) return bol_c.raw;
  bol_room = bol_room === bol_NARROW ? bol_NARROW : bol_WIDE;
  var bol_on = bol_count(bol_c);
  var bol_key = [bol_c.k, bol_on, bol_c.wide, bol_uiNow(), bol_room].join("|");
  if (bol_c.x && bol_c.xk === bol_key) return bol_c.x;
  var bol_line = bol_on != null ? bol_t("online", [bol_compact(bol_on)])
    : bol_c.pt ? bol_c.pt.msg || bol_t("partnerTag")
    : bol_plain(bol_c.motd || "");
  bol_c.xk = bol_key;
  bol_c.x = {experienceId: "bol." + bol_c.k, linksTo: {id: "bol." + bol_c.k},
             title: {value: String(bol_c.n || "")},
             creatorName: bol_kinds(bol_c, bol_room),
             listing: {displayImage: {url: bol_pic(bol_cover(bol_c))},
                       motd: {value: bol_line}},
             description: {value: ""}, logoImage: {url: ""},
             backgroundImage: {url: ""}, activities: [], badge: {type: 0}};
  return bol_c.x;
}
// A partner's banner at the top of the page, with Play: its name in the
// frame the game keeps for a logo (16:9), a landscape of its own behind the
// whole page, and a message and text the game does not cut (it stops at 50
// and 90 characters).
function bol_heroOf(bol_c) {
  var bol_pt = bol_c.pt, bol_x = bol_merge({}, bol_exp(bol_c));
  bol_x.logoImage = {url: bol_pic(bol_pt.wm || bol_pt.bn || bol_c.logo)};
  bol_x.backgroundImage = {url: bol_pic(bol_pt.bg)};
  bol_x.description = {value: bol_pt.s || bol_clean(bol_pt.d)};
  bol_x.listing = {displayImage: bol_x.listing.displayImage,
                   motd: {value: bol_pt.msg || bol_t("partners")}};
  return {type: "ExperienceFab", variant: "feature-play", title: {value: ""},
          experience: bol_x};
}
// The page has one backdrop, the last banner's. The partner's stays: an
// event's banner is drawn without its own.
function bol_Banner(bol_p) {
  var bol_f = __UFM__(function (bol_v) {
    var bol_x = bol_v && bol_v.experience, bol_all = bol_sb.all;
    if (!bol_x || bol_is(bol_x.experienceId) || !bol_all
        || !bol_all.partners.some(function (bol_c) { return bol_c.pt.bg; }))
      return bol_v;
    return bol_merge(bol_merge({}, bol_v), {
      experience: bol_merge(bol_merge({}, bol_x), {
        backgroundImage: {url: ""}})});
  }, [], [bol_p.fab]);
  return __R__.createElement(bol_reg.base.ExperienceFab, {fab: bol_f});
}

// A line as the game's font can draw it: descriptions are pasted from
// Discord, with its markdown and emoji the font has no glyph for.
function bol_plain(bol_l) {
  return String(bol_l)
    .replace(/[\uD800-\uDBFF][\uDC00-\uDFFF]/g, "")
    .replace(/[←-⇿⌀-➿⬀-⯿️‍]/g, "")
    .replace(/<a?:\w+:\d+>/g, "")
    .replace(/\*\*|__|~~|`/g, "")
    .replace(/^\s*(?:(?:>+|[-*•](?=\s))\s*)+/, "")
    .replace(/^[\s\-|:–—]+$/, "")
    .replace(/\s{2,}/g, " ")
    .trim();
}
// A description in paragraphs, its first ones: some servers paste their
// whole forum post.
function bol_clean(bol_value) {
  var bol_out = [], bol_blank = false;
  String(bol_value || "").split("\n").forEach(function (bol_l) {
    bol_l = bol_plain(bol_l);
    if (!bol_l) {
      bol_blank = bol_out.length > 0;
      return;
    }
    if (bol_blank) bol_out.push("");
    bol_blank = false;
    bol_out.push(bol_l);
  });
  if (bol_out.length > 12) bol_out = bol_out.slice(0, 12).concat(["…"]);
  return bol_out.join("\n");
}

// --------------------------------------------------------------------------
// A server's own page, the game's: its banner, Play, its description and
// what we know of it, then a partner's news and activities, or those the
// game's details give for a server it knows.

function bol_cardOf(bol_id) {
  if (!bol_sb.all) bol_rebuild();
  return bol_sb.all && bol_is(bol_id)
    ? bol_findCard(bol_sb.all, bol_id.slice(4)) : null;
}
// The game's details of a server it knows, once loaded.
function bol_detOf(bol_c) {
  var bol_d = bol_sb.det;
  // The two lists number their servers apart: an id alone may be another's.
  return bol_c && bol_c.id != null && bol_d && bol_d.ok
    && bol_d.id === String(bol_c.id)
    && bol_d.kd === (bol_c.kind === "tp" ? __KD__.ThirdParty
                                         : __KD__.External) ? bol_d : null;
}
function bol_facts(bol_c) {
  var bol_s = bol_c.s || {}, bol_out = [];
  if (bol_s.a)
    bol_out.push(bol_t("address", [bol_s.a + (bol_s.p && bol_s.p !== 19132
                                              ? ":" + bol_s.p : "")]));
  var bol_k = (bol_s.t || []).slice(0, 5);
  if (bol_s.ln) bol_k.push(bol_s.ln);
  if (bol_k.length) bol_out.push(bol_k.join(" · "));
  if (bol_s.v) bol_out.push(bol_t("version", [bol_s.v]));
  if (bol_s.w) bol_out.push(bol_t("website", [bol_s.w]));
  if (bol_s.dc) bol_out.push(bol_t("discord", [bol_s.dc]));
  return bol_out;
}
function bol_pdpOf(bol_c) {
  if (!bol_c) return null;
  var bol_s = bol_c.s || {}, bol_pt = bol_c.pt;
  var bol_info = bol_c.kind === "tp" ? bol_feat.info[bol_c.id] || {} : {};
  var bol_det = bol_detOf(bol_c) || {};
  var bol_body = bol_clean(bol_pt ? bol_pt.d : bol_s.d || bol_det.desc
                           || bol_info.desc || bol_c.motd || "");
  // The listing site's stand-in for a server that wrote nothing.
  if (/^no description provided\.?$/i.test(bol_body)) bol_body = "";
  var bol_more = bol_facts(bol_c);
  if (bol_more.length)
    bol_body = (bol_body ? bol_body + "\n\n" : "") + bol_more.join("\n");
  var bol_news = bol_pt ? bol_pt.news : bol_det.news || bol_info.news;
  var bol_acts = bol_pt ? bol_pt.acts : bol_det.acts || bol_info.acts;
  var bol_wide = bol_pt ? bol_pt.bn : bol_c.wide || bol_c.shot
    || bol_det.img || bol_info.img || bol_stock(bol_c.k);
  var bol_msg = bol_pt ? bol_pt.msg : bol_c.motd || "";
  // Later builds show the first line or so of a description under the name,
  // and none of the rest: that one gets a section of its own (bol_About).
  var bol_first = bol_body;
  if (bol_about)
    bol_first = bol_pt && bol_pt.s
      || bol_clean(bol_s.d || bol_det.desc || bol_info.desc || "")
        .split("\n")[0];
  return {type: "ExperiencePdpFab", experiencePdp: {
    bolAbout: bol_about ? bol_body : "",
    title: {value: String(bol_c.n || bol_det.name || "")},
    // What later builds' page shows besides: a logo, in a 16:9 frame like a
    // card's (a square one would lose its top and bottom), a backdrop, who
    // runs the server and its message of the day.
    logoImage: {url: bol_pic(bol_pt ? bol_pt.wm || bol_pt.bn
                                    : bol_c.card || bol_cover(bol_c))},
    backgroundImage: {url: bol_pic(bol_pt && bol_pt.bg || bol_wide)},
    creatorName: String(bol_c.n || bol_det.name || ""),
    creatorImage: {url: bol_pic(bol_pt ? bol_pt.lg : bol_c.logo)},
    motds: bol_msg ? [{value: bol_msg}] : [],
    description: {value: bol_first},
    // A wide picture only: a logo loses its top and bottom there.
    banner: {url: bol_pic(bol_wide)},
    activities: (bol_acts || []).map(function (bol_a) {
      return {title: {value: String(bol_a.t || "")},
              subtitle: {value: String(bol_a.st || "")},
              description: {value: bol_clean(bol_a.d)},
              image: {url: bol_pic(bol_a.img)}};
    }),
    news: bol_news ? {title: {value: bol_pt && bol_pt.nt || ""},
                      description: {value: bol_clean(bol_news)}}
                   : undefined}};
}

// --------------------------------------------------------------------------
// The blocks of the page, published to the facets the game reads.

// Microsoft's page with the partners' banner above it: nothing of it is
// changed, moved or left out, and while it loads, or when it does not come,
// the game says so as it always does.
function bol_guests() {
  var bol_ids = bol_ms.ids || [];
  bol_bad.set(bol_ms.failed || !bol_ms.busy && !bol_ids.length);
  bol_busy.set(bol_ms.busy);
  if (!bol_ids.length) return [];
  return bol_sb.all.partners.map(function (bol_c) {
    return {id: "bol.f.hero." + bol_c.k, fab: bol_heroOf(bol_c)};
  }).concat(bol_ids.map(function (bol_id) { return {id: bol_id}; }));
}
function bol_blocks() {
  if (!bol_full()) return bol_guests();
  var bol_out = [{id: "bol.f.bar", fab: {type: "bol:bar"}}];
  if (!bol_sb.all) return bol_out;
  var bol_ws = bol_words(bol_sb.query);
  var bol_rows = bol_rowsFor(bol_sb.all, bol_ws, bol_sb.lang, bol_sb.mode);
  if (!bol_rows.length && !bol_sb.all.wait)
    bol_out.push({id: "bol.f.note", fab: {
      type: "bol:note", text: bol_ws.length || bol_sb.lang || bol_sb.mode
        ? bol_t("noMatch") : bol_t("listUnavailable")}});
  bol_rows.forEach(function (bol_r) {
    if (bol_r.theirs) {
      bol_r.theirs.forEach(function (bol_id) { bol_out.push({id: bol_id}); });
      return;
    }
    if (bol_r.partner) {
      bol_r.cards.forEach(function (bol_c) {
        bol_out.push({id: "bol.f.hero." + bol_c.k, fab: bol_heroOf(bol_c)});
      });
      return;
    }
    var bol_n = bol_r.limit ? Math.max(bol_r.limit, bol_sb.open[bol_r.key] || 0)
                            : bol_r.cards.length;
    var bol_shown = bol_r.cards.slice(0, bol_n);
    // A row holds a handful; opened, it goes on as the grid.
    var bol_style = bol_r.limit && bol_n > bol_r.limit ? "grid"
                                                       : bol_r.variant;
    var bol_room = bol_style === "grid" ? bol_WIDE : bol_NARROW;
    bol_out.push({id: "bol.f.l." + bol_r.key, fab: {
      type: "ExperienceListFab", variant: bol_style,
      title: {value: bol_r.title},
      pagedExperiences: {experiences: bol_shown.map(function (bol_c) {
        return bol_exp(bol_c, bol_room);
      })}}});
    if (bol_r.limit)
      bol_out.push({id: "bol.f.more." + bol_r.key, fab: {
        type: "bol:more", list: bol_r.key, shown: bol_shown.length,
        left: bol_r.cards.length - bol_shown.length}});
  });
  return bol_out;
}

// What a block looks like, to republish only the ones that changed.
function bol_sig(bol_f) {
  if (!bol_f) return "";
  var bol_list = bol_f.pagedExperiences;
  if (!bol_list) return JSON.stringify(bol_f);
  return [bol_f.type, bol_f.variant, bol_f.title.value].concat(
    bol_list.experiences.map(function (bol_e) {
      return bol_e.experienceId + "\t" + bol_e.title.value + "\t"
        + bol_e.creatorName + "\t" + bol_e.listing.motd.value + "\t"
        + bol_e.listing.displayImage.url;
    })).join("\n");
}
function bol_set(bol_id, bol_f) {
  bol_sb.vals[bol_id] = bol_f;
  var bol_s = bol_sig(bol_f);
  if (bol_sb.sigs[bol_id] === bol_s) return;
  bol_sb.sigs[bol_id] = bol_s;
  if (bol_sb.fabs[bol_id])
    bol_sb.fabs[bol_id].set({fetchStatus: bol_f ? 2 : 3, fab: bol_f});
}
// The block the game asks for: its facet, made once and kept up to date.
function bol_fab(bol_id) {
  var bol_f = bol_sb.fabs[bol_id];
  if (!bol_f) {
    var bol_v = bol_id.slice(0, 8) === "bol.pdp."
      ? bol_pdpOf(bol_cardOf("bol." + bol_id.slice(8))) : bol_sb.vals[bol_id];
    bol_sb.vals[bol_id] = bol_v;
    bol_sb.sigs[bol_id] = bol_sig(bol_v);
    bol_f = bol_sb.fabs[bol_id] = bol_facet({fetchStatus: bol_v ? 2 : 3,
                                             fab: bol_v || null});
  }
  return bol_f;
}
function bol_pages() {
  for (var bol_id in bol_sb.fabs) {
    if (bol_id.slice(0, 8) === "bol.pdp.")
      bol_set(bol_id, bol_pdpOf(bol_cardOf("bol." + bol_id.slice(8))));
  }
}
function bol_rebuild() {
  if (!bol_sb.snap) return;
  if (bol_sb.used !== bol_sb.snap) {
    bol_sb.used = bol_sb.snap;
    bol_sb.base = bol_cards(bol_sb.snap);
  }
  var bol_b = bol_sb.base;
  bol_sb.ms = bol_msBlocks();
  bol_sb.all = {cat: bol_b.cat, mine: bol_b.mine, partners: bol_b.partners,
                ms: bol_sb.ms, wait: !bol_msDone(),
                featured: bol_left(bol_b.featured).map(bol_withDetails)};
  var bol_ids = [];
  bol_blocks().forEach(function (bol_x) {
    bol_ids.push(bol_x.id);
    if (bol_x.fab) bol_set(bol_x.id, bol_x.fab);
  });
  bol_show(bol_ids);
  bol_pages();
}
// Gives the page its blocks. The game draws them in place, block n where
// block n was, and for one frame draws a new block with the component of
// the one it replaces, which the game's banner does not survive. So the
// blocks from the first one that changes are first taken away, then the
// new ones put back on the next frame.
var bol_showing = null;
function bol_show(bol_ids) {
  clearTimeout(bol_showing);
  var bol_old = bol_sb.ids.get(), bol_same = 0;
  while (bol_same < bol_old.length && bol_same < bol_ids.length &&
         bol_old[bol_same] === bol_ids[bol_same]) bol_same++;
  if (bol_same === bol_old.length && bol_same === bol_ids.length) return;
  if (bol_same === bol_old.length) { bol_sb.ids.set(bol_ids); return; }
  bol_sb.ids.set(bol_old.slice(0, bol_same));
  bol_showing = setTimeout(function () { bol_sb.ids.set(bol_ids); }, 0);
}
var bol_typing = null;
function bol_soon() {
  clearTimeout(bol_typing);
  bol_typing = setTimeout(bol_rebuild, 150);
}

// --------------------------------------------------------------------------
// The game's hooks: the page's layout, its blocks, its pictures, its cards.

// The game's layout hook, for one of our layouts. Called where the game
// calls its own, so it may read the player's lists and the game's join
// and details facets: the same hooks for the page and a server's page.
function bol_layout(bol_id) {
  bol_hooks(bol_id);
  var bol_l = bol_sb.lays[bol_id];
  if (!bol_l)
    bol_l = bol_sb.lays[bol_id] = {
      fabIds: bol_id === bol_HUB ? bol_sb.ids
                                 : bol_facet(["bol.pdp." + bol_id.slice(4)]),
      isLoading: bol_id === bol_HUB && !bol_full() ? bol_busy : bol_NO,
      hasError: bol_id === bol_HUB && !bol_full() ? bol_bad : bol_NO};
  return bol_l;
}
function bol_hooks(bol_id) {
  var bol_R = __R__, bol_me = bol_R.useRef(null);
  if (!bol_me.current) bol_me.current = {};
  var bol_cx = bol_me.current, bol_hub = bol_id === bol_HUB;
  var bol_ext = __USF__(__EXT__), bol_tp = __USF__(__TP__);
  var bol_snap = __UFM__(function (bol_x, bol_y) {
    return bol_snapshot(bol_x, bol_y);
  }, [], [bol_ext, bol_tp]);
  // Writes go through the live list object, as the game's own form does:
  // it answers null on success and an error code otherwise.
  bol_cx.act = __UFC__(function (bol_x) {
    return function (bol_op, bol_s, bol_id_) {
      if (bol_op === "remove")
        return {error: bol_x.removeExternalServerWorld(parseInt(bol_id_))};
      var bol_err = bol_x.addExternalServerWorld(bol_s.n, bol_s.a, bol_s.p);
      return {error: bol_err, id: bol_x.addedServerId};
    };
  }, [], [bol_ext]);
  var bol_det = __USF__(__DET__);
  bol_cx.load = __UFC__(function (bol_v) {
    return function (bol_id_, bol_kind) {
      bol_v.loadNetworkWorldDetails(String(bol_id_), bol_kind);
    };
  }, [], [bol_det]);
  var bol_joiner = __USF__(__JOINER__), bol_opts = __USF__(__NOTIF__);
  bol_cx.direct = __UFC__(function (bol_j) {
    return function (bol_kind, bol_id_) {
      if (bol_kind === __KD__.External)
        bol_j.joinExternalServer(String(bol_id_));
      else bol_j.joinThirdPartyServer(String(bol_id_));
    };
  }, [], [bol_joiner]);
  // Whether the player turned the safety warning off for this kind.
  bol_cx.quiet = __UFC__(function (bol_o) {
    return function (bol_kind) {
      return !!(bol_kind === __KD__.External
                ? bol_o.doNotShowMultiplayerIpSafetyWarning
                : bol_o.doNotShowMultiplayerOnlineSafetyWarning);
    };
  }, [], [bol_opts]);
  bol_cx.router = __ROUTER__();
  // What the details hold: for the featured servers' walk, and for the
  // page of a server the game knows.
  var bol_detNow = __UFM__(function (bol_v) {
    var bol_n = bol_v.networkDetails || {};
    return {ok: !!bol_v.hasLoadedDetails,
            id: bol_n.id == null ? "" : String(bol_n.id), kd: bol_n.type,
            img: bol_n.imagePath || "", on: bol_n.playerCount,
            mx: bol_n.capacity, ping: bol_n.pingStatus || 0,
            name: String(bol_n.name || bol_n.title || ""),
            desc: String(bol_n.description || ""),
            news: String(bol_n.newsDescription || ""),
            acts: Array.from(bol_n.activities || []).map(function (bol_a) {
              return {t: String(bol_a.title || ""),
                      st: String(bol_a.subtitle || ""),
                      d: String(bol_a.description || ""),
                      img: String(bol_a.imagePath || "")};
            })};
  }, [], [bol_det]);
  // Microsoft's layout for this page, which ours stands in for.
  var bol_lay = __LAYOUT__ ? __LAYOUT__(bol_ms.id) : null;
  // Whether this page is the one on screen. A build that does not tell
  // gets no walk: the featured cards then keep their icon.
  var bol_seen = __SHOWN__ ? __SHOWN__() : null;
  // The game's language, followed live.
  var bol_loc = __LOCALE__ ? bol_R.useContext(__LOCALE__) : null;
  var bol_code = bol_uiOf(bol_loc && bol_loc.locale);
  if (bol_code !== bol_uiNow() || !bol_cur) bol_localize(bol_code);
  bol_R.useEffect(function () {
    bol_ctxs.push(bol_cx);
    bol_ctx = bol_cx;
    if (bol_hub) bol_sb.hubs++;
    else bol_sb.pages++;
    return function () {
      var bol_i = bol_ctxs.indexOf(bol_cx);
      if (bol_i >= 0) bol_ctxs.splice(bol_i, 1);
      if (bol_ctxs.length) bol_ctx = bol_ctxs[bol_ctxs.length - 1];
      if (bol_hub) bol_sb.hubs--;
      else bol_sb.pages--;
      if (!bol_sb.hubs && !bol_sb.pages) bol_stay();
      bol_walk();
    };
  }, []);
  bol_R.useEffect(function () {
    if (!bol_hub || !bol_seen) return undefined;
    var bol_off = bol_seen.observe(function (bol_v) {
      bol_sb.shown = bol_v === true;
      if (bol_sb.shown) bol_feat.hold = false;
      bol_walk();
    });
    return function () {
      bol_off();
      bol_sb.shown = false;
      bol_walk();
    };
  }, [bol_seen]);
  bol_R.useEffect(function () {
    if (!bol_hub || !bol_lay) return undefined;
    var bol_offs = [
      bol_lay.fabIds.observe(function (bol_v) {
        bol_ms.ids = Array.from(bol_v || []).map(String);
        if (bol_sb.readers) bol_sb.readers(bol_ms.ids);
        bol_msNews();
      }),
      bol_lay.isLoading.observe(function (bol_v) {
        bol_ms.busy = bol_v === true;
        bol_msNews();
      }),
      bol_lay.hasError.observe(function (bol_v) {
        bol_ms.failed = bol_v === true;
        bol_msNews();
      })];
    bol_msNews();
    return function () {
      bol_offs.forEach(function (bol_off) { bol_off(); });
    };
  }, [bol_lay && bol_lay.fabIds, bol_hub]);
  bol_R.useEffect(function () {
    return bol_snap.observe(function (bol_v) {
      bol_sb.snap = bol_v;
      bol_rebuild();
    });
  }, [bol_snap]);
  bol_R.useEffect(function () {
    return bol_detNow.observe(function (bol_v) {
      bol_sb.det = bol_v;
      bol_arrived();
      bol_pages();
      bol_beat.set(bol_beat.get() + 1);
      bol_walk();
    });
  }, [bol_detNow]);
  bol_R.useEffect(function () { bol_rebuild(); }, [bol_code]);
  // The page of a server the game knows: its details, loaded.
  bol_R.useEffect(function () {
    var bol_c = bol_hub ? null : bol_cardOf(bol_id);
    if (!bol_c || bol_c.id == null || !bol_cx.load) return;
    bol_cx.load(String(bol_c.id), bol_c.kind === "tp" ? __KD__.ThirdParty
                                                      : __KD__.External);
  }, [bol_id]);
}

// The game's block hooks call these for our ids.
var bol_reg = null;
function bol_registry(bol_base) {
  if (bol_reg && bol_reg.base === bol_base) return bol_reg.r;
  var bol_r = bol_merge({}, bol_base);
  bol_r["bol:bar"] = bol_Bar;
  bol_r["bol:more"] = bol_More;
  bol_r["bol:note"] = bol_Note;
  if (bol_base.ExperienceFab && bol_full()) bol_r.ExperienceFab = bol_Banner;
  bol_reg = {base: bol_base, r: bol_r};
  return bol_r;
}
// A card or a banner's button pressed: true when it was ours, after
// opening its page or, from a banner, joining it.
function bol_tap(bol_e, bol_playNow) {
  if (!bol_on() || !bol_e || !bol_is(bol_e.experienceId)) return false;
  var bol_id = bol_e.experienceId;
  if (bol_playNow) bol_play(bol_cardOf(bol_id));
  else if (bol_ctx.router)
    bol_ctx.router.push("/play/servers/experience/" + bol_id + "/" + bol_id);
  return true;
}
// Play on a server's page.
function bol_pdpPlay(bol_id, bol_theirs) {
  if (!bol_on() || !bol_is(bol_id)) return bol_theirs;
  return function () { bol_play(bol_cardOf(bol_id)); };
}
// The players a server's page shows.
function bol_counts(bol_list, bol_id) {
  if (!bol_on() || !bol_is(bol_id)) return bol_list;
  var bol_c = bol_cardOf(bol_id), bol_n = bol_c ? bol_count(bol_c) : null;
  return bol_n != null ? [{experienceId: bol_id, playerCount: bol_n}] : [];
}

// --------------------------------------------------------------------------
// Our own blocks: the search bar, "Show more" and a line of text, made of
// the game's text field, buttons and text.

// The window's size class where this build has no hook for it.
function bol_wide() {
  return "desktop";
}

function bol_Bar() {
  var bol_R = __R__, bol_h = bol_R.createElement;
  var bol_field = __UFS__(bol_sb.query);
  var bol_tick = bol_R.useState(0);
  var bol_msg = bol_R.useState("");
  var bol_read = bol_R.useState(bol_ms.ids || []);
  bol_toast = bol_msg[1];
  bol_sb.readers = bol_read[1];
  bol_R.useEffect(function () {
    if (!bol_msg[0]) return undefined;
    var bol_timer = setTimeout(function () { bol_msg[1](""); }, 4000);
    return function () { clearTimeout(bol_timer); };
  }, [bol_msg[0]]);
  var bol_onType = bol_R.useCallback(function (bol_v) {
    bol_field[1](bol_v);
    bol_sb.query = String(bol_v == null ? "" : bol_v);
    delete bol_sb.open.results;
    bol_soon();
  }, []);
  function bol_pick(bol_key) {
    return function (bol_v) {
      bol_sb[bol_key] = String(bol_v == null ? "" : bol_v);
      bol_sb.open = {};
      bol_tick[1](function (bol_n) { return bol_n + 1; });
      bol_rebuild();
    };
  }
  var bol_narrow = __SIZE__() === "narrow";
  function bol_cell(bol_grow, bol_first, bol_kid) {
    return bol_h("div", {style: bol_narrow
      ? {marginTop: bol_first ? 0 : "1rem"}
      : {flexGrow: bol_grow, flexShrink: 1, flexBasis: 0,
         marginLeft: bol_first ? 0 : "1rem"}}, bol_kid);
  }
  return bol_h("div", {style: {display: "flex", flexDirection: "column"}},
    bol_h("div", {style: {display: "flex",
                          flexDirection: bol_narrow ? "column" : "row"}},
      bol_cell(5, true, bol_h(__TEXTFIELD__, {
        label: bol_t("search"), value: bol_field[0],
        placeholder: bol_t("searchPlaceholder"), onChange: bol_onType})),
      bol_cell(3, false, bol_h(__DROPDOWN__, {
        label: bol_t("language"), options: bol_langChoices(),
        value: bol_sb.lang, onChange: bol_pick("lang")})),
      bol_cell(3, false, bol_h(__DROPDOWN__, {
        label: bol_t("gameMode"), options: bol_modeChoices(),
        value: bol_sb.mode, onChange: bol_pick("mode")}))),
    bol_msg[0] ? bol_h("div", {style: {marginTop: "1rem"}},
                       bol_h(__TEXT__, {type: "body"}, bol_msg[0])) : null,
    bol_read[0].map(function (bol_id) {
      return bol_h(bol_Reader, {key: bol_id, id: bol_id});
    }),
    bol_h(__SPACER__, {size: 7}));
}

function bol_More(bol_p) {
  var bol_h = __R__.createElement;
  return bol_h(__UNWRAP__, {data: bol_p.fab}, function (bol_f) {
    if (!bol_f || !(bol_f.left > 0)) return null;
    return bol_h("div", {style: {display: "flex", flexDirection: "column",
                                 alignItems: "flex-end",
                                 marginTop: "-1.6rem"}},
      bol_h("div", {style: {width: "24rem", maxWidth: "50%"}},
        bol_h(__BUTTON__, {
          variant: "secondary", inputLegend: bol_t("showMore"),
          onClick: function () {
            bol_sb.open[bol_f.list] = bol_f.shown + bol_PAGE;
            bol_rebuild();
          }}, bol_t("showMore"))),
      bol_h(__SPACER__, {size: 7}));
  });
}

// "Description" on the page of one of our servers: all of it, and what we
// know of the server, under the game's own heading.
function bol_About(bol_p) {
  var bol_h = __R__.createElement, bol_tr = __TRANSLATE__("PlayScreen.serverTab");
  return bol_h(__UNWRAP__, {data: bol_p.pdp}, function (bol_v) {
    var bol_text = bol_v && bol_v.bolAbout;
    if (!bol_text) return null;
    var bol_title = bol_tr.t(".ServerDescription.title");
    var bol_lines = bol_h(bol_Paras, {
      text: bol_facet(bol_text), as: function (bol_l) {
        return bol_h(__TEXT__, {type: "paragraphs", variant: "dimmer",
                                overflowWrap: "break-word"}, bol_l.children);
      }});
    return bol_h("div", null,
      bol_h(__HEADING__, {title: bol_title}),
      bol_h(__SPACER__, {size: 1}),
      bol_h(__FOCUS__, {className: __FOCUSCLASS__, classNameFocused: __FOCUSED__,
                        narrationText: bol_title + " . " + bol_text,
                        inputLegend: false},
            bol_lines, bol_h(__OUTLINE__, {interactive: false})),
      bol_h(__SPACER__, {size: 7}));
  });
}

// A server's description on its page, a line of the game's text per line
// and a gap between paragraphs: the game's own puts it all on one line.
function bol_Paras(bol_p) {
  var bol_R = __R__, bol_h = bol_R.createElement;
  return bol_h(__UNWRAP__, {data: bol_p.text}, function (bol_v) {
    var bol_out = [];
    String(bol_v || "").split(/\n\s*\n/).forEach(function (bol_para, bol_i) {
      if (bol_i) bol_out.push(bol_h(__SPACER__, {key: "g" + bol_i, size: 3}));
      bol_para.split("\n").forEach(function (bol_l, bol_j) {
        bol_out.push(bol_h(bol_p.as, {key: bol_i + "." + bol_j}, bol_l));
      });
    });
    return bol_h(bol_R.Fragment, null, bol_out);
  });
}

function bol_Note(bol_p) {
  var bol_h = __R__.createElement;
  return bol_h(__UNWRAP__, {data: bol_p.fab}, function (bol_f) {
    return bol_h("div", {style: {display: "flex", flexDirection: "column",
                                 alignItems: "center"}},
      bol_h(__TEXT__, {type: "body", variant: "dimmer"},
            bol_f && bol_f.text || ""),
      bol_h(__SPACER__, {size: 7}));
  });
}
