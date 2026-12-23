import os
import subprocess
import sys
import time

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from windiskcleaner import actions, compress, journal, settings
from windiskcleaner.scanner import scan
from windiskcleaner.ui import more_tabs
from windiskcleaner.ui.main_window import MainWindow

MB = 1 << 20


def test_estimate_tells_compressible_from_packed(tmp_path, make):
    make("tool/zeros.dll", content=b"\0" * MB)
    make("noise/random.bin", content=os.urandom(MB))
    make("noise/movie.mp4", content=b"\0" * MB)  # counted as already compressed
    assert compress.estimate(str(tmp_path / "tool")) < 0.05
    assert compress.estimate(str(tmp_path / "noise")) > 0.95
    assert compress.estimate(str(tmp_path / "empty")) == 1.0


def test_estimate_looks_all_along_big_files(tmp_path, make):
    """The start of a virtual disk is nearly empty, whatever the rest holds."""
    head = 1 << 16
    make("full/disk.vmdk", content=b"\0" * head + os.urandom(4 * MB))
    make("empty/disk.vmdk", content=os.urandom(head) + b"\0" * 4 * MB)
    assert compress.estimate(str(tmp_path / "full")) > 0.9
    assert compress.estimate(str(tmp_path / "empty")) < 0.1


def test_estimate_reads_a_bounded_amount(tmp_path, make, monkeypatch):
    monkeypatch.setattr(compress, "SAMPLES", 4)
    for i in range(40):
        make(f"app/{i:02}.bin", content=(b"\0" if i % 2 else os.urandom(1)) * 70_000)
    make("app/packed.zip", 40 * 70_000)
    seen = []
    monkeypatch.setattr(compress, "_ratio", lambda path, _size, _at: seen.append(path) or 0.5)
    assert compress.estimate(str(tmp_path / "app")) == pytest.approx(0.75)  # half is packed
    assert len(seen) <= 4


def test_on_disk_counts_logical_size_and_files(tmp_path, make):
    make("app/a.bin", 1000)
    make("app/sub/b.bin", 2000)
    logical, used, files = compress.on_disk(str(tmp_path / "app"))
    assert (logical, files) == (3000, 2) and used > 0


def test_candidates_are_big_catalogue_folders_inside_the_scan(tmp_path, make, monkeypatch):
    monkeypatch.setattr(compress, "CANDIDATE_MIN", 1000)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "me"))
    make("Local/Programs/Editor/editor.exe", 5000)
    make("Local/Programs/Tiny/tiny.exe", 10)
    make("Local/Android/Sdk/platforms/android.jar", 3000)
    sdk = str(tmp_path / "Local" / "Android" / "Sdk")
    result = scan(str(tmp_path))
    found = compress.candidates(result)
    assert [p for p, _ in found] == [str(tmp_path / "Local" / "Programs" / "Editor"), sdk]
    assert sdk not in [p for p, _ in compress.candidates(result, exclude=[sdk])]


def test_idle_virtual_machines_are_candidates(tmp_path, make, monkeypatch):
    monkeypatch.setattr(compress, "CANDIDATE_MIN", MB)
    idle = time.time() - 200 * 86400
    for name, mtime in (("Old", idle), ("InUse", None)):
        make(f"VM/{name}/vm.vmx", 10, mtime=idle)
        make(f"VM/{name}/vm.vmdk", 2 * MB, mtime=mtime)
    old = str(tmp_path / "VM" / "Old")
    result = scan(str(tmp_path))
    assert compress.candidates(result) == [(old, 2 * MB + 10)]
    assert compress.candidates(result, exclude=[str(tmp_path / "VM")]) == []


def settle(app, window):
    while window.workers:
        for worker in list(window.workers):
            worker.wait(5000)
        app.processEvents()


def test_several_folders_one_after_the_other(tmp_path, make, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    tab = window.compress_tab
    folders = [str(tmp_path / name) for name in "abc"]
    for folder in folders:
        make(os.path.join(os.path.basename(folder), "x.bin"), 5000)
        tab.add(folder)
    tab.table.selectAll()
    first, second, _third = (tab.table.item(row, 0).text() for row in range(3))
    asked, told, done = [], [], []
    monkeypatch.setattr(more_tabs, "confirm", lambda _p, _t, text, *_: asked.append(text) or True)
    monkeypatch.setattr(QMessageBox, "information", lambda *a: told.append(a[-1]))

    def compact(path, _algorithm, *, source, cancelled):
        done.append(path)
        if path == second:
            window.cancel()  # the user stops here
        return actions.Report(compressed=1000, freed=1000)

    monkeypatch.setattr(actions, "compress", compact)
    tab.compress_selected()
    settle(app, window)
    assert done == [first, second]
    assert all(folder in asked[0] for folder in folders)
    assert "2.0 KB" in told[0] and window.session.compressed == 2000

    def grow(path, _cancelled):
        if path == first:
            raise OSError("in use")
        return 3000

    monkeypatch.setattr(actions, "uncompress", grow)
    tab.table.selectAll()
    tab.uncompress_selected()
    settle(app, window)
    assert "5.9 KB" in told[1] and "in use" in told[1]  # one failure does not stop the others
    tab.estimate_selected()
    settle(app, window)
    assert all("99" in tab.table.item(row, 3).text() or "100" in tab.table.item(row, 3).text()
               for row in range(3))
    window.close()


def test_compress_refuses_windows_roots_and_exclusions(tmp_path, make, monkeypatch):
    calls = []
    monkeypatch.setattr(actions, "_compact", lambda folder, sw, cancelled=None: calls.append(sw))
    monkeypatch.setenv("WINDIR", str(tmp_path / "Windows"))
    make("Windows/System32/x.dll", 10)
    make("mine/a.bin", 10)
    values = settings.load()
    values["exclude"] = [str(tmp_path / "mine")]
    settings.save(values)
    for folder in (tmp_path / "Windows" / "System32", tmp_path / "mine", tmp_path / "none"):
        report = actions.compress(str(folder))
        assert report.skipped and not report.compressed
    assert calls == []
    with pytest.raises(ValueError):
        actions.compress(str(tmp_path), "ZIP")


def test_compressed_entry_is_restored_by_decompressing(tmp_path, make, monkeypatch):
    calls = []

    def fake(folder, switches, cancelled=None):
        calls.append(switches)
        return subprocess.CompletedProcess([], 0, "", "")

    monkeypatch.setattr(actions, "_compact", fake)
    sizes = iter([(10, 10, 1), (10, 4, 1), (10, 4, 1), (10, 10, 1)])
    monkeypatch.setattr(compress, "on_disk", lambda _path: next(sizes))
    make("app/a.bin", 10)
    actions.compress(str(tmp_path / "app"), "LZX")
    entry = journal.load()[-1]
    assert (entry["mode"], entry["location"]) == (journal.COMPRESSED, "LZX")
    actions.restore(entry)
    assert calls == [["/C", "/EXE:LZX"], ["/U", "/EXE"]]
    assert journal.load()[-1]["state"] == "restored"


@pytest.mark.skipif(sys.platform != "win32", reason="compact.exe")
def test_real_compression_round_trip(tmp_path, make):
    """Our own small folder is compressed for real, then decompressed."""
    make("app/zeros.dll", content=b"\0" * (2 * MB))
    folder = str(tmp_path / "app")
    report = actions.compress(folder, "XPRESS4K")
    if not report.compressed:
        pytest.skip(f"compression not available here: {report.skipped}")
    assert compress.on_disk(folder)[1] < MB
    actions.uncompress(folder)
    assert compress.on_disk(folder)[1] >= 2 * MB
