"""Keep the native WineGDK Xbox and file-picker delta reproducible."""
# SPDX-License-Identifier: MIT

import hashlib
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from bol import prefix, storebroker
from bol.config import (
    WINEGDK_SOURCE_COMMIT,
    WINEGDK_SOURCE_MANIFEST_SHA256,
)

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/build-winegdk-bullseye.sh"
CONTAINER_SCRIPT = ROOT / "scripts/build-winegdk-container.sh"
PACKAGER = ROOT / "scripts/package-engine.sh"
BUILD_WORKFLOW = ROOT / ".github/workflows/build-winegdk.yml"
ENGINE_WORKFLOW = ROOT / ".github/workflows/build-engine.yml"
RELEASE_WORKFLOW = ROOT / ".github/workflows/release.yml"
BASE_PATCH = (ROOT / "third_party/winegdk-r12" /
              "online-patches-after-user-ready.patch")
DELTA = ROOT / "third_party/winegdk-native5"
# Patches written since the pinned engine, which no build applies yet.
PENDING = DELTA / "pending"
PATCH = DELTA / "0001-winegdk-native5-Xbox-and-file-picker-runtime.patch"
FOLLOWUP_PATCH = (
    DELTA / "0002-windows.storage-use-legacy-single-file-dialog.patch"
)
CLIENT_SURFACE_PATCH = (
    DELTA / "0005-winex11-use-client-surface-origin.patch"
)
ACHIEVEMENTS_PATCH = (
    DELTA / "0003-xgameruntime-use-windows-achievements-token.patch"
)
CONTEXT_CALLBACK_PATCH = (
    DELTA / "0004-combase-implement-context-callback.patch"
)
XSTORE_PATCH = (
    DELTA / "0006-xgameruntime-stop-faking-xstore-answers.patch"
)
MAPPED_FD_PATCH = (
    DELTA / "0007-ntdll-load-main-image-from-a-mapped-fd.patch"
)
PATH_MAP_PATCH = (
    DELTA / "0008-ntdll-accept-a-path-in-the-image-map.patch"
)
XSYSTEM_PATCH = (
    DELTA / "0009-xgameruntime-support-IXSystemImpl2-5-and-stub-"
            "XSystemHandleTrack.patch"
)
SAVE_PICKER_PATCH = (
    DELTA / "0010-windows.storage-implement-the-file-save-picker.patch"
)
WAYLAND_SEAT_PATCH = (
    DELTA / "0011-winewayland-bind-wl_seat-no-newer-than-the-pointer-"
            "listener.patch"
)
GAMING_SERVICES_PATCH = (
    DELTA / "0012-xgameruntime-run-titles-that-target-a-newer-gaming-"
            "services.patch"
)
PRIVATE_USAGE_PATCH = (
    DELTA / "0013-kernelbase-report-PrivateUsage-from-"
            "GetProcessMemoryInfo.patch"
)
FSYNC_PATCH = (
    DELTA / "0014-ntdll-server-fall-back-to-fsync-without-ntsync.patch"
)
VM_COUNTERS_PATCH = (
    DELTA / "0015-ntdll-reread-proc-self-status-through-a-kept-"
            "descriptor.patch"
)
TIME_ZONE_PATCH = (
    DELTA / "0016-ntdll-check-the-time-zone-at-most-once-a-second.patch"
)
GAME_EVENT_PATCH = (
    DELTA / "0017-xgameruntime-record-the-title-s-XGameEventWrite-calls.patch"
)
INTL_PATCH = (
    DELTA / "0018-jscript-add-the-Intl-object-Internet-Explorer-11-has.patch"
)
CALL_FLAGS_PATCH = (
    DELTA
    / "0019-jscript-call-not-get-when-METHOD-PROPERTYGET-carries-arguments.patch"
)
SHELL_BROWSER_PATCH = (
    DELTA / "0020-ieframe-serve-SID_SShellBrowser-from-the-WebBrowser-control.patch"
)
PREAUTH_BYPASS_PATCH = (
    DELTA / "0021-xgameruntime-use-preauth-without-oauth-refresh.patch"
)
AGE_GROUP_PATCH = (
    DELTA / "0022-xgameruntime-read-the-age-group-claim-it-matches.patch"
)
MAPPED_IMAGE_READ_PATCH = (
    DELTA / "0023-ntdll-read-the-main-image-back-as-it-was-mapped.patch"
)
FULLSCREEN_FRAME_PATCH = (
    DELTA / "0024-winex11-keep-a-window-s-frame-and-place-across-fullscreen-changes.patch"
)
DEVICE_NAME_PATCH = (
    DELTA / "0025-winevulkan-name-the-device-a-program-creates.patch"
)
APP_SAVE_PICKER_PATCH = (
    DELTA / "0026-windows.storage-implement-the-Windows-App-SDK-file-save-picker.patch"
)
GAME_CONFIG_PATCH = (
    DELTA / "0027-xgameruntime-accept-a-MicrosoftGame.config-without-an-MSAAppId.patch"
)
WOW64_SUSPEND_PATCH = (
    DELTA / "0028-ntdll-add-RtlWow64SuspendThread-semi-stub-implementation.patch"
)
PLAIN_HTTP_PATCH = (
    DELTA / "0029-xgameruntime-answer-an-http-URL-s-security-query-without-a-request.patch"
)
WAKE_ADDRESS_PATCH = (
    DELTA / "0030-ntdll-unlink-a-woken-wait-on-address-entry-before-releasing-it.patch"
)
LISTEN_TIMEOUT_PATCH = (
    DELTA / "0031-wininet-accept-INTERNET_OPTION_LISTEN_TIMEOUT-on-a-handle.patch"
)
GAME_INVITE_PATCH = (
    DELTA / "0032-xgameruntime-serve-the-XGameInvite-class.patch"
)
TITLE_APARTMENT_PATCH = (
    DELTA / "0033-xgameruntime-leave-the-title-s-thread-its-COM-apartment-when-asked.patch"
)
TITLE_PROGRAMS_PATCH = (
    DELTA / "0034-ntdll-start-a-title-s-other-executables-from-the-image-map.patch"
)
KEEP_MAXIMIZED_PATCH = (
    DELTA / "0035-winex11-keep-a-maximized-window-maximized-while-it-is-fullscreen.patch"
)
DIRECT_SYSCALLS_PATCH = (
    DELTA / "0036-ntdll-serve-direct-system-calls-when-asked.patch"
)
UWP_OPEN_PICKER_PATCH = (
    DELTA / "0037-windows.storage-implement-the-file-open-picker.patch"
)
WAYLAND_KEYS_PATCH = (
    DELTA / "0038-winewayland-leave-the-keys-to-the-focused-window.patch"
)
GRABBED_CTRL_PATCH = (
    DELTA / "0039-winex11-send-the-modifiers-a-keyboard-grab-kept-from-the-window.patch"
)
VECTOR_REGISTERS_PATCH = (
    DELTA / "0040-ntdll-save-the-vector-registers-xsavec-leaves-out.patch"
)
CENTROID_PATCH = (
    DELTA / "0041-wined3d-interpolate-at-the-centroid-when-a-shader-asks.patch"
)
LICENSE_TOKEN_PATCH = (
    DELTA / "0042-xgameruntime-ask-the-launcher-for-the-title-s-license-token.patch"
)
GLOBALROOT_PATCH = (
    DELTA / "0043-ntdll-open-DOS-files-through-GLOBALROOT.patch"
)
TITLE_CLASSES_PATCH = (
    DELTA / "0044-xgameruntime-serve-XError-XGameProtocol-and-XPersistentLocalStorage.patch"
)
GAME_SAVE_PATCH = (
    DELTA / "0045-xgameruntime-serve-XGameSave-from-the-prefix.patch"
)
XCURL_REQUESTS_PATCH = (
    DELTA / "0046-winhttp-send-the-requests-Microsoft-s-XCurl-makes.patch"
)
DEVICE_TOKEN_PATCH = (
    DELTA / "0047-xgameruntime-name-the-device-in-a-title-s-token.patch"
)
TITLE_EVENTS_PATCH = (
    DELTA / "0048-xgameruntime-tell-a-title-its-user-its-services-and-its-port.patch"
)
ADD_ON_LICENCES_PATCH = (
    DELTA / "0049-xgameruntime-answer-for-the-Store-s-add-on-licences.patch"
)
# The follow-ups after 0013. They were first applied around the manifest so
# that native22 kept verifying; native23 pins every file they change.
LATE_PATCHES = (FSYNC_PATCH, VM_COUNTERS_PATCH, TIME_ZONE_PATCH,
                GAME_EVENT_PATCH, INTL_PATCH, CALL_FLAGS_PATCH,
                SHELL_BROWSER_PATCH, PREAUTH_BYPASS_PATCH, AGE_GROUP_PATCH,
                MAPPED_IMAGE_READ_PATCH, FULLSCREEN_FRAME_PATCH,
                DEVICE_NAME_PATCH, APP_SAVE_PICKER_PATCH, GAME_CONFIG_PATCH,
                WOW64_SUSPEND_PATCH, PLAIN_HTTP_PATCH,
                WAKE_ADDRESS_PATCH, LISTEN_TIMEOUT_PATCH,
                GAME_INVITE_PATCH, TITLE_APARTMENT_PATCH,
                TITLE_PROGRAMS_PATCH, KEEP_MAXIMIZED_PATCH,
                DIRECT_SYSCALLS_PATCH, UWP_OPEN_PICKER_PATCH,
                WAYLAND_KEYS_PATCH, GRABBED_CTRL_PATCH,
                VECTOR_REGISTERS_PATCH, CENTROID_PATCH,
                LICENSE_TOKEN_PATCH, GLOBALROOT_PATCH,
                TITLE_CLASSES_PATCH, GAME_SAVE_PATCH,
                XCURL_REQUESTS_PATCH, DEVICE_TOKEN_PATCH,
                TITLE_EVENTS_PATCH, ADD_ON_LICENCES_PATCH)
SOURCE_SUMS = DELTA / "SOURCE-SHA256SUMS"
CHANGED_FILES = {
    "dlls/combase/combase.c",
    "dlls/combase/combase_private.h",
    "dlls/combase/dcom.idl",
    "dlls/combase/marshal.c",
    "dlls/combase/stubmanager.c",
    "dlls/ieframe/shellbrowser.c",
    "dlls/ieframe/webbrowser.c",
    "dlls/jscript/Makefile.in",
    "dlls/jscript/dispex.c",
    "dlls/jscript/global.c",
    "dlls/jscript/intl.c",
    "dlls/jscript/jscript.h",
    "dlls/jscript/string.c",
    "dlls/kernelbase/debug.c",
    "dlls/ntdll/Makefile.in",
    "dlls/ntdll/ntdll.spec",
    "dlls/ntdll/process.c",
    "dlls/ntdll/sync.c",
    "dlls/ntdll/unix/file.c",
    "dlls/ntdll/unix/fsync.c",
    "dlls/ntdll/unix/fsync.h",
    "dlls/ntdll/unix/loader.c",
    "dlls/ntdll/unix/process.c",
    "dlls/ntdll/unix/server.c",
    "dlls/ntdll/unix/signal_x86_64.c",
    "dlls/ntdll/unix/sync.c",
    "dlls/ntdll/unix/system.c",
    "dlls/ntdll/unix/unix_private.h",
    "dlls/ntdll/unix/virtual.c",
    "dlls/ole32/dcom.idl",
    "dlls/windows.storage.applicationdata/Makefile.in",
    "dlls/windows.storage.applicationdata/main.c",
    "dlls/windows.storage.applicationdata/private.h",
    "dlls/windows.storage.applicationdata/storagefile.c",
    "dlls/windows.storage/Makefile.in",
    "dlls/windows.storage/classes.idl",
    "dlls/windows.storage/main.c",
    "dlls/windows.storage/openpicker.c",
    "dlls/windows.storage/pickers.c",
    "dlls/windows.storage/private.h",
    "dlls/windows.storage/savepicker.c",
    "dlls/windows.storage/tests/storage.c",
    "dlls/windows.storage/vector.c",
    "dlls/windows.storage/winappsavepicker.c",
    "dlls/wined3d/glsl_shader.c",
    "dlls/winevulkan/loader.c",
    "dlls/winewayland.drv/wayland.c",
    "dlls/winewayland.drv/wayland_text_input.c",
    "dlls/winex11.drv/event.c",
    "dlls/winex11.drv/keyboard.c",
    "dlls/winex11.drv/window.c",
    "dlls/winex11.drv/x11drv.h",
    "dlls/winhttp/request.c",
    "dlls/winhttp/session.c",
    "dlls/winhttp/winhttp_private.h",
    "dlls/wininet/internet.c",
    "dlls/xgameruntime/GDKComponent/System/XStoreLicenseToken.c",
    "dlls/xgameruntime/GDKComponent/System/Networking/XNetworking.c",
    "dlls/xgameruntime/GDKComponent/System/TitleEvents.c",
    "dlls/xgameruntime/GDKComponent/System/XGameSave.c",
    "dlls/xgameruntime/GDKComponent/System/XGameServices.c",
    "dlls/xgameruntime/tests/taskqueue.c",
    "dlls/xgameruntime/GDKComponent/System/User/XUser.c",
    "dlls/xgameruntime/GDKComponent/System/User/XUser.h",
    "dlls/xgameruntime/GDKComponent/System/User/DeviceAuth.c",
    "dlls/xgameruntime/GDKComponent/System/User/DeviceAuth.h",
    "dlls/xgameruntime/GDKComponent/System/User/Token.c",
    "dlls/xgameruntime/GDKComponent/System/User/Token.h",
    "dlls/xgameruntime/GDKComponent/System/Threading/XAsync.c",
    "dlls/xgameruntime/GDKComponent/System/Threading/XAsync.h",
    "dlls/xgameruntime/GDKComponent/System/XStore.c",
    "dlls/xgameruntime/GDKComponent/System/XGameEvent.c",
    "dlls/xgameruntime/GDKComponent/System/XGameInvite.c",
    "dlls/xgameruntime/GDKComponent/InitInternalGDKC.c",
    "dlls/xgameruntime/GDKComponent/System/XGame.c",
    "dlls/xgameruntime/GDKComponent/System/XSystem.c",
    "dlls/xgameruntime/GDKComponent/System/Networking/HTTPClient.c",
    "dlls/xgameruntime/Makefile.in",
    "dlls/xgameruntime/main.c",
    "dlls/xgameruntime/private.h",
    "dlls/xgameruntime/tests/xgameruntime.c",
    "include/Makefile.in",
    "include/comsvcs.idl",
    "include/microsoft.ui.idl",
    "include/microsoft.windows.storage.pickers.idl",
    "include/objidlbase.idl",
    "include/psapi.h",
    "include/windows.storage.pickers.idl",
    "include/winternl.h",
    "include/xgame.idl",
    "include/xgameerr.h",
    "include/wine/server_protocol.h",
    "include/winhttp.h",
    "include/xtaskqueue.h",
    "libs/uuid/uuid.c",
    "server/Makefile.in",
    "server/fsync.c",
    "server/fsync.h",
    "server/inproc_sync.c",
    "server/main.c",
    "server/process.c",
    "server/protocol.def",
    "server/request_handlers.h",
    "server/request_trace.h",
    "server/thread.c",
}
PINNED_SOURCE_FILES = CHANGED_FILES | {"dlls/winex11.drv/init.c"}


