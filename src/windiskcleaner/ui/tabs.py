"""The tabs of the main window. Thin: decisions are made in the Qt-free modules."""

from __future__ import annotations

import os
import subprocess

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from windiskcleaner import actions, advisor, journal, rules, system, vhdx
from windiskcleaner.duplicates import DupGroup, copies_in, default_excludes, find_duplicates
from windiskcleaner.log import logger
from windiskcleaner.rules import RESTORE_POINT, Action, Safety
from windiskcleaner.scanner import scan
from windiskcleaner.strings import fmt_date, fmt_size, fmt_stamp, pick, tr
from windiskcleaner.ui.pie import PieWidget
from windiskcleaner.ui.review_dialog import ReviewDialog
from windiskcleaner.ui.terminal import Terminal, decode
from windiskcleaner.ui.treemap import TreemapWidget
from windiskcleaner.ui.widgets import (
    GREY_FREE,
    GREY_OTHER,
    GREY_UNSCANNED,
    MAX_ROWS,
    NO,
    PALETTE,
    RIGHT,
    ROLE,
    YES,
    SortItem,
    auto_fit,
    confirm,
    make_table,
    matches,
    swatch,
    with_filter,
)

CHECKED, UNCHECKED = Qt.CheckState.Checked, Qt.CheckState.Unchecked
MAX_LOG_ROWS = 2000
MAX_GROUPS = 5000  # groups of duplicates listed
OWN_FILES = {"archive", "files"}  # categories whose items may also be moved to another drive


def one_click(rec) -> bool:
    """Only safe items can be cleaned without the guided check."""
    return rec is not None and rec.action is Action.DELETE and rec.safety is Safety.SAFE


def trash_action(menu: QMenu, path: str, slot) -> None:
    """"Move to the Recycle Bin" in a right-click menu, greyed out for what is never touched."""
    action = menu.addAction(tr("file.trash"), slot)
    if actions.is_protected(path):
        action.setEnabled(False)
        action.setText(tr("file.protected"))


