"""Everything that changes the user's machine goes through this module, and nowhere else."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from windiskcleaner import compress as wof
from windiskcleaner import journal, offline, settings
from windiskcleaner.log import logger
from windiskcleaner.scanner import key, scan, under

# The one-file exe unpacks itself into %TEMP%: cleaning temporary files must not delete it.
_OWN_RUNTIME = key(sys._MEIPASS) if hasattr(sys, "_MEIPASS") else ""
ARCHIVE_FOLDER = "WinDiskCleaner-Archive"
MAX_LOGGED_SKIPS = 25


@dataclass
class Report:
    freed: int = 0  # bytes no longer where they were (trashed + permanent + moved)
    deleted: int = 0  # items
    trashed: int = 0  # bytes now in the Recycle Bin: not free until it is emptied
    permanent: int = 0
    moved: int = 0  # bytes now on another drive
    compressed: int = 0  # bytes saved by NTFS compression (files stay in place)
    skipped: list[tuple[str, str]] = field(default_factory=list)  # (path, reason)
    # (path, bytes) that do not fit in the Recycle Bin: untouched, the user decides again
    too_big: list[tuple[str, int]] = field(default_factory=list)

    def merge(self, other: Report) -> None:
        self.freed += other.freed
        self.deleted += other.deleted
        self.trashed += other.trashed
        self.permanent += other.permanent
        self.moved += other.moved
        self.compressed += other.compressed
        self.skipped += other.skipped
        self.too_big += other.too_big


def _logged(what: str, report: Report) -> Report:
    logger.info("%s: %d items, %d bytes (bin %d, permanent %d, moved %d), %d skipped, "
                "%d too big for the bin", what, report.deleted, report.freed, report.trashed,
                report.permanent, report.moved, len(report.skipped), len(report.too_big))
    for path, why in report.skipped[:MAX_LOGGED_SKIPS]:
        logger.warning("%s skipped: %s (%s)", what, path, why)
    if len(report.skipped) > MAX_LOGGED_SKIPS:  # one line each would flood the 1 MB log
        logger.warning("%s: %d more skipped", what, len(report.skipped) - MAX_LOGGED_SKIPS)
    return report


def excluded() -> list[str]:
    """Keys of what the user asked WinDiskCleaner never to touch (Settings → Exclusions)."""
    return [key(p) for p in settings.load()["exclude"]]


def excluded_hit(k: str, keys: Iterable[str]) -> bool:
    """`k` is an excluded item, lies inside one, or contains one (removing it would take
    the excluded item with it)."""
    return any(k == e or under(k, e) or under(e, k) for e in keys)


# Folders and files Windows or every program relies on. What is inside them may be removed,
# they themselves never.
_CONTAINERS = (
    r"%SystemDrive%\Users", r"%SystemDrive%\Recovery", r"%SystemDrive%\hiberfil.sys",
    r"%SystemDrive%\pagefile.sys", r"%SystemDrive%\swapfile.sys",
    "%PROGRAMDATA%", r"%PROGRAMDATA%\Microsoft", r"%PROGRAMDATA%\Package Cache",
    r"%USERPROFILE%\AppData", r"%USERPROFILE%\AppData\LocalLow", "%APPDATA%", "%TEMP%",
    "%LOCALAPPDATA%", r"%LOCALAPPDATA%\Microsoft", r"%LOCALAPPDATA%\Packages",
    r"%LOCALAPPDATA%\Programs",
)
# At the root of every drive, contents included: Windows keeps an index of what is in the
# first two, a PC may start from the others.
_DRIVE_FOLDERS = ("$recycle.bin", "system volume information", "boot", "efi", "bootmgr", "bootnxt")


def is_protected(path: str, exclude: Iterable[str] | None = None) -> bool:
    """Hard-wired never-touch list plus the user's exclusions. Checked again right before
    every deletion. `exclude` (keys) saves reading the settings once per item."""
    k = key(path)
    if excluded_hit(k, excluded() if exclude is None else exclude):
        return True
    env = os.environ
    tail = os.path.splitdrive(k)[1]
    if tail in ("", os.sep):
        return True  # a drive root
    if tail.split(os.sep)[1] in _DRIVE_FOLDERS or any(
            k == key(os.path.expandvars(c)) for c in _CONTAINERS):
        return True
    windir = key(env.get("WINDIR", r"C:\Windows"))
    if k == windir or under(k, windir):
        return not under(k, os.path.join(windir, "temp"))
    for var in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        root = key(env[var]) if var in env else None
        if root and (k == root or under(k, root)):
            return True
    if offline.is_protected(path):
        return True
    profile = key(env.get("USERPROFILE", os.path.expanduser("~")))
    if k == profile:
        return True
    if not under(k, os.path.dirname(profile)) or under(k, profile):
        return False
    # Under C:\Users but outside the profile: someone else's profile, or this one under another
    # name (8.3 short name like RUNNER~1 in %TEMP%, junction). Only this branch pays for realpath.
    return not under(key(os.path.realpath(path)), key(os.path.realpath(profile)))


def preview(targets: Iterable[str]) -> list[str]:
    """What would be removed: the contents of directory targets, and file targets themselves."""
    items: list[str] = []
    for target in targets:
        if os.path.isdir(target):
            try:
                with os.scandir(target) as entries:
                    items += [e.path for e in entries]
            except OSError:
                pass
        elif os.path.lexists(target):
            items.append(target)
    return items


def needs_admin(path: str) -> bool:
    """Whether Windows denies this process the right to delete `path`. It only asks: the
    item is opened and closed, nothing changes."""
    if sys.platform != "win32":
        return False
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    # DELETE access, shared with everyone, existing item; folders too, links not followed.
    handle = kernel32.CreateFileW(_long(path), 0x10000, 7, None, 3, 0x02200000, None)
    if handle == ctypes.c_void_p(-1).value:
        return ctypes.get_last_error() == 5  # access denied
    kernel32.CloseHandle(handle)
    return False


def _why_not_trashed(path: str) -> str:
    """Qt only says it failed: find the likely reason, for the report and the log."""
    if needs_admin(path):
        return "access denied: administrator rights needed, or it belongs to Windows itself"
    if len(path) >= 260:
        return "path too long for the Recycle Bin"
    if os.path.isdir(path):
        return "a file inside is in use, or the folder is too big for the Recycle Bin"
    try:
        with open(path, "r+b"):
            pass
    except OSError as err:
        return f"in use or locked: {err.strerror}"
    return "the Recycle Bin refused it"


def _qt_trash(path: str) -> str:
    """Move to the Recycle Bin; returns where the item now is, when Windows tells."""
    from PySide6.QtCore import QFile  # imported lazily: this module stays usable without Qt

    # The instance method (not the static one) renames the QFile to its place in the bin.
    handle = QFile(path)
    if not handle.moveToTrash():
        raise OSError(_why_not_trashed(path))
    where = os.path.normpath(handle.fileName())
    return where if key(where) != key(path) else ""


def _is_dir(path: str) -> bool:
    """A real folder: a junction is removed as the link it is, never entered."""
    return os.path.isdir(path) and not offline.is_link(path)


def _measure(path: str) -> tuple[int, int]:
    """(bytes, files) of a file or folder; zeros when unreadable."""
    try:
        if _is_dir(path):
            node = scan(path, max_depth=0).root
            return node.size, node.files
        return os.lstat(path).st_size, 1
    except OSError:
        return 0, 0


def _force(function, path: str, _err) -> None:
    """rmtree's error handler: clear the read-only attribute and try once more."""
    if function in (os.unlink, os.rmdir):
        try:
            os.chmod(path, stat.S_IWRITE)
            function(path)
        except OSError:
            pass  # really in use: the caller sees that the item is still there