XGAME_C = "dlls/xgameruntime/GDKComponent/System/XGame.c"
# Just enough of Wine to compile XGame.c's MicrosoftGame.config parser on its
# own and run it on a file.
_PARSER_PRELUDE = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef int BOOL;
typedef unsigned char BOOLEAN;
typedef uint32_t UINT32;
typedef size_t SIZE_T;
typedef int32_t HRESULT;
#define TRUE 1
#define FALSE 0
#define S_OK ((HRESULT)0)
#define E_GAMERUNTIME_GAMECONFIG_BAD_FORMAT ((HRESULT)0x8924010B)
const char *debugstr_an( const char *s, int n ) { (void)s; (void)n; return ""; }
#define WARN(...) fprintf(stderr, __VA_ARGS__)
UINT32 winegdk_game_title_id;
char winegdk_game_msa_app_id[17];
BOOLEAN winegdk_game_msa_full_trust;
"""
_PARSER_MAIN = r"""
int main( int argc, char **argv )
{
    static char buffer[1 << 16];
    FILE *file = fopen( argv[1], "rb" );
    size_t read = fread( buffer, 1, sizeof(buffer) - 1, file );
    HRESULT hr;

    (void)argc;
    fclose( file );
    buffer[read] = 0;
    hr = parse_game_config( buffer );
    printf( "%08x %08x %s %d\n", (unsigned)hr, winegdk_game_title_id,
            winegdk_game_msa_app_id, winegdk_game_msa_full_trust );
    return 0;
}
"""


def _xgame_source(patches):
    """XGame.c as the given patches leave it: 0001 creates the file."""
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["git", "init", "-q", tmp], check=True)
        for patch in patches:
            subprocess.run(["git", "-C", tmp, "apply", f"--include={XGAME_C}",
                            str(patch)], check=True)
        return (Path(tmp) / XGAME_C).read_bytes()


def _parser_program(source):
    """The config parser of an XGame.c, with a main() around it."""
    text = source.decode()
    start = text.index("static BOOL ascii_space(")
    helpers = text[start:text.index("\n}\n", start) + 3]
    start = text.index("static const char *skip_xml_misc(")
    end = text.index("malformed:\n    return E_GAMERUNTIME_GAMECONFIG_BAD_FORMAT;"
                     "\n}\n", start)
    parser = text[start:text.index("}\n", end) + 2]
    return _PARSER_PRELUDE + helpers + parser + _PARSER_MAIN



class WineGdkSourceDeltaTests(unittest.TestCase):
    def _constant(self, name):
        match = re.search(
            rf'^readonly {name}="([^"]+)"', SCRIPT.read_text(), re.MULTILINE)
        self.assertIsNotNone(match, name)
        return match.group(1)

    def test_builder_pins_target_base_patch_and_all_changed_sources(self):
        self.assertEqual(self._constant("EXPECTED_COMMIT"),
                         WINEGDK_SOURCE_COMMIT)
        self.assertRegex(self._constant("PUBLIC_BASE_COMMIT"),
                         r"^[0-9a-f]{40}$")
        self.assertEqual(
            hashlib.sha256(BASE_PATCH.read_bytes()).hexdigest(),
            self._constant("VENDORED_BASE_PATCH_SHA256"),
        )
        self.assertEqual(
            hashlib.sha256(PATCH.read_bytes()).hexdigest(),
            self._constant("VENDORED_PATCH_SHA256"),
        )
        self.assertEqual(
            hashlib.sha256(FOLLOWUP_PATCH.read_bytes()).hexdigest(),
            self._constant("VENDORED_FOLLOWUP_PATCH_SHA256"),
        )
        self.assertEqual(
            hashlib.sha256(ACHIEVEMENTS_PATCH.read_bytes()).hexdigest(),
            self._constant("VENDORED_ACHIEVEMENTS_PATCH_SHA256"),
        )
        self.assertEqual(
            hashlib.sha256(CONTEXT_CALLBACK_PATCH.read_bytes()).hexdigest(),
            self._constant("VENDORED_CONTEXT_CALLBACK_PATCH_SHA256"),
        )
        self.assertEqual(
            hashlib.sha256(CLIENT_SURFACE_PATCH.read_bytes()).hexdigest(),
            self._constant("VENDORED_CLIENT_SURFACE_PATCH_SHA256"),
        )
        self.assertEqual(
            hashlib.sha256(XSTORE_PATCH.read_bytes()).hexdigest(),
            self._constant("VENDORED_XSTORE_PATCH_SHA256"),
        )
        self.assertEqual(
            hashlib.sha256(MAPPED_FD_PATCH.read_bytes()).hexdigest(),
            self._constant("VENDORED_MAPPED_FD_PATCH_SHA256"),
        )
        self.assertEqual(
            hashlib.sha256(PATH_MAP_PATCH.read_bytes()).hexdigest(),
            self._constant("VENDORED_PATH_MAP_PATCH_SHA256"),
        )
        self.assertEqual(
            hashlib.sha256(XSYSTEM_PATCH.read_bytes()).hexdigest(),
            self._constant("VENDORED_XSYSTEM_PATCH_SHA256"),
        )
        self.assertEqual(
            hashlib.sha256(SAVE_PICKER_PATCH.read_bytes()).hexdigest(),
            self._constant("VENDORED_SAVE_PICKER_PATCH_SHA256"),
        )
        self.assertEqual(
            hashlib.sha256(WAYLAND_SEAT_PATCH.read_bytes()).hexdigest(),
            self._constant("VENDORED_WAYLAND_SEAT_PATCH_SHA256"),
        )
        self.assertEqual(
            hashlib.sha256(GAMING_SERVICES_PATCH.read_bytes()).hexdigest(),
            self._constant("VENDORED_GAMING_SERVICES_PATCH_SHA256"),
        )
        self.assertEqual(
            hashlib.sha256(PRIVATE_USAGE_PATCH.read_bytes()).hexdigest(),
            self._constant("VENDORED_PRIVATE_USAGE_PATCH_SHA256"),
        )
        self.assertEqual(
            hashlib.sha256(FSYNC_PATCH.read_bytes()).hexdigest(),
            self._constant("VENDORED_FSYNC_PATCH_SHA256"),
        )
        self.assertEqual(
            hashlib.sha256(GAME_EVENT_PATCH.read_bytes()).hexdigest(),
            self._constant("VENDORED_GAME_EVENT_PATCH_SHA256"),
        )
        self.assertEqual(
            hashlib.sha256(SOURCE_SUMS.read_bytes()).hexdigest(),
            self._constant("SOURCE_SHA256SUMS_SHA256"),
        )
        self.assertEqual(
            hashlib.sha256(SOURCE_SUMS.read_bytes()).hexdigest(),
            WINEGDK_SOURCE_MANIFEST_SHA256,
        )
        pinned = {
            line.split("  ", 1)[1]
            for line in SOURCE_SUMS.read_text().splitlines() if line
        }
        self.assertEqual(pinned, PINNED_SOURCE_FILES)

    def test_patch_completes_native_context_and_file_picker_without_patcher(self):
        text = PATCH.read_text()
        followup = FOLLOWUP_PATCH.read_text()
        achievements = ACHIEVEMENTS_PATCH.read_text()
        context_callback = CONTEXT_CALLBACK_PATCH.read_text()
        xstore = XSTORE_PATCH.read_text()
        mapped_fd = (MAPPED_FD_PATCH.read_text() + PATH_MAP_PATCH.read_text()
                     + XSYSTEM_PATCH.read_text()
                     + SAVE_PICKER_PATCH.read_text()
                     + WAYLAND_SEAT_PATCH.read_text()
                     + GAMING_SERVICES_PATCH.read_text()
                     + PRIVATE_USAGE_PATCH.read_text()
                     + "".join(path.read_text() for path in LATE_PATCHES))
        self.assertTrue(text.startswith(f"From {WINEGDK_SOURCE_COMMIT} "))
        changed = {
            left for left, right in re.findall(
                r"^diff --git a/(\S+) b/(\S+)$",
                text + followup + achievements + context_callback + xstore
                + mapped_fd,
                re.MULTILINE,
            )
            if left == right
        }
        self.assertEqual(changed, CHANGED_FILES)

        additions = "\n".join(
            line[1:] for line in (
                text + followup + achievements + context_callback
            ).splitlines()
            if line.startswith("+") and not line.startswith("+++")
        )
        self.assertIn("WineGDKLoadGameConfig", additions)
        self.assertIn("XUserGetTokenAndSignatureUtf16Data", additions)
        self.assertIn("xbl_privileges", additions)
        self.assertIn("if (sandboxIdUsed)", additions)
        self.assertIn("native Xbox app configuration ready", additions)
        self.assertIn("*maxUsers = 1", additions)
        self.assertIn("XUserGamertagComponent_ModerSuffix", additions)
        self.assertIn("result_token_len + 1", additions)
        self.assertIn("result_token_utf16_count * sizeof(WCHAR)", additions)
        self.assertIn("performing native InitializeApiImplEx2 one-time attempt",
                      additions)
        self.assertIn("INIT_ONCE", additions)
        self.assertIn("realms_token", additions)
        self.assertIn("https://pocket.realms.minecraft.net/", additions)
        self.assertIn("pocket.realms.minecraft.net", additions)
        self.assertIn("bedrock.frontend.realms.minecraft-services.net",
                      additions)
        self.assertIn("bedrock.frontendlegacy.realms.minecraft-services.net",
                      additions)
        self.assertIn(
            "RuntimeClass_Microsoft_Windows_Storage_Pickers_FileOpenPicker",
            additions,
        )
        self.assertIn("IFileOpenPickerFactory", additions)
        self.assertIn("PickSingleFileAsync", additions)
        self.assertIn("PickMultipleFilesAsync", additions)
        self.assertIn("FOS_ALLOWMULTISELECT", additions)
        self.assertIn("CLSID_FileOpenDialog", additions)
        followup_additions = "\n".join(
            line[1:] for line in followup.splitlines()
            if line.startswith("+") and not line.startswith("+++")
        )
        followup_deletions = "\n".join(
            line[1:] for line in followup.splitlines()
            if line.startswith("-") and not line.startswith("---")
        )
        self.assertIn("IMPORTS = uuid shell32 ole32 comdlg32 combase",
                      followup_additions)
        self.assertIn("OPENFILENAMEW dialog = {0}", followup_additions)
        self.assertIn("GetOpenFileNameW( &dialog )", followup_additions)
        self.assertIn("dialog.hwndOwner = operation->hwnd",
                      followup_additions)
        self.assertIn("OFN_FILEMUSTEXIST", followup_additions)
        self.assertIn("OFN_PATHMUSTEXIST", followup_additions)
        self.assertIn("hr = show_file_dialog( operation, &result );",
                      followup_additions)
        self.assertIn("operation_complete( operation, hr, result );",
                      followup_additions)
        self.assertIn(
            "RuntimeClass_Windows_Storage_StorageFile",
            followup_additions,
        )
        self.assertIn("storage_file_statics_iid", followup_additions)
        self.assertIn("statics_GetFileFromPathAsync", followup_additions)
        self.assertIn("IID_IAsyncOperation_StorageFile",
                      followup_additions)
        self.assertIn("IID_IStorageItem", followup_additions)
        self.assertIn("item_get_Name", followup_additions)
        self.assertIn("item_get_Path", followup_additions)
        self.assertIn("HANDLE thread;", followup_deletions)
        self.assertIn("CloseHandle( operation->thread )", followup_deletions)
        self.assertIn("static DWORD WINAPI file_picker_worker",
                      followup_deletions)
        self.assertIn("operation_add_ref( operation );", followup_deletions)
        self.assertIn("CreateThread(", followup_deletions)
        self.assertIn("completed typed async operation", followup)
        self.assertIn("caller apartment", followup)
        self.assertNotIn("IFileDialog_Show( file_dialog, NULL )",
                         followup_additions)
        self.assertEqual(
            followup_deletions.count(
                "IFileDialog_Show( file_dialog, operation->hwnd )"
            ),
            1,
        )
        self.assertIn("IPickFileResult_AddRef( *results = operation->result )",
                      additions)
        self.assertNotIn("payments.realms.minecraft-services.net", additions)
        self.assertNotIn("WineGDKApplyOnlinePatches", additions)
        self.assertNotIn("VirtualProtect", additions)
        self.assertNotIn("GetModuleInformation", additions)

        deletions = "\n".join(
            line[1:] for line in PATCH.read_text().splitlines()
            if line.startswith("-") and not line.startswith("---")
        )
        self.assertIn("WineGDKApplyOnlinePatches", deletions)
        self.assertIn("VirtualProtect", deletions)

        achievement_additions = "\n".join(
            line[1:] for line in achievements.splitlines()
            if line.startswith("+") and not line.startswith("+++")
        )
        for field in (
            '"achievements_token"',
            '"achievements_uhs"',
            '"achievements_expiry_epoch"',
        ):
            self.assertIn(field, achievement_additions)
        self.assertIn(
            'url_host_matches( url, "achievements.xboxlive.com", FALSE )',
            achievement_additions,
        )
        self.assertIn(
            "if (!achievements_request && FAILED( dowork_hr ))",
            achievement_additions,
        )
        self.assertIn(
            "user_impl->user_token, rp, &xsts_token, &token_uhs",
            achievement_additions,
        )
        self.assertIn(
            "using user-only XSTS for Xbox Achievements.",
            achievement_additions,
        )
        trace_guard = (
            "if (SUCCEEDED( dowork_hr ))\n"
            '                    TRACE( "using user-only XSTS for Xbox '
            'Achievements.\\n" );'
        )
        self.assertEqual(achievement_additions.count(trace_guard), 1)
        self.assertNotIn(
            "if (SUCCEEDED( dowork_hr ))\n"
            "                if (SUCCEEDED( dowork_hr ))",
            achievement_additions,
        )
        self.assertIn('GetJsonStringValue( object, L"uhs"', achievements)
        for strict_decimal_guard in (
            "if (!length) return E_FAIL;",
            "if (text[i] < '0' || text[i] > '9') return E_FAIL;",
            "if (parsed > (~(UINT64)0 - digit) / 10) return E_FAIL;",
            "if (!parsed) return E_FAIL;",
            "if (text[i] < L'0' || text[i] > L'9') return FALSE;",
            "if (parsed > (~(UINT64)0 - digit) / 10) return FALSE;",
            "if (!parsed) return FALSE;",
        ):
            self.assertIn(strict_decimal_guard, achievement_additions)
        self.assertIn(
            "ParseDecimalUint64( uhs_str, uhs_str_len, uhs )",
            achievement_additions,
        )
        self.assertNotIn("strtoull( uhs_str", achievement_additions)
        for lock_operation in (
            "InitializeSRWLock( &impl->achievements_lock )",
            "AcquireSRWLockShared(",
            "ReleaseSRWLockShared(",
            "AcquireSRWLockExclusive(",
            "ReleaseSRWLockExclusive(",
        ):
            self.assertIn(lock_operation, achievement_additions)
        self.assertEqual(
            achievement_additions.count(
                "RequestXstsTokenForRelyingParty(\n"
                "                            user_impl->user_token, rp, "
                "&xsts_token,"
            ),
            1,
        )
        self.assertIn(
            "now > 0 ? now + 3 * 3600 : 0",
            achievement_additions,
        )
        self.assertIn(
            "user_impl->achievements_token =\n"
            "                                    cached_token;",
            achievement_additions,
        )
        self.assertNotIn("rewrite_minecraft_achievements_url", achievements)
        self.assertNotIn("896928775", achievements)
        self.assertNotIn("1739947436", achievements)
        self.assertLess(
            achievements.index("if (achievements_request)"),
            achievements.index(
                "else if (DeviceAuth_IsInitialized() && "
                "user_impl->oauth_token"
            ),
        )

        xstore_additions = "\n".join(
            line[1:] for line in xstore.splitlines()
            if line.startswith("+") and not line.startswith("+++")
        )
        xstore_deletions = "\n".join(
            line[1:] for line in xstore.splitlines()
            if line.startswith("-") and not line.startswith("---")
        )
        # Neither store query may fabricate an answer any more: no async is
        # begun, so the caller's block and its unknown task queue stay untouched.
        self.assertEqual(xstore_additions.count("E_GAMESTORE_NETWORK_ERROR"), 4)
        self.assertIn("no store service available, failing the", xstore_additions)
        for fabricated in (
            'XAsyncBegin( asyncBlock, NULL, store_QueryGameLicenseAsync',
            'XAsyncBegin( asyncBlock, NULL, store_QueryAssociatedProductsAsync',
            'XAsyncComplete( data->async, S_OK, 144 )',
            'memset( data->buffer, 0, data->bufferSize )',
            'p[64] = 1;  /* isActive = true */',
        ):
            self.assertIn(fabricated, xstore_deletions)
        for begun in ("XAsyncBegin(", "XAsyncGetResult(", "XAsyncComplete("):
            self.assertNotIn(begun, xstore_additions)
        # A queue this DLL does not own may still be the native sidecar's.
        for routed in (
            "WineGDKGetNativeThreading",
            "IXThreadingImpl_XTaskQueueDuplicateHandle",
            "IXThreadingImpl_XTaskQueueSubmitDelayedCallback",
            "IXThreadingImpl_XTaskQueueCloseHandle",
            "stateImpl->queueIsNative = TRUE",
            "belongs to neither task queue implementation",
        ):
            self.assertIn(routed, xstore_additions)
        self.assertIn(
            "is not a Wine XTaskQueue, using process queue",
            xstore_deletions,
        )

        context_additions = "\n".join(
            line[1:] for line in context_callback.splitlines()
            if line.startswith("+") and not line.startswith("+++")
        )
        for marker in (
            "struct thread_context *context = impl_from_IContextCallback",
            "CoGetContextToken((ULONG_PTR *)&current_context)",
            "apartment_get_current_or_mta()",
            "IRundown_DoCallback",
            "IRundown_DoNonreentrantCallback",
            "RPC_E_SERVERFAULT",
        ):
            self.assertIn(marker, context_additions)
        self.assertNotIn("RoFailFastWithErrorContext", context_additions)

    def test_builder_replays_reviewed_r12_then_native_delta(self):
        text = SCRIPT.read_text()
        self.assertIn('apply --check "$VENDORED_BASE_PATCH"', text)
        self.assertIn('apply --check "$VENDORED_PATCH"', text)
        self.assertIn('apply --check "$VENDORED_FOLLOWUP_PATCH"', text)
        self.assertIn(
            'apply --check "$VENDORED_ACHIEVEMENTS_PATCH"',
            text,
        )
        self.assertIn(
            'apply --check "$VENDORED_CONTEXT_CALLBACK_PATCH"',
            text,
        )
        self.assertLess(text.index('apply "$VENDORED_BASE_PATCH"'),
                        text.index('apply --check "$VENDORED_PATCH"'))
        self.assertLess(text.index('apply "$VENDORED_PATCH"'),
                        text.index('apply --check "$VENDORED_FOLLOWUP_PATCH"'))
        self.assertLess(
            text.index('apply "$VENDORED_FOLLOWUP_PATCH"'),
            text.index('apply --check "$VENDORED_ACHIEVEMENTS_PATCH"'),
        )
        self.assertLess(
            text.index('apply "$VENDORED_ACHIEVEMENTS_PATCH"'),
            text.index('apply --check "$VENDORED_CONTEXT_CALLBACK_PATCH"'),
        )
        self.assertIn('apply --check "$VENDORED_XSTORE_PATCH"', text)
        self.assertLess(
            text.index('apply "$VENDORED_CLIENT_SURFACE_PATCH"'),
            text.index('apply --check "$VENDORED_XSTORE_PATCH"'),
        )
        self.assertNotIn("VENDORED_PICKER_COMPLETION_PATCH", text)

    def test_container_builder_applies_hash_locked_followup(self):
        text = CONTAINER_SCRIPT.read_text()
        self.assertIn(
            'readonly VENDORED_FOLLOWUP_PATCH_SHA256='
            f'"{hashlib.sha256(FOLLOWUP_PATCH.read_bytes()).hexdigest()}"',
            text,
        )
        self.assertIn('apply --check "$VENDORED_FOLLOWUP_PATCH"', text)
        self.assertIn(
            'readonly VENDORED_ACHIEVEMENTS_PATCH_SHA256='
            f'"{hashlib.sha256(ACHIEVEMENTS_PATCH.read_bytes()).hexdigest()}"',
            text,
        )
        self.assertIn(
            'apply --check "$VENDORED_ACHIEVEMENTS_PATCH"',
            text,
        )
        self.assertIn(
            'readonly VENDORED_CONTEXT_CALLBACK_PATCH_SHA256='
            f'"{hashlib.sha256(CONTEXT_CALLBACK_PATCH.read_bytes()).hexdigest()}"',
            text,
        )
        self.assertIn(
            'apply --check "$VENDORED_CONTEXT_CALLBACK_PATCH"',
            text,
        )
        self.assertLess(
            text.index('archive --format=tar "$EXPECTED_COMMIT"'),
            text.index('apply --check "$VENDORED_FOLLOWUP_PATCH"'),
        )
        self.assertLess(
            text.index('apply "$VENDORED_FOLLOWUP_PATCH"'),
            text.index('apply --check "$VENDORED_ACHIEVEMENTS_PATCH"'),
        )
        self.assertLess(
            text.index('apply "$VENDORED_ACHIEVEMENTS_PATCH"'),
            text.index('apply --check "$VENDORED_CONTEXT_CALLBACK_PATCH"'),
        )
        self.assertIn(
            'readonly VENDORED_XSTORE_PATCH_SHA256='
            f'"{hashlib.sha256(XSTORE_PATCH.read_bytes()).hexdigest()}"',
            text,
        )
        self.assertLess(
            text.index('apply "$VENDORED_CLIENT_SURFACE_PATCH"'),
            text.index('apply --check "$VENDORED_XSTORE_PATCH"'),
        )
        self.assertNotIn("VENDORED_PICKER_COMPLETION_PATCH", text)

    def test_builder_can_finalize_the_verified_prefix_after_install(self):
        text = SCRIPT.read_text()
        self.assertIn(
            'local work_root="$1"\n  local prefix="$work_root/prefix"',
            text,
        )
        self.assertIn(
            'BOL_WINEGDK_INTERNAL=1 "$SCRIPT_PATH" --internal-finalize '
            '"$WORK_ROOT"',
            text,
        )
        self.assertIn(
            "source_manifest_sha256=$SOURCE_SHA256SUMS_SHA256",
            text,
        )
        self.assertIn(
            "source_manifest_sha256=$EXPECTED_SOURCE_MANIFEST_SHA256",
            CONTAINER_SCRIPT.read_text(),
        )

    def test_tier_one_identity_includes_the_vendored_source_manifest(self):
        build = BUILD_WORKFLOW.read_text()
        engine = ENGINE_WORKFLOW.read_text()
        release = RELEASE_WORKFLOW.read_text()
        # One script names the release, from the commit, the manifest and
        # the build recipe; no workflow spells the name out itself.
        tag_script = (ROOT / "scripts/winegdk-release-tag.sh").read_text()
        self.assertIn("pin WINEGDK_SOURCE_MANIFEST_SHA256", tag_script)
        self.assertIn(
            'echo "winegdk-${commit:0:12}-${manifest:0:12}'
            '${recipe:+-$recipe}"', tag_script)
        self.assertIn('tag="$(scripts/winegdk-release-tag.sh)"', build)
        self.assertIn('out="winegdk-prefix-${tag#winegdk-}.tar.gz"', build)
        self.assertIn('scripts/release-files.sh publish "$TARBALL"', build)
        # The store first, then the release the prefix had of its own.
        self.assertIn('scripts/release-files.sh fetch "$prefix_archive"', engine)
        self.assertIn('"$tag"', engine)
        self.assertIn(
            'needs_build "$wtag" "winegdk-prefix-${wtag#winegdk-}.tar.gz"',
            release,
        )
        self.assertIn(
            '"source_manifest_sha256": expected_source_manifest',
            PACKAGER.read_text(),
        )

    def test_packager_overlays_prefix_only_after_isolated_snapshot(self):
        text = PACKAGER.read_text()
        snapshot = 'cp -al "$ENGINE_DIR/." "$STAGED_ENGINE/"'
        overlay = (
            'cp -a --remove-destination "$WINEGDK_PREFIX/." '
            '"$STAGED_ENGINE/files/"'
        )
        self.assertIn(snapshot, text)
        self.assertIn(overlay, text)
        self.assertLess(text.index(snapshot), text.index(overlay))

    def test_packager_removes_the_legacy_i386_unix_runtime(self):
        text = PACKAGER.read_text()
        overlay = (
            'cp -a --remove-destination "$WINEGDK_PREFIX/." '
            '"$STAGED_ENGINE/files/"'
        )
        removal = (
            'rm -rf "$STAGED_ENGINE/files/lib/wine/i386-unix"'
        )
        self.assertIn(removal, text)
        self.assertIn(
            '! -e "$STAGED_ENGINE/files/lib/wine/i386-unix"', text)
        self.assertLess(text.index(overlay), text.index(removal))
        overlay_end = text.index(
            "\nfi\n\n# The combined i386+x86_64 WineGDK build",
            text.index(overlay),
        )
        self.assertLess(overlay_end, text.index(removal))
        self.assertLess(
            text.index('"$WINEGDK_PREFIX/lib/wine/i386-unix"'),
            text.index(overlay),
        )

    def test_winegdk_builders_require_a_pure_wow64_prefix(self):
        for script, prefix_name in (
            (SCRIPT, "prefix"),
            (CONTAINER_SCRIPT, "PREFIX"),
        ):
            with self.subTest(script=script.name):
                text = script.read_text()
                path = f'"${prefix_name}/lib/wine/i386-unix"'
                self.assertIn(f"! -e {path}", text)
                self.assertIn(f"! -L {path}", text)

    def test_the_container_builder_applies_every_vendored_patch(self):
        """The container script is what CI actually runs.

        Wiring a patch into the Bullseye script alone left CI exporting the
        source without it, and the build died on the source-hash check with
        nothing pointing at the omission.
        """
        text = CONTAINER_SCRIPT.read_text()
        # 0001 and the r12 base are already inside the commit the container
        # exports; every follow-up has to be applied on top of it by name.
        for path in (
            FOLLOWUP_PATCH,
            ACHIEVEMENTS_PATCH,
            CONTEXT_CALLBACK_PATCH,
            CLIENT_SURFACE_PATCH,
            XSTORE_PATCH,
            MAPPED_FD_PATCH,
            PATH_MAP_PATCH,
            XSYSTEM_PATCH,
        ):
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            with self.subTest(patch=path.name):
                self.assertIn(path.name, text, f"{path.name} is never applied")
                self.assertIn(digest, text, f"{path.name} is not pinned")

    def test_no_workflow_quotes_a_container_script_containing_an_apostrophe(self):
        """A quoted container script must not contain an apostrophe.

        Workflows hand a whole shell script to `docker run` as one
        single-quoted argument. An apostrophe inside it -- in a comment, even
        -- closes that argument, so the container runs a truncated script and
        the remainder is executed by the runner host instead. That is how an
        `apt-get install` ended up on the runner, failing with "are you root?"
        while the container had happily run everything before it.
        """
        opener = re.compile(r"^(\s*)bash .*-c '$")
        for workflow in sorted((ROOT / ".github/workflows").glob("*.yml")):
            lines = workflow.read_text().splitlines()
            inside = None
            for number, line in enumerate(lines, start=1):
                if inside is None:
                    match = opener.match(line)
                    if match:
                        inside = match.group(1)
                    continue
                if line.strip() == "'" :
                    inside = None
                    continue
                with self.subTest(workflow=workflow.name, line=number):
                    self.assertNotIn(
                        "'", line,
                        f"{workflow.name}:{number} would end the quoted "
                        "script passed to the container")

    def test_no_build_script_line_ends_in_a_doubled_backslash(self):
        """A doubled continuation silently truncates a command's arguments.

        Generating one of these turned `verify_sha256 \\` into a call with a
        literal backslash and no arguments, which `bash -n` accepts happily --
        the package job died on "$2: unbound variable" instead.
        """
        for script in (SCRIPT, CONTAINER_SCRIPT, PACKAGER):
            for number, line in enumerate(
                    script.read_text().splitlines(), start=1):
                if line.rstrip().endswith("\\\\"):
                    self.fail(f"{script.name}:{number} ends in '\\\\'")

    def test_every_pinned_file_line_belongs_to_a_command(self):
        """A file argument whose command was lost runs as a command.

        Merging three patches at one insertion point dropped the
        `verify_sha256 \\` line above each of them: `bash -n` accepts the
        result, and the package job died trying to execute the first patch
        ("Permission denied", exit 126).
        """
        argument = re.compile(r'\s+"\$\{?\w+\}?/[^"]+" \\$')
        for script in (SCRIPT, CONTAINER_SCRIPT, PACKAGER):
            lines = script.read_text().splitlines()
            for number, line in enumerate(lines[1:], start=2):
                if argument.fullmatch(line):
                    with self.subTest(script=script.name, line=number):
                        self.assertTrue(
                            lines[number - 2].rstrip().endswith("\\"),
                            f"{script.name}:{number} continues no command")

    def test_every_packager_pin_matches_the_file_it_names(self):
        """Each verify_sha256 pin must be the digest of its own file.

        Re-pinning one delta with a shell substitution once overwrote the
        r12 README's pin with the native5 README's digest. Nothing caught it
        until a CI package job refused the staged tree.
        """
        text = PACKAGER.read_text()
        roots = {"r12_root": ROOT / "third_party/winegdk-r12",
                 "native_root": DELTA}
        pins = re.findall(
            r'verify_sha256 "\$(\w+)/([^"]+)" \\\n\s*"([0-9a-f]{64})"',
            text)
        self.assertTrue(pins, "no verify_sha256 pins found")
        for variable, relative, digest in pins:
            root = roots.get(variable)
            if root is None:
                continue
            path = root / relative
            with self.subTest(file=f"{variable}/{relative}"):
                self.assertTrue(path.is_file(), f"{path} is pinned but absent")
                self.assertEqual(
                    hashlib.sha256(path.read_bytes()).hexdigest(), digest)

    def test_packager_pins_current_native_source_provenance(self):
        text = PACKAGER.read_text()
        for path in (
            DELTA / "README.md",
            SOURCE_SUMS,
            PATCH,
            FOLLOWUP_PATCH,
            ACHIEVEMENTS_PATCH,
            CONTEXT_CALLBACK_PATCH,
            CLIENT_SURFACE_PATCH,
            XSTORE_PATCH,
            MAPPED_FD_PATCH,
            PATH_MAP_PATCH,
            XSYSTEM_PATCH,
        ):
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            self.assertIn(digest, text, path.name)

    def test_packager_requires_native_app_context_in_both_architectures(self):
        text = PACKAGER.read_text()
        arch_loop = text.index('for arch in "${ARCHES[@]}"; do',
                               text.index("# The native engine must expose"))
        marker = text.index(
            'has_text "$xgdk" "native Xbox app configuration ready"',
            arch_loop,
        )
        loop_end = text.index("\ndone", marker)
        self.assertLess(arch_loop, marker)
        self.assertLess(marker, loop_end)

    def test_packager_attests_and_requires_achievements_fix(self):
        text = PACKAGER.read_text()
        provenance = (
            '"native5/'
            '0003-xgameruntime-use-windows-achievements-token.patch"'
        )
        self.assertIn(provenance, text)
        self.assertIn(
            '"native5/0004-combase-implement-context-callback.patch"',
            text,
        )
        self.assertIn(
            '"native5/0005-winex11-use-client-surface-origin.patch"',
            text,
        )
        self.assertIn(
            '"native5/0006-xgameruntime-stop-faking-xstore-answers.patch"',
            text,
        )
        self.assertNotIn("0005-windows.storage", text)

        arch_loop = text.index('for arch in "${ARCHES[@]}"; do',
                               text.index("# The native engine must expose"))
        marker = text.index(
            '"using user-only XSTS for Xbox Achievements."',
            arch_loop,
        )
        loop_end = text.index("\ndone", marker)
        self.assertLess(arch_loop, marker)
        self.assertLess(marker, loop_end)

        xstore_marker = text.index(
            '"no store service available, failing the"',
            arch_loop,
        )
        self.assertLess(arch_loop, xstore_marker)
        self.assertLess(xstore_marker, loop_end)


    def test_xsystem_answers_every_interface_revision_the_game_asks_for(self):
        """Each GDK library in 1.26.50 asks XSystem for its own interface ID.

        libHttpClient.GDK.dll, PlayFabMultiplayerGDK.dll and the Xbox Live
        services thunks new in 1.26.50 each query CLSID_XSystemImpl for a
        different revision and call only vtable slot 4 on what they get. The
        thunks do not survive E_NOINTERFACE: friends and Realms never came up
        for a signed-in player (#266).
        """
        additions = "\n".join(
            line[1:] for line in XSYSTEM_PATCH.read_text().splitlines()
            if line.startswith("+") and not line.startswith("+++")
        )
        for data1 in ("0x1861cf2e", "0x6fd71f09", "0x67ce4bfc"):
            self.assertIn(data1, additions)
        for iid in ("IID_IXSystemImpl2", "IID_IXSystemImpl3",
                    "IID_IXSystemImpl5"):
            self.assertIn(f"IsEqualGUID( iid, &{iid} )", additions)
        self.assertIn("return S_OK;", additions)
        # The flattened vtable itself is untouched: slot 4 stays the sandbox
        # query every one of those callers makes.
        self.assertNotIn("x_system_vtbl", XSYSTEM_PATCH.read_text())

    def test_the_wayland_seat_is_bound_no_newer_than_its_listener(self):
        # #296: wl_seat 8 sends wl_pointer.axis_value120, which a listener
        # built against Bullseye's libwayland has no slot for, and the first
        # turn of the wheel aborted the game.
        text = WAYLAND_SEAT_PATCH.read_text()
        additions = "\n".join(
            line[1:] for line in text.splitlines()
            if line.startswith("+") and not line.startswith("+++")
        )
        self.assertIn("#ifdef WL_POINTER_AXIS_VALUE120_SINCE_VERSION",
                      additions)
        self.assertIn("#define WAYLAND_SEAT_VERSION 8", additions)
        self.assertIn("#define WAYLAND_SEAT_VERSION 7", additions)
        self.assertIn("version < WAYLAND_SEAT_VERSION ?", additions)
        self.assertIn("-                                         version < 8 ? "
                      "version : 8);", text)

    def test_a_newer_gaming_services_target_does_not_stop_the_title(self):
        # #274: Preview 1.26.70 asks for Gaming Services 7849 and quit before
        # its window, on some launches only: the switch that skips the check
        # was read through uninitialised variables.
        text = GAMING_SERVICES_PATCH.read_text()
        additions = "\n".join(
            line[1:] for line in text.splitlines()
            if line.startswith("+") and not line.startswith("+++")
        )
        removals = "\n".join(
            line[1:] for line in text.splitlines()
            if line.startswith("-") and not line.startswith("---")
        )
        self.assertIn("return E_GAMERUNTIME_VERSION_MISMATCH;", removals)
        self.assertNotIn("E_GAMERUNTIME_VERSION_MISMATCH", additions)
        self.assertIn("DWORD valueSize = sizeof(DWORD);", additions)
        self.assertIn("DWORD value = 0;", additions)
        self.assertIn("return result == ERROR_SUCCESS && value != 0;",
                      additions)
        self.assertNotIn("FAILED( result )", additions)

    def test_private_usage_reaches_a_caller_that_asked_for_it(self):
        # #292: Minecraft read stack leftovers as its own memory use and
        # replaced other players' skins with default ones.
        text = PRIVATE_USAGE_PATCH.read_text()
        additions = "\n".join(
            line[1:] for line in text.splitlines()
            if line.startswith("+") and not line.startswith("+++")
        )
        self.assertIn("VM_COUNTERS_EX vmc;", additions)
        self.assertIn("if (count >= sizeof(PROCESS_MEMORY_COUNTERS_EX))",
                      additions)
        self.assertIn("->PrivateUsage = vmc.PrivateUsage;", additions)
        self.assertIn("pmc->cb = sizeof(PROCESS_MEMORY_COUNTERS_EX);",
                      additions)
        # A caller with the short structure still gets the short size.
        self.assertIn("else pmc->cb = sizeof(PROCESS_MEMORY_COUNTERS);",
                      additions)
        self.assertIn("} PROCESS_MEMORY_COUNTERS_EX;", additions)

    def test_fsync_backs_ntsync_up_without_replacing_it(self):
        # Wine 11 lost esync/fsync: without /dev/ntsync (mainline < 6.14)
        # every wait was a wineserver round-trip. 0014 is Valve's futex_waitv
        # backend for the inproc sync framework, used only when ntsync fails.
        text = FSYNC_PATCH.read_text()
        additions = "\n".join(
            line[1:] for line in text.splitlines()
            if line.startswith("+") and not line.startswith("+++")
        )
        self.assertIn("b62913d8cab fsync: Introduce futex-based inproc sync "
                      "backend.", text)
        # The server still tries ntsync first and only then falls back.
        server_open = additions.index(
            'fd = open( "/dev/ntsync", O_CLOEXEC | O_RDONLY );')
        fallback = additions.index(
            "else if (do_fsync()) fd = FSYNC_USED_BY_SERVER;")
        self.assertLess(server_open, fallback)
        self.assertIn("do_fsync_cached = 0;", additions)
        self.assertIn('getenv( "WINEFSYNC" )', additions)
        self.assertIn("__NR_futex_waitv", additions)
        # Proton's per-game switches are environment-only and off by default.
        for name in ("WINE_FSYNC_SIMULATE_SCHED_QUANTUM",
                     "WINE_FSYNC_YIELD_TO_WAITERS",
                     "WINE_FSYNC_HELP_SIMULATED_PULSE"):
            self.assertIn(f'fsync_env_flag( "{name}" )', additions)
        self.assertNotIn("SteamGameId", additions)
        # Valve's bundled header is not used; the system one stays.
        self.assertNotIn("ntsync_tmp.h", additions)
        # The protocol change ships with its regenerated outputs, which a
        # plain configure && make does not rebuild.
        self.assertIn("#define SERVER_PROTOCOL_VERSION 931", additions)
        self.assertIn("DECL_HANDLER(fsync_free_shm_idx);", additions)
        changed = set(re.findall(r"^diff --git a/(\S+) b/\1$", text,
                                 re.MULTILINE))
        self.assertIn("server/protocol.def", changed)
        self.assertIn("include/wine/server_protocol.h", changed)
        self.assertIn("server/request_handlers.h", changed)
        self.assertIn("server/request_trace.h", changed)
        # configure is not regenerated by the builders, so nothing may
        # depend on a new configure check.
        self.assertNotIn("configure.ac", changed)
        self.assertNotIn("HAVE_LINUX_FUTEX_H", additions)
        # glibc kept shm_open in librt until 2.34 and the engine is built
        # against Debian 11's 2.31; configure only adds -lrt when
        # clock_gettime needs it, so both links name it themselves.
        self.assertIn("$(HWLOC_LIBS) -lrt", additions)
        self.assertIn("$(INOTIFY_LIBS) $(PROCSTAT_LIBS) -lrt", additions)
        # native23 pins every file 0014 changes in SOURCE-SHA256SUMS.
        self.assertLessEqual(changed, PINNED_SOURCE_FILES,
                             changed - PINNED_SOURCE_FILES)

    def test_both_builders_require_the_fsync_fallback_in_the_server(self):
        for script in (SCRIPT, CONTAINER_SCRIPT):
            with self.subTest(script=script.name):
                text = script.read_text()
                self.assertIn('grep -qa "WINEFSYNC"', text)
                self.assertIn('grep -qa "/dev/ntsync"', text)

    def test_the_save_picker_is_what_every_export_activates(self):
        # #167: RoActivateInstance of this class failed with
        # REGDB_E_CLASSNOTREG, and every export stayed on its loading screen.
        text = SAVE_PICKER_PATCH.read_text()
        additions = "\n".join(
            line[1:] for line in text.splitlines()
            if line.startswith("+") and not line.startswith("+++")
        )
        self.assertIn("runtimeclass FileSavePicker;", additions)
        self.assertIn("RuntimeClass_Windows_Storage_Pickers_FileSavePicker",
                      additions)
        # The interface ID the game's own binary carries, not a guess at it.
        self.assertIn("uuid(3286ffcb-617f-4cc5-af6a-b3fdf29ad145)", additions)
        self.assertIn("0x3e68d4bd, 0x7135, 0x4d10", additions)
        self.assertIn("GetSaveFileNameW( &dialog )", additions)
        self.assertIn("OFN_OVERWRITEPROMPT", additions)
        self.assertIn("dialog.lpstrDefExt = extension;", additions)
        self.assertIn("OPEN_ALWAYS", additions)
        self.assertIn("storage_file_statics_iid", additions)
        # Declared once more so widl can compute the map's signature.
        self.assertIn(
            "interface Windows.Foundation.Collections.IVector<HSTRING>;",
            additions)

    def test_the_windows_app_sdk_save_picker_is_what_exports_activate(self):
        # #410: Minecraft 1.26.65 asks for the Windows App SDK class instead
        # of the UWP one 0010 implements, and its export button did nothing.
        additions = self._additions(APP_SAVE_PICKER_PATCH)
        self.assertIn("runtimeclass FileSavePicker;", additions)
        self.assertIn(
            "RuntimeClass_Microsoft_Windows_Storage_Pickers_FileSavePicker",
            additions)
        # The IDs of Microsoft.Windows.Storage.Pickers.winmd (WinAppSDK 1.8);
        # the factory's is the one the game's executable carries.
        self.assertIn("uuid(79f1f4df-741b-59b2-aa06-fe9ac817b7dd)", additions)
        self.assertIn("uuid(2e256696-30b6-5a05-a8f5-c752db6dd268)", additions)
        # The vtable order of IFileSavePicker in that winmd.
        idl = additions[additions.index("interface IFileSavePicker : IInspectable"):]
        idl = idl[:idl.index("}")]
        self.assertEqual(
            re.findall(r"HRESULT (\w+)\(", idl),
            ["SuggestedStartLocation", "SuggestedStartLocation",
             "CommitButtonText", "CommitButtonText", "FileTypeChoices",
             "DefaultFileExtension", "DefaultFileExtension",
             "SuggestedFileName", "SuggestedFileName", "SuggestedFolder",
             "SuggestedFolder", "PickSaveFileAsync"])
        self.assertIn("app_file_save_picker.cs", additions)
        self.assertIn("save_file_dialog_show( hwnd, known_folder_from_location( location ), folder",
                      additions)
        self.assertEqual(
            self._changed_files(APP_SAVE_PICKER_PATCH),
            {"dlls/windows.storage/Makefile.in",
             "dlls/windows.storage/classes.idl",
             "dlls/windows.storage/main.c",
             "dlls/windows.storage/pickers.c",
             "dlls/windows.storage/private.h",
             "dlls/windows.storage/savepicker.c",
             "dlls/windows.storage/winappsavepicker.c",
             "include/microsoft.windows.storage.pickers.idl"})
        digest = hashlib.sha256(APP_SAVE_PICKER_PATCH.read_bytes()).hexdigest()
        for script in (SCRIPT, CONTAINER_SCRIPT):
            with self.subTest(script=script.name):
                self.assertEqual(
                    digest,
                    re.search(r'^readonly VENDORED_APP_SAVE_PICKER_PATCH_SHA256="([^"]+)"',
                              script.read_text(), re.MULTILINE).group(1))
        packager = PACKAGER.read_text()
        self.assertIn('has_text "$storage" ": app_file_save_picker.cs"', packager)
        self.assertIn('has_file_picker_registration "$storage" FileSavePicker',
                      packager)
        self.assertIn(r'"\Microsoft.Windows.Storage.Pickers.FileSavePicker"',
                      (ROOT / "bol" / "auth.py").read_text())

    def test_a_game_config_without_an_msa_app_id_is_accepted(self):
        # #420, #425: Minecraft Dungeons' MicrosoftGame.config has a TitleId
        # and MSAFullTrust but no MSAAppId. The parser called that malformed,
        # GDKC_InitAPI failed with 0x8924010b and the game quit at once.
        text = GAME_CONFIG_PATCH.read_text()
        removals = "\n".join(
            line[1:] for line in text.splitlines()
            if line.startswith("-") and not line.startswith("---"))
        self.assertIn("if (!!has_title != !!has_msa) goto malformed;", removals)
        self.assertNotIn("!!has_msa", self._additions(GAME_CONFIG_PATCH))
        self.assertEqual(self._changed_files(GAME_CONFIG_PATCH), {XGAME_C})
        digest = hashlib.sha256(GAME_CONFIG_PATCH.read_bytes()).hexdigest()
        for script in (SCRIPT, CONTAINER_SCRIPT):
            with self.subTest(script=script.name):
                self.assertEqual(
                    digest,
                    re.search(r'^readonly VENDORED_GAME_CONFIG_PATCH_SHA256="([^"]+)"',
                              script.read_text(), re.MULTILINE).group(1))
        self.assertIn('has_text "$xgdk" "is not sixteen hexadecimal digits, '
                      'leaving it out"', PACKAGER.read_text())

    def test_fex_finds_the_suspend_call_it_imports(self):
        # #455: FEX-Emu's ARM64EC and WoW64 modules import
        # ntdll.RtlWow64SuspendThread and call it when a process ends. Wine
        # 11.1 has no such export, so the first emulated process to end
        # with a second thread aborted and wineboot left no prefix.
        text = WOW64_SUSPEND_PATCH.read_text()
        self.assertIn("From: Billy Laws", text)
        self.assertIn("+@ stdcall -arch=win64 RtlWow64SuspendThread(long ptr)",
                      text)
        self.assertEqual(self._changed_files(WOW64_SUSPEND_PATCH),
                         {"dlls/ntdll/ntdll.spec", "dlls/ntdll/process.c",
                          "include/winternl.h"})
        digest = hashlib.sha256(WOW64_SUSPEND_PATCH.read_bytes()).hexdigest()
        for script in (SCRIPT, CONTAINER_SCRIPT):
            with self.subTest(script=script.name):
                self.assertEqual(
                    digest,
                    re.search(r'^readonly VENDORED_WOW64_SUSPEND_PATCH_SHA256="([^"]+)"',
                              script.read_text(), re.MULTILINE).group(1))
        self.assertIn("RtlWow64SuspendThread || {", PACKAGER.read_text())

    def test_an_http_url_is_answered_without_a_request(self):
        # libHttpClient asks XNetworkingQuerySecurityInformationForUrlAsync
        # before every request and WebSocket it opens, whatever the scheme.
        # The runtime sent a GET to read the certificate; an http:// one has
        # none, Wine's WinHTTP failed the query without an error, S_OK came
        # back with a NULL context and its hCertStore was read: the title
        # went down on the first http:// URL it opened.
        self.assertEqual(
            self._changed_files(PLAIN_HTTP_PATCH),
            {"dlls/xgameruntime/GDKComponent/System/Networking/HTTPClient.c"})
        additions = self._additions(PLAIN_HTTP_PATCH)
        # No request for a URL without TLS, as Windows answers from local
        # state; https:// still reads its certificate.
        self.assertIn("if ( uc.nScheme != INTERNET_SCHEME_HTTPS )", additions)
        self.assertIn('"%s has no TLS, answered without a request\\n"',
                      additions)
        # A query that fails without an error is no certificate.
        self.assertIn("SetLastError( ERROR_SUCCESS );", additions)
        self.assertIn("if ( !certContext )", additions)
        digest = hashlib.sha256(PLAIN_HTTP_PATCH.read_bytes()).hexdigest()
        for script in (SCRIPT, CONTAINER_SCRIPT):
            with self.subTest(script=script.name):
                self.assertEqual(
                    digest,
                    re.search(r'^readonly VENDORED_PLAIN_HTTP_PATCH_SHA256="([^"]+)"',
                              script.read_text(), re.MULTILINE).group(1))
        self.assertIn('has_text "$xgdk" "has no TLS, answered without a '
                      'request"', PACKAGER.read_text())

    def test_a_woken_waiter_is_unlinked_before_it_is_released(self):
        # #483: Wine 11.1 cleared entry->addr before unlinking the entry, so
        # a waiter that timed out in between returned, reused its stack, and
        # the next wake in its bucket read through the stale link (a read of
        # 0x112 at ntdll.dll+0x3a2d5 in native32). Upstream's 81e52628.
        text = WAKE_ADDRESS_PATCH.read_text()
        self.assertIn("From: Paul Gofman", text)
        self.assertEqual(self._changed_files(WAKE_ADDRESS_PATCH),
                         {"dlls/ntdll/sync.c"})
        added = self._additions(WAKE_ADDRESS_PATCH)
        self.assertEqual(added.count(
            "WritePointerRelease( (void * volatile *)&entry->addr, NULL );"), 2)
        self.assertIn("ReadPointerAcquire( (void * volatile *)&entry.addr )",
                      added)
        self.assertIn("tids[count++] = (HANDLE)(ULONG_PTR)tid;", added)
        digest = hashlib.sha256(WAKE_ADDRESS_PATCH.read_bytes()).hexdigest()
        for script in (SCRIPT, CONTAINER_SCRIPT):
            with self.subTest(script=script.name):
                self.assertEqual(
                    digest,
                    re.search(r'^readonly VENDORED_WAKE_ADDRESS_PATCH_SHA256="([^"]+)"',
                              script.read_text(), re.MULTILINE).group(1))

    def test_education_sign_in_sets_the_listen_timeout(self):
        # Minecraft Education's sign-in library sets
        # INTERNET_OPTION_LISTEN_TIMEOUT after redeeming the sign-in code.
        # Wine refused it with ERROR_INTERNET_INVALID_OPTION (12009), so the
        # sign-in stopped on "Something went wrong [53u4r]".
        text = LISTEN_TIMEOUT_PATCH.read_text()
        self.assertIn("+    case INTERNET_OPTION_LISTEN_TIMEOUT:", text)
        self.assertEqual(self._changed_files(LISTEN_TIMEOUT_PATCH),
                         {"dlls/wininet/internet.c"})
        digest = hashlib.sha256(LISTEN_TIMEOUT_PATCH.read_bytes()).hexdigest()
        for script in (SCRIPT, CONTAINER_SCRIPT):
            with self.subTest(script=script.name):
                self.assertEqual(
                    digest,
                    re.search(r'^readonly VENDORED_LISTEN_TIMEOUT_PATCH_SHA256="([^"]+)"',
                              script.read_text(), re.MULTILINE).group(1))
        self.assertIn('"INTERNET_OPTION_LISTEN_TIMEOUT %lu ignored" || {',
                      PACKAGER.read_text())

    @unittest.skipUnless(shutil.which("git") and shutil.which("cc"),
                         "needs git and a C compiler")
    def test_the_config_parser_reads_the_configs_titles_ship(self):
        # The parser itself, compiled out of XGame.c as 0001 and 0027 leave
        # it -- the same file SOURCE-SHA256SUMS pins -- and run on configs.
        before = _xgame_source([PATCH])
        after = _xgame_source([PATCH, GAME_CONFIG_PATCH])
        pinned = re.search(r"^([0-9a-f]{64})  " + re.escape(XGAME_C) + "$",
                           SOURCE_SUMS.read_text(), re.MULTILINE).group(1)
        self.assertEqual(hashlib.sha256(after).hexdigest(), pinned)

        head = ('<?xml version="1.0" encoding="utf-8"?>\n'
                '<Game configVersion="0">\n'
                '  <Identity Name="Microsoft.Lovika" Publisher="CN=x" '
                'Version="1.17.0.0"/>\n')
        configs = {
            # Minecraft Dungeons: TitleId and MSAFullTrust, no MSAAppId.
            "dungeons": head + "  <TitleId>67ACC3CD</TitleId>\n"
                               "  <MSAFullTrust>true</MSAFullTrust>\n</Game>\n",
            "both": head + "  <TitleId>35760C07</TitleId>\n"
                           "  <MSAAppId>0000000048183522</MSAAppId>\n</Game>\n",
            # The schema allows a GUID too; nothing reads it, so it is left out.
            "guid": head + "  <TitleId>67ACC3CD</TitleId>\n"
                           "  <MSAAppId>7bd5e2f6-1d4a-4a8e-9a43-3c1f0e3bb1a2"
                           "</MSAAppId>\n</Game>\n",
            "msa_only": head + "  <MSAAppId>0000000048183522</MSAAppId>\n"
                               "</Game>\n",
            "unclosed": head + "  <TitleId>67ACC3CD</TitleId>\n"
                               "  <MSAAppId>0000000048183522\n</Game>\n",
            "bad_title": head + "  <TitleId>67ACC3</TitleId>\n</Game>\n",
        }
        bad = "8924010b"

        def run(source):
            with tempfile.TemporaryDirectory() as tmp:
                program = Path(tmp) / "parser.c"
                program.write_text(_parser_program(source))
                binary = Path(tmp) / "parser"
                subprocess.run(["cc", "-std=c99", "-Wall", "-Werror", "-o",
                                str(binary), str(program)], check=True)
                results = {}
                for name, config in configs.items():
                    path = Path(tmp) / f"{name}.config"
                    path.write_text(config)
                    results[name] = subprocess.run(
                        [str(binary), str(path)], check=True,
                        capture_output=True, text=True).stdout.split()
                return results

        old, new = run(before), run(after)
        # The bug, reproduced on the parser as 0001 left it.
        self.assertEqual(old["dungeons"][0], bad)
        self.assertEqual(new["dungeons"], ["00000000", "67acc3cd", "1"])
        self.assertEqual(new["both"],
                         ["00000000", "35760c07", "0000000048183522", "0"])
        self.assertEqual(old["both"], new["both"])
        self.assertEqual(new["guid"], ["00000000", "67acc3cd", "0"])
        self.assertEqual(new["msa_only"],
                         ["00000000", "00000000", "0000000048183522", "0"])
        self.assertEqual(new["unclosed"][0], bad)
        self.assertEqual(new["bad_title"][0], bad)

    @staticmethod
    def _additions(path):
        return "\n".join(
            line[1:] for line in path.read_text().splitlines()
            if line.startswith("+") and not line.startswith("+++")
        )

    def test_age_group_claim_is_matched_word_for_word(self):
        # wcsncmp is 0 on a match: read as a boolean it made every adult
        # signed in without the launcher's pre-auth a child, every child a
        # teen and every teen of unknown age.
        text = AGE_GROUP_PATCH.read_text()
        additions = self._additions(AGE_GROUP_PATCH)
        removals = "\n".join(
            line[1:] for line in text.splitlines()
            if line.startswith("-") and not line.startswith("---"))
        for word in ("Adult", "Teen", "Child"):
            with self.subTest(claim=word):
                self.assertIn(
                    f"agg_len == {len(word)} && "
                    f'!wcsncmp( agg_str, L"{word}", {len(word)} )',
                    additions)
                self.assertIn(f'wcsncmp( agg_str, L"{word}"', removals)
        self.assertNotRegex(additions, r"[^!]wcsncmp\( agg_str")
        self.assertIn("WindowsDeleteString( agg );", additions)
        self.assertEqual(self._changed_files(AGE_GROUP_PATCH),
                         {"dlls/xgameruntime/GDKComponent/System/User/"
                          "Token.c"})

    def test_own_memory_counters_cost_one_read(self):
        # Minecraft asks for its memory counters every frame: an open, stdio
        # reads, hundreds of sscanf() and a close were 2.8% of its main thread.
        additions = self._additions(VM_COUNTERS_PATCH)
        self.assertIn("static LONG proc_self_status_fd = -1;", additions)
        self.assertIn(
            'open( "/proc/self/status", O_RDONLY | O_CLOEXEC )', additions)
        self.assertIn("pread( fd, buffer, sizeof(buffer) - 1, 0 )", additions)
        # Two threads racing to open it keep one descriptor, never leak one.
        self.assertIn(
            "InterlockedCompareExchange( &proc_self_status_fd, fd, -1 )",
            additions)
        self.assertNotIn("sscanf", additions)
        for field in ("VmPeak:", "VmSize:", "VmHWM:", "VmRSS:", "RssAnon:",
                      "VmSwap:"):
            with self.subTest(field=field):
                self.assertIn(f'"{field}"', additions)
        # Another process's counters are still read afresh and closed.
        self.assertIn('"/proc/%u/status", unix_pid', additions)
        self.assertIn("close( fd );", additions)

    def test_time_zone_is_checked_at_most_once_a_second(self):
        # Four GetTimeZoneInformation calls per frame each made glibc stat
        # /etc/localtime twice before finding the cached answer still valid.
        text = TIME_ZONE_PATCH.read_text()
        additions = self._additions(TIME_ZONE_PATCH)
        self.assertIn("static time_t last_check = -1;", additions)
        self.assertIn("now = time(NULL);", additions)
        self.assertIn("if (now == last_check)", additions)
        # The early return comes before any libc time zone call.
        self.assertLess(text.index("if (now == last_check)"),
                        text.index("tm = gmtime(&year_start);"))
        # Both paths that leave a valid cache record the check.
        self.assertEqual(additions.count("last_check = now;"), 2)

    @staticmethod
    def _changed_files(path):
        return set(re.findall(r"^diff --git a/(\S+) b/\1$", path.read_text(),
                              re.MULTILINE))

    def test_a_store_title_reads_its_own_executable_as_it_was_mapped(self):
        # #383: the Store keeps the executable encrypted on disk and Windows
        # decrypts it on every read. Here only the mapped image was plaintext,
        # so a title checksumming its own file -- Themida's anti-file
        # patching -- read ciphertext and stopped on "File corrupted!".
        self.assertEqual(self._changed_files(MAPPED_IMAGE_READ_PATCH), {
            "dlls/ntdll/unix/file.c", "dlls/ntdll/unix/loader.c",
            "dlls/ntdll/unix/unix_private.h"})
        additions = self._additions(MAPPED_IMAGE_READ_PATCH)
        # The image is a named file object, so GetMappedFileName() and the
        # process image name give the executable; the nameless handle is
        # only the fallback.
        self.assertIn('"/proc/%d/fd/%d"', additions)
        self.assertIn(
            "status = open_fd_as_file( &handle, opened, GENERIC_READ | "
            "SYNCHRONIZE, &attr,", additions)
        self.assertIn(
            "if (status) status = wine_server_fd_to_handle( opened, ",
            additions)
        # The opened descriptor is the one it was asked for, nothing else.
        self.assertIn("got.st_dev == want.st_dev && got.st_ino == "
                      "want.st_ino", additions)
        # Only a plain read of that same inode is redirected; a write, a
        # delete, a directory or another file still reach the disk.
        for guard in (
            "if (disposition != FILE_OPEN && disposition != FILE_OPEN_IF) "
            "return FALSE;",
            "if (options & (FILE_DIRECTORY_FILE | FILE_DELETE_ON_CLOSE)) "
            "return FALSE;",
            "if (!(access & data_access) || (access & ~read_access)) "
            "return FALSE;",
            "st->st_dev == mapped_image_dev && st->st_ino == "
            "mapped_image_ino",
        ):
            with self.subTest(guard=guard):
                self.assertIn(guard, additions)
        self.assertNotIn("FILE_WRITE_DATA", additions)
        # Unreachable /proc falls back to the file on disk, as before.
        self.assertIn("/proc out of reach: the file on disk, as before",
                      additions)
        # The size by name is the executable's, not the padded ciphertext's.
        self.assertIn("st.st_size = plain.st_size;", additions)
        # The descriptor is kept only once the image is mapped.
        self.assertIn("set_mapped_main_image( unix_name, image_fd );",
                      additions)

    def test_jscript_has_the_intl_object_ie11_had(self):
        # #351: the Microsoft account page Minecraft Education opens reads
        # Intl while it renders; with none the sign-in stayed an empty card.
        additions = self._additions(INTL_PATCH)
        for name in ("NumberFormat", "DateTimeFormat", "Collator",
                     "getCanonicalLocales", "supportedLocalesOf"):
            self.assertIn(f'L"{name}"', additions)
        self.assertIn("return init_intl(ctx);", additions)
        self.assertIn("intl_compare_strings(ctx, NULL, vthis", additions)
        self.assertIn("intl.c", additions)
        for script in (SCRIPT, CONTAINER_SCRIPT):
            with self.subTest(script=script.name):
                self.assertEqual(
                    hashlib.sha256(INTL_PATCH.read_bytes()).hexdigest(),
                    re.search(r'^readonly VENDORED_INTL_PATCH_SHA256="([^"]+)"',
                              script.read_text(), re.MULTILINE).group(1))
        packager = PACKAGER.read_text()
        self.assertIn(hashlib.sha256(INTL_PATCH.read_bytes()).hexdigest(),
                      packager)
        self.assertIn("grep -Fx getCanonicalLocales", packager)

    def test_jscript_calls_when_method_or_get_carries_arguments(self):
        # #351: the first document.createElement("div") of a page came back
        # as the createElement function, Knockout threw, and the Office
        # sign-in Education opens drew no form.
        additions = self._additions(CALL_FLAGS_PATCH)
        self.assertIn("pdp->cArgs > pdp->cNamedArgs", additions)
        self.assertEqual(self._changed_files(CALL_FLAGS_PATCH),
                         {"dlls/jscript/dispex.c"})
        digest = hashlib.sha256(CALL_FLAGS_PATCH.read_bytes()).hexdigest()
        for script in (SCRIPT, CONTAINER_SCRIPT):
            with self.subTest(script=script.name):
                self.assertEqual(
                    digest,
                    re.search(r'^readonly VENDORED_CALL_FLAGS_PATCH_SHA256="([^"]+)"',
                              script.read_text(), re.MULTILINE).group(1))
        self.assertIn(digest, PACKAGER.read_text())

    def test_fullscreen_switches_keep_the_frame_and_place(self):
        # #324: under GNOME's Mutter, F11 left Minecraft maximized under the
        # top bar, minimized for a moment, lower by its title bar each time it
        # left fullscreen, or without the keyboard focus.
        self.assertEqual(self._changed_files(FULLSCREEN_FRAME_PATCH),
                         {"dlls/winex11.drv/window.c",
                          "dlls/winex11.drv/x11drv.h"})
        additions = self._additions(FULLSCREEN_FRAME_PATCH)
        # A mapped fullscreen window keeps the decorations it had: Mutter
        # unframes or remanages a window whose decorations change.
        self.assertIn("if (data->is_fullscreen && data->pending_state.wm_state "
                      "!= WithdrawnState &&", additions)
        self.assertIn("mwm_hints.decorations = "
                      "data->desired_state.mwm_hints.decorations;", additions)
        # The windowed rect reported before the window covers the monitor is
        # not the window's.
        self.assertIn("if ((data->current_state.net_wm_state & "
                      "(1 << NET_WM_STATE_FULLSCREEN)) &&", additions)
        # Leaving fullscreen, the window manager restores the rect the window
        # had; it is not asked for again, and the rects in between are not
        # taken as the window's until it has a size of its own.
        self.assertIn("else data->fullscreen_restore_rect = "
                      "data->current_state.rect;", additions)
        self.assertIn("EqualRect( new_rect, &data->fullscreen_restore_rect )",
                      additions)
        self.assertIn("if (data->leaving_fullscreen) return 0;", additions)
        self.assertIn("(answer || value->right - value->left != "
                      "data->fullscreen_rect.right - "
                      "data->fullscreen_rect.left ||", additions)
        digest = hashlib.sha256(FULLSCREEN_FRAME_PATCH.read_bytes()).hexdigest()
        for script in (SCRIPT, CONTAINER_SCRIPT):
            with self.subTest(script=script.name):
                self.assertEqual(
                    digest,
                    re.search(r'^readonly VENDORED_FULLSCREEN_FRAME_PATCH_SHA256="([^"]+)"',
                              script.read_text(), re.MULTILINE).group(1))
        self.assertIn(digest, PACKAGER.read_text())

    def test_webbrowser_gives_oneauth_its_window(self):
        # #351: OneAuth asks the WebBrowser control for SID_SShellBrowser and
        # its window right after the e-mail address; both failed and sign-in
        # ended on "Something went wrong [9zj22]".
        additions = self._additions(SHELL_BROWSER_PATCH)
        self.assertIn("IsEqualGUID(&SID_SShellBrowser, guidService)", additions)
        self.assertIn("*phwnd = This->doc_host->frame_hwnd", additions)
        self.assertEqual(self._changed_files(SHELL_BROWSER_PATCH),
                         {"dlls/ieframe/shellbrowser.c",
                          "dlls/ieframe/webbrowser.c"})
        digest = hashlib.sha256(SHELL_BROWSER_PATCH.read_bytes()).hexdigest()
        for script in (SCRIPT, CONTAINER_SCRIPT):
            with self.subTest(script=script.name):
                self.assertEqual(
                    digest,
                    re.search(r'^readonly VENDORED_SHELL_BROWSER_PATCH_SHA256="([^"]+)"',
                              script.read_text(), re.MULTILINE).group(1))
        self.assertIn(digest, PACKAGER.read_text())

    def test_winevulkan_names_the_device_it_creates(self):
        # #333: on a laptop with two cards nothing said which one the game
        # rendered on. The launcher turns the channel on and doctor reads the
        # line back, so the patch, the launcher and the parser must agree.
        additions = self._additions(DEVICE_NAME_PATCH)
        self.assertIn("WINE_DECLARE_DEBUG_CHANNEL(vkdevice);", additions)
        self.assertIn("else if (TRACE_ON(vkdevice))", additions)
        self.assertIn('"%s, vendor %#x, device %#x, driver %#x.\\n"',
                      additions)
        self.assertEqual(self._changed_files(DEVICE_NAME_PATCH),
                         {"dlls/winevulkan/loader.c"})
        digest = hashlib.sha256(DEVICE_NAME_PATCH.read_bytes()).hexdigest()
        for script in (SCRIPT, CONTAINER_SCRIPT):
            with self.subTest(script=script.name):
                self.assertEqual(
                    digest,
                    re.search(r'^readonly VENDORED_DEVICE_NAME_PATCH_SHA256="([^"]+)"',
                              script.read_text(), re.MULTILINE).group(1))
        self.assertIn('"vendor %#x, device %#x, driver %#x."',
                      PACKAGER.read_text())
        self.assertIn('_RENDERED_ON_CHANNEL = "+vkdevice"',
                      (ROOT / "bol" / "launch.py").read_text())

        from bol.gpus import _RENDERED_ON
        # What the engine printed on 2026-11-28, on both kinds of card.
        for line, name, vendor, device in (
            (b'00d4:trace:vkdevice:vkCreateDevice "NVIDIA GeForce RTX 4060", '
             b'vendor 0x10de, device 0x2882, driver 0x89a8c040.',
             b"NVIDIA GeForce RTX 4060", b"0x10de", b"0x2882"),
            (b'00d4:trace:vkdevice:vkCreateDevice "llvmpipe (LLVM 19.1.7, '
             b'256 bits)", vendor 0x10005, device 0, driver 0x1.',
             b"llvmpipe (LLVM 19.1.7, 256 bits)", b"0x10005", b"0"),
        ):
            with self.subTest(name=name):
                self.assertEqual(_RENDERED_ON.search(line).groups(),
                                 (name, vendor, device))

    def test_game_events_reach_the_launcher(self):
        # #152: QueryApiImpl refused this class with E_NOTIMPL, XSAPI dropped
        # every event the game wrote, and no achievement ever unlocked.
        additions = self._additions(GAME_EVENT_PATCH)
        self.assertIn(
            "DEFINE_GUID(CLSID_XGameEventImpl, 0xbbfbdcc7, 0xbfe7, 0x409b, "
            "0xa5, 0xca, 0xed, 0xf0, 0x54, 0x96, 0x0b, 0x4d);",
            additions)
        self.assertIn("IsEqualGUID( runtimeClassId, &CLSID_XGameEventImpl )",
                      additions)
        self.assertIn("*out = x_game_event_get();", additions)
        self.assertIn("GDKComponent/System/XGameEvent.c", additions)
        # The file bol/gameevents.py reads and forwards.
        self.assertIn('L"BOL_GAME_EVENT_LOG"', additions)
        self.assertIn('"BOL_GAME_EVENT_LOG"',
                      (ROOT / "bol" / "gameevents.py").read_text())

    def test_late_patches_are_pinned_and_applied_before_the_source_check(self):
        """SOURCE-SHA256SUMS describes the tree every engine is built from.

        0014 to 0017 were applied around the manifest while native22 was
        current; native23 pins every file they change and moves
        WINEGDK_SOURCE_MANIFEST_SHA256 with it, so no patch may land on top of
        the verified tree any more.
        """
        late = sorted(
            path for path in DELTA.glob("*.patch")
            if path.name[:4] >= "0014"
        )
        self.assertEqual(late, sorted(LATE_PATCHES))
        for path in late:
            changed = self._changed_files(path)
            with self.subTest(patch=path.name):
                self.assertLessEqual(changed, PINNED_SOURCE_FILES,
                                     changed - PINNED_SOURCE_FILES)
        self.assertEqual(
            self._changed_files(GAME_EVENT_PATCH) & PINNED_SOURCE_FILES,
            {"dlls/xgameruntime/main.c", "dlls/xgameruntime/private.h",
             "dlls/xgameruntime/Makefile.in",
             "dlls/xgameruntime/GDKComponent/System/XGameEvent.c"},
        )
        check = 'sha256sum --strict -c "$SOURCE_SHA256SUMS"'
        for script in (SCRIPT, CONTAINER_SCRIPT):
            text = script.read_text()
            verified = text.index(check)
            for path in late:
                with self.subTest(script=script.name, patch=path.name):
                    name = re.search(
                        r'^readonly (VENDORED_\w+_PATCH)="[^"]*/'
                        + re.escape(path.name) + '"$',
                        text, re.MULTILINE).group(1)
                    self.assertLess(text.index(f'apply --check "${name}"'),
                                    text.index(f'apply "${name}"'))
                    self.assertLess(text.index(f'apply "${name}"'), verified)
                    self.assertEqual(text.count(f'apply "${name}"'), 1)

    def test_packager_requires_game_events_in_both_architectures(self):
        text = PACKAGER.read_text()
        arch_loop = text.index('for arch in "${ARCHES[@]}"; do',
                               text.index("# The native engine must expose"))
        marker = text.index(
            'has_text "$xgdk" "short write of an event record"', arch_loop)
        self.assertLess(marker, text.index("\ndone", arch_loop))
        self.assertIn('WARN( "short write of an event record',
                      self._additions(GAME_EVENT_PATCH))

    def test_packager_refuses_an_engine_without_what_native35_adds(self):
        # Each check looks for a string of the code itself: a stripped module
        # carries no symbols.
        text = PACKAGER.read_text(encoding="utf-8")
        start = text.index('for arch in "${ARCHES[@]}"; do',
                           text.index("# The native engine must expose"))
        end = text.index("\ndone", start)
        both, unix = text[start:end], text[end:text.index(
            "# Hash the exact bytes that users will run.")]
        for patch, checks, string in (
                (UWP_OPEN_PICKER_PATCH, both, ": uwp_file_open_picker.cs"),
                (CENTROID_PATCH, both, "noperspective centroid in "),
                (TITLE_PROGRAMS_PATCH, unix, "starting its plaintext, fd"),
                (DIRECT_SYSCALLS_PATCH, unix, "WINEGDK_DIRECT_SYSCALLS"),
                (GRABBED_CTRL_PATCH, unix, "Sending the missed press of vkey")):
            with self.subTest(patch=patch.name):
                self.assertIn(f'"{string}" || {{', checks)
                self.assertIn(string, self._additions(patch))
        self.assertIn('has_file_picker_registration "$storage" FileOpenPicker '
                      '\\\n    "ForceRemove Windows.Storage.Pickers" || {', both)

    def test_every_vendored_patch_is_applied_and_attested(self):
        """A patch in third_party ships only if the builders apply it.

        0009 was merged into third_party/winegdk-native5 with nothing applying
        it, so it would have sat there while every engine was built without
        it. Every patch file must be pinned and applied by both builders and
        listed in the packager's provenance.
        """
        bullseye = SCRIPT.read_text()
        container = CONTAINER_SCRIPT.read_text()
        packager = PACKAGER.read_text()
        for path in sorted(DELTA.glob("*.patch")):
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            with self.subTest(patch=path.name):
                self.assertIn(path.name, bullseye)
                self.assertIn(digest, bullseye)
                self.assertIn(f"native5/{path.name}", packager)
                self.assertIn(digest, packager)
                # The container exports a commit that already contains 0001.
                if not path.name.startswith("0001-"):
                    self.assertIn(path.name, container)
                    self.assertIn(digest, container)

    def test_a_pending_patch_is_numbered_described_and_not_built(self):
        """pending/ holds what waits for the next engine: a patch there is
        in no build, so nothing may name it as if it were, and its number
        follows the last patch the builds do apply."""
        wired = [int(path.name[:4]) for path in DELTA.glob("*.patch")]
        pending = sorted(PENDING.glob("*.patch"))
        self.assertEqual(
            [int(path.name[:4]) for path in pending],
            list(range(max(wired) + 1, max(wired) + 1 + len(pending))))
        built = "".join(script.read_text() for script in
                        (SCRIPT, CONTAINER_SCRIPT, PACKAGER))
        readme = (PENDING / "README.md").read_text() if pending else ""
        for path in pending:
            with self.subTest(patch=path.name):
                self.assertNotIn(path.name, built)
                self.assertIn(f"## {path.name[:4]}: ", readme)
                self.assertNotIn(b"\r", path.read_bytes())

    def test_dungeons_finds_the_game_invite_class(self):
        # #541: Minecraft Dungeons quits when the runtime refuses this class.
        # One of the two folders holds the patch, before and after an engine
        # is built with it.
        found = list(DELTA.glob("**/*-serve-the-XGameInvite-class.patch"))
        self.assertEqual(len(found), 1)
        added = self._additions(found[0])
        self.assertIn(
            "DEFINE_GUID(CLSID_XGameInviteImpl, 0x0651aae2, 0x4012, 0x4077, "
            "0xbf, 0x84, 0x8b, 0x90, 0x97, 0x09, 0x0e, 0x2c);", added)
        self.assertIn("IsEqualGUID( runtimeClassId, &CLSID_XGameInviteImpl )",
                      added)
        self.assertIn("GDKComponent/System/XGameInvite.c", added)

    def test_the_license_token_is_asked_of_the_launcher(self):
        # The names both sides use (bol/storebroker.py), and that the engine
        # gives up after the launcher does, not before.
        found = list(DELTA.glob("**/*-for-the-title-s-license-token.patch"))
        self.assertEqual(len(found), 1)
        added = self._additions(found[0])
        self.assertIn(f'L"{storebroker.VARIABLE}"', added)
        self.assertIn('"license-token\\n%u\\n"', added)
        self.assertIn('L"%s\\\\%u-%u.request"', added)
        self.assertIn('L"%s\\\\%u-%u.answer"', added)
        timeout = re.search(r"#define ANSWER_TIMEOUT_MS +([0-9]+)", added)
        self.assertGreater(int(timeout[1]),
                           storebroker.ASK_TIMEOUT_SECONDS * 1000)

    def test_the_apartment_is_the_title_s_only_when_asked(self):
        # The launcher asks for Unreal games alone (bol/launch.py).
        found = list(DELTA.glob("**/*-its-COM-apartment-when-asked.patch"))
        self.assertEqual(len(found), 1)
        added = self._additions(found[0])
        self.assertIn('L"WINEGDK_TITLE_APARTMENT"', added)
        self.assertIn("return CoInitializeEx( NULL, COINIT_MULTITHREADED );",
                      added)
        self.assertIn('env["WINEGDK_TITLE_APARTMENT"] = "keep"',
                      (ROOT / "bol/launch.py").read_text(encoding="utf-8"))

    def test_what_dungeons_ii_needs_is_served_when_asked(self):
        # #537: Minecraft asks for some of it too and has always gone on
        # without. The launcher asks for that game alone (bol/launch.py).
        added = {}
        for name in ("serve-XError-XGameProtocol-and-XPersistentLocalStorage",
                     "serve-XGameSave-from-the-prefix",
                     "name-the-device-in-a-title-s-token",
                     "tell-a-title-its-user-its-services-and-its-port",
                     "answer-for-the-Store-s-add-on-licences"):
            found = list(DELTA.glob(f"**/*-xgameruntime-{name}.patch"))
            self.assertEqual(len(found), 1, name)
            added[name] = self._additions(found[0])
        first, saves, token, title, add_ons = added.values()
        self.assertIn('"WINEGDK_TITLE_SERVICES"', first)
        for text in (first, token, title, add_ons):
            self.assertIn("title_services_enabled()", text)
        # The class is found through the first patch's list, behind the same
        # condition.
        self.assertIn("x_game_save_get", saves)
        launcher = (ROOT / "bol/launch.py").read_text(encoding="utf-8")
        self.assertIn('env["WINEGDK_TITLE_SERVICES"] = "1"', launcher)
        for name in ("WINEGDK_PLAYFAB_RP", "WINEGDK_MINECRAFT_SERVICES_RP"):
            self.assertIn(f'"{name}"', title)
            self.assertIn(f'env["{name}"]', launcher)
        # Microsoft's task queue sets one byte of it: read as four, events were
        # lost with the engine's own threading library, not with Wine's.
        self.assertIn("void* context, _In_ BOOLEAN canceled);", title)
        self.assertNotIn("BOOL canceled )", title)
        # Where Repair looks for what the title saved (bol/prefix.py).
        kept = " ".join(prefix._GAME_DATA_GLOBS)
        self.assertIn('"XGameSave"', saves)
        self.assertIn("/XGameSave", kept)
        self.assertIn("PersistentLocalStorage", first)
        self.assertIn("/PersistentLocalStorage", kept)

    def test_a_title_s_own_system_calls_are_served_when_asked(self):
        # Minecraft Dungeons II makes some without ntdll.dll, and Linux took
        # them for its own (#537, #555). The launcher asks for it alone.
        found = list(DELTA.glob("**/*-serve-direct-system-calls-when-asked"
                                ".patch"))
        self.assertEqual(len(found), 1)
        added = self._additions(found[0])
        self.assertIn('getenv( "WINEGDK_DIRECT_SYSCALLS" )', added)
        self.assertIn("static LONG syscall_dispatch_enabled;", added)
        # Interrupt 0x2e is the other way in, and the one Wine asks for in
        # KUSER_SHARED_DATA.
        self.assertIn("case 0x2e:", added)
        # Wine puts %gs right on the way in from ntdll, which these calls skip.
        self.assertIn("if (gsbase != (ULONG_PTR)NtCurrentTeb()) "
                      "arch_prctl( ARCH_SET_GS, NtCurrentTeb() );", added)
        # Turning it all off is itself a Linux call, made from the handler.
        self.assertRegex(added, r"->syscall_dispatch = 0;\s*"
                                r"prctl\( PR_SET_SYSCALL_USER_DISPATCH, "
                                r"PR_SYS_DISPATCH_OFF")
        self.assertIn('env["WINEGDK_DIRECT_SYSCALLS"] = "1"',
                      (ROOT / "bol/launch.py").read_text(encoding="utf-8"))

    def test_a_system_call_keeps_vector_registers_that_are_all_zero(self):
        # xsavec leaves them out, and the way back read what was there before
        # (Wine bug 60504): all ten that Windows keeps are saved by hand then.
        found = list(DELTA.glob("**/*-the-vector-registers-xsavec-leaves-out"
                                ".patch"))
        self.assertEqual(len(found), 1)
        added = self._additions(found[0])
        self.assertIn('"testl $2,0x2c0(%rcx)', added)
        for register in range(6, 16):
            place = 0x1c0 + 16 * (register - 6)
            self.assertIn(f'"movdqa %xmm{register},{place:#x}(%rcx)', added)

    def test_the_first_gdk_builds_have_their_file_picker(self):
        # Minecraft 1.21.120 imports a skin through the UWP class and closed
        # without it (#556). The launcher registers it.
        found = list(DELTA.glob("**/*-implement-the-file-open-picker.patch"))
        self.assertEqual(len(found), 1)
        added = self._additions(found[0])
        self.assertIn("runtimeclass FileOpenPicker", added)
        self.assertIn("file_open_picker_factory", added)
        self.assertIn(r"\Windows.Storage.Pickers.FileOpenPicker",
                      (ROOT / "bol/auth.py").read_text(encoding="utf-8"))

    def test_a_title_starts_its_other_executables_from_the_map(self):
        # Minecraft Dungeons' sign-in page is drawn by an executable of its
        # own, which the Store keeps encrypted on disk like the main one.
        found = list(DELTA.glob("**/*-other-executables-from-the-image-map"
                                ".patch"))
        self.assertEqual(len(found), 1)
        added = self._additions(found[0])
        self.assertIn("status = open_mapped_image( handle, *unix_name, attr );",
                      added)
        self.assertIn("inherit_mapped_images();", added)
        # Only the title takes what the launcher staged.
        self.assertIn("if (!used || entry == used) continue;", added)

    def test_going_fullscreen_leaves_the_window_maximized(self):
        # #324: GNOME Shell stops showing a window from a change of state to
        # its next change of size. Taking the maximized state away once the
        # window covers the monitor is a change of state only.
        found = list(DELTA.glob("**/*-maximized-while-it-is-fullscreen"
                                ".patch"))
        self.assertEqual(len(found), 1)
        added = self._additions(found[0])
        self.assertIn("new_state |= data->pending_state.net_wm_state & "
                      "(1 << NET_WM_STATE_MAXIMIZED);", added)

    def test_a_wayland_window_keeps_the_keys_held_in_it(self):
        # #591, #592: Plasma's keyboard turns a held A, S or D into a press
        # and a release at once in any text field but a terminal's, and the
        # driver declares the focused window one, a game's included.
        found = list(DELTA.glob("**/*-leave-the-keys-to-the-focused-window"
                                ".patch"))
        self.assertEqual(len(found), 1)
        self.assertEqual(self._changed_files(found[0]),
                         {"dlls/winewayland.drv/wayland_text_input.c"})
        text = found[0].read_text(encoding="utf-8")
        self.assertIn("\n-            ZWP_TEXT_INPUT_V3_CONTENT_PURPOSE_NORMAL);"
                      "\n+            ZWP_TEXT_INPUT_V3_CONTENT_PURPOSE_TERMINAL);",
                      text)
        # The purpose counts from the next commit on, so it is set between the
        # request that enables the text input and that commit.
        hunk = text[text.index("@@"):]
        order = [hunk.index(request) for request in (
            "zwp_text_input_v3_enable(", "CONTENT_PURPOSE_TERMINAL",
            "zwp_text_input_v3_commit(")]
        self.assertEqual(order, sorted(order))

    def test_ctrl_reaches_the_window_when_the_desktop_grabs_it(self):
        # #504: Cinnamon and GNOME grab Left Ctrl to locate the pointer, and
        # hand the window only the key that follows. The game saw a plain C.
        found = list(DELTA.glob("**/*-send-the-modifiers-a-keyboard-grab-kept"
                                "-from-the-window.patch"))
        self.assertEqual(len(found), 1)
        self.assertEqual(self._changed_files(found[0]), {
            "dlls/winex11.drv/event.c", "dlls/winex11.drv/keyboard.c",
            "dlls/winex11.drv/x11drv.h"})
        additions = self._additions(found[0])
        # The virtual desktop's window is told of the same grab as the game's,
        # and a second press could come after the release.
        self.assertIn("if (event->mode == NotifyGrab && "
                      "hwnd != NtUserGetDesktopWindow()) "
                      "X11DRV_SendGrabbedCtrl( hwnd, event->display );",
                      additions)
        # A Ctrl the program knows of is not pressed a second time.
        self.assertIn("if ((keystate[VK_LCONTROL] | keystate[VK_RCONTROL]) "
                      "& 0x80) return;", additions)
        # Right Ctrl has to be released as itself: 0x100 marks these keys.
        self.assertIn("if (keys[vkey].vkey & 0x100) "
                      "flags |= KEYEVENTF_EXTENDEDKEY;", additions)
        # Presses found when a grab ends are kept only for that, not for a
        # window that has just been given the focus, and only modifiers are
        # sent: after Alt+Tab, Tab is down too.
        self.assertIn("if (ungrab && keys[vkey].pressed)", additions)
        self.assertIn("{ VK_LSHIFT, VK_RSHIFT, VK_LCONTROL, VK_RCONTROL, "
                      "VK_LMENU, VK_RMENU };", additions)

    def test_block_edges_stay_in_their_tile_with_anti_aliasing(self):
        # #534: Minecraft's block shaders ask for the texture coordinate
        # inside the face, and Wine's OpenGL renderer took the pixel's centre.
        # GLSL before 4.20 only takes "centroid" with the "in" or "out" that
        # follows it.
        found = list(DELTA.glob("**/*-interpolate-at-the-centroid-when-a-"
                                "shader-asks.patch"))
        self.assertEqual(len(found), 1)
        self.assertEqual(self._changed_files(found[0]),
                         {"dlls/wined3d/glsl_shader.c"})
        added = self._additions(found[0])
        for case, qualifier in (
                ("WINED3DSIM_LINEAR_CENTROID", ""),
                ("WINED3DSIM_LINEAR_NOPERSPECTIVE_CENTROID",
                 "noperspective ")):
            self.assertIn(f'case {case}:', added)
            self.assertIn(f'return output ? "{qualifier}centroid out " : '
                          f'"{qualifier}centroid in ";', added)
        # Mesa links two stages only when both have the word, from GLSL 4.40
        # on too, where Wine left the qualifiers of the outputs out.
        self.assertIn("\n    caps->wined3d_caps |= "
                      "WINED3D_SHADER_CAP_OUTPUT_INTERPOLATION;", added)
        self.assertIn("shader_glsl_interpolation_qualifiers(mode, true)",
                      added)


if __name__ == "__main__":
    unittest.main()
