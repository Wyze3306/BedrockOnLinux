"""bol.webview — WebKitGTK for xodus-cli on hosts that ship none.

xodus-cli links wry/tao unconditionally, so ``libwebkit2gtk-4.1.so.0`` has to
be loadable before its ``main()`` runs. That makes WebKitGTK a hard dependency
of *everything* the launcher asks Xodus for: the Microsoft sign-in window, the
game download, and ``xodus-cli run``, which starts every Store-installed game
because its executable stays encrypted on disk.

Distributions package that library, so the ordinary case is to use the host's.
Immutable images are the problem: SteamOS ships no WebKitGTK, and installing
one means disabling the read-only rootfs and losing it again at the next OS
update (issue #184). For those hosts the launcher fetches the closure of that
stack — built by .github/workflows/build-xodus.yml from the same pinned Debian
snapshot as xodus-cli itself — and runs the binary against it.

Two details make the bundle work anywhere:

* WebKitGTK spawns ``WebKitWebProcess`` and ``WebKitNetworkProcess`` from a
  directory that is compiled into the library. ``WEBKIT_EXEC_PATH`` only
  overrides it in developer builds, so the launcher rewrites that literal in
  its own copy to a short path under XDG_RUNTIME_DIR and links the helpers
  there. The replacement has to fit in the original literal, which is why it
  cannot simply point back into the bundle.
* Everything else WebKit looks up by path — the injected bundle, the GIO TLS
  backend, the pixbuf loaders, the GSettings schemas — is redirected with
  environment variables that are set for xodus-cli alone.

Whichever library ends up being used, it is asked for the settings that keep
that window alive on someone else's desktop: no DMABUF renderer, which is how it
dies on a good many Wayland compositors (issue #186), no painting on the
graphics card and no font cache another program wrote, which both leave it
white (issue #550), and no accessibility bus, whose text interface aborts the
web process outright (issue #236). No one renderer draws on every machine, so
the window is also looked at once its page has loaded, and opened again with
WebKitGTK's own choice when nothing of the page shows (issue #585).
"""
# SPDX-License-Identifier: MIT

import ctypes
import ctypes.util
import hashlib
import mmap
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from pathlib import Path
from xml.sax.saxutils import escape

from . import hostarch
from .archive import safe_extract_tar
from .config import (
    CACHE,
    WEBKIT_DRAWS_WITHOUT_EGL,
    XODUS_REV,
    XODUS_WEBVIEW_ARM64_EXEC_DIR,
    XODUS_WEBVIEW_ARM64_SHA256,
    XODUS_WEBVIEW_DIR,
    XODUS_WEBVIEW_EXEC_DIR,
    XODUS_WEBVIEW_REV,
    XODUS_WEBVIEW_SHA256,
)
from .log import BolError, info, ok, warn
from .util import (
    AssetMissing,
    DownloadNotSaved,
    download,
    download_failure_reason,
    download_first,
    env_flag,
    files_url,
    https_proxy_in_use,
    install_lock,
    release_asset_url,
)

# The GUI and the game launch both ask several times per run whether the host
# can load the binary; the answer cannot change while the launcher lives.
_HOST_PROBE = {}

ASSET = f"xodus-webview-{XODUS_WEBVIEW_REV}.tar.xz"
# The aarch64 runtime for the aarch64 xodus-cli (#250), published beside it
# (before the launcher's file store, under xodus-<XODUS_REV>-aarch64). Its
# marker carries the suffix, so the x86-64 runtime an earlier launcher
# unpacked here is replaced.
ARM64_SUFFIX = "-aarch64"
ARM64_ASSET = f"xodus-webview-{XODUS_WEBVIEW_REV}{ARM64_SUFFIX}.tar.xz"


def _arm64():
    """Whether the runtime has to be the aarch64 one: wherever xodus-cli is
    (bol.hostarch.native_helpers), since it loads the library itself."""
    return hostarch.native_helpers()


def _exec_dir():
    """The helper directory compiled into the runtime's library."""
    return XODUS_WEBVIEW_ARM64_EXEC_DIR if _arm64() else XODUS_WEBVIEW_EXEC_DIR


def _pinned_sha256():
    return XODUS_WEBVIEW_ARM64_SHA256 if _arm64() else XODUS_WEBVIEW_SHA256


# Written by scripts/build-xodus-webview.sh; the loader cache stores absolute
# module paths, which only exist once the bundle is unpacked here.
_PLACEHOLDER = "@BOL_WEBVIEW@"
_HELPERS = ("WebKitWebProcess", "WebKitNetworkProcess", "WebKitGPUProcess")
_WEBKIT_LIB = "lib/libwebkit2gtk-4.1.so.0"
# Set for xodus-cli only. Kept here so the generated launch wrapper can put the
# game's environment back exactly as it found it.
_VARS = ("LD_LIBRARY_PATH", "WEBKIT_INJECTED_BUNDLE_PATH", "GIO_EXTRA_MODULES",
         "GDK_PIXBUF_MODULE_FILE", "GSETTINGS_SCHEMA_DIR", "GTK_PATH",
         "GTK_MODULES", "GTK_IM_MODULE")

_PACKAGES = (("apt-get", "libwebkit2gtk-4.1-0"), ("dnf", "webkit2gtk4.1"),
             ("pacman", "webkit2gtk-4.1"), ("zypper", "libwebkit2gtk-4_1-0"))

# ld.so, when the C library is older than a binary was linked against:
# "…/libc.so.6: version `GLIBC_2.39' not found (required by …/xodus-cli)".
# Up to 64d39eb87a56-p11, xodus-cli was built on the same Debian snapshot as
# the bundled runtime, so no WebKitGTK -- the host's or the bundle's -- could
# get it past that (#264). From -p14 it is linked against glibc 2.31 and the
# object named is the bundle's, whose glibc floor a host WebKitGTK sidesteps.
_GLIBC_TOO_OLD = re.compile(
    r"(?<!weak )version [`']GLIBC_(\d+(?:\.\d+)+)' not found")
_GLIBC_REQUIRED_BY = re.compile(
    r"(?<!weak )version [`']GLIBC_\d+(?:\.\d+)+' not found "
    r"\(required by ([^)\n]+)\)")

# WebKitGTK composites into a DMABUF buffer and hands that to the display
# server. Where the handoff is refused the connection is torn down instead of
# degraded: the sign-in window disappears the moment it is created and the
# launcher only gets "Gdk-Message: Error 71 (Protocol error) dispatching to
# Wayland display" to show for it -- reported on KDE Plasma and GNOME alike,
# and it takes the Minecraft download down with it since nobody can sign in
# (issue #186). Turning it off falls back to shared-memory rendering, which for
# one login page costs nothing anybody can measure, so it is not worth making
# conditional on a compositor or a driver we would have to guess at.
_RENDERER = "WEBKIT_DISABLE_DMABUF_RENDERER"

# From 2.46 on, WebKitGTK paints with Skia, on the graphics card when it can.
# On AMD's RDNA4 cards (RX 9060/9070) nothing of what it paints that way shows
# up: the page runs behind an empty window, with the DMABUF renderer or
# without it, and with this it is drawn (block/buzz#2643, same card family,
# distribution and desktop as #550). The processor paints a login page just
# as well.
_PAINT = "WEBKIT_SKIA_ENABLE_CPU_RENDERING"

# Those two draw where WebKitGTK's own choice shows nothing, and two reports
# read the other way round, both from Linux Mint on X11: a window that stays
# white with its page loaded (#585), and one that showed the page as soon as
# xodus-cli ran without the launcher's environment (#366). Nothing that can be
# asked before the window opens tells the machines apart. What can be done is
# to look: see WindowWatch, and draw_differently() for the change. It holds
# for the rest of the session, so the next sign-in starts from the renderer
# that drew.
_DRAWING = {"webkit": False}