class Overview(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.stack = []
        self.volume = None
        self.up = QPushButton(tr("ui.up"))
        self.up.clicked.connect(self.go_up)
        self.crumb = QLabel()
        self.crumb.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.pie = PieWidget()
        self.pie.clicked.connect(lambda i: self.enter(self.slice_nodes[i]))
        self.pie.context.connect(lambda i, pos: self.menu(self.slice_nodes[i], pos))
        self.treemap = TreemapWidget()
        self.treemap.clicked.connect(lambda i: self.enter(self.box_nodes[i]))
        self.treemap.context.connect(lambda i, pos: self.menu(self.box_nodes[i], pos))
        self.charts = QStackedWidget()
        self.charts.addWidget(self.pie)
        self.charts.addWidget(self.treemap)
        self.view = QPushButton(tr("ui.treemap"))
        self.view.clicked.connect(self.toggle_view)
        self.table = make_table(
            [tr("col.name"), tr("col.size"), tr("col.share"), tr("col.files")], stretch=0
        )
        self.table.cellDoubleClicked.connect(lambda row, _c: self.enter(self.row_nodes[row]))
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.table_menu)
        top = QHBoxLayout()
        top.addWidget(self.up)
        top.addWidget(self.crumb, 1)
        top.addWidget(self.view)
        split = QSplitter()
        split.addWidget(self.charts)
        split.addWidget(self.table)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 1)
        split.setSizes([640, 520])
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(split, 1)
        self.slice_nodes, self.row_nodes, self.box_nodes = [], [], []

    def load(self, root, volume) -> None:
        self.stack, self.volume = [root], volume
        self.refresh()

    def toggle_view(self) -> None:
        treemap = self.charts.currentWidget() is self.pie
        self.charts.setCurrentWidget(self.treemap if treemap else self.pie)
        self.view.setText(tr("ui.pie") if treemap else tr("ui.treemap"))

    def enter(self, node) -> None:
        if node is not None and node.children:
            self.stack.append(node)
            self.refresh()

    def go_up(self) -> None:
        if len(self.stack) > 1:
            self.stack.pop()
            self.refresh()

    def refresh(self) -> None:
        node = self.stack[-1]
        self.crumb.setText(node.path)
        self.up.setEnabled(len(self.stack) > 1)
        rows = [(k.name, k.size, k.files, k, "") for k in node.children if k.size > 0]
        own = node.size - sum(k.size for k in node.children)
        if own > 0:
            rows.append((tr("ui.files_here"), own, None, None, ""))
        rows.sort(key=lambda r: -r[1])
        top, rest = rows[:10], rows[10:]
        shown = [(*r[:4], PALETTE[i]) for i, r in enumerate(top)]
        if rest:
            shown.append((tr("ui.other"), sum(r[1] for r in rest), None, None, GREY_OTHER))
        if len(self.stack) == 1 and self.volume:
            unscanned = self.volume.total - self.volume.free - node.size
            if unscanned > 0:
                shown.append((tr("ui.unscanned"), unscanned, None, None, GREY_UNSCANNED))
            shown.append((tr("ui.free"), self.volume.free, None, None, GREY_FREE))
        self.pie.set_slices([(r[0], r[1], r[4]) for r in shown])
        self.slice_nodes = [r[3] for r in shown]
        # The treemap shows every child (and its children), not just the top ten.
        boxes = [r for r in rows if r[1] > 0]
        self.treemap.set_items([
            (name, size, PALETTE[i % len(PALETTE)] if child else GREY_OTHER,
             [g.size for g in child.children if g.size > 0] if child else [])
            for i, (name, size, _files, child, _c) in enumerate(boxes)
        ])
        self.box_nodes = [r[3] for r in boxes]
        # The table lists every child: the slices that were merged into "other" appear singly.
        listed = [r for r in shown if r[4] != GREY_OTHER] + rest
        listed.sort(key=lambda r: -r[1])
        total = sum(r[1] for r in listed) or 1
        self.row_nodes = [r[3] for r in listed]
        self.table.setRowCount(len(listed))
        for i, (name, size, files, _node, colour) in enumerate(listed):
            first = QTableWidgetItem(name)
            if colour:
                first.setIcon(swatch(colour))
            cells = [first, QTableWidgetItem(fmt_size(size)),
                     QTableWidgetItem(f"{size / total:.1%}"),
                     QTableWidgetItem("" if files is None else f"{files:,}")]
            for col, cell in enumerate(cells):
                if col:
                    cell.setTextAlignment(RIGHT)
                self.table.setItem(i, col, cell)

    # ---- right click -----------------------------------------------------------------
    def table_menu(self, pos) -> None:
        row = self.table.rowAt(pos.y())
        if row >= 0:
            self.menu(self.row_nodes[row], self.table.viewport().mapToGlobal(pos))

    def menu(self, node, global_pos) -> None:
        if node is None:  # free space, "other", loose files: not one folder
            return
        menu = QMenu(self)
        menu.addAction(tr("file.open"), lambda: actions.open_in_explorer(node.path))
        trash_action(menu, node.path, lambda: self.delete(node))
        menu.addAction(tr("file.rescan"), lambda: self.rescan(node))
        menu.addAction(tr("file.compress"), lambda: self.win.compress_tab.add(node.path))
        menu.addAction(tr("file.exclude"), lambda: self.win.add_exclusion(node.path))
        menu.exec(global_pos)

    def rescan(self, node) -> None:
        """Measure one folder again (after cleaning it elsewhere) without a full scan."""
        parent, chain = self.stack[-1], list(self.stack)  # the user may navigate meanwhile
        if node not in parent.children:
            return
        depth = max(0, 6 - len(self.stack))  # keep the tree as deep as a full scan

        def job(_progress, cancelled):
            return scan(node.path, watch_paths=rules.watch_paths(node.path),
                        watch_names=advisor.REGENERABLE, max_depth=depth, cancelled=cancelled)

        def finished(result):
            if node not in parent.children:
                return
            fresh = result.root
            parent.children[parent.children.index(node)] = fresh
            for ancestor in chain:
                ancestor.size += fresh.size - node.size
                ancestor.files += fresh.files - node.files
            logger.info("rescan %s: %d -> %d bytes", node.path, node.size, fresh.size)
            self.refresh()

        self.win.run(job, finished)

    def delete(self, node) -> None:
        text = tr("file.trash_confirm", path=node.path, size=fmt_size(node.size))
        if not confirm(self, tr("rec.confirm_title"), text):
            return
        parent, chain = self.stack[-1], list(self.stack)  # the user may navigate meanwhile

        def job(_progress, _cancelled):
            return actions.delete([node.path], [os.path.dirname(node.path)], source="overview")

        def finished(outcome):
            if outcome.deleted and node in parent.children:
                parent.children.remove(node)
                for ancestor in chain:
                    ancestor.size -= node.size
                    ancestor.files -= node.files
                self.refresh()
            self.win.show_report(outcome)

        self.win.remove(job, finished)


