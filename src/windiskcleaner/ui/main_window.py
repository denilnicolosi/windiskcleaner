"""The window. Thin: all decisions are made in the Qt-free modules."""

from __future__ import annotations

import json
import os
import sys
import time

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from windiskcleaner import (
    __version__,
    actions,
    advisor,
    games,
    history,
    journal,
    report,
    rules,
    settings,
    strings,
    system,
    updates,
)
from windiskcleaner.log import logger
from windiskcleaner.log import setup as setup_log
from windiskcleaner.scanner import DEFAULT_WORKERS, scan
from windiskcleaner.strings import fmt_size, tr
from windiskcleaner.ui.icon import app_icon
from windiskcleaner.ui.more_tabs import CompressTab, GamesTab, GrowthTab, TypesTab
from windiskcleaner.ui.settings_dialog import SettingsDialog
from windiskcleaner.ui.tabs import (
    Duplicates,
    FileTable,
    JournalTab,
    Overview,
    ProgramsTab,
    RecPanel,
    SystemTab,
)
from windiskcleaner.ui.widgets import MAX_ROWS, Worker, confirm, few

_WINDOWS: list[QMainWindow] = []  # keeps windows alive across a language change


def apply_theme(theme: str) -> None:
    scheme = {"light": Qt.ColorScheme.Light, "dark": Qt.ColorScheme.Dark}.get(
        theme, Qt.ColorScheme.Unknown
    )
    QGuiApplication.styleHints().setColorScheme(scheme)