# What is in the window of process argv[1], read from the X server the way a
# screenshot is: "#ffffff" when one colour fills it, "drawn" when not. The
# edges are left out, for a title bar or a border drawn by GTK itself. Any
# other end than exit code 0 means it cannot be told: no X server, a Wayland
# window, one that is minimized. It runs in a Python of its own because an X
# error -- the window may close at any moment -- ends the process by default,
# and the handler that prevents it is one per process.
_WINDOW_PROBE = """
import ctypes
import sys
from ctypes import POINTER, byref, c_char_p, c_int, c_long, c_uint, c_ulong
from ctypes import c_void_p


class Image(ctypes.Structure):
    _fields_ = [("width", c_int), ("height", c_int), ("xoffset", c_int),
                ("format", c_int), ("data", c_void_p), ("byte_order", c_int),
                ("bitmap_unit", c_int), ("bitmap_bit_order", c_int),
                ("bitmap_pad", c_int), ("depth", c_int),
                ("bytes_per_line", c_int), ("bits_per_pixel", c_int)]


HANDLER = ctypes.CFUNCTYPE(c_int, c_void_p, c_void_p)
ignore = HANDLER(lambda display, event: 0)
ints, uints, longs = POINTER(c_int), POINTER(c_uint), POINTER(c_ulong)
x = ctypes.CDLL("libX11.so.6")
x.XSetErrorHandler.argtypes = [HANDLER]
x.XSetErrorHandler.restype = c_void_p
x.XOpenDisplay.argtypes = [c_char_p]
x.XOpenDisplay.restype = c_void_p
x.XDefaultRootWindow.argtypes = [c_void_p]
x.XDefaultRootWindow.restype = c_ulong
x.XInternAtom.argtypes = [c_void_p, c_char_p, c_int]
x.XInternAtom.restype = c_ulong
x.XGetWindowProperty.argtypes = [
    c_void_p, c_ulong, c_ulong, c_long, c_long, c_int, c_ulong, longs, ints,
    longs, longs, POINTER(longs)]
x.XGetGeometry.argtypes = [
    c_void_p, c_ulong, longs, ints, ints, uints, uints, uints, uints]
x.XTranslateCoordinates.argtypes = [
    c_void_p, c_ulong, c_ulong, c_int, c_int, ints, ints, longs]
x.XGetImage.argtypes = [
    c_void_p, c_ulong, c_int, c_int, c_uint, c_uint, c_ulong, c_int]
x.XGetImage.restype = POINTER(Image)


def numbers(window, name):
    kind, form, count, rest = c_ulong(), c_int(), c_ulong(), c_ulong()
    data = longs()
    failed = x.XGetWindowProperty(
        display, window, x.XInternAtom(display, name, 0), 0, 4096, 0, 0,
        byref(kind), byref(form), byref(count), byref(rest), byref(data))
    if failed or not data or form.value != 32:
        return []
    return [data[i] & 0xffffffff for i in range(count.value)]


def size(window):
    parent, left, top = c_ulong(), c_int(), c_int()
    wide, high, border, depth = c_uint(), c_uint(), c_uint(), c_uint()
    if not x.XGetGeometry(display, window, byref(parent), byref(left),
                          byref(top), byref(wide), byref(high),
                          byref(border), byref(depth)):
        return 0, 0
    return wide.value, high.value


def colour(window):
    wide, high = size(window)
    across, down = size(root)
    left, top, child = c_int(), c_int(), c_ulong()
    x.XTranslateCoordinates(display, window, root, 0, 0, byref(left),
                            byref(top), byref(child))
    # Only what is on the screen can be read.
    x0 = max(wide * 5 // 100, -left.value)
    x1 = min(wide * 95 // 100, across - left.value)
    y0 = max(high * 15 // 100, -top.value)
    y1 = min(high * 95 // 100, down - top.value)
    if x1 - x0 < 100 or y1 - y0 < 100:
        return None
    image = x.XGetImage(display, window, x0, y0, x1 - x0, y1 - y0,
                        0xffffffff, 2)
    if not image:
        return None
    image = image.contents
    if image.bits_per_pixel != 32 or image.byte_order or not image.data:
        return None
    line = image.bytes_per_line
    pixels = ctypes.string_at(image.data, line * image.height)
    for y in range(image.height):
        row = pixels[y * line:y * line + image.width * 4]
        # Blue, green, red; the fourth byte means nothing.
        for part in range(3):
            if row[part::4] != pixels[part:part + 1] * image.width:
                return "drawn"
    return "#%02x%02x%02x" % (pixels[2], pixels[1], pixels[0])


x.XSetErrorHandler(ignore)
display = x.XOpenDisplay(None)
if not display:
    sys.exit(1)
root = x.XDefaultRootWindow(display)
for window in numbers(root, b"_NET_CLIENT_LIST"):
    if numbers(window, b"_NET_WM_PID") == [int(sys.argv[1])]:
        found = colour(window)
        if found:
            print(found)
            sys.exit(0)
sys.exit(2)
"""
_FLAT_COLOUR = re.compile(r"#[0-9a-f]{6}")

# A Flatpak runtime reads the font caches of the host's programs, which it
# finds under /run/host. Its fontconfig refuses a cache older than its own
# format and takes any newer one for its own: Chrome 154, Brave and others
# bundle a fontconfig that writes such caches in ~/.cache/fontconfig, under
# the older format's file names too. WebKitGTK then walks the list of font
# families for ever, before it has loaded anything: a white window, one
# processor core at 100 %, and no "Sign-in page loaded" in the log (#550;
# OrcaSlicer/OrcaSlicer#16576, Stremio/stremio-linux-shell#172).
#
# So the sign-in is given the runtime's font configuration without those two
# directories. The fonts are the same ones; their cache is the one fontconfig
# keeps in xodus-cli's own home, written by the library that reads it. Outside
# a Flatpak that is already the only one it reads (bol.xodus._xdg_dirs).
_FONTS = "FONTCONFIG_FILE"
_FONTS_CONF = Path("/etc/fonts/fonts.conf")
_FLATPAK_FONTS_CONF = "50-flatpak.conf"
_HOST_FONT_CACHES = re.compile(
    r"[ \t]*<cachedir[^>]*>\s*/run/host/[^<]*</cachedir>[ \t]*\n?")
_FONTS_INCLUDE = re.compile(
    r"<include[^>]*>\s*(?:/etc/fonts/)?conf\.d/?\s*</include>")

# WebKitGTK also publishes the page on the accessibility bus, and its AT-SPI
# text interface is not safe to call. GetAttributes and GetAttributeRun map the
# attribute run they found back onto UTF-8 offsets by indexing an offset table
# with the end of that run -- which the code above them lets reach past the end
# of the object's own text. Indexing a WTF::Vector out of range aborts on the
# spot, so it is the *web process* that dies: the sign-in page goes blank in
# the middle of the login and the launcher is left with "sign-in did not
# complete", the reason for it only in a coredump (issue #236; still WebKitGTK
# 2.52's AccessibilityObjectTextAtspi.cpp). One accessibility client walking
# the window is enough to reach that, and a desktop running one is not
# something the user chose or can see.
#
# Set and empty, this puts WebKit's whole bridge out of reach: the page is
# never registered on the a11y bus, so nothing can call into that code. The
# window renders and behaves as before; it is simply not published to
# assistive technology. That is a real loss for anyone who needs a screen
# reader here, so it is one variable to take back -- and an address set by the
# session already wins, the same way the renderer's does.
_A11Y = "WEBKIT_A11Y_BUS_ADDRESS"
_A11Y_OPT_IN = "BOL_WEBVIEW_A11Y"

# WebKitGTK speaks TLS through GIO, and GIO through a module it finds at run
# time -- glib-networking's libgiognutls.so, in GIO's module directory or on
# GIO_EXTRA_MODULES. A host whose WebKitGTK loads but whose GIO finds no such
# module shows "TLS support is not available" where the Microsoft sign-in
# should be: a Nix or Guix WebKitGTK reached outside the wrapper that sets
# GIO_EXTRA_MODULES for it (#249). Loading the library proves nothing about
# that, so the probe asks the GIO that WebKitGTK itself loads, in the
# environment xodus-cli gets.
#
# The same process then asks that GIO for its default proxy resolver, which
# is the first thing WebKitGTK's network process does with it. glib-networking
# ships a GNOME resolver that reads the org.gnome.system.proxy settings, and
# GIO builds it before asking whether it applies: where that schema
# (gsettings-desktop-schemas) is not on XDG_DATA_DIRS, building it is a fatal
# "Settings schema 'org.gnome.system.proxy' is not installed". The network
# process dies with it, twice, and the sign-in window says "WebKit encountered
# an internal error" (#249: the nonguix package, whose wrapper sets
# XDG_DATA_DIRS to its own inputs, on a real Guix). The TLS answer is printed
# before that question is asked, so a probe killed by it still has one.
_TLS_PROBE = (
    "import ctypes\n"
    "import os\n"
    "import sys\n"
    "ctypes.CDLL('libwebkit2gtk-4.1.so.0', mode=ctypes.RTLD_GLOBAL)\n"
    "gio = ctypes.CDLL('libgio-2.0.so.0')\n"
    "gio.g_tls_backend_get_default.restype = ctypes.c_void_p\n"
    "gio.g_tls_backend_supports_tls.argtypes = [ctypes.c_void_p]\n"
    "backend = gio.g_tls_backend_get_default()\n"
    "if not (backend and gio.g_tls_backend_supports_tls(backend)):\n"
    "    sys.exit(3)\n"
    "os.write(1, b'tls\\n')\n"
    "gio.g_proxy_resolver_get_default.restype = ctypes.c_void_p\n"
    "gio.g_proxy_resolver_get_default()\n"
    "sys.exit(0)\n"
)
_TLS_MISSING = 3
_TLS_SAID = "tls"
_TLS_PROBE_KEYS = ("LD_LIBRARY_PATH", "GIO_MODULE_DIR", "GIO_EXTRA_MODULES",
                   "GIO_USE_TLS", "GIO_USE_PROXY_RESOLVER", "XDG_DATA_DIRS",
                   "GSETTINGS_SCHEMA_DIR")