def _remove(path: str) -> None:
    """Remove a file, a link or a whole folder, read-only items included. What is in use
    stays: OSError for a single file, a folder that still exists otherwise."""
    if _is_dir(path):
        shutil.rmtree(path, **{"onexc" if sys.version_info >= (3, 12) else "onerror": _force})
        return
    try:
        os.remove(path)
    except PermissionError:
        os.chmod(path, stat.S_IWRITE)
        os.remove(path)


def _discard(path: str) -> None:
    """`_remove` for callers that then check whether the item is still there."""
    try:
        _remove(path)
    except OSError:
        pass


def _record(path: str, *details) -> None:
    """Write to the journal. The item is gone already: a log that cannot be written (full
    disk) must not stop the cleanup half-way."""
    try:
        journal.add(path, *details)
    except OSError as err:
        logger.error("not written to the log of removed items: %s (%s)", path, err)


def delete(
    items: Iterable[str],
    roots: Iterable[str],
    *,
    permanent: bool = False,
    trash: Callable[[str], str | None] | None = None,
    source: str = "",
    progress: Callable[[int, int, str], None] | None = None,
    batch: str = "",
    cancelled: Callable[[], bool] | None = None,
) -> Report:
    """Remove `items`, each of which must lie inside one of `roots` (or be a root file).

    Not permanent: moved to the Recycle Bin. Items in use are skipped, never forced.
    What does not fit in the bin stays where it is, in `Report.too_big`: Windows would delete
    it for good, or throw out older items to make room. Every removed item is written to the
    journal.
    """
    trash = trash or _qt_trash
    batch = batch or journal.new_batch()
    allowed = [key(r) for r in roots]
    skip = excluded()
    report = Report()
    room: dict[str, int | None] = {}  # drive -> bytes that still fit in its Recycle Bin
    items = list(items)
    for i, item in enumerate(items):
        if cancelled and cancelled():
            break  # what was done stays done and is in the journal
        if progress:
            progress(i, len(items), item)
        k = key(item)
        inside = any(under(k, r) or (k == r and not os.path.isdir(item)) for r in allowed)
        if excluded_hit(k, skip):
            report.skipped.append((item, "excluded in Settings"))
            continue
        if not inside or is_protected(item, skip):
            report.skipped.append((item, "outside the allowed location"))
            continue
        if _OWN_RUNTIME and (k == _OWN_RUNTIME or under(_OWN_RUNTIME, k)):
            report.skipped.append((item, "WinDiskCleaner's own runtime files"))
            continue
        before, files = _measure(item)
        drive = offline.drive_root(item)
        if not permanent:
            if drive not in room:
                room[drive] = bin_room(item)
            left = room[drive]
            if left is not None and (not left or before > left):
                report.too_big.append((item, before))
                continue
        location = ""
        try:
            if not permanent:
                location = trash(item) or ""
            else:
                _remove(item)
        except OSError as err:
            report.skipped.append((item, str(err)))
            continue
        if os.path.lexists(item):  # partly removed: some files were in use
            report.freed += max(0, before - _measure(item)[0])
            report.skipped.append((item, "in use"))
            continue
        report.freed += before
        report.deleted += 1
        if permanent:
            report.permanent += before
        else:
            report.trashed += before
            room[drive] = None if left is None else left - before
        mode = journal.PERMANENT if permanent else journal.TRASH
        _record(item, before, files, mode, location, source, batch)
    return _logged(f"delete [{source}]", report)


