"""Advice for a drive that holds the user's files and not the running Windows."""

import os
import time

import pytest
from PySide6.QtWidgets import QApplication

from windiskcleaner import advisor, offline, rules
from windiskcleaner.duplicates import DupGroup, copies_in
from windiskcleaner.rules import Action
from windiskcleaner.scanner import key, scan, under
from windiskcleaner.ui import tabs
from windiskcleaner.ui.main_window import MainWindow

MB = 1 << 20
OLD = time.time() - 3 * 365 * advisor.DAY
YEAR = time.time() - 400 * advisor.DAY


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def drive(tmp_path, monkeypatch):
    """tmp_path/disk plays the part of D:\\, a drive without Windows."""
    root = tmp_path / "disk"
    root.mkdir()
    k, real = key(str(root)), offline.drive_root
    monkeypatch.setattr(offline, "drive_root", lambda p: (
        str(root) if key(p) == k or under(key(p), k) else real(p)))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "c" / "me"))
    monkeypatch.setattr(advisor, "ARCHIVE_MIN", 2 * MB)
    return str(root)


def advice(root, **options):
    result = scan(root, watch_paths=rules.watch_paths(root), **options)
    return {r.id: r for r in advisor.build(result)}, result


def settle(app, window):
    while window.workers:
        for worker in list(window.workers):
            worker.wait(5000)
        app.processEvents()


# ---- whose files they are ------------------------------------------------------------
def own_files(make, base):
    """The user's files anywhere on a drive, and look-alikes that belong to programs."""
    (make(f"{base}/Work/Photos.zip", MB), make(f"{base}/Work/Photos/1.jpg", 1))
    make(f"{base}/Software/setup.exe", 2 * MB, mtime=YEAR)
    make(f"{base}/Software/linux.iso", 2 * MB, mtime=YEAR)
    make(f"{base}/Backup/2019.rar", 2 * MB, mtime=OLD)
    make(f"{base}/Books/atlas.pdf", 2 * MB, mtime=OLD)
    # not proposed:
    make(f"{base}/Software/new.iso", 2 * MB)
    make(f"{base}/Portable/app.exe", 2 * MB, mtime=OLD)  # a program: its library is beside it
    make(f"{base}/Portable/lib.dll", 1)
    make(f"{base}/Play/level.pak", 2 * MB, mtime=OLD)
    make(f"{base}/Films/clip.mkv", 2 * MB, mtime=OLD)  # often the only backup of it
    for folder in ("SteamLibrary/steamapps/common/G", "Program Files/App", "$Recycle.Bin/S-1-5",
                   "Other/steamapps/common/G", "Epic Games/G"):
        make(f"{base}/{folder}/pack.zip", 2 * MB, mtime=OLD)


def test_own_files_on_a_data_drive_get_advice(drive, make):
    own_files(make, "disk")
    recs, _result = advice(drive)
    found = {i: sorted(os.path.relpath(p, drive) for p in recs[i].paths) for i in (
        "archive_twins", "old_installers", "archive_old")}
    assert found == {
        "archive_twins": [r"Work\Photos.zip"],
        "old_installers": [r"Software\linux.iso", r"Software\setup.exe"],
        "archive_old": [r"Backup\2019.rar", r"Books\atlas.pdf"],
    }
    assert "archive_videos" not in recs and "archive_vms" not in recs
    assert {recs[i].category for i in found} == {"files"}  # shown in the Advice tab


def test_outside_the_profile_nothing_changes_on_the_system_drive(tmp_path, make, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "me"))
    monkeypatch.setattr(advisor, "ARCHIVE_MIN", 2 * MB)
    own_files(make, "root")
    recs, _result = advice(str(tmp_path))
    assert not {"archive_twins", "old_installers", "archive_old"} & set(recs)


