"""Defects found by re-reading the whole program: never-touch list, half-done removals, full
disks, damaged files, work done on the window's own thread."""

import io
import os
import stat
import sys

import pytest
from PySide6.QtCore import QThread
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox

from windiskcleaner import __main__, actions, advisor, journal, rules, settings, system, updates
from windiskcleaner.rules import Action, Safety
from windiskcleaner.scanner import scan
from windiskcleaner.system import Volume
from windiskcleaner.ui import tabs
from windiskcleaner.ui.main_window import MainWindow
from windiskcleaner.ui.review_dialog import ReviewDialog

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows")


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def settle(app, window):
    while window.workers:
        for worker in list(window.workers):
            worker.wait(5000)
        app.processEvents()


def junction(target, link):
    import _winapi

    try:
        _winapi.CreateJunction(str(target), str(link))
    except OSError:
        pytest.skip("cannot create junctions here")


# ---- never-touch list ----------------------------------------------------------------
@windows_only
def test_folders_that_hold_everything_are_protected_but_not_their_contents(monkeypatch):
    for name, value in (
        ("WINDIR", r"C:\Windows"), ("SystemDrive", "C:"), ("USERPROFILE", r"C:\Users\me"),
        ("LOCALAPPDATA", r"C:\Users\me\AppData\Local"), ("PROGRAMDATA", r"C:\ProgramData"),
        ("APPDATA", r"C:\Users\me\AppData\Roaming"), ("TEMP", r"C:\Users\me\AppData\Local\Temp"),
    ):
        monkeypatch.setenv(name, value)
    whole = [
        r"C:\Users", r"C:\Users\me\AppData", r"C:\Users\me\AppData\Local",
        r"C:\Users\me\AppData\LocalLow", r"C:\Users\me\AppData\Roaming",
        r"C:\Users\me\AppData\Local\Temp", r"C:\Users\me\AppData\Local\Microsoft",
        r"C:\ProgramData", r"C:\ProgramData\Microsoft", r"C:\ProgramData\Package Cache",
        r"C:\Recovery", r"C:\hiberfil.sys", r"C:\pagefile.sys", r"C:\swapfile.sys",
        r"D:\$RECYCLE.BIN", r"D:\$Recycle.Bin\S-1-5-21\$R1.iso", r"D:\System Volume Information\x",
    ]
    assert [p for p in whole if not actions.is_protected(p)] == []
    inside = [
        r"C:\Users\me\AppData\Local\App", r"C:\Users\me\AppData\Local\Temp\a.tmp",
        r"C:\ProgramData\App\cache", r"D:\hiberfil.sys", r"D:\Recovery",
    ]
    assert [p for p in inside if actions.is_protected(p)] == []


def test_the_menu_cannot_trash_what_is_protected(app, make, monkeypatch, tmp_path):
    monkeypatch.setenv("WINDIR", str(tmp_path / "Windows"))
    menu = QMenu()
    tabs.trash_action(menu, make("Windows/System32/x.dll", 1), lambda: None)
    tabs.trash_action(menu, make("mine/x.bin", 1), lambda: None)
    assert [a.isEnabled() for a in menu.actions()] == [False, True]


# ---- removals that used to stop half-way ----------------------------------------------
@windows_only
def test_read_only_files_are_removed_and_moved(tmp_path, make):
    paths = [make("cache/lone.bin", 5), make("cache/dir/deep/inner.bin", 7), make("VM/disk.bin", 9)]
    for path in paths:
        os.chmod(path, stat.S_IREAD)
    root = str(tmp_path / "cache")
    outcome = actions.delete(actions.preview([root]), [root], permanent=True)
    assert (outcome.deleted, outcome.freed, outcome.skipped) == (2, 12, [])
    dest = tmp_path / "other-drive"
    dest.mkdir()
    outcome = actions.move([str(tmp_path / "VM")], str(dest))
    assert (outcome.moved, outcome.skipped) == (9, []) and not (tmp_path / "VM").exists()


@windows_only
def test_a_junction_is_removed_without_touching_its_target(tmp_path, make):
    precious = make("elsewhere/precious.txt", 500)
    make("cache/a.bin", 1)
    link = tmp_path / "cache" / "link"
    junction(tmp_path / "elsewhere", link)
    outcome = actions.delete([str(link)], [str(tmp_path / "cache")], permanent=True)
    assert (outcome.deleted, outcome.freed, outcome.skipped) == (1, 0, [])
    assert not os.path.lexists(link) and os.path.exists(precious)
    junction(tmp_path / "elsewhere", link)
    assert advisor.measure(str(link)) == 0  # what it points at is counted where it lives
    assert actions.compress(str(link)).skipped[0][1] == "not a folder"


def test_a_log_that_cannot_be_written_does_not_stop_the_cleanup(tmp_path, make, monkeypatch):
    def full(*_args):
        raise OSError(28, "No space left on device")

    root = str(tmp_path / "cache")
    make("cache/a.bin", 1)
    make("cache/b.bin", 1)
    monkeypatch.setattr(journal, "add", full)
    outcome = actions.delete(actions.preview([root]), [root], permanent=True)
    assert outcome.deleted == 2 and not os.listdir(root)


