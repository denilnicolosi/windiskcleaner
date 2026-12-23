"""Transparent NTFS compression (Windows' own compact.exe, WOF): what is worth compressing
and how much it would save. Read-only: compressing itself is actions.compress.

Compressed files stay where they are and open as usual; Windows decompresses them in
memory. Best for folders that are read a lot and rarely written: programs, SDKs, games.
A file a program rewrites is stored uncompressed again.
"""

from __future__ import annotations

import os
import stat
import sys
import time
import zlib
from collections.abc import Iterable

from windiskcleaner.scanner import key, under

ALGORITHMS = ("XPRESS4K", "XPRESS8K", "XPRESS16K", "LZX")  # faster ... smaller
DEFAULT = "XPRESS8K"
# Already compressed: compact gains nothing on these, the estimate counts them as 1:1.
PACKED = {
    ".zip", ".7z", ".rar", ".gz", ".xz", ".bz2", ".zst", ".cab", ".msi", ".jar", ".apk",
    ".nupkg", ".whl", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".mp3", ".mp4", ".mkv",
    ".avi", ".mov", ".webm", ".ogg", ".flac", ".m4a", ".pak", ".bk2", ".bik", ".usm",
}
MIN_FILE = 4096  # WOF leaves files this small as they are
SAMPLES = 512  # points looked at for one estimate
SAMPLE = 64 * 1024  # bytes read at each one
CANDIDATE_MIN = 300 << 20
IDLE_DAYS = 180  # a virtual machine used since then is not proposed: it would be rewritten

# Folders proposed for compression when they exist: installed tools that are read, not
# written. Program Files is left to the user (right-click any folder → Compress).
CANDIDATES = (
    r"%LOCALAPPDATA%\Programs\*",
    r"%LOCALAPPDATA%\Android\Sdk",
    r"%LOCALAPPDATA%\Arduino15\packages",
    r"%LOCALAPPDATA%\nvm\v*",
    r"%LOCALAPPDATA%\JetBrains\Toolbox\apps\*",
    r"%USERPROFILE%\.vscode\extensions",
    r"%USERPROFILE%\.gradle\caches",
    r"%USERPROFILE%\.m2\repository",
    r"%USERPROFILE%\scoop\apps",
)


def allocated(path: str) -> int:
    """Bytes a file really takes, compression included (logical size off Windows)."""
    if sys.platform != "win32":
        return os.lstat(path).st_size
    import ctypes

    kernel32 = ctypes.windll.kernel32
    kernel32.GetCompressedFileSizeW.restype = ctypes.c_ulong
    high = ctypes.c_ulong(0)
    low = kernel32.GetCompressedFileSizeW(path, ctypes.byref(high))
    if low == 0xFFFFFFFF and ctypes.GetLastError():
        return os.lstat(path).st_size
    return (high.value << 32) + low


def _files(root: str) -> Iterable[tuple[str, int]]:
    """(path, size) of every regular file below `root`; links and junctions not followed."""
    stack = [root]
    while stack:
        try:
            with os.scandir(stack.pop()) as entries:
                for entry in entries:
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    attrs = getattr(st, "st_file_attributes", 0)
                    if attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT or stat.S_ISLNK(st.st_mode):
                        continue
                    if stat.S_ISDIR(st.st_mode):
                        stack.append(entry.path)
                    elif stat.S_ISREG(st.st_mode):
                        yield entry.path, st.st_size
        except OSError:
            continue


def on_disk(root: str) -> tuple[int, int, int]:
    """(logical bytes, bytes really used, files) of a folder."""
    logical = used = count = 0
    for path, size in _files(root):
        try:
            used += allocated(path)
        except OSError:
            continue
        logical += size
        count += 1
    return logical, used, count


def _ratio(path: str, size: int, at: int) -> float:
    """Compressed size of the data around `at`, as a fraction of its size.

    ponytail: zlib's fastest level on 4 KB blocks stands in for XPRESS 8K. Measured against
    the real one on virtual machines, SDKs and programs: within one point. XPRESS 4K saves
    about 3 points less, 16K 2 more, LZX more still.
    """
    try:
        with open(path, "rb") as f:
            f.seek(max(0, min(at, size - SAMPLE)))
            data = f.read(SAMPLE)
    except OSError:
        return 1.0
    blocks = [data[i : i + 4096] for i in range(0, len(data), 4096)]
    return sum(min(len(b), len(zlib.compress(b, 1))) for b in blocks) / len(data) if data else 1.0


def estimate(root: str) -> float:
    """Expected size after compression as a fraction of today's (0.4 = saves 60 %), from
    points spread evenly over all the bytes: the start of a virtual disk is nearly empty."""
    files = list(_files(root))
    total = sum(size for _path, size in files)
    step = max(SAMPLE, total // SAMPLES)
    at = min(step, total) // 2  # the next point, counted from the start of the current file
    after = looked = 0.0
    for path, size in files:
        points = range(at, size, step)
        at += len(points) * step - size
        looked += len(points)
        packed = size < MIN_FILE or os.path.splitext(path)[1].lower() in PACKED
        after += len(points) if packed else sum(_ratio(path, size, p) for p in points)
    return after / looked if looked else 1.0


def candidates(result, exclude: Iterable[str] = ()) -> list[tuple[str, int]]:
    """(folder, size) of catalogue folders and idle virtual machines inside the scan worth
    compressing, biggest first."""
    import glob

    from windiskcleaner.advisor import measure, vm_folders

    root, keys = key(result.root.path), [key(p) for p in exclude]

    def excluded(k: str) -> bool:
        return any(k == e or under(k, e) or under(e, k) for e in keys)

    idle = time.time() - IDLE_DAYS * 86400
    found = [(vm.path, vm.size) for vm in vm_folders(result)
             if vm.mtime < idle and vm.size >= CANDIDATE_MIN and not excluded(key(vm.path))]
    for pattern in CANDIDATES:
        expanded = os.path.expandvars(pattern)
        if "%" in expanded:
            continue
        for path in glob.glob(expanded):
            k = key(path)
            if not os.path.isdir(path) or not under(k, root) or excluded(k):
                continue
            size = measure(path, result)
            if size >= CANDIDATE_MIN:
                found.append((path, size))
    return sorted(found, key=lambda pair: -pair[1])
