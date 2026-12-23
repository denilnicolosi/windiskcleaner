"""Read-only facts about the machine: drives and installed programs."""

from __future__ import annotations

import shutil
import string
import subprocess
import sys
from dataclasses import dataclass

UNINSTALL = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
DRIVE_FIXED = 3
NO_WINDOW = 0x08000000


@dataclass(frozen=True)
class Volume:
    root: str  # "C:\\"
    total: int
    free: int
    fixed: bool


@dataclass(frozen=True)
class Program:
    name: str
    publisher: str
    size: int  # bytes, as declared by the installer; 0 when unknown
    installed: str  # YYYYMMDD or ""
    uninstall: str = ""  # the program's own uninstaller command line
    location: str = ""  # InstallLocation, when the installer recorded it


def started_programs() -> list[str]:
    """Full paths of the programs this user has started in the running Windows, as remembered
    by its compatibility assistant."""
    if sys.platform != "win32":
        return []
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows NT"
                            r"\CurrentVersion\AppCompatFlags\Compatibility Assistant\Store") as k:
            return [winreg.EnumValue(k, i)[0] for i in range(winreg.QueryInfoKey(k)[1])]
    except OSError:
        return []


def is_admin() -> bool:
    if sys.platform != "win32":
        return False
    import ctypes

    return bool(ctypes.windll.shell32.IsUserAnAdmin())


def volumes() -> list[Volume]:
    if sys.platform != "win32":
        return []
    import ctypes

    kernel32 = ctypes.windll.kernel32
    mask = kernel32.GetLogicalDrives()
    found = []
    for i, letter in enumerate(string.ascii_uppercase):
        if not mask >> i & 1:
            continue
        root = f"{letter}:\\"
        try:
            usage = shutil.disk_usage(root)
        except OSError:  # empty card reader, disconnected network drive
            continue
        fixed = kernel32.GetDriveTypeW(root) == DRIVE_FIXED
        found.append(Volume(root, usage.total, usage.free, fixed))
    return found


def _running_images_tasklist() -> set[str]:
    try:
        out = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True, errors="replace",
            timeout=15, creationflags=NO_WINDOW,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    return {line.split('","')[0].strip('"').lower()
            for line in out.splitlines() if line.startswith('"')}


def running_images() -> set[str]:
    """Lower-case executable names of every running process."""
    if sys.platform != "win32":
        return set()
    import ctypes
    import ctypes.wintypes

    snapshot_flag = 0x00000002  # TH32CS_SNAPPROCESS

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", ctypes.wintypes.DWORD),
            ("cntUsage", ctypes.wintypes.DWORD),
            ("th32ProcessID", ctypes.wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", ctypes.wintypes.DWORD),
            ("cntThreads", ctypes.wintypes.DWORD),
            ("th32ParentProcessID", ctypes.wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", ctypes.wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    kernel32 = ctypes.windll.kernel32
    h_snapshot = kernel32.CreateToolhelp32Snapshot(snapshot_flag, 0)
    # INVALID_HANDLE_VALUE (-1)
    if h_snapshot in (-1, 0, 0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF):
        return _running_images_tasklist()

    pe = PROCESSENTRY32W()
    pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
    names: set[str] = set()
    try:
        if kernel32.Process32FirstW(h_snapshot, ctypes.byref(pe)):
            while True:
                names.add(pe.szExeFile.lower())
                if not kernel32.Process32NextW(h_snapshot, ctypes.byref(pe)):
                    break
    finally:
        kernel32.CloseHandle(h_snapshot)
    return names or _running_images_tasklist()


def running(image: str) -> bool:
    """Whether a process with this executable name ("chrome.exe") is running."""
    if sys.platform != "win32" or not image:
        return False
    return image.lower() in running_images()


def installed_programs() -> list[Program]:
    """Programs listed in “Installed apps”, biggest first."""
    if sys.platform != "win32":
        return []
    import winreg

    def value(k, name, default):
        try:
            return winreg.QueryValueEx(k, name)[0]
        except OSError:
            return default

    programs: dict[str, Program] = {}
    views = (
        (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY),
        (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY),
        (winreg.HKEY_CURRENT_USER, 0),
    )
    for hive, view in views:
        try:
            base = winreg.OpenKey(hive, UNINSTALL, 0, winreg.KEY_READ | view)
        except OSError:
            continue
        with base:
            for i in range(winreg.QueryInfoKey(base)[0]):
                try:
                    with winreg.OpenKey(base, winreg.EnumKey(base, i)) as k:
                        name = value(k, "DisplayName", "")
                        if not name or value(k, "SystemComponent", 0) == 1:
                            continue
                        size = value(k, "EstimatedSize", 0)
                        size = size * 1024 if isinstance(size, int) else 0
                        prog = Program(
                            str(name), str(value(k, "Publisher", "")), size,
                            str(value(k, "InstallDate", "")),
                            str(value(k, "UninstallString", "")),
                            str(value(k, "InstallLocation", "")).strip().strip('"'),
                        )
                except OSError:
                    continue
                if prog.name not in programs or programs[prog.name].size < prog.size:
                    programs[prog.name] = prog
    return sorted(programs.values(), key=lambda p: -p.size)