_TLS_CACHE = {}

# Where the default resolver is fatal, GIO is told to use another one for
# xodus-cli: libproxy (glib-networking's, which honours https_proxy and the
# rest, and PAC files), the plain environment-variable resolver of builds
# without libproxy, and GLib's own "dummy", which connects directly, as a
# last resort. Each is tried in the probe before it is chosen, because GIO
# falls back to its usual order -- and to the same abort -- when the one it
# was told to use is not installed.
_PROXY_VAR = "GIO_USE_PROXY_RESOLVER"
_PROXY_FALLBACKS = ("libproxy", "environment", "dummy")

# WebKitGTK up to 2.52 draws every page through EGL, with or without a GPU:
# the web process opens a surfaceless EGL display when the EGL library offers
# that platform, the default display otherwise, and aborts when the one it
# picked cannot be initialized ("Could not create default EGL display:
# EGL_BAD_PARAMETER. Aborting..."). The window it was drawing for stays open
# and stays blank, with nothing on screen to say why (issue #273). That
# happens where libEGL.so.1 has nothing behind it: libglvnd without an EGL
# vendor, a Mesa built without EGL. A missing GPU is not it -- Mesa's
# software renderer serves both platforms.
#
# 2.54 draws the same page with no EGL display at all, and the bundled runtime
# carries 2.54. So the probe -- the same two questions, in the same order --
# is only asked for a host WebKitGTK older than that, and a "no" hands the
# sign-in over to the bundled runtime instead of opening a window that cannot
# draw. Should a WebKitGTK still give up, the line it prints when it does is
# recognised as it arrives (EGL_ABORT).
#
# The libEGL in question is the one WebKitGTK gets, through libepoxy, which
# opens it on first use. Guix and Nix patch an absolute path into libepoxy, so
# that libEGL is nowhere a lookup by name would find it, and asking for
# "libEGL.so.1" from here reported a WebKitGTK that draws fine as one that
# cannot (#249). Loading WebKitGTK first and letting libepoxy open its own
# makes the lookup by name return that same library; where libepoxy is not
# there to ask, the name is all there is.
_EGL_PROBE = (
    "import ctypes\n"
    "import sys\n"
    "try:\n"
    "    ctypes.CDLL('libwebkit2gtk-4.1.so.0', mode=ctypes.RTLD_GLOBAL)\n"
    "    ctypes.CDLL('libepoxy.so.0').epoxy_has_egl()\n"
    "except (OSError, AttributeError):\n"
    "    pass\n"
    "try:\n"
    "    egl = ctypes.CDLL('libEGL.so.1')\n"
    "except OSError as exc:\n"
    "    print(exc)\n"
    "    sys.exit(5)\n"
    "egl.eglQueryString.restype = ctypes.c_char_p\n"
    "egl.eglQueryString.argtypes = [ctypes.c_void_p, ctypes.c_int]\n"
    "egl.eglGetProcAddress.restype = ctypes.c_void_p\n"
    "egl.eglGetProcAddress.argtypes = [ctypes.c_char_p]\n"
    "egl.eglGetDisplay.restype = ctypes.c_void_p\n"
    "egl.eglGetDisplay.argtypes = [ctypes.c_void_p]\n"
    "egl.eglInitialize.argtypes = [ctypes.c_void_p] * 3\n"
    "egl.eglTerminate.argtypes = [ctypes.c_void_p]\n"
    "client = (egl.eglQueryString(None, 0x3055) or b'').split()\n"
    "base = next((name for ext, name in (\n"
    "    (b'EGL_EXT_platform_base', b'eglGetPlatformDisplayEXT'),\n"
    "    (b'EGL_KHR_platform_base', b'eglGetPlatformDisplay'))\n"
    "    if ext in client), None)\n"
    "if b'EGL_MESA_platform_surfaceless' in client and base:\n"
    "    platform = 'surfaceless'\n"
    "    get = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_uint,\n"
    "                           ctypes.c_void_p, ctypes.c_void_p)(\n"
    "        egl.eglGetProcAddress(base))\n"
    "    display = get(0x31DD, None, None)\n"
    "else:\n"
    "    platform = 'default'\n"
    "    display = egl.eglGetDisplay(None)\n"
    "if display and egl.eglInitialize(display, None, None):\n"
    "    egl.eglTerminate(display)\n"
    "    sys.exit(0)\n"
    "print(platform, egl.eglGetError())\n"
    "sys.exit(4)\n"
)
_EGL_NO_DISPLAY = 4
_EGL_NO_LIBRARY = 5
_EGL_PROBE_KEYS = ("LD_LIBRARY_PATH", "__EGL_VENDOR_LIBRARY_FILENAMES",
                   "__EGL_VENDOR_LIBRARY_DIRS", "EGL_PLATFORM",
                   "LIBGL_ALWAYS_SOFTWARE", "DISPLAY", "WAYLAND_DISPLAY")
_EGL_CACHE = {}
_EGL_ERRORS = {
    0x3001: "EGL_NOT_INITIALIZED", 0x3002: "EGL_BAD_ACCESS",
    0x3003: "EGL_BAD_ALLOC", 0x3008: "EGL_BAD_DISPLAY",
    0x3009: "EGL_BAD_MATCH", 0x300C: "EGL_BAD_PARAMETER",
}
# What the web process prints when it gives up, for a host the probe could not
# tell about.
EGL_ABORT = re.compile(
    r"Could not create (?:(\w+) )?EGL display: ([^.]+)\. Aborting")


def host_package_name():
    """What the host's package manager calls the WebKitGTK runtime."""
    for manager, package in _PACKAGES:
        if shutil.which(manager):
            return package
    return "libwebkit2gtk-4.1-0"


def host_has_webkitgtk():
    """Whether the WebKitGTK the sign-in webview needs is installed.

    ctypes rather than pkg-config: the runtime library is what matters, and the
    development package is not installed on a user's machine. Loading it is
    what proves it, so find_library -- which only reads the ldconfig cache --
    is the fallback, for layouts where the soname alone is not enough.
    """
    try:
        ctypes.CDLL("libwebkit2gtk-4.1.so.0")
        return True
    except OSError:
        pass
    located = ctypes.util.find_library("webkit2gtk-4.1")
    if not located:
        return False
    try:
        ctypes.CDLL(located)
        return True
    except OSError:
        return False


