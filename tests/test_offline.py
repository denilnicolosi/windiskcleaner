"""A drive holding a Windows that is not the running one (an old or external system disk)."""

import ctypes
import os

import pytest
from PySide6.QtWidgets import QApplication

from windiskcleaner import __main__, actions, advisor, games, offline, rules, settings, system
from windiskcleaner.duplicates import default_excludes, find_duplicates
from windiskcleaner.rules import Action
from windiskcleaner.scanner import FileInfo, key, scan, under
from windiskcleaner.system import Program
from windiskcleaner.ui import main_window, tabs

MB = 1 << 20
LOCAL = "disk/Users/old/AppData/Local"
LAST = 1_600_000_000  # 13-09-2020: when the other Windows was last started


@pytest.fixture
def disk(tmp_path, make, monkeypatch):
    """tmp_path/disk plays the part of E:\\, with a Windows and one user on it."""
    root = str(tmp_path / "disk")
    real = offline.drive_root
    monkeypatch.setattr(offline, "drive_root", lambda p: (
        root if key(p) == key(root) or under(key(p), key(root)) else real(p)))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "c" / "me"))  # tmp_path is in the real AppData
    monkeypatch.setattr(advisor, "ARCHIVE_MIN", 2 * MB)
    make("disk/Windows/System32/ntoskrnl.exe", 1)
    make("disk/Users/old/NTUSER.DAT", 1)
    make("disk/Users/Default/NTUSER.DAT", 1)
    (tmp_path / "disk/Users/Public").mkdir()
    return root


def advice(root, **options):
    result = scan(root, watch_paths=rules.watch_paths(root))
    return {r.id: r for r in advisor.build(result, **options)}


def test_environments_of_another_windows(disk):
    [env] = offline.environments(disk)
    assert env["LOCALAPPDATA"] == os.path.join(disk, "Users", "old", "AppData", "Local")
    assert env["WINDIR"] == os.path.join(disk, "Windows")
    assert offline.environments(os.environ.get("WINDIR", "C:\\Windows")) == []  # the running one


def test_no_windows_no_environments(disk):
    os.remove(os.path.join(disk, "Windows", "System32", "ntoskrnl.exe"))
    assert offline.environments(disk) == []


def test_other_windows_gets_advice(disk, make):
    make(f"{LOCAL}/Temp/a.tmp", 300)
    make("disk/Windows/Temp/b.tmp", 40)
    make(f"{LOCAL}/Google/Chrome/User Data/Default/Cache/c", 50)
    make(f"{LOCAL}/Chatty/Code Cache/d", 60)
    make(f"{LOCAL}/Chatty/GPUCache/e", 7)
    make("disk/hiberfil.sys", 900)
    make("disk/Windows/SoftwareDistribution/Download/kb.cab", 80)
    video = make("disk/Users/old/Videos/clip.mp4", 2 * MB)
    recs = advice(disk)
    assert recs["user_temp"].size == 300 and recs["user_temp"].permanent
    assert recs["windows_temp"].size == 40
    assert recs["chrome_cache"].size == 50
    assert recs["chrome_cache"].process == ""  # this PC's Chrome does not use those files
    assert recs["app_caches"].size == 67 and recs["app_caches"].process == ""
    assert recs["other_windows_memory"].size == 900
    assert recs["other_windows_updates"].size == 80
    assert recs["archive_videos"].paths == [video]


def test_two_users_share_one_entry_and_windows_counts_once(disk, make):
    make("disk/Users/two/NTUSER.DAT", 1)
    make(f"{LOCAL}/Temp/a.tmp", 300)
    make("disk/Users/two/AppData/Local/Temp/a.tmp", 20)
    make("disk/Windows/Temp/b.tmp", 40)
    recs = advice(disk)
    assert recs["user_temp"].size == 320 and recs["windows_temp"].size == 40