# ---- virtual machines ----------------------------------------------------------------
def machine(make, folder, name="vm", mtime=None):
    for part, size in (("vmx", 10), ("vmdk", 10), ("nvram", 5), ("vmsd", 1)):
        make(f"{folder}/{name}.{part}", size)
    make(f"{folder}/vmware-vmx.dmp", 100)
    make(f"{folder}/caches/x", 1)
    for i in (1, 2):
        make(f"{folder}/{name}-s00{i}.vmdk", 2 * MB, mtime=mtime)
    return 4 * MB + 127


def test_a_virtual_machine_is_proposed_whole_or_not_at_all(drive, make):
    size = machine(make, "disk/VM/Ubuntu", mtime=OLD)
    make("disk/VBox/Win/Win.vbox", 10)
    make("disk/VBox/Win/Win.vdi", 2 * MB)
    make("disk/VBox/Win/Snapshots/{1}.vdi", 2 * MB)
    lone = make("disk/Images/lone.vdi", 2 * MB)
    machine(make, "disk/VM/Two", "a")
    machine(make, "disk/VM/Two", "b")  # which file is whose cannot be told
    machine(make, "disk/Downloads", "kali")
    make("disk/Downloads/thesis.docx", 5)  # the folder is not only the machine
    make("disk/Images/part-s003.vmdk", 2 * MB, mtime=OLD)  # useless alone, and so is the rest
    make("disk/Images/state.vmem", 2 * MB, mtime=OLD)
    recs, result = advice(drive)
    vms = recs["archive_vms"]
    assert sorted(vms.paths) == sorted([
        os.path.join(drive, "VM", "Ubuntu"), os.path.join(drive, "VBox", "Win"), lone])
    assert vms.size == size + 4 * MB + 10 + 2 * MB
    assert "archive_old" not in recs
    dates = {i.path: i.mtime for i in advisor.review_items(vms, result)}
    assert dates[lone] == pytest.approx(time.time(), abs=60)


def test_machines_deeper_than_the_scan_tree_are_measured(drive, make):
    size = machine(make, "disk/a/b/Ubuntu", mtime=OLD)
    for name in ("vmx", "vmdk", "nvram", "vmsd"):
        os.utime(os.path.join(drive, "a", "b", "Ubuntu", f"vm.{name}"), (OLD, OLD))
    for rel in ("vmware-vmx.dmp", os.path.join("caches", "x")):
        os.utime(os.path.join(drive, "a", "b", "Ubuntu", rel), (OLD, OLD))
    recs, result = advice(drive, max_depth=1)
    [vm] = advisor.review_items(recs["archive_vms"], result)
    assert vm.size == size and vm.mtime == pytest.approx(OLD)  # last use, not the folder's date