class RecPanel(QWidget):
    """Recommendations of the given categories (None = all the others)."""

    SPECIAL = {"system", "archive"}

    def __init__(self, win, categories: set[str] | None):
        super().__init__()
        self.win, self.categories = win, categories
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(
            [tr("col.name"), tr("col.size"), tr("col.safety"), tr("col.action")]
        )
        auto_fit(self.tree, 0)
        self.tree.currentItemChanged.connect(lambda *_: self.show_detail())
        self.tree.itemDoubleClicked.connect(lambda *_: self.review_button.click())
        self.why = QLabel()
        self.why.setWordWrap(True)
        self.why.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.paths = QPlainTextEdit()
        self.paths.setReadOnly(True)
        self.paths.setMaximumHeight(90)
        self.clean = QPushButton(tr("rec.clean"))
        self.clean.clicked.connect(self.clean_checked)
        self.clean.setVisible(categories is None)
        self.all_safe = QPushButton(tr("rec.all_safe"))
        self.all_safe.setToolTip(tr("rec.all_safe_tip"))
        self.all_safe.clicked.connect(self.check_all_safe)
        self.all_safe.setVisible(categories is None)
        self.review_button = QPushButton(tr("rec.review"))
        self.review_button.clicked.connect(self.review)
        self.open = QPushButton(tr("rec.open"))
        self.open.clicked.connect(lambda: actions.open_in_explorer(self.current().paths[0]))
        self.tool = QPushButton(tr("rec.tool"))
        self.tool.clicked.connect(self.open_tool)
        buttons = QHBoxLayout()
        for button in (self.all_safe, self.clean, self.review_button, self.open, self.tool):
            buttons.addWidget(button)
        buttons.addStretch(1)
        self.commands = QHBoxLayout()  # one button per command of the selected item
        layout = QVBoxLayout(self)
        layout.addWidget(self.tree, 1)
        layout.addWidget(self.why)
        layout.addWidget(self.paths)
        layout.addLayout(self.commands)
        layout.addLayout(buttons)
        self.show_detail()

    def load(self, recs) -> None:
        self.tree.clear()
        groups: dict[str, QTreeWidgetItem] = {}
        totals: dict[str, int] = {}
        for rec in recs:
            wanted = (
                rec.category in self.categories if self.categories
                else rec.category not in self.SPECIAL
            )
            if not wanted:
                continue
            if rec.category not in groups:
                groups[rec.category] = QTreeWidgetItem(self.tree, [tr(f"cat.{rec.category}")])
                groups[rec.category].setExpanded(True)
            item = QTreeWidgetItem(groups[rec.category], [
                rec.title, fmt_size(rec.size) if rec.size else "",
                tr(f"safety.{rec.safety.value}"), tr(f"action.{rec.action.value}"),
            ])
            item.setData(0, ROLE, rec)
            if rec.action is Action.DELETE and rec.safety is Safety.SAFE:
                item.setCheckState(0, UNCHECKED)
            if rec.paths:  # without paths it is an estimate, already counted elsewhere
                totals[rec.category] = totals.get(rec.category, 0) + rec.size
        for category, group in groups.items():
            group.setText(1, fmt_size(totals[category]) if totals.get(category) else "")
        self.show_detail()

    def current(self):
        item = self.tree.currentItem()
        return item.data(0, ROLE) if item else None

    def show_detail(self) -> None:
        rec = self.current()
        self.why.setText(rec.why if rec else "")
        self.paths.setPlainText("\n".join(rec.paths[:MAX_ROWS]) if rec else "")
        self.paths.setHidden(bool(rec) and not rec.paths)
        self.review_button.setEnabled(bool(rec and rec.action is Action.REVIEW))
        self.open.setEnabled(bool(rec and rec.paths))
        self.tool.setEnabled(bool(rec and rec.tool))
        own_tab = bool(rec and rec.tool.startswith("tab:"))
        self.tool.setText(tr("rec.open_dups") if own_tab else tr("rec.tool"))
        while self.commands.count():
            widget = self.commands.takeAt(0).widget()
            if widget:
                widget.deleteLater()
        for cmd in rec.commands if rec else ():
            shield = "🛡 " if cmd.admin else ""
            button = QPushButton(f"▶ {shield}{pick(cmd.label)}")
            button.setToolTip(subprocess.list2cmdline(cmd.argv))
            button.clicked.connect(lambda _checked=False, c=cmd: self.run_command(c))
            self.commands.addWidget(button)
        self.commands.addStretch(1)

    # ---- commands --------------------------------------------------------------------
    def open_tool(self) -> None:
        tool = self.current().tool
        if tool == "tab:dups":  # not a program: another tab of this window
            self.win.tabs.setCurrentWidget(self.win.dups)
            return
        try:
            actions.launch(tool)
        except OSError as err:
            QMessageBox.warning(self, self.current().title, tr("ui.failed", err=err))

    def run_command(self, cmd) -> None:
        title = pick(cmd.label)
        if cmd.admin and not system.is_admin():
            if confirm(self, title, tr("cmd.need_admin")):
                self.win.relaunch_admin()
            return
        values = self.ask_values(cmd, title) if cmd.ask else [""]
        if not values:
            return
        try:
            queue = [cmd.build(value) for value in values]
        except ValueError:
            QMessageBox.warning(self, title, tr("cmd.bad_value"))
            return
        if cmd.changes:
            lines = "\n".join(subprocess.list2cmdline(argv) for argv in queue)
            box = QMessageBox(QMessageBox.Icon.Warning, title, tr("cmd.confirm", line=lines),
                              YES | NO, self)
            box.setDefaultButton(NO)
            point = None
            if cmd.admin:  # it changes Windows itself: offer a restore point first
                point = QCheckBox(tr("cmd.restore_point"))
                point.setChecked(True)
                box.setCheckBox(point)
            if box.exec() != YES:
                return
            if point is not None and point.isChecked():
                queue.insert(0, RESTORE_POINT.build())
        Terminal(self, title, queue).exec()

    def ask_values(self, cmd, title: str) -> list[str]:
        """Values for the command: ticked in a list when the tool can list them, else typed."""
        options = []
        if cmd.options_from:
            try:
                listed = subprocess.run(list(cmd.options_from), capture_output=True, timeout=30,
                                        creationflags=vhdx.NO_WINDOW)
                options = cmd.options(decode(listed.stdout))
            except (OSError, subprocess.SubprocessError) as err:
                logger.warning("could not list options with %s: %s", cmd.options_from, err)
        if not options:
            value, ok = QInputDialog.getText(self, title, pick(cmd.ask))
            return [value.strip()] if ok else []
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.resize(560, 360)
        choices = QListWidget()
        for value, line in options:
            item = QListWidgetItem(line)
            item.setData(ROLE, value)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(UNCHECKED)
            choices.addItem(item)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel(pick(cmd.ask)))
        layout.addWidget(choices, 1)
        layout.addWidget(buttons)
        if not dialog.exec():
            return []
        items = [choices.item(i) for i in range(choices.count())]
        return [item.data(ROLE) for item in items if item.checkState() == CHECKED]

    # ---- guided check ----------------------------------------------------------------
    def review(self) -> None:
        rec = self.current()
        if not rec or rec.action is not Action.REVIEW:
            return
        if not self.closed_first([rec]):
            return
        result = self.win.result

        def ask(items):
            if not items:
                QMessageBox.information(self, rec.title, tr("rev.empty"))
                return
            if self.win.offer_admin([item.path for item in items]):
                return
            ReviewDialog(self.win, rec, rec.category in OWN_FILES,
                         self.win.archive_destination(), items).exec()

        # Folders deeper than the scan tree are measured from disk: seconds for an SDK.
        self.win.run(lambda _p, _c: advisor.review_items(rec, result), ask)

    # ---- safe cleanup ----------------------------------------------------------------
    def checked(self) -> list[QTreeWidgetItem]:
        found = []
        for g in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(g)
            for i in range(group.childCount()):
                item = group.child(i)
                if (item.checkState(0) == CHECKED and not item.isDisabled()
                        and one_click(item.data(0, ROLE))):
                    found.append(item)
        return found

    def closed_first(self, recs) -> bool:
        """False if the user stops because a program that owns these files is still open."""
        wanted = {p for r in recs for p in r.process.split("|") if p}
        running = system.running_images() if wanted else set()
        open_now = sorted(p for p in wanted if p.lower() in running)
        if not open_now:
            return True
        return confirm(self, tr("rec.confirm_title"),
                       tr("rec.still_open", apps="\n".join(f"• {p}" for p in open_now)))

    def check_all_safe(self) -> None:
        """Tick every safe item, then ask as usual: the preview and confirmation stay."""
        for g in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(g)
            for i in range(group.childCount()):
                item = group.child(i)
                # Not item.flags(): every tree item is "user checkable" by default.
                if one_click(item.data(0, ROLE)) and not item.isDisabled():
                    item.setCheckState(0, CHECKED)
        self.clean_checked()

    def clean_checked(self) -> None:
        items = self.checked()
        if not items:
            QMessageBox.information(self, tr("rec.confirm_title"), tr("rec.none_checked"))
            return
        recs = [item.data(0, ROLE) for item in items]
        if not self.closed_first(recs):
            return
        plan = [(rec, actions.preview(rec.paths)) for rec in recs]
        how = "rec.how_permanent" if any(r.permanent for r in recs) else "rec.how_trash"
        text = tr(
            "rec.confirm",
            n=sum(len(targets) for _rec, targets in plan),
            size=fmt_size(sum(r.size for r in recs)),
            titles="\n".join(f"• {r.title}" for r in recs),
            how=tr(how),
        )
        details = "\n".join(t for _rec, targets in plan for t in targets[:MAX_ROWS])
        if not confirm(self, tr("rec.confirm_title"), text, details):
            return

        count = sum(len(targets) for _rec, targets in plan)
        batch = journal.new_batch()  # one cleanup, undone in one click from the Log tab

        def job(progress, cancelled):
            total, done = actions.Report(), 0
            for rec, targets in plan:
                total.merge(actions.delete(
                    targets, rec.paths, permanent=rec.permanent, source=rec.id, batch=batch,
                    cancelled=cancelled,
                    progress=lambda i, _n, path, done=done: progress((done + i, count), path),
                ))
                done += len(targets)
            return total

        def finished(total):
            for item in items:
                item.setCheckState(0, UNCHECKED)
                item.setDisabled(True)
            self.win.show_report(total, batch)

        self.win.remove(job, finished, self.win.item_progress, batch)


