"""Another Windows on the scanned drive (an old or external system disk). Read-only.

%LOCALAPPDATA%, %WINDIR% and the like name the folders of the Windows that is running. For a
drive that holds a different one, `environments` gives the same variables pointing there.
"""

from __future__ import annotations

import os
import stat

from windiskcleaner.scanner import key

NOT_USERS = {"default", "default user", "public", "all users"}
_LINKS = (stat.IO_REPARSE_TAG_MOUNT_POINT, stat.IO_REPARSE_TAG_SYMLINK)
# At the root of a drive: Windows and its programs, then games. Never the user's own files.
WINDOWS_ROOTS = {
    "windows", "windows.old", "program files", "program files (x86)", "programdata", "recovery",
    "perflogs", "esd", "msocache", "config.msi", "boot", "efi", "system volume information",
}
PROGRAM_ROOTS = WINDOWS_ROOTS | {
    "windowsapps", "wpsystem", "xboxgames", "steamlibrary", "epic games", "gog games",
    "riot games", "battle.net", "ea games", "origin games", "ubisoft",
}
MEMORY_FILES = ("hiberfil.sys", "pagefile.sys", "swapfile.sys")
PROGRAM_FOLDERS = ("Program Files", "Program Files (x86)", "ProgramData")
# Inside those of the other Windows: parts of Windows itself, and what its programs share.
_WINDOWS_PARTS = {
    "internet explorer", "modifiablewindowsapps", "windows defender",
    "windows defender advanced threat protection", "windows mail", "windows media player",
    "windows multimedia platform", "windows nt", "windows photo viewer",
    "windows portable devices", "windows security", "windows sidebar", "windowsapps",
    "windowspowershell",
}
_SHARED = {"common files", "microsoft", "package cache", "packages", "softwaredistribution",
           "usoprivate", "usoshared"}


def drive_root(path: str) -> str:
    """"E:\\" for anything on E:; "" for network paths."""
    drive = os.path.splitdrive(os.path.abspath(path))[0]
    return drive + os.sep if len(drive) == 2 else ""


def foreign_root(path: str) -> str:
    """Root of the drive `path` is on, unless it is the drive of the running Windows."""
    root = drive_root(path)
    here = drive_root(os.environ.get("WINDIR", r"C:\Windows"))
    return "" if root and here and key(root) == key(here) else root


def windows_root(path: str) -> str:
    """Root of the drive `path` is on, if it holds a Windows that is not the running one."""
    root = foreign_root(path)
    kernel = os.path.join(root, "Windows", "System32", "ntoskrnl.exe")
    return root if root and os.path.isfile(kernel) else ""


def _profiles(root: str) -> list[str]:
    try:
        with os.scandir(os.path.join(root, "Users")) as entries:
            return [e.path for e in entries if e.name.lower() not in NOT_USERS
                    and not is_link(e.path) and os.path.isfile(os.path.join(e.path, "NTUSER.DAT"))]
    except OSError:
        return []


def environments(path: str) -> list[dict[str, str]]:
    """Variables of the other Windows on the drive of `path`, one set per user; [] if none."""
    root = windows_root(path)
    if not root:
        return []
    base = {
        "SYSTEMDRIVE": root.rstrip(os.sep),
        "WINDIR": os.path.join(root, "Windows"),
        "PROGRAMDATA": os.path.join(root, "ProgramData"),
        "PROGRAMFILES": os.path.join(root, "Program Files"),
        "PROGRAMFILES(X86)": os.path.join(root, "Program Files (x86)"),
    }
    return [base | {
        "USERPROFILE": profile,
        "LOCALAPPDATA": os.path.join(profile, "AppData", "Local"),
        "APPDATA": os.path.join(profile, "AppData", "Roaming"),
        "TEMP": os.path.join(profile, "AppData", "Local", "Temp"),
    } for profile in _profiles(root)] or [base]


def last_started(root: str) -> float:
    """When the Windows on the drive `root` was last in use (its boot log and its users'
    registries), 0 if nothing tells."""
    traces = [os.path.join(root, "Windows", "bootstat.dat"),
              *(os.path.join(profile, "NTUSER.DAT") for profile in _profiles(root))]
    return max((os.path.getmtime(f) for f in traces if os.path.isfile(f)), default=0.0)


def is_link(path: str) -> bool:
    """A junction or symlink (not a OneDrive placeholder, which is a reparse point too)."""
    try:
        return getattr(os.lstat(path), "st_reparse_tag", 0) in _LINKS
    except OSError:
        return False


def through_link(path: str) -> bool:
    """`path` is, or lies behind, a junction or symlink. The junctions of another Windows were
    written when it was C: — followed from here they lead into the running Windows."""
    while True:
        if is_link(path):
            return True
        parent = os.path.dirname(path)
        if parent == path:
            return False
        path = parent


def is_protected(path: str) -> bool:
    """Never-touch list of the other Windows: it may still have to start."""
    root = windows_root(path)
    if not root:
        return False
    k = key(path)
    windir, users = key(os.path.join(root, "Windows")), key(os.path.join(root, "Users"))
    if k == windir or k.startswith(windir + os.sep):
        free = ("temp", os.path.join("softwaredistribution", "download"))
        if not any(k.startswith(os.path.join(windir, f) + os.sep) for f in free):
            return True
    if k == users or os.path.dirname(k) == users or k == key(os.path.join(root, "Recovery")):
        return True
    for folder in (key(os.path.join(root, name)) for name in PROGRAM_FOLDERS):
        if k == folder:
            return True
        if k.startswith(folder + os.sep):
            first, *inside = k[len(folder) + 1 :].split(os.sep)
            if first in _WINDOWS_PARTS or first in _SHARED and not inside:
                return True
    return through_link(os.path.dirname(path))