def load_failure(binary, env=None):
    """Why the dynamic loader cannot start ``binary``, or None when it can.

    `--version` is answered by the argument parser before Xodus touches the
    network, the keyring or a device identity, so this costs a few
    milliseconds and reports exactly what the loader thinks, rather than
    guessing from one library's presence. What it printed is the answer: a
    missing library and a C library that is too old are different problems.
    """
    try:
        proc = subprocess.run([str(binary), "--version"], env=env,
                              stdout=subprocess.DEVNULL,
                              stderr=subprocess.PIPE, text=True,
                              errors="replace", timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        return str(exc) or type(exc).__name__
    if proc.returncode == 0:
        return None
    return (proc.stderr or "").strip() or f"exit status {proc.returncode}"


def host_tls_available(env=None):
    """Whether the host's WebKitGTK can open an https:// page.

    False only when the probe ran and GIO said it has no TLS backend; a probe
    that could not run at all (no Python able to load the library, a
    timeout) is "cannot tell", and answers True so that nothing which used
    to work is taken away on a guess.
    """
    return _gio_answer(env)[0]


def host_proxy_aborts(env=None):
    """Whether GIO's default proxy resolver stops the process that asks for
    it, in the GIO the host's WebKitGTK loads -- which makes WebKitGTK's
    network process die as it starts. False when the probe could not tell,
    and when there is no TLS to get that far with."""
    return not _gio_answer(env)[1]


def _gio_answer(env=None):
    """(TLS available, proxy resolver survives) for ``env``, probed once."""
    source = os.environ if env is None else env
    key = tuple(source.get(name) for name in _TLS_PROBE_KEYS)
    if key not in _TLS_CACHE:
        try:
            proc = subprocess.run([sys.executable, "-c", _TLS_PROBE],
                                  env=dict(source), stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, text=True,
                                  errors="replace", timeout=30)
        except (OSError, subprocess.SubprocessError):
            proc = None
        if proc is None or proc.returncode == 0:
            _TLS_CACHE[key] = (True, True)
        elif proc.returncode == _TLS_MISSING:
            _TLS_CACHE[key] = (False, True)
        else:
            # Killed after saying TLS works: by the proxy resolver. Killed
            # before: it cannot tell, and nothing is taken away on a guess.
            said = (proc.stdout or "").split()
            _TLS_CACHE[key] = (True, _TLS_SAID not in said)
    return _TLS_CACHE[key]


def portable_proxy_resolver(env):
    """Point GIO at a proxy resolver that does not kill WebKitGTK's network
    process, when its default one would. Returns what it replaced, in
    restore_env()'s shape; a resolver the session already chose is kept."""
    if (env.get(_PROXY_VAR) or "").strip() or not host_proxy_aborts(env):
        return {}
    for name in _PROXY_FALLBACKS:
        trial = dict(env)
        trial[_PROXY_VAR] = name
        if host_proxy_aborts(trial):
            continue
        previous = {_PROXY_VAR: env.get(_PROXY_VAR)}
        env[_PROXY_VAR] = name
        info("This system's GIO stops WebKitGTK's network process as it "
             "picks a proxy resolver (glib-networking's GNOME one, without "
             "the org.gnome.system.proxy settings of "
             "gsettings-desktop-schemas). The Microsoft sign-in uses the "
             f"{name} proxy resolver instead.")
        return previous
    return {}


def egl_failure(env=None):
    """Why WebKitGTK cannot draw on this host, or None when it can.

    None as well when the probe could not run at all: as with TLS, a sign-in
    that might work is not refused on a guess.
    """
    source = os.environ if env is None else env
    key = tuple(source.get(name) for name in _EGL_PROBE_KEYS)
    if key not in _EGL_CACHE:
        try:
            proc = subprocess.run([sys.executable, "-c", _EGL_PROBE],
                                  env=dict(source), stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, text=True,
                                  errors="replace", timeout=30)
        except (OSError, subprocess.SubprocessError):
            proc = None
        _EGL_CACHE[key] = _egl_answer(proc)
    return _EGL_CACHE[key]


def _egl_answer(proc):
    if proc is None:
        return None
    said = (proc.stdout or "").strip()
    if proc.returncode == _EGL_NO_LIBRARY:
        return f"libEGL.so.1 could not be loaded ({said or 'not found'})"
    if proc.returncode != _EGL_NO_DISPLAY:
        return None
    platform, _, code = said.partition(" ")
    try:
        error = _EGL_ERRORS.get(int(code), hex(int(code)))
    except ValueError:
        error = "no error code"
    return f"the {platform or 'default'} EGL display did not open ({error})"


def bundled(env):
    """Whether ``env`` runs xodus-cli against the bundled runtime."""
    libraries = str(XODUS_WEBVIEW_DIR / "lib")
    return libraries in (env.get("LD_LIBRARY_PATH") or "").split(os.pathsep)


def host_webkit_version():
    """(major, minor) of the host's WebKitGTK, or None when it cannot be told."""
    try:
        library = ctypes.CDLL("libwebkit2gtk-4.1.so.0")
        major = int(library.webkit_get_major_version())
        minor = int(library.webkit_get_minor_version())
    except (OSError, AttributeError, ValueError):
        return None
    return (major, minor)


def host_egl_failure(env=None):
    """Why the host's WebKitGTK would open a blank sign-in window, or None.

    Only a WebKitGTK older than WEBKIT_DRAWS_WITHOUT_EGL can: from that
    version on it draws without an EGL display. A version that cannot be read
    is not refused on a guess.
    """
    version = host_webkit_version()
    if version is None or version >= WEBKIT_DRAWS_WITHOUT_EGL:
        return None
    failure = egl_failure(env)
    if failure is None:
        return None
    return f"its WebKitGTK {version[0]}.{version[1]} needs an EGL display, " \
           f"and {failure}"


def egl_message(detail):
    """What to tell someone whose WebKitGTK gave up for want of EGL."""
    return (
        "The Microsoft sign-in window stayed blank: this WebKitGTK draws "
        "every page through EGL, and " + detail + ". Install Mesa with EGL "
        "enabled (it also draws without a GPU), or the EGL vendor file of "
        "your graphics driver if libEGL comes from libglvnd, then sign in "
        "again. The Flatpak build carries its own graphics libraries.")


def _host_failure(binary, env=None):
    source = os.environ if env is None else env
    key = (str(binary),) + tuple(source.get(name) for name in _CA_VARS)
    if key not in _HOST_PROBE:
        _HOST_PROBE[key] = load_failure(binary, None if env is None
                                        else dict(env))
    return _HOST_PROBE[key]


# ------------------------------------------------------------ host libraries
# Where the host's WebKitGTK found its own dependencies. On Guix and Nix a
# wrapper puts only WebKitGTK's directory on LD_LIBRARY_PATH: the library
# finds GTK, libsoup and the rest through its RUNPATH, but xodus-cli links
# those directly and has no RUNPATH of its own, so it does not start (#249).
# The directories are read from /proc/self/maps after loading the library,
# minus any holding a C library: the loader brings its own.
_DIRS_PROBE = (
    "import ctypes\n"
    "import os\n"
    "import sys\n"
    "def maps():\n"
    "    out = []\n"
    "    with open('/proc/self/maps') as stream:\n"
    "        for line in stream:\n"
    "            parts = line.split(None, 5)\n"
    "            if len(parts) == 6 and parts[5].startswith('/'):\n"
    "                out.append(parts[5].strip())\n"
    "    return out\n"
    "before = set(maps())\n"
    "try:\n"
    "    ctypes.CDLL('libwebkit2gtk-4.1.so.0')\n"
    "except OSError:\n"
    "    sys.exit(3)\n"
    "dirs = []\n"
    "for path in maps():\n"
    "    if path in before or '.so' not in os.path.basename(path):\n"
    "        continue\n"
    "    folder = os.path.dirname(path)\n"
    "    if folder not in dirs:\n"
    "        dirs.append(folder)\n"
    "print('\\n'.join(dirs))\n"
)
_C_LIBRARIES = ("libc.so.6", "ld-linux-x86-64.so.2", "ld-linux-aarch64.so.1")


def host_webkit_dirs(env=None):
    """The directories the host's WebKitGTK loads its libraries from, or []
    when it does not load here."""
    try:
        proc = subprocess.run([sys.executable, "-c", _DIRS_PROBE],
                              env=dict(os.environ if env is None else env),
                              stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, text=True,
                              errors="replace", timeout=30)
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0:
        return []
    dirs = []
    for folder in proc.stdout.splitlines():
        folder = folder.strip()
        if not folder or any(os.path.exists(os.path.join(folder, name))
                             for name in _C_LIBRARIES):
            continue
        dirs.append(folder)
    return dirs


def _missing_library(failure):
    return bool(failure) and "error while loading shared libraries" in \
        failure and "cannot open shared object file" in failure


def _with_host_webkit_dirs(binary, env, failure):
    """Let ``binary`` find what the host's WebKitGTK links to, when that is
    all that stops it. Returns (failure, restore map)."""
    if not _missing_library(failure):
        return failure, {}
    current = [d for d in (env.get("LD_LIBRARY_PATH") or "").split(os.pathsep)
               if d]
    extra = [d for d in host_webkit_dirs(env) if d not in current]
    if not extra:
        return failure, {}
    trial = dict(env)
    trial["LD_LIBRARY_PATH"] = os.pathsep.join(current + extra)
    if load_failure(binary, trial) is not None:
        return failure, {}
    previous = {"LD_LIBRARY_PATH": env.get("LD_LIBRARY_PATH")}
    env["LD_LIBRARY_PATH"] = trial["LD_LIBRARY_PATH"]
    info("Using this system's WebKitGTK, with the libraries it was built "
         "against: " + ", ".join(extra[:3]) + (" …" if len(extra) > 3
                                                else ""))
    return None, previous


# ------------------------------------------------------------ certificates
# xodus-cli builds its HTTPS client before it even reads its arguments, and
# rustls takes SSL_CERT_FILE / SSL_CERT_DIR as the whole truth when they are
# set: one that names nothing usable leaves it with no certificate at all,
# and every run -- `--version` included -- panics with "No CA certificates
# were loaded from the system". Fedora 44 removed /etc/pki/tls/cert.pem and
# /etc/pki/tls/certs/ca-bundle.crt, which is where such settings tend to
# point (#394).
_CA_VARS = ("SSL_CERT_FILE", "SSL_CERT_DIR")
_PEM = b"-----BEGIN CERTIFICATE-----"


def _holds_certificates(path):
    try:
        with open(path, "rb") as stream:
            return _PEM in stream.read(8 << 20)
    except OSError:
        return False


def _dir_holds_certificates(value):
    for folder in str(value).split(os.pathsep):
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    name = entry.name.lower()
                    if name.endswith((".pem", ".crt", ".0", ".1")) and \
                            _holds_certificates(entry.path):
                        return True
        except OSError:
            continue
    return False


def usable_ca_env(env):
    """Drop SSL_CERT_FILE / SSL_CERT_DIR from ``env`` when they hold no
    certificate, so that the system's own store is used. Returns what was
    dropped, in restore_env()'s shape."""
    previous = {}
    checks = (("SSL_CERT_FILE", _holds_certificates),
              ("SSL_CERT_DIR", _dir_holds_certificates))
    for name, usable in checks:
        value = (env.get(name) or "").strip()
        if name in env and (not value or not usable(value)):
            previous[name] = env.pop(name)
            info(f"{name} is set to {value or '(nothing)'}, which holds no "
                 "certificate; the Minecraft downloader uses the system's "
                 "certificates instead.")
    return previous


def panic_reason(text):
    """What a Rust panic in ``text`` says, or None when it is no panic."""
    lines = [line.strip() for line in (text or "").splitlines()
             if line.strip()]
    for index, line in enumerate(lines):
        if " panicked at " in line:
            said = lines[index + 1] if index + 1 < len(lines) else line
            inner = re.search(r'General\("([^"]+)"\)', said)
            return inner.group(1) if inner else said
    return None


def panic_message(reason):
    """What to tell someone whose xodus-cli stopped as it started."""
    message = ("The Minecraft downloader (xodus-cli) stopped as it started: "
               + reason.rstrip(".") + ".")
    if "CA certificates" in reason:
        message += (
            " It found no certificate authorities to check Microsoft's "
            "servers with. Install your distribution's ca-certificates "
            "package; if SSL_CERT_FILE or SSL_CERT_DIR is set in your "
            "session, make sure it names a bundle that exists.")
    return message


def _host_glibc():
    """The C library version this system runs, e.g. "2.35", or None."""
    try:
        name, _, version = os.confstr("CS_GNU_LIBC_VERSION").partition(" ")
    except (AttributeError, OSError, ValueError):
        return None
    return version.strip() if name == "glibc" and version.strip() else None


def _only_in(owners, root):
    """Whether every object the loader named lives under ``root``."""
    root = Path(root)
    return bool(owners) and all(
        Path(owner.strip()).is_relative_to(root) for owner in owners)


def glibc_too_old_message(text, bundle=XODUS_WEBVIEW_DIR):
    """What to tell a system whose glibc is older than xodus-cli needs.

    None unless the loader said so. The newest version it asked for is the
    floor. When only objects of the bundled runtime under ``bundle`` asked for
    it, the host's own WebKitGTK is the way around it; when xodus-cli did,
    installing WebKitGTK, or the bundled runtime, cannot lower it.
    """
    wanted = _GLIBC_TOO_OLD.findall(text or "")
    if not wanted:
        return None
    floor = max(wanted, key=lambda version: tuple(
        int(part) for part in version.split(".")))
    host = _host_glibc()
    if bundle is not None and _only_in(
            _GLIBC_REQUIRED_BY.findall(text or ""), bundle):
        return (
            "Minecraft is downloaded and started through xodus-cli, which "
            "needs the WebKitGTK library, and this system has none it can "
            f"use. The bundled replacement needs glibc {floor} or newer"
            + (f", and this system has glibc {host}" if host else "")
            + f". Install WebKitGTK with your package manager "
            f"({host_package_name()}), or use the Flatpak build, which "
            "carries its own runtime.")
    return (
        "Minecraft is downloaded and started through xodus-cli, which needs "
        f"glibc {floor} or newer"
        + (f", and this system has glibc {host}" if host else "")
        + ". Installing WebKitGTK does not change that. Use the Flatpak "
        "build, which carries its own runtime, or a distribution release "
        f"that ships glibc {floor} or newer.")


# ---------------------------------------------------------------- install


def installed():
    """True when the bundled runtime is unpacked and matches the pin."""
    marker = XODUS_WEBVIEW_DIR / ".rev"
    try:
        current = marker.read_text(encoding="utf-8").strip()
    except OSError:
        return False
    # The pinned runtime still counts when the data feed names a newer one:
    # ensure_runtime() moves to it when it can, and a feed that cannot be
    # served must not take a working sign-in away.
    if _arm64():
        accepted = (XODUS_WEBVIEW_REV + ARM64_SUFFIX,)
    else:
        accepted = (XODUS_WEBVIEW_REV, _pin()[0])
    return (current in accepted
            and (XODUS_WEBVIEW_DIR / _WEBKIT_LIB).is_file())


# Feed revisions that failed to install in this process: not tried again
# on every sign-in and every launch.
_FEED_PIN_FAILED = set()


def _release_urls(asset, tag):
    """Where ``asset`` is published: the launcher's file store first, then
    the release ``tag`` it was published under before the store existed."""
    return files_url(asset), release_asset_url(tag, asset)


def _pin(embedded=False):
    """(rev, sha256, urls, asset) of the runtime to install.

    ``urls`` are tried in order until one has the archive. The signed data
    feed (bol.feed) may replace the pinned revision, with an address of its
    own; the archive is still only accepted by its SHA-256. The feed names
    x86-64 runtimes only, so an aarch64 one is always the pinned one.
    """
    if _arm64():
        return (XODUS_WEBVIEW_REV + ARM64_SUFFIX, XODUS_WEBVIEW_ARM64_SHA256,
                _release_urls(ARM64_ASSET, f"xodus-{XODUS_REV}{ARM64_SUFFIX}"),
                ARM64_ASSET)
    rev, sha256, url = XODUS_WEBVIEW_REV, XODUS_WEBVIEW_SHA256, None
    if not embedded:
        from . import feed
        rev, sha256, url = feed.resolve(
            "webview", XODUS_WEBVIEW_REV, XODUS_WEBVIEW_SHA256)
        if rev in _FEED_PIN_FAILED:
            rev, sha256, url = XODUS_WEBVIEW_REV, XODUS_WEBVIEW_SHA256, None
    asset = ASSET if rev == XODUS_WEBVIEW_REV \
        else f"xodus-webview-{rev}.tar.xz"
    urls = (url,) if url else _release_urls(asset, f"xodus-{XODUS_REV}")
    return rev, sha256, urls, asset


def _installed_rev():
    try:
        return (XODUS_WEBVIEW_DIR / ".rev").read_text(
            encoding="utf-8").strip()
    except OSError:
        return None


def _local_asset(asset=None):
    """The reviewed archive shipped beside an unreleased candidate, if any."""
    asset = asset or ASSET
    anchors = []
    appimage = os.environ.get("APPIMAGE", "").strip()
    if appimage:
        anchors.append(Path(appimage).expanduser().resolve().parent)
    try:
        anchors.append(Path(sys.argv[0]).expanduser().resolve().parent)
    except (OSError, RuntimeError):
        pass
    return next((anchor / asset for anchor in anchors
                 if (anchor / asset).is_file()), None)


def _fetch(pin=None):
    """The verified archive, downloaded if it is not already beside us."""
    _rev, pinned_sha256, urls, ASSET = pin or _pin(embedded=True)
    expected = pinned_sha256.strip().lower()
    if not expected:
        raise BolError(
            f"The bundled WebKitGTK runtime '{ASSET}' has not been published "
            "yet, so it cannot be verified or installed.")
    archive = _local_asset(ASSET)
    local = archive is not None
    if not local:
        archive = CACHE / ASSET
        if not archive.is_file():
            info("Downloading WebKitGTK for the Microsoft sign-in "
                 "(one-time, ~80 MB) …")
            try:
                download_first(urls, archive, "WebKitGTK runtime",
                               fetch=download, missing_ok=True,
                               attempts=2 if len(urls) == 1 else 5)
            except AssetMissing as exc:
                raise BolError(
                    f"The WebKitGTK runtime '{ASSET}' has not been published "
                    "yet.") from exc
            except DownloadNotSaved:
                raise
            except BolError as exc:
                # download()'s own words stay in the activity log (#481).
                reason = download_failure_reason(str(exc), "github.com") \
                    or "the download failed"
                proxy = (" This session sends its connections through a "
                         "proxy (https_proxy): check that it is running and "
                         "lets github.com through."
                         if https_proxy_in_use() else "")
                raise BolError(
                    "The WebKitGTK runtime the Microsoft sign-in window needs "
                    f"could not be downloaded: {reason}. It is downloaded "
                    f"once, from github.com (about 80 MB).{proxy}") from exc

    actual = hashlib.sha256(archive.read_bytes()).hexdigest()
    if actual != expected:
        # Never keep bytes that failed the pin: a cached bad archive would make
        # every later retry fail before download() could fetch a good one.
        if not local:
            archive.unlink(missing_ok=True)
        raise BolError(
            f"WebKitGTK runtime SHA-256 mismatch (expected {expected}, got "
            f"{actual}); it was not installed.")
    return archive


def _rewrite_loader_cache(staging, root):
    """Point the pixbuf loader cache at where the bundle will live.

    ``root``, not ``staging``: the cache records absolute module paths, and it
    is read long after the staging directory has been renamed into place.
    """
    cache = staging / "pixbuf-loaders" / "loaders.cache"
    try:
        text = cache.read_text(encoding="utf-8")
    except OSError:
        return
    cache.write_text(text.replace(_PLACEHOLDER, str(root)), encoding="utf-8")


def ensure_runtime():
    """Unpack the bundled WebKitGTK runtime, and return its directory.

    Raises BolError with something the user can act on; callers add the
    host-package alternative, which is the better answer wherever it works.
    """
    pin = _pin()
    if installed() and _installed_rev() == pin[0]:
        return XODUS_WEBVIEW_DIR
    # One download and unpacking at a time: two sign-ins, or a sign-in and a
    # PLAY, wrote into the same .part file and renamed the same folder (#481).
    with install_lock(CACHE / ".webview-runtime.lock"):
        if installed() and _installed_rev() == pin[0]:
            return XODUS_WEBVIEW_DIR
        return _ensure_runtime(pin)


def _ensure_runtime(pin):
    if pin[0] not in (XODUS_WEBVIEW_REV, XODUS_WEBVIEW_REV + ARM64_SUFFIX):
        try:
            return _install_runtime(pin)
        except BolError as exc:
            _FEED_PIN_FAILED.add(pin[0])
            warn(f"The updated sign-in runtime ({pin[0]}) could not be "
                 f"installed ({exc}); using the one this launcher pins.")
            if installed():
                return XODUS_WEBVIEW_DIR
            pin = _pin(embedded=True)
    return _install_runtime(pin)


def _install_runtime(pin):
    archive = _fetch(pin)
    XODUS_WEBVIEW_DIR.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".webview-dl-",
                                    dir=XODUS_WEBVIEW_DIR.parent))
    previous = XODUS_WEBVIEW_DIR.with_name(XODUS_WEBVIEW_DIR.name + ".old")
    try:
        try:
            with tarfile.open(archive) as tar:
                safe_extract_tar(tar, staging)
        except Exception as exc:
            raise BolError(
                f"The WebKitGTK runtime archive is unreadable ({exc}).") \
                from exc
        if not (staging / _WEBKIT_LIB).is_file():
            raise BolError(
                "The WebKitGTK runtime archive carries no "
                "libwebkit2gtk-4.1.so.0.")
        _rewrite_loader_cache(staging, XODUS_WEBVIEW_DIR)
        (staging / ".rev").write_text(pin[0] + "\n",
                                      encoding="utf-8")
        shutil.rmtree(previous, ignore_errors=True)
        if XODUS_WEBVIEW_DIR.exists():
            XODUS_WEBVIEW_DIR.rename(previous)
        staging.rename(XODUS_WEBVIEW_DIR)
        staging = None
    finally:
        if staging is not None:
            shutil.rmtree(staging, ignore_errors=True)
        shutil.rmtree(previous, ignore_errors=True)
    ok("WebKitGTK runtime ready (Microsoft sign-in and game download).")
    return XODUS_WEBVIEW_DIR