def test_a_machine_in_the_profile_is_whole_too(tmp_path, make, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setattr(advisor, "ARCHIVE_MIN", 2 * MB)
    machine(make, "Documents/Virtual Machines/Ubuntu", mtime=OLD)
    recs, _result = advice(str(tmp_path))
    assert recs["archive_vms"].paths == [
        str(tmp_path / "Documents" / "Virtual Machines" / "Ubuntu")]
    assert recs["archive_vms"].category == "archive" and "archive_old" not in recs


# ---- Recycle Bin and copies ----------------------------------------------------------
def test_recycle_bin_of_the_scanned_drive(drive, make):
    make("disk/$Recycle.Bin/S-1-5/desktop.ini", 129)
    assert "recycle_bin" not in advice(drive)[0]  # empty
    make("disk/$Recycle.Bin/S-1-5/$R1.iso", 5000)
    rec = advice(drive)[0]["recycle_bin"]
    assert (rec.size, rec.category, rec.action) == (5129, "files", Action.GUIDE)
    rule = rules.recycle_bin("D:\\")
    [empty] = rule.commands
    assert empty.build()[-1] == "Clear-RecycleBin -DriveLetter D -Force" and empty.changes
    assert rule.paths == ("D:\\$Recycle.Bin",) and all(rule.title) and all(empty.label)
    here = os.environ.get("SystemDrive", "C:") + "\\"
    assert rules.recycle_bin(here).category == "system"  # beside the other Windows items


def test_copies_on_one_drive_are_pointed_out(drive, make, monkeypatch):
    monkeypatch.setattr(advisor, "COPIES_MIN", 2 * MB)
    for folder in ("A", "B", "C/D"):
        make(f"disk/{folder}/photo.psd", 2 * MB)
    make("disk/E/photo.psd", 2 * MB + 1)  # another picture
    machine(make, "disk/VM/One")
    machine(make, "disk/VM/Two")  # parts of machines are not loose copies
    rec = advice(drive)[0]["same_drive_copies"]
    assert (rec.size, rec.paths, rec.action, rec.tool) == (4 * MB, [], Action.GUIDE, "tab:dups")


def test_picking_a_folder_always_leaves_one_copy():
    groups = [DupGroup(5, [r"D:\a\1", r"D:\b\1"]), DupGroup(5, [r"D:\b\2", r"D:\b\x\2"]),
              DupGroup(5, [r"D:\a\3", r"D:\bb\3"])]
    assert copies_in(groups, r"D:\b") == {r"D:\b\1", r"D:\b\x\2"}


# ---- the window ----------------------------------------------------------------------
def test_ticking_every_copy_in_a_folder(app, monkeypatch):
    window = MainWindow()
    groups = [DupGroup(5, [rf"D:\a\{i}", rf"D:\b\{i}"]) for i in range(300)]
    window.dups.load(groups)
    assert window.dups.tree.topLevelItemCount() == 300
    window.dups.tree.topLevelItem(0).child(0).setCheckState(0, tabs.CHECKED)  # the other copy
    window.dups.pick(r"D:\b")
    ticked = [child.text(0) for child in window.dups.ticked()]
    assert sorted(ticked) == sorted(rf"D:\b\{i}" for i in range(300))
    window.close()


def test_the_copies_advice_opens_the_duplicates_tab(app, drive, make, monkeypatch):
    monkeypatch.setattr(advisor, "COPIES_MIN", 2 * MB)
    make("disk/A/photo.psd", 2 * MB)
    make("disk/B/photo.psd", 2 * MB)
    recs, result = advice(drive)
    window = MainWindow()
    window.on_scan_done((result, [], list(recs.values())))
    tree = window.advice.tree
    [group] = [g for g in map(tree.topLevelItem, range(tree.topLevelItemCount()))
               if g.child(0).data(0, tabs.ROLE).category == "files"]
    assert group.text(1) == ""  # an estimate already counted elsewhere is not added up
    tree.setCurrentItem(group.child(0))
    assert window.advice.paths.isHidden()  # no empty box when there is no path to show
    window.advice.open_tool()
    assert window.tabs.currentWidget() is window.dups
    window.close()


def test_duplicates_skip_machines_and_programs(app, drive, make, monkeypatch):
    machine(make, "disk/VM/One")
    recs, result = advice(drive)
    window = MainWindow()
    window.on_scan_done((result, [], list(recs.values())))
    seen = []
    monkeypatch.setattr(
        tabs, "find_duplicates", lambda _files, exclude, **_k: seen.extend(exclude) or [])
    window.dups.search()
    settle(app, window)
    assert os.path.join(drive, "VM", "One") in seen
    assert os.path.join(drive, "$Recycle.Bin") in seen
    window.close()


def test_own_files_can_be_moved_to_another_drive(app, drive, make, monkeypatch):
    make("disk/Backup/2019.rar", 2 * MB, mtime=OLD)
    recs, result = advice(drive)
    window = MainWindow()
    window.on_scan_done((result, [], [recs["archive_old"]]))
    seen = []

    class FakeDialog:
        def __init__(self, _win, _rec, allow_move, *_rest):
            seen.append(allow_move)

        def exec(self):
            return 0

    monkeypatch.setattr(tabs, "ReviewDialog", FakeDialog)
    window.advice.tree.setCurrentItem(window.advice.tree.topLevelItem(0).child(0))
    assert not window.advice.paths.isHidden()
    window.advice.review()
    settle(app, window)
    assert seen == [True]
    window.close()