def _long(path: str) -> str:
    """Extended-length form of `path` on Windows, so paths past 260 characters still work.
    The archive mirrors the whole original path under the destination, which easily
    crosses that limit."""
    if sys.platform != "win32" or path.startswith("\\\\?\\"):
        return path
    path = os.path.abspath(path)
    return "\\\\?\\UNC\\" + path[2:] if path.startswith("\\\\") else "\\\\?\\" + path


def archive_target(item: str, dest_root: str) -> str:
    """Where `item` lands under `dest_root`: its full original path, drive letter included."""
    drive, tail = os.path.splitdrive(os.path.abspath(item))
    return os.path.join(dest_root, ARCHIVE_FOLDER, drive.rstrip(":"), tail.lstrip("\\/"))


def move(
    items: Iterable[str],
    dest_root: str,
    *,
    source: str = "",
    progress: Callable[[int, int, str], None] | None = None,
    batch: str = "",
    cancelled: Callable[[], bool] | None = None,
) -> Report:
    """Move `items` to another drive: copy, verify, and only then remove the original."""
    report = Report()
    skip = excluded()
    batch = batch or journal.new_batch()
    items = list(items)
    for i, item in enumerate(items):
        if cancelled and cancelled():
            break
        if progress:
            progress(i, len(items), item)
        if excluded_hit(key(item), skip):
            report.skipped.append((item, "excluded in Settings"))
            continue
        if is_protected(item, skip) or not os.path.lexists(item):
            report.skipped.append((item, "outside the allowed location"))
            continue
        size, files = _measure(item)
        target = archive_target(item, dest_root)
        far = _long(target)
        if os.path.lexists(far):
            report.skipped.append((item, "already present at the destination"))
            continue
        try:
            if shutil.disk_usage(dest_root).free < size + (64 << 20):
                report.skipped.append((item, "not enough space at the destination"))
                continue
            os.makedirs(os.path.dirname(far), exist_ok=True)
            if _is_dir(item):
                shutil.copytree(item, far)
            else:
                shutil.copy2(item, far)
        except OSError as err:
            _discard(far)
            report.skipped.append((item, str(err)))
            continue
        if _measure(far) != (size, files):
            _discard(far)
            report.skipped.append((item, "the copy did not match the original"))
            continue
        _discard(item)
        if os.path.lexists(item):
            report.skipped.append((item, "copied, but the original is in use and was kept"))
            continue
        report.freed += size
        report.moved += size
        report.deleted += 1
        _record(item, size, files, journal.MOVED, target, source, batch)
    return _logged(f"move [{source}] to {dest_root}", report)