# ------------------------------------------------------- helper processes


def helper_dir():
    """Where WebKitGTK is told to spawn its helper processes from.

    Short by necessity: it replaces a literal inside the library, so it cannot
    be longer than the compiled-in path. XDG_RUNTIME_DIR is the right home for
    it -- per-user, 0700 and on tmpfs -- with a /tmp fallback for the sessions
    that have none.
    """
    uid = os.getuid()
    runtime = os.environ.get("XDG_RUNTIME_DIR", "").strip()
    if runtime and Path(runtime).is_dir():
        return Path(runtime) / "bol-webkit"
    return Path(f"/tmp/bol-webkit-{uid}")


def _own_private_dir(path):
    """Create ``path`` as a private directory owned by us, or refuse it.

    /tmp is shared, so a directory that is already there is only reused when it
    is a real directory, ours, and not group- or world-writable.
    """
    try:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    except OSError as exc:
        raise BolError(
            f"Could not create the WebKitGTK helper directory {path} "
            f"({exc}).") from exc
    entry = os.lstat(path)
    if not stat.S_ISDIR(entry.st_mode) or entry.st_uid != os.getuid() \
            or entry.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        raise BolError(
            f"The WebKitGTK helper directory {path} is not private to this "
            "account; refusing to run the sign-in from it.")
    return path