def test_paths_inside_one_another_are_counted_once(tmp_path, make):
    make("app/cache/a.bin", 100)
    make("app/cache/old/b.bin", 40)
    base = str(tmp_path / "app" / "cache")
    rule = rules.Rule("t", "dev", (base, os.path.join(base, "old"), base), Safety.SAFE,
                      Action.DELETE, "t", "t")
    [rec] = advisor.build(scan(str(tmp_path)), rules=[rule])
    assert (rec.paths, rec.size) == ([base], 140)


# ---- damaged files, odd consoles, updates ---------------------------------------------
def test_settings_that_are_not_an_object_are_ignored():
    os.makedirs(settings.data_dir(), exist_ok=True)
    with open(settings._file(), "w", encoding="utf-8") as f:
        f.write("[1, 2]")
    assert settings.load() == settings.DEFAULTS


def test_csv_report_on_a_console_that_is_not_utf8(tmp_path, make, monkeypatch):
    make("a/x.bin", 1)
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252"))
    assert __main__.main(["--report", "csv", "--root", str(tmp_path)]) == 0
    sys.stdout.flush()
    assert raw.getvalue().startswith("\ufeffkind,path".encode())


def test_report_without_a_console_asks_for_a_file(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "stdout", None)  # the packaged exe, started without redirection
    with pytest.raises(SystemExit) as stop:
        __main__.main(["--report", "json", "--root", str(tmp_path)])
    assert stop.value.code == 2


def test_the_updated_exe_unpacks_its_own_files(make, monkeypatch):
    """Without the variable PyInstaller takes the new exe for a child of the old one."""
    started = []
    monkeypatch.setattr(updates.subprocess, "Popen", lambda argv, **kw: started.append(kw["env"]))
    updates.swap(make("app/new.exe", 1), "9.0.0", make("app/WinDiskCleaner.exe", 1))
    assert started[0]["PYINSTALLER_RESET_ENVIRONMENT"] == "1" and "PATH" in started[0]


# ---- the window keeps answering --------------------------------------------------------
def test_guided_check_measures_off_the_window_thread(app, tmp_path, make, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    make(".android/avd/Pixel.avd/userdata.img", 900)
    result = scan(str(tmp_path), watch_paths=rules.watch_paths())
    window = MainWindow()
    window.on_scan_done((result, [], advisor.build(result)))
    where, shown, real = [], [], advisor.review_items

    def items(*args):
        where.append(QThread.currentThread() is app.thread())
        return real(*args)

    class FakeDialog(ReviewDialog):
        def exec(self):
            shown.append([os.path.basename(i.path) for i in self.items])
            return 0

    monkeypatch.setattr(advisor, "review_items", items)
    monkeypatch.setattr(tabs, "ReviewDialog", FakeDialog)
    tree = window.advice.tree
    groups = [tree.topLevelItem(g) for g in range(tree.topLevelItemCount())]
    rows = [g.child(i) for g in groups for i in range(g.childCount())]
    tree.setCurrentItem(next(r for r in rows if r.data(0, tabs.ROLE).id == "android_avd"))
    window.advice.review()
    settle(app, window)
    assert shown == [["Pixel.avd"]] and where == [False]
    window.close()


def test_trashing_a_file_from_the_tables_runs_in_the_background(app, make, tmp_path, monkeypatch):
    a, b = make("d/a.bin", 1 << 20), make("d/b.bin", 1 << 20)
    window = MainWindow()
    window.big.load(scan(str(tmp_path)).big_files)
    where = []

    def trash(path):
        where.append(QThread.currentThread() is app.thread())
        os.rename(path, path + "~")

    monkeypatch.setattr(tabs, "confirm", lambda *a, **k: True)
    monkeypatch.setattr(actions, "_qt_trash", trash)
    monkeypatch.setattr(window, "show_report", lambda *a, **k: None)
    window.big.trash(a, "1 MB")
    settle(app, window)
    assert where == [False] and [f.path for f in window.big.files] == [b]
    assert window.big.rowCount() == 1
    window.close()


def test_a_bin_that_was_not_emptied_is_reported(app, monkeypatch):
    window = MainWindow()
    told = []
    monkeypatch.setattr("windiskcleaner.ui.main_window.confirm", lambda *a, **k: True)
    monkeypatch.setattr(actions, "empty_recycle_bin", lambda: False)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: told.append(a[2]))
    window.empty_bin()
    settle(app, window)
    assert len(told) == 1
    window.close()


def test_a_report_that_cannot_be_saved_is_reported(app, tmp_path, make, monkeypatch):
    make("a/x.bin", 1)
    window = MainWindow()
    window.on_scan_done((scan(str(tmp_path)), [], []))
    told = []
    missing = str(tmp_path / "no" / "such" / "folder.json")
    monkeypatch.setattr("windiskcleaner.ui.main_window.QFileDialog.getSaveFileName",
                        lambda *a: (missing, ""))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: told.append(a[2]))
    window.export("json")
    assert len(told) == 1
    window.close()


def test_a_drive_plugged_in_later_appears_in_the_list(app, monkeypatch):
    drives = [Volume("C:\\", 10, 5, True)]
    monkeypatch.setattr(system, "volumes", lambda: list(drives))
    window = MainWindow()
    drives += [Volume("X:\\", 10, 5, True)]
    window.drive.showPopup()
    window.drive.hidePopup()
    assert [window.drive.itemData(i) for i in range(window.drive.count())] == ["C:\\", "X:\\"]
    assert window.drive.currentData() == "C:\\" and len(window.volumes) == 2
    window.close()
