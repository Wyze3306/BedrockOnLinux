"""What the launcher's self-update may replace, by how it was installed.

'file' swaps the release's .pyz in for argv[0]. That is right for a .pyz,
and wrong for the console script pip writes in a venv or ~/.local/bin -- the
installed package stays behind, at the old version (#306) -- and for
`python3 -m bol`, where argv[0] is bol/__main__.py itself.
"""
# SPDX-License-Identifier: MIT

import os
from pathlib import Path
from unittest import mock

from bol import update


def _kind(argv0, package):
    environ = {k: v for k, v in os.environ.items() if k != "APPIMAGE"}
    with mock.patch.dict(os.environ, environ, clear=True), \
            mock.patch.object(update, "_self_path", return_value=argv0), \
            mock.patch.object(update, "_package_dir", return_value=package):
        return update.update_kind()


def _file(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("")
    return path


def test_a_pip_install_is_left_to_pip(tmp_path):
    venv = tmp_path / "venv"
    script = _file(venv / "bin/bedrock-on-linux")
    package = venv / "lib/python3.14/site-packages/bol"
    assert _kind(script, package) == "system"


def test_a_distribution_built_wheel_is_left_to_the_package_manager(tmp_path):
    script = _file(tmp_path / "bin/bedrock-on-linux")
    package = tmp_path / "lib/python3/dist-packages/bol"
    assert _kind(script, package) == "system"


def test_python_m_bol_in_a_checkout_is_left_to_git(tmp_path):
    (tmp_path / ".git").mkdir()
    main = _file(tmp_path / "bol/__main__.py")
    assert _kind(main, main.parent) == "git"


def test_python_m_bol_never_swaps_a_pyz_in_for_its_own_main(tmp_path):
    main = _file(tmp_path / "bol/__main__.py")
    assert _kind(main, main.parent) == "system"


def test_a_writable_pyz_is_still_replaced_by_the_new_one(tmp_path):
    pyz = _file(tmp_path / "bin/bedrock-on-linux.pyz")
    assert _kind(pyz, pyz / "bol") == "file"


def test_the_checkout_script_is_still_left_to_git(tmp_path):
    (tmp_path / ".git").mkdir()
    script = _file(tmp_path / "bedrock-on-linux")
    assert _kind(script, tmp_path / "bol") == "git"


def _read_only(*paths):
    """os.access as on a file or folder this account may not write in,
    whoever runs the tests: root may write anywhere."""
    real = os.access

    def access(path, mode):
        if mode & os.W_OK and Path(path) in paths:
            return False
        return real(path, mode)
    return mock.patch.object(update.os, "access", access)


def test_a_read_only_pyz_outside_usr_is_still_a_pyz(tmp_path):
    """It was "system": "Installed from a package — update with your
    package manager", of a file no package manager installed."""
    pyz = _file(tmp_path / "Apps/bedrock-on-linux.pyz")
    with _read_only(pyz), \
            mock.patch.object(update, "package_format", return_value=None):
        assert _kind(pyz, pyz / "bol") == "file"


def test_a_pyz_in_a_read_only_folder_says_so_before_downloading(tmp_path):
    pyz = _file(tmp_path / "Apps/bedrock-on-linux.pyz")
    rel = {"version": "3.0.1", "tag": "v3.0.1",
           "url": "https://example.invalid/v3.0.1",
           "assets": [{"name": "bedrock-on-linux-3.0.1.pyz",
                       "browser_download_url": "https://example.invalid/x",
                       "sha256": "0" * 64}]}
    environ = {k: v for k, v in os.environ.items() if k != "APPIMAGE"}
    with _read_only(pyz, pyz.parent), \
            mock.patch.dict(os.environ, environ, clear=True), \
            mock.patch.object(update, "is_flatpak", return_value=False), \
            mock.patch.object(update, "package_format", return_value=None), \
            mock.patch.object(update, "_self_path", return_value=pyz), \
            mock.patch.object(update, "_package_dir",
                              return_value=pyz / "bol"), \
            mock.patch.object(update, "download") as download:
        state, message = update.self_update(rel)
    assert (state, message) == (
        "error",
        f"The update cannot replace {pyz}: this account may not write in "
        f"{pyz.parent}. Move the launcher to a folder of yours, your home "
        "folder say, then update again; or download v3.0.1 from "
        "https://example.invalid/v3.0.1.")
    download.assert_not_called()