def _point_helpers_at(root, target):
    """Rewrite the helper directory compiled into the bundled library.

    The replacement is NUL-padded to the original length, so this is an
    in-place edit of one C string that moves nothing else in the file. The
    archive it came from was already checked against its SHA-256 pin.
    """
    original = _exec_dir().encode() + b"\x00"
    replacement = str(target).encode()
    if len(replacement) >= len(original):
        raise BolError(
            f"The WebKitGTK helper directory {target} is too long to point "
            f"the runtime at (limit {len(original) - 1} characters).")
    replacement += b"\x00" * (len(original) - len(replacement))
    # mmap rather than read_bytes(): this runs on every launch, and the library
    # is ~100 MB.
    with open(root / _WEBKIT_LIB, "r+b") as handle:
        with mmap.mmap(handle.fileno(), 0) as image:
            if image.find(replacement) >= 0:
                return
            offset = _helper_literal(image, len(original))
            if offset is None:
                raise BolError(
                    "The bundled WebKitGTK does not carry the expected helper "
                    "path, so its helper processes cannot be relocated.")
            image[offset:offset + len(replacement)] = replacement


# A literal this launcher already rewrote: helper_dir() ends in one of these
# names, and the rest of the original literal is NUL padding.
_REWRITTEN = re.compile(rb"(?<=\x00)/[^\x00]*/bol-webkit(?:-\d+)?\x00")


def _helper_literal(image, length):
    """Where the helper directory literal is, pristine or rewritten before.

    The rewrite stays in the unpacked library, so the next launch finds the
    directory an earlier one chose, not the compiled-in path. That directory
    changes with the session: XDG_RUNTIME_DIR is set in one and not in the
    next, which falls back to /tmp, or names another place. Each launch has to
    be able to move it again.
    """
    offset = image.find(_exec_dir().encode() + b"\x00")
    if offset >= 0:
        return offset
    found = [match.start() for match in _REWRITTEN.finditer(image)
             if match.end() - match.start() <= length
             and not image[match.end():match.start() + length].strip(b"\x00")]
    return found[0] if len(found) == 1 else None