def test_commands_for_the_running_windows_are_not_offered_for_the_other(disk, make):
    make("disk/hiberfil.sys", 900)  # "powercfg /h off" would act on the running Windows
    make("disk/Windows/WinSxS/x.dll", 900)
    make(f"{LOCAL}/Docker/wsl/data.vhdx", 900)
    for rec in advice(disk).values():
        assert not (rec.paths and (rec.commands or rec.tool)), rec.id


def test_offline_rules_are_reviewed_and_only_for_another_windows(tmp_path):
    assert all(r.action is Action.REVIEW and not r.commands and not r.tool
               for r in rules.OFFLINE_RULES)
    ids = {r.id for r in advisor.build(scan(str(tmp_path)))}
    assert not ids & {r.id for r in rules.OFFLINE_RULES}


def test_other_windows_folder_is_protected(disk, make):
    dll = make("disk/Windows/System32/a.dll", 1)
    temp = make("disk/Windows/Temp/a.tmp", 1)
    update = make("disk/Windows/SoftwareDistribution/Download/kb.cab", 1)
    cache = make(f"{LOCAL}/Temp/a.tmp", 1)
    for path in (dll, os.path.join(disk, "Windows"), os.path.join(disk, "Windows", "Temp"),
                 os.path.join(disk, "Users"), os.path.join(disk, "Users", "old")):
        assert actions.is_protected(path), path
    for path in (temp, update, cache):
        assert not actions.is_protected(path), path


def test_other_windows_is_neither_compressed_nor_searched_for_duplicates(disk, make, monkeypatch):
    calls = []
    monkeypatch.setattr(actions, "_compact", lambda *a: calls.append(a))
    report = actions.compress(os.path.join(disk, "Windows", "System32"))
    assert report.skipped and not calls
    body = os.urandom(5000)
    make("disk/Windows/a.dll", content=body)
    make("disk/Program Files/App/a.dll", content=body)
    mine = [make(f"disk/photos/{n}.jpg", content=body) for n in "ab"]
    files = [FileInfo(5000, 0.0, os.path.join(d, n)) for d, _dirs, names in os.walk(disk)
             for n in names if n.endswith((".dll", ".jpg"))]
    [group] = find_duplicates(files, exclude=default_excludes(disk))
    assert group.paths == mine


# ---- getting rid of it ---------------------------------------------------------------
@pytest.fixture
def programs(disk, make, monkeypatch):
    monkeypatch.setattr(advisor, "WHOLE_MIN", 100)
    monkeypatch.setattr(games, "installed_games", lambda: [])
    monkeypatch.setattr(system, "started_programs", lambda: [])
    make("disk/Windows/bootstat.dat", 1, mtime=LAST)
    make("disk/Users/old/NTUSER.DAT", 1, mtime=LAST - 5)
    make("disk/Program Files/Maker/bin/app.exe", 300, mtime=LAST)
    make("disk/Program Files/Tiny/x.exe", 10, mtime=LAST)
    make("disk/Program Files (x86)/Old/app.exe", 200, mtime=LAST)
    make("disk/ProgramData/Vendor/data.db", 400, mtime=LAST)
    for part in ("Program Files/Common Files", "Program Files/Windows NT", "ProgramData/Microsoft",
                 "ProgramData/Package Cache", "Program Files (x86)/Microsoft"):
        make(f"disk/{part}/part.dll", 500, mtime=LAST)
    return [os.path.join(disk, *p) for p in (
        ("Program Files", "Maker"), ("Program Files (x86)", "Old"), ("ProgramData", "Vendor"))]


def test_programs_of_the_other_windows_are_asked_one_by_one(disk, programs):
    rec = advice(disk)["other_windows_programs"]
    assert sorted(rec.paths) == sorted(programs) and rec.size == 900
    assert (rec.category, rec.action) == ("windows", Action.REVIEW)
    assert sorted(i.path for i in advisor.review_items(rec)) == sorted(programs)  # whole folders