def _compact(folder: str, switches: list[str],
             cancelled: Callable[[], bool] | None = None) -> subprocess.CompletedProcess:
    # Run inside the folder with "*": no path on the command line, so nothing to quote.
    argv = ["compact.exe", *switches, "/S", "/I", "/Q", "*"]
    process = subprocess.Popen(
        argv, cwd=folder, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    while True:
        try:
            out, err = process.communicate(timeout=0.5)
            return subprocess.CompletedProcess(argv, process.returncode, out, err)
        except subprocess.TimeoutExpired:
            if cancelled and cancelled():
                process.kill()  # files already done stay compressed, each one is whole


def _compress_refusal(path: str, skip: Iterable[str]) -> str:
    k = key(path)
    if not _is_dir(path):
        return "not a folder"
    if excluded_hit(k, skip):
        return "excluded in Settings"
    windirs = [os.environ.get("WINDIR", r"C:\Windows")]
    if other := offline.windows_root(path):
        windirs.append(os.path.join(other, "Windows"))
    if os.path.splitdrive(k)[1] in ("", os.sep) or any(
            k == key(w) or under(k, key(w)) for w in windirs):
        return "Windows and drive roots are never compressed here"
    return ""


def compress(path: str, algorithm: str = wof.DEFAULT, *, source: str = "",
             batch: str = "", cancelled: Callable[[], bool] | None = None) -> Report:
    """Compress a folder in place with Windows' compact.exe. Nothing is removed; undone
    by `uncompress` (or Restore in the Log tab). Slow on big folders: run it in a worker."""
    if algorithm not in wof.ALGORITHMS:
        raise ValueError(f"unknown algorithm: {algorithm!r}")
    report = Report()
    reason = _compress_refusal(path, excluded())
    if reason:
        report.skipped.append((path, reason))
        return _logged(f"compress [{source}]", report)
    _logical, before, files = wof.on_disk(path)
    try:
        done = _compact(path, ["/C", f"/EXE:{algorithm}"], cancelled)
    except OSError as err:
        report.skipped.append((path, str(err)))
        return _logged(f"compress [{source}]", report)
    after = wof.on_disk(path)[1]
    report.compressed = report.freed = max(0, before - after)
    report.deleted = 0
    if not report.compressed:
        tail = (done.stdout or done.stderr).strip().splitlines()[-1:] if done.returncode else []
        report.skipped.append((path, tail[0] if tail else (
            "nothing saved: already compressed, not compressible, in use, or administrator "
            "rights are needed")))
    else:
        _record(path, report.compressed, files, journal.COMPRESSED, algorithm, source,
                batch or journal.new_batch())
    logger.info("compress %s with %s: %d -> %d bytes on disk", path, algorithm, before, after)
    return _logged(f"compress [{source}]", report)


def uncompress(path: str, cancelled: Callable[[], bool] | None = None) -> int:
    """Undo `compress`. Returns the bytes the folder takes again. Raises OSError."""
    before = wof.on_disk(path)[1]
    done = _compact(path, ["/U", "/EXE"], cancelled)
    after = wof.on_disk(path)[1]
    logger.info("uncompress %s: %d -> %d bytes on disk (exit %d)", path, before, after,
                done.returncode)
    if done.returncode and after <= before:
        lines = (done.stdout or done.stderr).strip().splitlines()
        raise OSError(lines[-1] if lines else "compact.exe failed")
    return max(0, after - before)


def restore(entry: dict) -> None:
    """Put a journal entry back where it was. Raises OSError with the reason if it cannot."""
    _put_back(entry)
    journal.mark_restored(entry["id"])


def _put_back(entry: dict) -> None:
    location, original = entry.get("location", ""), entry["path"]
    if entry.get("state") == "restored":
        raise OSError("already restored")
    if entry["mode"] == journal.COMPRESSED:
        if not os.path.isdir(original):
            raise OSError("the folder is no longer there")
        uncompress(original)
        return
    if entry["mode"] == journal.PERMANENT:
        raise OSError("deleted permanently: it cannot be recovered")
    if not location:
        raise OSError("Windows did not report its place in the Recycle Bin: restore it from there")
    if not os.path.lexists(_long(location)):
        raise OSError("no longer there: the Recycle Bin was emptied or the copy was removed")
    if os.path.lexists(original):
        raise OSError("something else is now at the original location")
    os.makedirs(os.path.dirname(original), exist_ok=True)
    shutil.move(_long(location), original)
    if entry["mode"] == journal.TRASH:
        # The bin keeps a small $I… record beside each $R… item; drop it so no ghost remains.
        folder, name = os.path.split(location)
        if name.upper().startswith("$R"):
            _discard(os.path.join(folder, "$I" + name[2:]))


def restore_last(
    progress: Callable[[int, int, str], None] | None = None,
) -> tuple[list[str], list[tuple[str, str]]]:
    """Put back everything of the most recent cleanup that can come back.
    Returns (restored paths, [(path, reason)]). Permanent deletions are not attempted."""
    entries = journal.load()
    batches = [e.get("batch") for e in entries if e.get("batch")]
    if not batches:
        return [], []
    todo = [e for e in entries if e.get("batch") == batches[-1] and e["state"] == "removed"
            and e["mode"] != journal.PERMANENT]
    done, failed, ids = [], [], []
    for i, entry in enumerate(todo):
        if progress:
            progress(i, len(todo), entry["path"])
        try:
            _put_back(entry)
            done.append(entry["path"])
            ids.append(entry["id"])
        except OSError as err:
            failed.append((entry["path"], str(err)))
    journal.mark(ids, "restored")  # one rewrite: per item it took minutes on a big cleanup
    logger.info("restore last cleanup: %d restored, %d failed", len(done), len(failed))
    for path, why in failed[:MAX_LOGGED_SKIPS]:
        logger.warning("restore failed: %s (%s)", path, why)
    return done, failed


def purge_batch(
    batch: str,
    progress: Callable[[int, int, str], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> Report:
    """Permanently delete from the Recycle Bin what one cleanup put there, and nothing else.
    The caller has asked the user first. Only real bin items ($R… in $Recycle.Bin) qualify."""
    report = Report()
    todo = [e for e in journal.load() if e.get("batch") == batch and e["mode"] == journal.TRASH
            and e["state"] == "removed" and e.get("location")]
    ids = []
    for i, entry in enumerate(todo):
        if cancelled and cancelled():
            break
        location = entry["location"]
        if progress:
            progress(i, len(todo), location)
        folder, name = os.path.split(location)
        if not name.upper().startswith("$R") or "$recycle.bin" not in key(folder).split(os.sep):
            report.skipped.append((location, "not an item of the Recycle Bin"))
            continue
        far = _long(location)
        if not os.path.lexists(far):
            continue  # already gone: the bin was emptied
        _discard(far)
        if os.path.lexists(far):
            report.skipped.append((location, "in use"))
            continue
        _discard(os.path.join(folder, "$I" + name[2:]))
        report.freed += entry.get("size", 0)
        report.permanent += entry.get("size", 0)
        report.deleted += 1
        ids.append(entry["id"])
    journal.mark(ids, "purged")
    return _logged(f"purge [{batch}]", report)


def recycle_bin_size(root: str | None = None) -> int:
    """Bytes held by the Recycle Bin of the drive `root`, or of all drives (0 when unknown)."""
    if sys.platform != "win32":
        return 0
    import ctypes

    class Info(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_ulong), ("size", ctypes.c_int64), ("items", ctypes.c_int64)]

    info = Info()
    info.cbSize = ctypes.sizeof(info)
    if ctypes.windll.shell32.SHQueryRecycleBinW(root, ctypes.byref(info)) != 0:
        return 0
    return info.size


def bin_room(path: str) -> int | None:
    """Bytes that still fit in the Recycle Bin of the drive of `path`; 0 where there is none
    (USB sticks, network drives, bin switched off), None when Windows does not say."""
    if sys.platform != "win32":
        return None
    import ctypes
    import winreg

    kernel, root = ctypes.windll.kernel32, offline.drive_root(path)
    if not root or kernel.GetDriveTypeW(root) in (2, 4):  # removable, network
        return 0
    volume = ctypes.create_unicode_buffer(60)  # \\?\Volume{GUID}\
    if not kernel.GetVolumeNameForVolumeMountPointW(root, volume, 60):
        return None
    where = (r"Software\Microsoft\Windows\CurrentVersion\Explorer\BitBucket\Volume" "\\"
             + volume.value[volume.value.find("{"):].rstrip("\\"))
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, where) as k:
            if winreg.QueryValueEx(k, "NukeOnDelete")[0]:
                return 0
            limit = winreg.QueryValueEx(k, "MaxCapacity")[0] << 20
    except OSError:
        return None  # nothing was ever deleted on this drive
    return max(0, limit - recycle_bin_size(root))


def empty_recycle_bin() -> bool:
    """Permanently delete everything in the Recycle Bin; False if something is still there.
    The caller confirms first."""
    import ctypes

    before = recycle_bin_size()
    ole32 = ctypes.windll.ole32
    ready = ole32.CoInitialize(None) >= 0  # shell functions need it, and this runs in a worker
    no_ui = 0x1 | 0x2 | 0x4  # no confirmation, no progress window, no sound
    code = ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, no_ui)
    if ready:
        ole32.CoUninitialize()
    left = recycle_bin_size()
    logger.info("recycle bin emptied: %d bytes, %d left (code %#x)", before - left, left,
                code & 0xFFFFFFFF)
    return code == 0 or not left  # an already empty bin answers with an error