def _link_helpers(root, target):
    """Publish the helper processes under the path the library now uses.

    Symlinks rather than copies: the helpers find the bundled libraries through
    a RUNPATH relative to $ORIGIN, which the loader resolves against the real
    file, so a link keeps them working without duplicating anything.
    """
    source = root / "libexec" / "webkit2gtk-4.1"
    for name in _HELPERS:
        original = source / name
        if not original.is_file():
            continue
        link = target / name
        try:
            if link.is_symlink() and os.readlink(link) == str(original):
                continue
            if link.is_symlink() or link.exists():
                link.unlink()
            link.symlink_to(original)
        except OSError as exc:
            raise BolError(
                f"Could not publish the WebKitGTK helper {name} in {target} "
                f"({exc}).") from exc


def prepare():
    """Install the runtime if needed and make it usable; return its directory.

    Both steps run on every launch: XDG_RUNTIME_DIR is cleared between
    sessions, so the helper links have to be re-made even when the bundle
    itself is already unpacked.
    """
    root = ensure_runtime()
    target = _own_private_dir(helper_dir())
    _point_helpers_at(root, target)
    _link_helpers(root, target)
    return root


def runtime_env(env, root=None):
    """Return ``env`` with the bundled runtime added, and what it replaced.

    The second value maps each variable to its previous setting (None where it
    was unset) so a child that must not inherit the bundle -- the game -- can
    be handed back the environment it would have had.
    """
    root = Path(root) if root is not None else XODUS_WEBVIEW_DIR
    previous = {name: env.get(name) for name in _VARS}
    libraries = str(root / "lib")
    existing = env.get("LD_LIBRARY_PATH", "")
    env["LD_LIBRARY_PATH"] = (libraries + os.pathsep + existing
                              if existing else libraries)
    env["WEBKIT_INJECTED_BUNDLE_PATH"] = str(
        root / "libexec" / "webkit2gtk-4.1" / "injected-bundle")
    env["GIO_EXTRA_MODULES"] = str(root / "gio-modules")
    env["GDK_PIXBUF_MODULE_FILE"] = str(
        root / "pixbuf-loaders" / "loaders.cache")
    env["GSETTINGS_SCHEMA_DIR"] = str(root / "schemas")
    # The host's GTK modules and input methods are built against the host's
    # GTK; loading them into the bundled one crashes the sign-in window.
    env["GTK_PATH"] = ""
    env["GTK_MODULES"] = ""
    env["GTK_IM_MODULE"] = "gtk-im-context-simple"
    return env, previous


def portable_renderer(env):
    """Ask WebKitGTK for the renderer that survives most compositors and cards.

    Returns what it replaced, in restore_env()'s shape, so the game can be
    handed back the environment it would have had. A value the session already
    set is left alone: that is how someone whose desktop is fine asks for the
    accelerated path back. So is everything once a window here was seen to
    stay blank with these settings (draw_differently).
    """
    previous = {name: env.get(name) for name in (_RENDERER, _PAINT)}
    if _DRAWING["webkit"]:
        return previous
    for name in previous:
        if not (env.get(name) or "").strip():
            env[name] = "1"
    return previous


def _session_chose_renderer():
    return any((os.environ.get(name) or "").strip()
               for name in (_RENDERER, _PAINT))


def draw_differently(env):
    """Take portable_renderer()'s settings back out of ``env``, and out of
    every later sign-in's, for a window that stayed blank with them. False
    when there is nothing else to try: the session set the renderer itself,
    or this window was WebKitGTK's own choice already. The next sign-in then
    starts from the settings again."""
    if _DRAWING["webkit"] or _session_chose_renderer():
        _DRAWING["webkit"] = False
        return False
    _DRAWING["webkit"] = True
    for name in (_RENDERER, _PAINT):
        env.pop(name, None)
    return True


def drawing(env):
    """Which WebKitGTK a sign-in window gets and how it is told to draw, for
    the sign-in's log: a white window reported without either says nothing
    (#585)."""
    version = None if bundled(env) else host_webkit_version()
    if bundled(env):
        library = "bundled WebKitGTK"
    elif version:
        library = f"WebKitGTK {version[0]}.{version[1]}"
    else:
        library = "WebKitGTK (version unknown)"
    settings = " ".join(f"{name}={env[name]}" for name in (_RENDERER, _PAINT)
                        if (env.get(name) or "").strip())
    return f"{library}, {settings or 'its own renderer'}"


def window_colour(pid):
    """What the window of process ``pid`` shows: a colour ("#ffffff") when
    nothing else is in it, "" when something is, None when it cannot be told
    -- which it can be on X11 alone, for a window that is not minimized."""
    try:
        proc = subprocess.run(
            [sys.executable, "-c", _WINDOW_PROBE, str(int(pid))],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
            errors="replace", timeout=10)
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    said = (proc.stdout or "").strip()
    if said == "drawn":
        return ""
    return said if _FLAT_COLOUR.fullmatch(said) else None


class WindowWatch:
    """Looks at a sign-in window every few seconds, for one that stays blank.

    xodus-cli says when a page has loaded, never whether any of it shows. A
    page behind a white window is one the player can only close (#585), with
    a log that reads like someone who changed their mind. So the window is
    looked at while it is open. With its first page loaded, and no other
    since, one that is a single colour for FLAT_LOOKS looks in a row is
    closed through ``close``: nothing can have been typed into it. ``blank``
    then tells the caller to open it again with ``env``, which now asks for
    the other renderer.

    After a second page it is left alone whatever it looks like. The page
    that hands over the sign-in is itself empty, and closing it would throw
    away a sign-in that is about to succeed. ``said()`` then keeps for the
    log that the window was blank, and since when (#584).
    """

    EVERY = 8
    FLAT_LOOKS = 3
    # A Wayland window is never found, and a minimized one is not for now.
    BLIND_LOOKS = 5

    def __init__(self, pid, env, close):
        self.blank = ""
        self._pid = pid
        self._env = env
        self._close = close
        self._pages = 0
        self._colour = None
        self._since = 0.0
        self._flat_looks = 0
        self._over = threading.Event()

    def start(self):
        if (os.environ.get("DISPLAY") or "").strip():
            threading.Thread(target=self._run, daemon=True,
                             name="sign-in-window").start()
        return self

    def page_loaded(self):
        self._pages += 1

    def stop(self):
        """The window is gone; what was last seen in it stays."""
        self._over.set()

    def _run(self):
        blind = 0
        while blind < self.BLIND_LOOKS and not self._over.wait(self.EVERY):
            pages = self._pages
            colour = window_colour(self._pid)
            if self._over.is_set():
                return
            blind = blind + 1 if colour is None else 0
            if self._look(colour, pages):
                return

    def _look(self, colour, pages):
        """Take in one look at the window; whether it was closed for it."""
        if colour is not None and colour != self._colour:
            self._colour, self._since = colour, time.monotonic()
        self._flat_looks = self._flat_looks + 1 if colour and pages == 1 else 0
        if self._flat_looks != self.FLAT_LOOKS or self._pages != pages \
                or not draw_differently(self._env):
            return False
        self.blank = colour
        info("The Microsoft sign-in window loaded its page and shows nothing "
             f"of it ({colour} all over). Opening it again with WebKitGTK's "
             "own renderer.")
        self._close()
        return True

    def said(self):
        """What there is to log about it, as a list of lines; none for a
        window that could not be looked at."""
        if self._colour is None:
            return []
        if not self._colour:
            return ["Sign-in window was showing something when last looked at"]
        seconds = int(time.monotonic() - self._since)
        return [f"Sign-in window was blank ({self._colour} all over) for its "
                f"last {seconds} s"]


def _fonts_without_host_caches(conf, copy):
    """The Flatpak runtime's fonts.conf and 50-flatpak.conf without the
    host's font caches, or None where they name none: outside a Flatpak, most
    of all. The first includes the second as ``copy``."""
    folder = conf.parent / "conf.d"
    try:
        flatpak, dropped = _HOST_FONT_CACHES.subn("", (
            folder / _FLATPAK_FONTS_CONF).read_text(encoding="utf-8"))
        if not dropped:
            return None
        main = conf.read_text(encoding="utf-8")
        # Fontconfig reads the files of conf.d that start with a digit, in
        # this order.
        names = sorted(path.name for path in folder.iterdir()
                       if re.match(r"[0-9].*\.conf$", path.name))
    except (OSError, UnicodeDecodeError):
        return None
    # Each on its own, as conf.d itself is included: a file that cannot be
    # read costs its rules and not the whole configuration.
    included = "\n".join(
        '\t<include ignore_missing="yes">'
        + escape(str(copy if name == _FLATPAK_FONTS_CONF else folder / name))
        + "</include>" for name in names)
    main, found = _FONTS_INCLUDE.subn(lambda _match: included, main, count=1)
    return (main, flatpak) if found else None