class FileTable(QTableWidget):
    def __init__(self, win):
        super().__init__(0, 3)
        self.win = win
        self.setHorizontalHeaderLabels([tr("col.size"), tr("col.modified"), tr("col.path")])
        self.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.verticalHeader().setVisible(False)
        auto_fit(self, 2)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self.menu)
        self.files, self.query = [], ""
        self.holder = with_filter(self, on_query=self.set_query)  # what the tab shows

    def load(self, files) -> None:
        """All matching files, biggest first; the first MAX_ROWS that pass the filter show."""
        self.files = files
        self.set_query(self.query)

    def set_query(self, query: str) -> None:
        self.query = query
        files = self.files if not query.strip() else [
            f for f in self.files if matches(query, f"{f.path} {fmt_date(f.mtime)}", f.size)
        ]
        files = files[:MAX_ROWS]
        self.setSortingEnabled(False)
        self.setRowCount(len(files))
        for i, f in enumerate(files):
            day = fmt_date(f.mtime)
            self.setItem(i, 0, SortItem(fmt_size(f.size), f.size))
            self.setItem(i, 1, SortItem(day, f.mtime))
            self.setItem(i, 2, QTableWidgetItem(f.path))
        self.setSortingEnabled(True)

    def menu(self, pos) -> None:
        row = self.rowAt(pos.y())
        if row < 0:
            return
        size, path = self.item(row, 0).text(), self.item(row, 2).text()
        menu = QMenu(self)
        menu.addAction(tr("file.open"), lambda: actions.open_in_explorer(path))
        trash_action(menu, path, lambda: self.trash(path, size))
        menu.exec(self.viewport().mapToGlobal(pos))

    def trash(self, path: str, size: str) -> None:
        text = tr("file.trash_confirm", path=path, size=size)
        if not confirm(self, tr("rec.confirm_title"), text):
            return

        def finished(outcome):
            if outcome.deleted:
                self.load([f for f in self.files if f.path != path])
            self.win.show_report(outcome)

        self.win.remove(lambda _p, _c: actions.delete([path], [path], source="files"), finished)