@pytest.mark.parametrize("trace", ["installed", "started", "played", "written"])
def test_what_the_running_windows_uses_there_is_not_proposed(disk, programs, make, monkeypatch,
                                                             trace):
    """People go on using programs and games of the old drive from the new Windows."""
    maker, old, vendor = programs
    inside = os.path.join(maker, "bin")
    here = []
    if trace == "installed":
        here = [Program("Maker", "Maker Ltd", 0, "", location=inside)]
    elif trace == "started":
        monkeypatch.setattr(system, "started_programs", lambda: [os.path.join(inside, "app.exe")])
    elif trace == "played":
        monkeypatch.setattr(games, "installed_games", lambda: [games.Game("G", "Steam", inside, 1)])
    else:
        make("disk/Program Files/Maker/save.dat", 1)  # after the other Windows was last started
    recs = advice(disk, programs=here)
    assert sorted(recs["other_windows_programs"].paths) == sorted([old, vendor])
    guide = recs["other_windows_remove"].why
    assert r"Program Files\Maker" in guide and "Vendor" not in guide  # formatting erases it too


def test_docker_used_by_the_running_windows_stays(disk, programs, make):
    make(f"{LOCAL}/Docker/wsl/disk/docker_data.vhdx", 900)  # written now
    assert "other_windows_disks" not in advice(disk)


def test_programs_started_here_are_read_from_windows():
    assert all(isinstance(path, str) for path in system.started_programs())


def test_virtual_disks_of_the_other_windows(disk, make, programs):
    make(f"{LOCAL}/Docker/wsl/disk/docker_data.vhdx", 900, mtime=LAST)
    make(f"{LOCAL}/Packages/Ubuntu_1/LocalState/ext4.vhdx", 800, mtime=LAST)
    rec = advice(disk)["other_windows_disks"]
    assert [os.path.basename(p) for p in rec.paths] == ["wsl", "ext4.vhdx"] and rec.size == 1700


def test_guide_to_remove_the_other_windows(disk, make, programs):
    make("disk/hiberfil.sys", 900)
    make("disk/Models/llm.bin", 3 * MB)
    make("disk/SteamLibrary/steamapps/common/G/g.pak", 2 * MB)
    make("disk/$Recycle.Bin/S-1/$R1", 5000)
    rec = advice(disk)["other_windows_remove"]
    assert (rec.category, rec.action, rec.paths) == ("windows", Action.GUIDE, [])
    assert rec.tool.endswith("diskmgmt.msc") and not rec.commands
    assert rec.size == 1 + 1 + 900 + 910 + 2500  # Windows, memory file, programs, shared parts
    assert "13-09-2020" in rec.why
    for kept in ("Models  3.0 MB", "SteamLibrary  2.0 MB", "Users"):
        assert kept in rec.why, kept
    assert "Program Files  " not in rec.why
    assert "other_windows_remove" not in advice(os.path.join(disk, "Users"))  # not a whole drive


def test_folders_of_the_other_windows_are_protected_not_their_programs(disk, programs):
    for part in ("Program Files", "Program Files (x86)", "ProgramData", "Recovery",
                 r"Program Files\Common Files", r"Program Files\Windows NT",
                 r"Program Files\Windows NT\part.dll", r"ProgramData\Microsoft",
                 r"ProgramData\Package Cache"):
        assert actions.is_protected(os.path.join(disk, part)), part
    for path in (*programs, os.path.join(disk, "ProgramData", "Microsoft", "part.dll")):
        assert not actions.is_protected(path), path
    for part in ("EFI", r"EFI\Microsoft\Boot\bootmgfw.efi", r"Boot\BCD", "bootmgr"):
        assert actions.is_protected("X:\\" + part), part  # what a PC starts from, on any drive


# ---- administrator rights ------------------------------------------------------------
@pytest.mark.skipif(os.name != "nt", reason="Windows permissions")
def test_needs_admin_only_asks(make, monkeypatch):
    mine = make("mine.txt", 1)
    kernel = os.path.join(os.environ["WINDIR"], "System32", "ntoskrnl.exe")
    assert actions.needs_admin(kernel) and not actions.needs_admin(mine)
    assert not actions.needs_admin(mine + ".gone") and os.path.exists(mine)
    monkeypatch.setattr(actions, "needs_admin", lambda _path: True)
    assert "administrator" in actions._why_not_trashed(mine)