def _write_changed(path, text):
    """Write ``path`` whole, unless it holds ``text`` already."""
    if path.is_file() and path.read_bytes() == text.encode("utf-8"):
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    scratch = path.with_name(f"{path.name}.{os.getpid()}")
    scratch.write_bytes(text.encode("utf-8"))
    os.replace(scratch, path)


def own_font_cache(env, conf=None, target=None):
    """Keep the sign-in window off the font caches other programs write.

    Returns what it replaced, in restore_env()'s shape. Nothing changes where
    the font configuration names no cache of the host, nor for a session that
    names a configuration of its own.
    """
    if (env.get(_FONTS) or "").strip():
        return {}
    target = Path(target or CACHE / "sign-in-fonts.conf")
    copy = target.with_name("sign-in-fonts-flatpak.conf")
    texts = _fonts_without_host_caches(Path(conf or _FONTS_CONF), copy)
    if texts is None:
        return {}
    try:
        _write_changed(copy, texts[1])
        _write_changed(target, texts[0])
    except OSError as exc:
        warn(f"Could not write {target} ({exc}); the Microsoft sign-in reads "
             "this computer's font caches as they are.")
        return {}
    previous = {_FONTS: env.get(_FONTS)}
    env[_FONTS] = str(target)
    return previous


def quiet_accessibility(env):
    """Keep the sign-in page off the accessibility bus.

    Returns what it replaced, in restore_env()'s shape, so the game can be
    handed back the environment it would have had. Whether the variable is
    already there is what decides, not whether it says anything: empty is the
    value that means "no bridge", so a session that set it has already made
    this choice. BOL_WEBVIEW_A11Y=1 is how someone who needs a screen reader on
    that window asks for the bridge back, and takes the abort with it.
    """
    previous = {_A11Y: env.get(_A11Y)}
    if _A11Y not in env and not env_flag(os.environ.get(_A11Y_OPT_IN)):
        env[_A11Y] = ""
    return previous


def _keep_first(previous, replaced):
    """Merge restore maps, keeping the value a variable had first."""
    for name, value in replaced.items():
        previous.setdefault(name, value)
    return previous


def restore_env(env, previous):
    """Undo runtime_env() on ``env`` (a mapping, usually os.environ)."""
    for name, value in (previous or {}).items():
        if value is None:
            env.pop(name, None)
        else:
            env[name] = value
    return env


def missing_message(detail=None):
    """Why the sign-in/download cannot run, and what to do about it."""
    return (
        (detail or "Minecraft is downloaded and started through xodus-cli, "
                   "which needs the WebKitGTK library and cannot find it.")
        + f"\nInstall it with your package manager ({host_package_name()}), "
        "or use the Flatpak build, which carries its own.")


def apply(binary, env, force=False):
    """Make ``binary`` usable from ``env``; return what that replaced.

    The renderer, accessibility and font settings go in either way -- the
    sign-in window is just as fragile against the host's WebKitGTK as against
    the bundled one. The library itself is only added where the host has none,
    which is the exception; everywhere it is packaged, that half is a no-op.
    Where the host's is kept, GIO is steered off a proxy resolver that would
    kill its network process (portable_proxy_resolver).

    The return value is always a restore map, in restore_env()'s shape. A
    failure leaves ``env`` exactly as it was found, and raises BolError with
    the host-package alternative spelled out.
    """
    previous = portable_renderer(env)
    previous.update(quiet_accessibility(env))
    previous.update(own_font_cache(env))
    previous.update(usable_ca_env(env))
    host_loads = False
    if not force:
        failure = _host_failure(binary, env)
        reason = panic_reason(failure)
        if reason:
            # It started, then stopped on its own: no WebKitGTK changes that.
            restore_env(env, previous)
            raise BolError(panic_message(reason))
        failure, extended = _with_host_webkit_dirs(binary, env, failure)
        _keep_first(previous, extended)
        host_loads = failure is None
        if failure is None:
            blank = host_egl_failure(env)
            if host_tls_available(env) and blank is None:
                return _keep_first(previous, portable_proxy_resolver(env))
            if blank is not None:
                # The bundle's WebKitGTK draws without one (#273).
                info(f"This system's WebKitGTK cannot draw the Microsoft "
                     f"sign-in: {blank}. Using the bundled WebKitGTK runtime "
                     "instead, which draws without one.")
            else:
                # The bundle carries its own GIO TLS module, and its library
                # directory goes in front of the host's.
                info("This system's WebKitGTK has no TLS support (GIO finds "
                     "no glib-networking module), so the Microsoft sign-in "
                     "would only say \"TLS support is not available\". Using "
                     "the bundled WebKitGTK runtime instead.")
        else:
            too_old = glibc_too_old_message(failure)
            if too_old:
                # The bundle is ~80 MB built against the same glibc floor.
                restore_env(env, previous)
                raise BolError(too_old)
    try:
        root = prepare()
    except BaseException as exc:
        if not isinstance(exc, BolError):
            # A stop asked for while the runtime downloaded (#481).
            restore_env(env, previous)
            raise
        if host_loads:
            # Same reasoning as a bundle that does not load, below: one that
            # cannot be fetched is no reason to refuse the host's library.
            info(f"The bundled WebKitGTK runtime is unavailable ({exc}); "
                 "keeping the system's WebKitGTK.")
            return _keep_first(previous, portable_proxy_resolver(env))
        restore_env(env, previous)
        raise BolError(missing_message(str(exc))) from exc
    _, replaced = runtime_env(env, root)
    failure = load_failure(binary, env)
    reason = panic_reason(failure)
    if reason:
        _keep_first(previous, replaced)
        restore_env(env, previous)
        raise BolError(panic_message(reason))
    if failure is not None:
        too_old = glibc_too_old_message(failure, root)
        if host_loads:
            # The bundle was only meant to stand in for a host WebKitGTK that
            # cannot sign in, and it cannot even load here: the host's still
            # runs the download and the game, and at worst the sign-in shows
            # the problem named above. That holds whatever stopped the
            # bundle -- an old glibc, or a distribution such as Guix or NixOS
            # with no FHS loader paths for it (#249) -- so a probe's verdict
            # on the host's library never costs a host that loads it the
            # whole of xodus-cli.
            restore_env(env, replaced)
            if too_old:
                info("The bundled WebKitGTK runtime needs a newer glibc than "
                     "this system has; keeping the system's WebKitGTK.")
            else:
                info("The bundled WebKitGTK runtime did not load on this "
                     "system (" + failure.splitlines()[0] + "); keeping the "
                     "system's WebKitGTK.")
            return _keep_first(previous, portable_proxy_resolver(env))
        _keep_first(previous, replaced)
        restore_env(env, previous)
        raise BolError(too_old or missing_message(
            "The bundled WebKitGTK runtime did not load on this system: "
            + failure.splitlines()[0]))
    _keep_first(previous, replaced)
    return previous


def status():
    """For `doctor`: where the webview's WebKitGTK comes from on this host.

    Returns (summary, package) where package is the host package to install,
    or None when the sign-in has a working library to use.
    """
    if host_has_webkitgtk():
        if not host_tls_available():
            return ("host WebKitGTK has no TLS support (glib-networking); "
                    "the bundled runtime is used instead"), None
        blank = host_egl_failure()
        if blank is not None:
            return (f"host WebKitGTK cannot draw: {blank}; the bundled "
                    "runtime is used instead"), None
        if not (os.environ.get(_PROXY_VAR) or "").strip() \
                and host_proxy_aborts():
            return ("OK (store sign-in; GIO's default proxy resolver "
                    "aborts, missing org.gnome.system.proxy, so another one "
                    "is used)"), None
        return "OK (store sign-in)", None
    if installed():
        return "OK (bundled runtime)", None
    if _pinned_sha256().strip():
        return "bundled runtime, downloaded on first use", None
    return "MISSING (store sign-in)", host_package_name()