class Duplicates(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.find = QPushButton(tr("dup.find"))
        self.find.clicked.connect(self.search)
        self.trash = QPushButton(tr("dup.trash"))
        self.trash.clicked.connect(self.trash_checked)
        self.status = QLabel(tr("dup.hint"))
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels([tr("col.path")])
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self.menu)
        top = QHBoxLayout()
        top.addWidget(self.find)
        top.addWidget(self.trash)
        top.addWidget(self.status, 1)
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.tree, 1)

    def search(self) -> None:
        if not self.win.result:
            QMessageBox.information(self, tr("tab.dups"), tr("ui.no_scan"))
            return
        result, exclude = self.win.result, self.win.settings["exclude"]
        min_size = self.win.settings["dup_min_mb"] << 20

        def job(progress, cancelled):
            # Two virtual machines share many identical files, and each needs its own.
            machines = [vm.path for vm in advisor.vm_folders(result)]
            return find_duplicates(
                result.big_files, exclude=default_excludes(result.root.path) + exclude + machines,
                min_size=min_size, progress=progress, cancelled=cancelled,
            )

        def on_progress(done, total):
            self.status.setText(tr("dup.progress", pct=done * 100 // total))
            self.win.set_progress(done, total)

        self.win.run(job, self.load, on_progress)

    def load(self, groups) -> None:
        self.tree.clear()
        for group in groups[:MAX_GROUPS]:
            head = QTreeWidgetItem(self.tree, [tr(
                "dup.group", n=len(group.paths), size=fmt_size(group.size),
                wasted=fmt_size(group.wasted),
            )])
            head.setData(0, ROLE, group.size)
            head.setExpanded(True)
            for path in group.paths:
                child = QTreeWidgetItem(head, [path])
                child.setCheckState(0, UNCHECKED)
        self.status.setText(tr(
            "dup.summary", groups=len(groups), size=fmt_size(sum(g.wasted for g in groups)),
        ))

    def groups(self) -> list[list[QTreeWidgetItem]]:
        heads = [self.tree.topLevelItem(g) for g in range(self.tree.topLevelItemCount())]
        return [[head.child(i) for i in range(head.childCount())] for head in heads]

    def ticked(self) -> list[QTreeWidgetItem]:
        return [item for group in self.groups() for item in group if item.checkState(0) == CHECKED]

    # ---- right click: every copy in one folder -----------------------------------------
    def copies(self, folder: str) -> set[str]:
        return copies_in([DupGroup(0, [i.text(0) for i in g]) for g in self.groups()], folder)

    def menu(self, pos) -> None:
        item = self.tree.itemAt(pos)
        if item is None or item.parent() is None:  # a group, not a file
            return
        path = folder = item.text(0)
        menu = QMenu(self)
        menu.addAction(tr("file.open"), lambda: actions.open_in_explorer(path))
        menu.addSeparator()
        while (above := os.path.dirname(folder)) != os.path.dirname(above):  # up to the drive
            folder = above
            text = tr("dup.pick", n=len(self.copies(folder)), folder=folder.replace("&", "&&"))
            menu.addAction(text, lambda f=folder: self.pick(f))
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    def pick(self, folder: str) -> None:
        """Tick every copy in `folder`. The groups it touches keep at least one copy unticked."""
        chosen = self.copies(folder)
        for group in self.groups():
            if any(item.text(0) in chosen for item in group):
                for item in group:
                    item.setCheckState(0, CHECKED if item.text(0) in chosen else UNCHECKED)
        ticked = self.ticked()
        size = sum(item.parent().data(0, ROLE) for item in ticked)
        self.status.setText(tr("dup.ticked", n=len(ticked), size=fmt_size(size)))

    def trash_checked(self) -> None:
        chosen = self.ticked()
        if any(all(i.checkState(0) == CHECKED for i in group) for group in self.groups() if group):
            QMessageBox.warning(self, tr("tab.dups"), tr("dup.keep_one"))
            return
        if not chosen:
            QMessageBox.information(self, tr("tab.dups"), tr("rec.none_checked"))
            return
        paths = [item.text(0) for item in chosen]
        size = sum(item.parent().data(0, ROLE) for item in chosen)
        text = tr("dup.confirm", n=len(paths), size=fmt_size(size))
        if not confirm(self, tr("rec.confirm_title"), text, "\n".join(paths)):
            return

        batch = journal.new_batch()

        def finished(outcome):
            for item in chosen:
                if not os.path.lexists(item.text(0)):  # skipped or cancelled ones stay listed
                    item.parent().removeChild(item)
            self.win.show_report(outcome, batch)

        def job(progress, cancelled):
            return actions.delete(
                paths, paths, source="duplicates", batch=batch, cancelled=cancelled,
                progress=lambda i, n, path: progress((i, n), path),
            )

        self.win.remove(job, finished, self.win.item_progress, batch)


class SystemTab(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.recs = RecPanel(win, {"system"})
        self.disks = make_table([tr("col.size"), tr("col.kind"), tr("col.path")])
        self.disks.setMaximumHeight(110)
        self.disks.itemSelectionChanged.connect(self.selection_changed)
        self.compact = QPushButton(tr("vhdx.compact"))
        self.compact.clicked.connect(self.compact_selected)
        self.hint = QLabel(tr("vhdx.hint"))
        self.hint.setWordWrap(True)
        box = QGroupBox(tr("vhdx.title"))
        inner = QVBoxLayout(box)
        inner.addWidget(self.hint)
        inner.addWidget(self.disks)
        inner.addWidget(self.compact, 0, Qt.AlignmentFlag.AlignLeft)
        layout = QVBoxLayout(self)
        layout.addWidget(self.recs, 1)
        layout.addWidget(box)
        self.selection_changed()

    def load(self, result, recs) -> None:
        self.recs.load(recs)
        disks = vhdx.find(result.big_files)
        self.disks.setRowCount(len(disks))
        for i, f in enumerate(disks):
            k = vhdx.kind(f.path)
            self.disks.setItem(i, 0, QTableWidgetItem(fmt_size(f.size)))
            kind_item = QTableWidgetItem(tr(f"kind.{k}"))
            kind_item.setData(ROLE, k)
            self.disks.setItem(i, 1, kind_item)
            self.disks.setItem(i, 2, QTableWidgetItem(f.path))
        self.selection_changed()

    def selected(self) -> tuple[str, str] | None:
        row = self.disks.currentRow()
        if row < 0:
            return None
        return self.disks.item(row, 1).data(ROLE), self.disks.item(row, 2).text()

    def selection_changed(self) -> None:
        chosen = self.selected()
        self.compact.setEnabled(bool(chosen and chosen[0] != "other"))
        self.hint.setText(tr("vhdx.other") if chosen and chosen[0] == "other" else tr("vhdx.hint"))

    def compact_selected(self) -> None:
        kind, path = self.selected()
        if kind == "docker" and system.running("Docker Desktop.exe"):
            QMessageBox.warning(self, tr("vhdx.title"), tr("vhdx.docker_running"))
            return
        if not confirm(self, tr("vhdx.title"), tr("vhdx.confirm", path=path)):
            return
        try:
            if system.is_admin():  # already elevated: show diskpart's output in the terminal
                Terminal(self, tr("vhdx.title"), [vhdx.prepare(path)]).exec()
                return
            vhdx.compact(path)
        except (OSError, ValueError) as err:
            QMessageBox.warning(self, tr("vhdx.title"), tr("ui.failed", err=err))
            return
        QMessageBox.information(self, tr("vhdx.title"), tr("vhdx.started"))


class ProgramsTab(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.programs = []
        self.table = make_table(
            [tr("col.name"), tr("col.size"), tr("col.publisher"), tr("col.installed")],
            stretch=0,
        )
        self.table.itemSelectionChanged.connect(
            lambda: self.uninstall.setEnabled(self.table.currentRow() >= 0)
        )
        hint = QLabel(tr("prog.hint"))
        hint.setWordWrap(True)
        self.uninstall = QPushButton(tr("prog.uninstall"))
        self.uninstall.setEnabled(False)
        self.uninstall.clicked.connect(self.uninstall_selected)
        apps = QPushButton(tr("prog.open"))
        apps.clicked.connect(lambda: actions.launch("ms-settings:appsfeatures"))
        self.leftovers = QPushButton(tr("prog.leftovers"))
        self.leftovers.setToolTip(tr("prog.leftovers_tip"))
        self.leftovers.setEnabled(False)
        self.leftovers.clicked.connect(self.find_leftovers)
        self.table.itemSelectionChanged.connect(
            lambda: self.leftovers.setEnabled(self.table.currentRow() >= 0)
        )
        buttons = QHBoxLayout()
        buttons.addWidget(self.uninstall)
        buttons.addWidget(self.leftovers)
        buttons.addWidget(apps)
        buttons.addStretch(1)
        layout = QVBoxLayout(self)
        layout.addWidget(hint)
        layout.addWidget(with_filter(self.table, size_col=1), 1)
        layout.addLayout(buttons)

    def load(self, programs) -> None:
        self.programs = programs
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(programs))
        for i, p in enumerate(programs):
            name = QTableWidgetItem(p.name)
            name.setData(ROLE, p)
            self.table.setItem(i, 0, name)
            size = SortItem(fmt_size(p.size) if p.size else "", p.size)
            size.setTextAlignment(RIGHT)
            self.table.setItem(i, 1, size)
            self.table.setItem(i, 2, QTableWidgetItem(p.publisher))
            day = p.installed  # YYYYMMDD in the registry: sorts as a number
            self.table.setItem(i, 3, SortItem(fmt_stamp(day), int(day) if day.isdigit() else 0))
        self.table.setSortingEnabled(True)

    def uninstall_selected(self) -> None:
        row = self.table.currentRow()
        if row < 0:
            return
        program = self.table.item(row, 0).data(ROLE)
        key = "prog.confirm" if program.uninstall else "prog.confirm_settings"
        if not confirm(self, tr("prog.uninstall"), tr(key, name=program.name)):
            return
        try:
            actions.uninstall(program.uninstall)
        except OSError as err:
            # Some uninstall commands are not directly startable: Windows' own list still is.
            QMessageBox.warning(self, tr("prog.uninstall"), tr("ui.failed", err=err))
            actions.launch("ms-settings:appsfeatures")
            return
        QMessageBox.information(self, tr("prog.uninstall"), tr("prog.after", name=program.name))

    def find_leftovers(self) -> None:
        row = self.table.currentRow()
        if row < 0:
            return
        program = self.table.item(row, 0).data(ROLE)
        exclude = self.win.settings["exclude"]

        def job(_progress, _cancelled):
            installed = system.installed_programs()  # fresh: the uninstaller just ran
            if any(p.name == program.name for p in installed):
                return None, installed
            return advisor.leftovers(program, installed, exclude), installed

        def done(out):
            rec, installed = out
            if rec is None and any(p.name == program.name for p in installed):
                QMessageBox.information(self, tr("prog.leftovers"),
                                        tr("prog.still_installed", name=program.name))
                return
            self.load(installed)
            if rec is None:
                QMessageBox.information(self, tr("prog.leftovers"),
                                        tr("prog.no_leftovers", name=program.name))
                return
            ReviewDialog(self.win, rec, False).exec()

        self.win.run(job, done)


class JournalTab(QWidget):
    """Everything WinDiskCleaner removed or moved, with a way back."""

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.table = make_table([
            tr("col.when"), tr("col.size"), tr("col.how"), tr("col.state"), tr("col.path"),
        ])
        self.table.itemSelectionChanged.connect(self.selection_changed)
        hint = QLabel(tr("log.hint"))
        hint.setWordWrap(True)
        self.restore = QPushButton(tr("log.restore"))
        self.restore.clicked.connect(self.restore_selected)
        undo = QPushButton(tr("log.undo_last"))
        undo.clicked.connect(self.undo_last)
        open_bin = QPushButton(tr("bin.open"))
        open_bin.clicked.connect(lambda: actions.launch("shell:RecycleBinFolder"))
        empty = QPushButton(tr("bin.empty"))
        empty.clicked.connect(self.win.empty_bin)
        buttons = QHBoxLayout()
        for button in (undo, self.restore, open_bin, empty):
            buttons.addWidget(button)
        buttons.addStretch(1)
        layout = QVBoxLayout(self)
        layout.addWidget(hint)
        layout.addWidget(self.table, 1)
        layout.addLayout(buttons)
        self.reload()

    def reload(self) -> None:
        entries = journal.load()[::-1][:MAX_LOG_ROWS]
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(entries))
        for i, e in enumerate(entries):
            when = SortItem(fmt_stamp(e["when"]), e["when"])  # ISO text sorts by date
            when.setData(ROLE, e)
            self.table.setItem(i, 0, when)
            size = SortItem(fmt_size(e["size"]), e["size"])
            size.setTextAlignment(RIGHT)
            self.table.setItem(i, 1, size)
            self.table.setItem(i, 2, QTableWidgetItem(tr(f"log.mode.{e['mode']}")))
            kept_in_place = e["mode"] == journal.COMPRESSED and e["state"] == "removed"
            state = "compressed" if kept_in_place else e["state"]
            self.table.setItem(i, 3, QTableWidgetItem(tr(f"log.state.{state}")))
            self.table.setItem(i, 4, QTableWidgetItem(e["path"]))
        self.table.setSortingEnabled(True)
        self.selection_changed()

    def selected(self) -> dict | None:
        row = self.table.currentRow()
        return self.table.item(row, 0).data(ROLE) if row >= 0 else None

    def selection_changed(self) -> None:
        entry = self.selected()
        recoverable = entry and entry["state"] == "removed" and entry["mode"] != journal.PERMANENT
        self.restore.setEnabled(bool(recoverable))

    def undo_last(self) -> None:
        if not confirm(self, tr("log.undo_last"), tr("log.undo_confirm")):
            return

        def finished(out):
            done, failed = out
            text = tr("log.undo_done", n=len(done))
            if failed:
                text += "\n\n" + tr("log.undo_failed", n=len(failed))
            box = QMessageBox(QMessageBox.Icon.Information, tr("log.undo_last"), text,
                              QMessageBox.StandardButton.Ok, self)
            if failed:
                box.setDetailedText("\n".join(f"{p} — {why}" for p, why in failed))
            box.exec()
            self.reload()

        self.win.run(
            lambda p, _c: actions.restore_last(lambda i, n, path: p((i, n), path)),
            finished, lambda pair, _path: self.win.set_progress(*pair),
        )

    def restore_selected(self) -> None:
        entry = self.selected()
        if not entry:
            return

        def job(_progress, _cancelled):  # decompressing a folder can take minutes
            try:
                actions.restore(entry)
            except OSError as err:
                return err
            return None

        def done(err):
            if err:
                QMessageBox.warning(self, tr("log.restore"), tr("log.restore_failed", err=err))
            else:
                QMessageBox.information(self, tr("log.restore"),
                                        tr("log.restored", path=entry["path"]))
            self.reload()

        self.win.run(job, done)