class DriveBox(QComboBox):
    """The list of drives, read again whenever it opens: one may have been plugged in."""

    def __init__(self, refresh):
        super().__init__()
        self.refresh = refresh

    def showPopup(self) -> None:
        self.refresh()
        super().showPopup()


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = settings.load()
        self.admin = system.is_admin()
        suffix = f" ({tr('ui.admin')})" if self.admin else ""
        self.setWindowTitle(f"WinDiskCleaner {__version__}{suffix}")
        self.setWindowIcon(app_icon())
        self.resize(1180, 760)
        self.result = self.programs = self.recs = self.release = None
        self.session = actions.Report()  # everything removed since the program started
        self.skip_summary = False
        self.close_when_idle = False
        self.growth: tuple | None = None  # (previous scan, this scan) for "What changed"
        self.workers: list[Worker] = []
        self.side_workers: list[Worker] = []  # update check/download: do not block scanning

        self.drive = DriveBox(self.load_drives)
        self.load_drives()
        self.scan_button = QPushButton(tr("ui.scan"))
        self.scan_button.clicked.connect(lambda: self.start_scan(self.drive.currentData()))
        self.folder_button = QPushButton(tr("ui.folder"))
        self.folder_button.clicked.connect(self.choose_folder)
        self.cancel_button = QPushButton(tr("ui.cancel"))
        self.cancel_button.clicked.connect(self.cancel)
        self.cancel_button.setEnabled(False)
        self.status = QLabel(tr("ui.ready"))
        self.admin_button = QPushButton("🛡 " + tr("ui.run_admin"))
        self.admin_button.setToolTip(tr("ui.run_admin_tip"))
        self.admin_button.clicked.connect(self.relaunch_admin)
        self.admin_button.setVisible(not self.admin)
        bar = QHBoxLayout()
        for widget in (self.drive, self.scan_button, self.folder_button, self.cancel_button):
            bar.addWidget(widget)
        bar.addWidget(self.status, 1)
        bar.addWidget(self.admin_button)

        self.banner = QFrame()
        self.banner.setFrameShape(QFrame.Shape.StyledPanel)
        self.banner_text = QLabel()
        notes = QPushButton(tr("upd.notes"))
        notes.clicked.connect(self.show_notes)
        self.install_button = QPushButton()
        self.install_button.clicked.connect(self.install_update)
        dismiss = QPushButton("✕")
        dismiss.setFixedWidth(30)
        dismiss.clicked.connect(self.banner.hide)
        banner_row = QHBoxLayout(self.banner)
        banner_row.addWidget(self.banner_text, 1)
        for button in (notes, self.install_button, dismiss):
            banner_row.addWidget(button)
        self.banner.hide()

        self.overview = Overview(self)
        self.advice = RecPanel(self, None)
        self.big = FileTable(self)
        self.old = FileTable(self)
        self.program_tab = ProgramsTab(self)
        self.system_tab = SystemTab(self)
        self.archive = RecPanel(self, {"archive"})
        self.archive_hint = QLabel()
        self.dups = Duplicates(self)
        self.compress_tab = CompressTab(self)
        self.growth_tab = GrowthTab(self)
        self.types_tab = TypesTab(self)
        self.games_tab = GamesTab(self)
        self.journal_tab = JournalTab(self)

        archive = QWidget()
        archive_layout = QVBoxLayout(archive)
        archive_layout.addWidget(self.archive_hint)
        archive_layout.addWidget(self.archive, 1)

        self.tabs = QTabWidget()
        for name, widget in (
            ("overview", self.overview), ("growth", self.growth_tab), ("advice", self.advice),
            ("big", self.big.holder), ("types", self.types_tab),
            ("old", self.old.holder), ("programs", self.program_tab), ("games", self.games_tab),
            ("system", self.system_tab),
            ("archive", archive), ("compress", self.compress_tab), ("dups", self.dups),
            ("log", self.journal_tab),
        ):
            self.tabs.addTab(widget, tr(f"tab.{name}"))

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.addLayout(bar)
        layout.addWidget(self.banner)
        layout.addWidget(self.tabs, 1)
        self.setCentralWidget(central)

        menu = self.menuBar().addMenu(tr("ui.file"))
        menu.addAction(tr("ui.export_json"), lambda: self.export("json"))
        menu.addAction(tr("ui.export_html"), lambda: self.export("html"))
        menu.addAction(tr("ui.export_csv"), lambda: self.export("csv"))
        self.menuBar().addAction(tr("ui.settings"), self.open_settings)

        # bottom bar: what is being done right now, and how far along it is
        self.activity = QLabel()
        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedWidth(320)
        self.progress_bar.hide()
        self.statusBar().addWidget(self.activity, 1)
        self.statusBar().addPermanentWidget(self.progress_bar)

    def load_drives(self) -> None:
        chosen = self.drive.currentData()
        self.volumes = system.volumes()
        self.drive.clear()
        for v in self.volumes:
            self.drive.addItem(f"{v.root}  ({fmt_size(v.free)} / {fmt_size(v.total)})", v.root)
        self.drive.setCurrentIndex(max(0, self.drive.findData(chosen)))

    # ---- background work -------------------------------------------------------------
    def run(self, fn, on_done, on_progress=None) -> bool:
        """Start a job; False if another one is running (one at a time: they share the
        journal and the scan tree). `on_done` may start the next one."""
        if any(w.isRunning() and not (w.over and w.wait(1000)) for w in self.workers):
            self.status.setText(tr("ui.busy"))
            return False
        worker = Worker(fn)
        self.workers.append(worker)
        worker.done.connect(on_done)
        worker.failed.connect(self.failed)
        if on_progress:
            worker.progress.connect(on_progress)
        worker.finished.connect(lambda: self.finished(worker))
        self.scan_button.setEnabled(False)
        self.folder_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.set_progress(0, 0)  # busy until the job reports how far it is
        worker.start()
        return True

    def finished(self, worker: Worker) -> None:
        self.workers.remove(worker)
        busy = bool(self.workers)
        self.scan_button.setEnabled(not busy)
        self.folder_button.setEnabled(not busy)
        self.cancel_button.setEnabled(busy)
        if not busy:
            self.progress_bar.hide()
            self.activity.clear()
            if self.close_when_idle:
                self.close()

    def set_progress(self, done: int, total: int) -> None:
        """Bottom progress bar; total <= 0 shows a busy indicator."""
        if total > 0:
            self.progress_bar.setRange(0, 1000)  # scaled: byte counts overflow the widget
            self.progress_bar.setValue(min(1000, done * 1000 // total))
        else:
            self.progress_bar.setRange(0, 0)
        self.progress_bar.show()

    def item_progress(self, pair, path) -> None:
        """Progress of a removal: pair = (items done, items in all)."""
        done, total = pair
        self.set_progress(done, total)
        self.activity.setText(tr("ui.removing", i=done + 1, n=total, path=str(path)[-90:]))

    def run_aside(self, fn, on_done, on_failed) -> None:
        worker = Worker(fn)
        self.side_workers.append(worker)
        worker.done.connect(on_done)
        worker.failed.connect(on_failed)
        worker.finished.connect(lambda: self.side_workers.remove(worker))
        worker.start()

    def cancel(self) -> None:
        for worker in self.workers:
            worker.requestInterruption()

    def failed(self, err: str) -> None:
        logger.error("operation failed: %s", err) if err else logger.info("cancelled")
        self.status.setText(tr("ui.failed", err=err) if err else tr("ui.cancelled"))

    # ---- scanning --------------------------------------------------------------------
    def choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, tr("ui.folder"))
        if folder:
            self.start_scan(os.path.normpath(folder))

    def start_scan(self, root: str | None) -> None:
        if not root:
            return
        old_days, exclude = self.settings["old_days"], self.settings["exclude"]
        volume = next((v for v in self.volumes if v.root.lower() == root.lower()), None)
        used = volume.total - volume.free if volume else 0  # unknown for a plain folder
        logger.info("scan start: %s", root)

        # Starting the processes costs about a second: worth it for a drive, not a folder.
        workers = DEFAULT_WORKERS if volume else 1

        def job(progress, cancelled):
            result = scan(
                root, watch_paths=rules.watch_paths(root), watch_names=advisor.REGENERABLE,
                cancelled=cancelled, workers=workers,
                progress=lambda files, path, size: progress((files, size), path),
            )
            programs = system.installed_programs()
            recs = advisor.build(result, programs=programs, old_days=old_days, exclude=exclude)
            return result, programs, recs

        def on_progress(pair, path):
            files, size = pair
            self.set_progress(size, used)
            pct = f"{min(99, size * 100 // used)}% — " if used else ""
            self.activity.setText(pct + tr("ui.scanning", n=files, path=path[-80:]))

        self.run(job, self.on_scan_done, on_progress)

    def on_scan_done(self, payload, growth: tuple | None = None) -> None:
        """Show a scan. `growth` is given when the same scan is shown again (new language or
        settings): it must not be recorded twice and compared with itself."""
        self.result, self.programs, self.recs = result, programs, recs = payload
        logger.info("scan done: %s, %d bytes, %d files, %.0f s, %d unreadable, %d advice items",
                    result.root.path, result.root.size, result.root.files, result.seconds,
                    result.denied, len(recs))
        root = result.root
        self.load_drives()
        volume = next((v for v in self.volumes if v.root.lower() == root.path.lower()), None)
        self.overview.load(root, volume)
        self.advice.load(recs)
        self.system_tab.load(result, recs)
        self.archive.load(recs)
        files = sorted(result.big_files, reverse=True)
        cutoff = time.time() - self.settings["old_days"] * advisor.DAY
        self.big.load(files)
        self.old.load([f for f in files if f.mtime < cutoff])
        self.program_tab.load(programs)
        self.compress_tab.load(result)
        self.types_tab.load(result.ext_sizes)
        found = games.installed_games()
        self.games_tab.load(found)
        self.tabs.setTabVisible(self.tabs.indexOf(self.games_tab), bool(found))
        if growth is None:
            try:
                before = history.previous(root.path)
                growth = (before, history.save(result))
            except OSError as err:  # a full or read-only data folder must not spoil the scan
                logger.warning("scan history not saved: %s", err)
        self.growth = growth
        if growth:
            self.growth_tab.load(*growth)
        best = self.archive_destination()
        free = next((v.free for v in self.volumes if v.root == best), 0)
        self.archive_hint.setText(
            tr("arch.target", drive=best, free=fmt_size(free)) if best else tr("arch.no_target")
        )
        self.status.setText(tr(
            "ui.done", size=fmt_size(root.size), files=root.files,
            secs=result.seconds, denied=result.denied,
        ))

    def archive_destination(self) -> str:
        """Fixed drive with the most free space, other than the scanned one ('' if none)."""
        scanned = self.result.root.path[0].lower() if self.result else ""
        others = [v for v in self.volumes if v.fixed and v.root[0].lower() != scanned]
        best = max(others, key=lambda v: v.free, default=None)
        return best.root if best else ""

    # ---- results ---------------------------------------------------------------------
    def remove(self, job, on_done, on_progress=None, batch: str = "") -> bool:
        """`run` for a job that removes files (it returns an actions.Report). What does not fit
        in the Recycle Bin is still in its place: it goes only after a second, separate yes."""

        def first(outcome):
            big, outcome.too_big = outcome.too_big, []
            if not big:
                on_done(outcome)
                return
            paths = [path for path, _size in big]

            def for_good(progress, cancelled):
                outcome.merge(actions.delete(
                    paths, [os.path.dirname(p) for p in paths], permanent=True,
                    source="no room in the bin", batch=batch, cancelled=cancelled,
                    progress=lambda i, n, path: progress((i, n), path),
                ))
                return outcome

            listed = [f"{fmt_size(size)}  {path}" for path, size in big]
            text = tr("bin.too_big", n=len(big), size=fmt_size(sum(size for _path, size in big)),
                      items=few(listed))
            if confirm(self, tr("bin.too_big_title"), text, "\n".join(listed)) \
                    and self.run(for_good, on_done, self.item_progress):
                return
            outcome.skipped += [(path, tr("bin.left")) for path in paths]
            on_done(outcome)

        return self.run(job, first, on_progress)

    def show_report(self, outcome: actions.Report, batch: str = "") -> None:
        self.session.merge(outcome)
        self.journal_tab.reload()
        lines = [tr("rec.result", n=outcome.deleted, size=fmt_size(outcome.freed),
                    skipped=len(outcome.skipped))]
        if outcome.trashed:
            lines.append(tr("rec.result_bin", size=fmt_size(outcome.trashed)))
        box = QMessageBox(
            QMessageBox.Icon.Information, tr("rec.confirm_title"), "\n\n".join(lines),
            QMessageBox.StandardButton.Ok, self,
        )
        if outcome.skipped:
            box.setDetailedText("\n".join(f"{p} — {why}" for p, why in outcome.skipped[:MAX_ROWS]))
        purge = None
        if outcome.trashed and batch:
            purge = box.addButton(tr("bin.purge", size=fmt_size(outcome.trashed)),
                                  QMessageBox.ButtonRole.ActionRole)
        box.exec()
        if purge is not None and box.clickedButton() is purge:
            self.purge(batch, outcome.trashed)

    def purge(self, batch: str, size: int) -> None:
        """Free the space of one cleanup at once, leaving the rest of the bin alone."""
        if not confirm(self, tr("bin.empty"), tr("bin.purge_confirm", size=fmt_size(size))):
            return

        def done(report):
            self.session.trashed = max(0, self.session.trashed - report.permanent)
            self.session.permanent += report.permanent
            self.journal_tab.reload()
            QMessageBox.information(self, tr("bin.empty"),
                                    tr("bin.purged", size=fmt_size(report.permanent)))

        self.run(
            lambda p, c: actions.purge_batch(batch, lambda i, n, path: p((i, n), path), c),
            done, self.item_progress,
        )

    def empty_bin(self, *, closing: bool = False) -> None:
        size = actions.recycle_bin_size()
        if not confirm(self, tr("bin.empty"), tr("bin.empty_confirm", size=fmt_size(size))):
            return

        def done(emptied):
            self.journal_tab.reload()
            if not emptied:
                QMessageBox.warning(self, tr("bin.empty"), tr("bin.not_emptied"))

        if closing:  # the window is going away: nothing would be there to wait for a job
            done(actions.empty_recycle_bin())
        else:
            self.run(lambda _p, _c: actions.empty_recycle_bin(), done)

    def export(self, kind: str) -> None:
        if not self.result:
            QMessageBox.information(self, "WinDiskCleaner", tr("ui.no_scan"))
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "WinDiskCleaner", f"windiskcleaner-report.{kind}")
        if not path:
            return
        data = report.to_dict(self.result, self.recs, self.programs)
        if kind == "csv":
            text = report.to_csv(self.result)
        else:
            text = json.dumps(data, indent=2) if kind == "json" else report.to_html(data)
        try:
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(text)
        except OSError as err:
            QMessageBox.warning(self, "WinDiskCleaner", tr("ui.failed", err=err))

    # ---- settings --------------------------------------------------------------------
    def open_settings(self) -> None:
        before = dict(self.settings)
        if not SettingsDialog(self).exec():
            return
        self.settings = settings.load()
        apply_theme(self.settings["theme"])
        changed = ("language", "exclude", "old_days")
        if any(self.settings[k] != before[k] for k in changed):
            self.reopen()  # rebuilds the advice with the new values

    def add_exclusion(self, path: str) -> None:
        values = settings.load()
        if path not in values["exclude"]:
            values["exclude"].append(path)
            settings.save(values)
            logger.info("exclusion added: %s", path)
        self.settings = values
        self.reopen()  # the advice no longer lists it

    def reopen(self) -> None:
        """Rebuild the window in the new language, keeping the scan and the session totals."""
        chosen = self.settings["language"]
        strings.LANG = chosen if chosen != "auto" else None
        if not self.result:
            self.replace_window(None)
            return
        result, programs = self.result, self.programs
        old_days, exclude = self.settings["old_days"], self.settings["exclude"]
        # Off the UI thread: folders deeper than the scan tree are measured from disk.
        self.run(
            lambda _p, _c: advisor.build(result, programs=programs, old_days=old_days,
                                         exclude=exclude),
            self.replace_window,
        )

    def replace_window(self, recs) -> None:
        fresh = MainWindow()
        fresh.session = self.session
        if recs is not None:
            fresh.on_scan_done((self.result, self.programs, recs), self.growth or (None, {}))
        fresh.tabs.setCurrentIndex(self.tabs.currentIndex())
        _WINDOWS.append(fresh)
        fresh.show()
        self.skip_summary = True
        self.close()

    def relaunch_admin(self) -> None:
        if actions.relaunch_elevated(self.result.root.path if self.result else ""):
            self.close()

    def offer_admin(self, paths: list[str]) -> bool:
        """True if the user restarts as administrator, which removing `paths` needs."""
        if self.admin or not any(actions.needs_admin(path) for path in paths) \
                or not confirm(self, tr("ui.run_admin"), tr("rev.need_admin")):
            return False
        self.relaunch_admin()
        return True

    # ---- updates ---------------------------------------------------------------------
    def check_updates(self, report_to=None) -> None:
        """Look for a newer release. `report_to(text)` gets the outcome of a manual check;
        an automatic check stays silent unless there is something new."""

        def found(release):
            self.release = release
            newer = release is not None and updates.is_newer(release.version)
            if newer:
                self.banner_text.setText(tr("upd.available", version=release.version))
                self.install_button.setText(
                    tr("upd.install") if updates.can_self_update() and release.exe_url
                    else tr("upd.open_page")
                )
                self.banner.show()
            if report_to:
                report_to(
                    tr("upd.available", version=release.version) if newer
                    else tr("upd.none") if release is None else tr("upd.current")
                )

        def failed(err):
            logger.warning("update check failed: %s", err)
            if report_to:
                report_to(tr("upd.failed", err=err))

        self.run_aside(lambda _p, _c: updates.latest(), found, failed)

    def show_notes(self) -> None:
        if self.release:
            QMessageBox.information(
                self, f"WinDiskCleaner {self.release.version}", self.release.notes or "—"
            )

    def install_update(self) -> None:
        release = self.release
        if not release:
            return
        if not (updates.can_self_update() and release.exe_url and release.sha_url):
            QDesktopServices.openUrl(QUrl(release.page))
            return
        if not confirm(self, "WinDiskCleaner", tr("upd.confirm", version=release.version)):
            return
        target = os.path.join(os.path.dirname(sys.executable), "WinDiskCleaner.new.exe")
        self.banner_text.setText(tr("upd.downloading"))
        self.install_button.setEnabled(False)

        def downloaded(path):
            try:
                installed = updates.swap(path, release.version)
            except OSError as err:
                failed(str(err))
                return
            logger.info("updated to %s: %s", release.version, installed)
            self.skip_summary = True
            self.close()

        def failed(err):
            logger.warning("update to %s failed: %s", release.version, err)
            self.install_button.setEnabled(True)
            self.banner_text.setText(tr("upd.failed", err=err))

        self.run_aside(lambda _p, _c: updates.download(release, target), downloaded, failed)

    # ---- closing ---------------------------------------------------------------------
    def closeEvent(self, event) -> None:
        if any(w.isRunning() for w in self.workers):
            # Never destroy a running job: ask it to stop and close when it has.
            self.cancel()
            self.close_when_idle = True
            self.activity.setText(tr("ui.closing"))
            event.ignore()
            return
        for worker in self.side_workers:
            worker.wait(5000)
        if self.session.deleted and not self.skip_summary:
            self.closing_summary()
        event.accept()
        if self in _WINDOWS:  # let it go: it holds a whole scan tree
            _WINDOWS.remove(self)
        self.deleteLater()

    def closing_summary(self) -> None:
        s = self.session
        lines = [tr("close.total", n=s.deleted, size=fmt_size(s.freed))]
        if s.trashed:
            lines.append(tr("close.trashed", size=fmt_size(s.trashed)))
        if s.permanent:
            lines.append(tr("close.permanent", size=fmt_size(s.permanent)))
        if s.moved:
            lines.append(tr("close.moved", size=fmt_size(s.moved)))
        box = QMessageBox(QMessageBox.Icon.Information, "WinDiskCleaner", "\n\n".join(lines),
                          QMessageBox.StandardButton.NoButton, self)
        role = QMessageBox.ButtonRole
        empty = open_bin = None
        if s.trashed:
            bin_size = fmt_size(actions.recycle_bin_size())
            empty = box.addButton(tr("bin.empty_now", size=bin_size), role.ActionRole)
            open_bin = box.addButton(tr("bin.open"), role.ActionRole)
        box.addButton(tr("ui.close"), role.AcceptRole)
        box.exec()
        if empty is not None and box.clickedButton() is empty:
            self.empty_bin(closing=True)
        elif open_bin is not None and box.clickedButton() is open_bin:
            actions.launch("shell:RecycleBinFolder")


def run(root: str | None = None) -> int:
    """The window. `root`: scanned as soon as it opens (after a restart as administrator)."""
    app = QApplication(sys.argv)
    app.setWindowIcon(app_icon())
    moved = settings.migrate_old_home()
    setup_log()
    if moved:
        logger.info("data folder moved from %s (former name)", moved)
    logger.info("start: WinDiskCleaner %s, admin=%s, packaged=%s", __version__, system.is_admin(),
                updates.can_self_update())
    values = settings.load()
    if values["language"] != "auto":
        strings.LANG = values["language"]
    apply_theme(values["theme"])
    try:
        journal.trim()
    except OSError as err:  # a full disk is when this program is needed most
        logger.warning("log of removed items not trimmed: %s", err)
    if updates.can_self_update():
        updates.cleanup()
    window = MainWindow()
    _WINDOWS.append(window)
    window.show()
    if root:
        window.drive.setCurrentIndex(max(0, window.drive.findData(root)))
        window.start_scan(root)
    if values["check_updates"]:
        window.check_updates()
    code = app.exec()
    logger.info("exit")
    return code