def open_in_explorer(path: str) -> None:
    if os.path.isdir(path):
        os.startfile(path)
    else:
        subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])


def launch(tool: str) -> None:
    """Open a tool: an executable, a shell: folder or an ms-settings: URI.

    "a|b" tries each in turn and opens the first full path that exists.
    """
    candidates = [os.path.expandvars(c) for c in tool.split("|")]
    tool = next((c for c in candidates if os.sep not in c or os.path.exists(c)), None)
    if tool is None:
        raise OSError("program not found")
    logger.info("launch: %s", tool)
    if tool.startswith("shell:"):
        subprocess.Popen(["explorer", tool])
    else:
        os.startfile(tool)


def uninstall(command: str) -> None:
    """Start a program's own uninstaller (its UninstallString), which asks the user itself."""
    logger.info("uninstall: %s", command or "(Windows settings)")
    if command:
        subprocess.Popen(command)
    else:
        launch("ms-settings:appsfeatures")


def remove_own_file(name: str) -> None:
    """Delete one of WinDiskCleaner's own files in its data folder (e.g. the imported
    winapp2.ini). Nothing outside that folder can be named."""
    if os.path.basename(name) != name or name in ("", ".", ".."):
        raise ValueError(f"not a plain file name: {name!r}")
    path = os.path.join(settings.data_dir(), name)
    if os.path.isfile(path):
        os.remove(path)
        logger.info("removed own file: %s", name)


def uninstall_game(launcher: str, app_id: str) -> None:
    """Ask the game's own launcher to uninstall it; the launcher asks the user to confirm."""
    if launcher == "Steam" and app_id.isdigit():
        uri = f"steam://uninstall/{app_id}"
    elif launcher == "Epic":
        uri = "com.epicgames.launcher://store/library"  # uninstall from the library there
    else:
        raise OSError("no uninstaller known for this game")
    logger.info("uninstall game: %s", uri)
    os.startfile(uri)


def relaunch_elevated(root: str = "") -> bool:
    """Start a second WinDiskCleaner as administrator (UAC prompt), which scans `root` at
    once. True if it was started."""
    import ctypes

    args = [] if getattr(sys, "frozen", False) else ["-m", "windiskcleaner"]
    args += ["--root", root] if root else []
    return ctypes.windll.shell32.ShellExecuteW(
        None, "runas", sys.executable, subprocess.list2cmdline(args), None, 1) > 32