@pytest.mark.skipif(os.name != "nt", reason="UAC")
def test_restart_as_administrator_scans_the_same_drive_again(monkeypatch):
    started, opened = [], []
    monkeypatch.setattr(ctypes.windll.shell32, "ShellExecuteW", lambda *a: started.append(a) or 42)
    assert actions.relaunch_elevated("E:\\") and actions.relaunch_elevated()
    assert started[0][1] == "runas" and started[0][3].endswith("--root E:\\")
    assert "--root" not in started[1][3]
    monkeypatch.setattr(main_window, "run", lambda root: opened.append(root) or 0)
    __main__.main(["--root", "E:\\"])
    __main__.main([])
    assert opened == ["E:\\", None]


def test_the_window_starts_the_scan_it_was_asked_for(tmp_path, monkeypatch):
    settings.save(settings.load() | {"check_updates": False})
    app = QApplication.instance() or QApplication([])

    class App:
        def __init__(self, _argv): ...
        def setWindowIcon(self, _icon): ...
        def exec(self):
            return 0

    scanned = []
    monkeypatch.setattr(main_window, "QApplication", App)
    monkeypatch.setattr(main_window, "setup_log", lambda: None)
    monkeypatch.setattr(main_window.MainWindow, "start_scan", lambda _w, root: scanned.append(root))
    main_window.run(str(tmp_path))
    main_window.run(None)
    assert scanned == [str(tmp_path)]
    while main_window._WINDOWS:
        main_window._WINDOWS.pop().close()
    app.processEvents()


def test_guided_check_offers_administrator_rights_first(disk, programs, monkeypatch):
    app = QApplication.instance() or QApplication([])
    result = scan(disk)
    recs = [r for r in advisor.build(result) if r.id == "other_windows_programs"]
    window = main_window.MainWindow()
    window.admin = False
    window.on_scan_done((result, [], recs))
    asked, opened, restarted = [], [], []
    monkeypatch.setattr(actions, "needs_admin", lambda _path: True)
    monkeypatch.setattr(actions, "relaunch_elevated", lambda root: restarted.append(root) or True)

    class FakeDialog:
        def __init__(self, *_args):
            opened.append(True)

        def exec(self):
            return 0

    monkeypatch.setattr(tabs, "ReviewDialog", FakeDialog)

    def review(answer):
        monkeypatch.setattr(main_window, "confirm", lambda *_: asked.append(True) or answer)
        window.advice.tree.setCurrentItem(window.advice.tree.topLevelItem(0).child(0))
        window.advice.review()
        while window.workers:
            window.workers[0].wait(5000)
            app.processEvents()

    review(False)
    assert (len(asked), len(opened), restarted) == (1, 1, [])  # the user goes on anyway
    window.admin = True
    review(False)
    assert (len(asked), len(opened)) == (1, 2)  # already administrator: nothing to ask
    window.admin = False
    review(True)
    assert (len(asked), len(opened), restarted) == (2, 2, [disk])
    window.close()


@pytest.mark.skipif(os.name != "nt", reason="junctions")
def test_links_of_the_other_windows_are_never_followed(disk, make, tmp_path):
    """Its junctions say C:\\Users\\...: read from here, that is the running Windows."""
    import _winapi

    live = make("live/Temp/precious.txt", 5)
    os.makedirs(os.path.join(disk, "Users", "old", "AppData", "Local"))
    link = os.path.join(disk, "Users", "old", "AppData", "Local", "Temp")
    try:
        _winapi.CreateJunction(str(tmp_path / "live" / "Temp"), link)
    except OSError:
        pytest.skip("cannot create junctions here")
    assert "user_temp" not in advice(disk)
    report = actions.delete(actions.preview([link]), [link], permanent=True)
    assert report.deleted == 0 and os.path.exists(live)
