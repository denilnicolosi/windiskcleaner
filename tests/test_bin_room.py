"""What does not fit in the Recycle Bin: left alone, then asked about separately."""

import contextlib
import os
import sys

import pytest
from PySide6.QtWidgets import QApplication

from windiskcleaner import actions, advisor, journal, rules
from windiskcleaner.actions import bin_room  # the real one: conftest.py replaces it for the tests
from windiskcleaner.scanner import scan
from windiskcleaner.ui.main_window import MainWindow
from windiskcleaner.ui.review_dialog import DELETE, ReviewDialog

MB = 1 << 20


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def trashed(monkeypatch):
    """Paths sent to the Recycle Bin; they are only renamed."""
    paths = []
    monkeypatch.setattr(actions, "_qt_trash", lambda p: paths.append(p) or os.rename(p, p + "~"))
    return paths


def settle(app, window):
    while window.workers:
        for worker in list(window.workers):
            worker.wait(5000)
        app.processEvents()


def test_only_what_fits_goes_to_the_bin(tmp_path, make, monkeypatch, trashed):
    a, b, c = make("d/a", 60), make("d/b", 50), make("d/c", 30)
    monkeypatch.setattr(actions, "bin_room", lambda _path: 100)
    outcome = actions.delete([a, b, c], [str(tmp_path / "d")])
    assert trashed == [a, c] and outcome.too_big == [(b, 50)] and os.path.exists(b)
    assert (outcome.trashed, outcome.deleted, outcome.skipped) == (90, 2, [])
    total = actions.Report()
    total.merge(outcome)
    assert total.too_big == [(b, 50)]


def test_without_a_bin_nothing_is_removed_until_asked(tmp_path, make, monkeypatch, trashed):
    empty = make("d/empty", 0)
    monkeypatch.setattr(actions, "bin_room", lambda _path: 0)  # a USB stick
    outcome = actions.delete([empty], [str(tmp_path / "d")])
    assert outcome.too_big == [(empty, 0)] and not trashed
    assert actions.delete([empty], [str(tmp_path / "d")], permanent=True).deleted == 1


@pytest.mark.skipif(sys.platform != "win32", reason="registry")
def test_room_is_windows_limit_minus_what_the_bin_holds(monkeypatch):
    import winreg

    values = {"MaxCapacity": 100, "NukeOnDelete": 0}  # MB
    monkeypatch.setattr(winreg, "OpenKey", lambda *_a: contextlib.nullcontext())
    monkeypatch.setattr(winreg, "QueryValueEx", lambda _key, name: (values[name], 4))
    monkeypatch.setattr(actions, "recycle_bin_size", lambda root=None: 30 * MB)
    here = os.environ["SystemDrive"] + "\\folder"
    assert bin_room(here) == 70 * MB
    monkeypatch.setattr(actions, "recycle_bin_size", lambda root=None: 130 * MB)
    assert bin_room(here) == 0
    values.update(MaxCapacity=900, NukeOnDelete=1)  # "do not move files to the Recycle Bin"
    assert bin_room(here) == 0
    assert bin_room("\\\\server\\share\\x") == 0

    def missing(*_args):
        raise OSError

    monkeypatch.setattr(winreg, "OpenKey", missing)
    assert bin_room(here) is None  # never used on this drive: Windows decides


@pytest.mark.parametrize("answer", [True, False])
def test_what_does_not_fit_needs_a_second_yes(app, tmp_path, make, monkeypatch, trashed, answer):
    path = make("data/big.bin", 2 * MB)
    result = scan(str(tmp_path))
    window = MainWindow()
    window.on_scan_done((result, [], []))
    asked, shown = [], []
    monkeypatch.setattr(actions, "bin_room", lambda _path: MB)
    monkeypatch.setattr("windiskcleaner.ui.tabs.confirm", lambda *a, **k: True)
    monkeypatch.setattr("windiskcleaner.ui.main_window.confirm",
                        lambda _w, _title, text, *_d: asked.append(text) or answer)
    monkeypatch.setattr(window, "show_report", lambda outcome, batch="": shown.append(outcome))
    window.overview.delete(next(n for n in result.root.children if n.name == "data"))
    settle(app, window)
    assert not trashed and len(asked) == 1 and str(tmp_path / "data") in asked[0]
    [outcome] = shown
    assert os.path.exists(path) is not answer
    assert (outcome.deleted, outcome.permanent) == ((1, 2 * MB) if answer else (0, 0))
    assert [p for p, _why in outcome.skipped] == ([] if answer else [str(tmp_path / "data")])
    assert bool(result.root.children) is not answer  # the chart follows what really happened
    window.close()


def test_both_halves_are_one_cleanup(app, tmp_path, make, monkeypatch, trashed):
    """Undo looks at the last cleanup: the part deleted for good must not hide the rest."""
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    make(".android/avd/Pixel.avd/userdata.img", 900)
    make(".android/avd/Old.avd/userdata.img", 100)
    result = scan(str(tmp_path), watch_paths=rules.watch_paths())
    window = MainWindow()
    window.on_scan_done((result, [], recs := advisor.build(result)))
    monkeypatch.setattr(actions, "bin_room", lambda _path: 500)
    monkeypatch.setattr("windiskcleaner.ui.main_window.confirm", lambda *a, **k: True)
    monkeypatch.setattr(window, "show_report", lambda outcome, batch="": None)
    dialog = ReviewDialog(window, next(r for r in recs if r.id == "android_avd"), False)
    dialog.choose(DELETE)
    dialog.choose(DELETE)
    dialog.run()
    settle(app, window)
    old, pixel = journal.load()
    assert (old["mode"], pixel["mode"]) == (journal.TRASH, journal.PERMANENT)
    assert old["batch"] == pixel["batch"] and [os.path.basename(p) for p in trashed] == ["Old.avd"]
    window.close()
