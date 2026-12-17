"""The launcher's one entry point.

``python3 -m bol``, the ``bedrock-on-linux`` script, the zipapp (.pyz) and
the console script a wheel installs all run :func:`main`. ``optiscaler`` is
not a subcommand of :mod:`bol.cli`, and the OptiScaler bootstrap has to run
before it: an entry point that called ``bol.cli.main`` itself answered
``bedrock-on-linux optiscaler install`` with "invalid choice" (#306).
"""
# SPDX-License-Identifier: MIT
import atexit
import os
import sys


def _profile_option(argv):
    """``(name, the arguments after it)`` for ``--profile NAME`` written
    before the command, or None. After the command it is that command's own
    (``shortcut --profile``), and stays there."""
    if len(argv) < 2:
        return None
    first = argv[1]
    if first == "--profile":
        if len(argv) < 3:
            return "", argv[2:]
        return argv[2], argv[3:]
    if first.startswith("--profile="):
        return first.split("=", 1)[1], argv[2:]
    return None


def _same_launcher(argv, orig_argv, executable):
    """The command that started this launcher, with ``argv[1:]`` swapped
    for what the caller puts after it. orig_argv keeps "-m bol" and any
    interpreter option, which a path to bol/__main__.py loses."""
    tail = len(argv) - 1
    orig = list(orig_argv or [])
    if orig and len(orig) > tail and orig[len(orig) - tail:] == list(argv[1:]):
        return [executable] + orig[1:len(orig) - tail]
    return [executable, os.path.abspath(argv[0])]


def relaunch_in_profile(argv=None, execve=os.execve, base_data=None):
    """Run ``--profile NAME <command>`` as <command> in that profile (#397).

    A profile is a BOL_HOME, and the data root is fixed the moment
    bol.config is imported, so the command starts again with BOL_HOME set
    rather than switching root halfway through. This is what lets a Steam
    launch option, per Steam user, open the launcher or start the game in
    one profile: ``--profile "Name" play``.
    """
    argv = sys.argv if argv is None else argv
    option = _profile_option(argv)
    if option is None:
        return
    name, rest = option
    from .log import BolError
    from .profiles import _profile_environment, find_profile
    if not name.strip():
        print("BedrockOnLinux: --profile needs the name of a profile.",
              file=sys.stderr, flush=True)
        sys.exit(2)
    try:
        folder = find_profile(name, base_data)
    except BolError as exc:
        print(f"BedrockOnLinux: {exc}", file=sys.stderr, flush=True)
        sys.exit(2)
    env = _profile_environment(folder, base_data)
    cmd = _same_launcher(argv, getattr(sys, "orig_argv", None),
                         sys.executable) + list(rest)
    execve(cmd[0], cmd, env)


def install_waiting_update(restart=True, execv=os.execv):
    """Put in place the update waiting beside the .pyz this launcher runs.

    A .pyz is not replaced while a launcher runs from it (bol.update): its
    update waits beside it, and the last launcher to leave puts it in place
    at its exit (``restart=False``). One killed first, or that left while
    another still ran, leaves it to the next start, which puts it in place
    before reading anything more out of the old file and then starts again
    as the new version. Cheap when nothing waits: one file looked for.
    """
    from .rollback import PROBE_ENV, next_path, running_file
    if (os.environ.get("APPIMAGE") or os.environ.get(PROBE_ENV)
            or "--version" in sys.argv[1:]):
        return
    target = running_file()
    try:
        if not target or not os.path.lexists(next_path(target)):
            return
        from .update import install_waiting
    except Exception:  # noqa: BLE001 - the old version runs on
        return
    version = install_waiting(target)
    if version is None or not restart:
        return
    cmd = _same_launcher(sys.argv, getattr(sys, "orig_argv", None),
                         sys.executable) + list(sys.argv[1:])
    try:
        execv(cmd[0], cmd)
    except OSError as exc:
        # This process cannot go on: the rest of it is in the old file.
        print(f"BedrockOnLinux: updated to v{version}, but it could not be "
              f"started ({exc}). Start it again.", file=sys.stderr,
              flush=True)
        os._exit(1)


_AT_EXIT = []


def main():
    # First of all: an update that left a launcher unable to start is undone
    # here, before anything of the new version has had a chance to fail.
    from .rollback import guard
    guard()
    install_waiting_update()
    if not _AT_EXIT:
        # Registered first, so it runs last: once the file is replaced,
        # nothing may be read out of it any more.
        _AT_EXIT.append(True)
        atexit.register(install_waiting_update, restart=False)
    # Apple silicon under Asahi: Wine and FEX-Emu need the 4 KiB pages of a
    # muvm microVM, so the whole launcher moves there before it starts
    # anything x86-64 (#250).
    from .hostarch import relaunch_in_muvm
    relaunch_in_muvm()
    relaunch_in_profile()
    # Before the first HTTPS request: an OpenSSL from Guix or Nix finds no
    # certificates of its own (#249).
    from .util import use_system_certificates
    use_system_certificates()
    # Actively detect a local network proxy when enabled (default on), before
    # downloads, update checks or sign-in run.
    from .proxy import apply as apply_proxy
    apply_proxy()
    if len(sys.argv) > 1 and sys.argv[1] == "optiscaler":
        from .optiscaler import cli_main
        entry = lambda: cli_main(sys.argv[2:])
    else:
        from .optiscaler import bootstrap
        bootstrap()
        from .cli import main as entry
    try:
        entry()
    except KeyboardInterrupt:
        print()
        sys.exit(130)


if __name__ == "__main__":
    main()
