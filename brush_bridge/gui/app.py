"""Brush Bridge desktop GUI (PySide6). Artist-first: pick brushes, pick a target, click once."""
from __future__ import annotations

import logging
import os
import sys
import traceback
from pathlib import Path
from typing import Any, Callable, Optional

from PIL import Image
from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPixmap, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QFileDialog, QFrame, QHBoxLayout,     QHeaderView, QInputDialog, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QPushButton, QSplitter, QTableWidget,
    QTableWidgetItem, QTabWidget, QTextBrowser, QVBoxLayout, QWidget,
)

from .. import __version__
from ..core import convert
from ..core.convert import DetectedApp, OpenedFile
from ..core.model import BrushRef
from ..core.plugin import FileInfo, codecs, load_plugins
from ..core.system import export_dir, open_in_explorer
from .brush_grid import (THUMB, BrushGridView, BrushListModel, GroupTree, PixmapCache, ThumbnailLoader,
                         pil_to_qimage)

log = logging.getLogger(__name__)

ROLE_SRC = Qt.UserRole + 2

# Friendlier names for export targets (codec names come from the format plugins).
CODEC_LABELS = {
    "csp": "Clip Studio Paint brushes (.sut)",
}


# Exported files may be opened on another computer with an older app; let the user pick its version.
EXPORT_VERSIONS = {
    "csp": ("Clip Studio Paint", "target_version",
            [("Auto (compatible with 2.0 and later, recommended)", ""), ("1.x (legacy)", "1.13"), ("2.x – 4.x", "2.0"), ("5.x and later", "5.0")]),
    "krita": ("Krita", "krita_version", [("Krita 5 (recommended)", ""), ("Krita 4", "4")]),
    "mypaint": ("MyPaint / GIMP / Krita", "mypaint_version",
                [("New v3 (MyPaint 1.1+, GIMP 2.10+, Krita 5; recommended)", 3), ("Old v2 (MyPaint 1.0 and earlier)", 2)]),
}


def codec_label(c) -> str:
    return CODEC_LABELS.get(c.id, c.name)

STYLE = """
QWidget { font-size: 13px; color: #e6e6ea; }
QMainWindow, QDialog { background: #1e1f23; }
QTabWidget::pane { background: #1e1f23; border: none; }
QTabBar::tab { padding: 8px 18px; font-size: 14px; background: #26272c; border: 1px solid #3a3b42; }
QTabBar::tab:selected { font-weight: bold; background: #34353c; }
QListWidget#sources, QTreeWidget#groups, QListView#grid { background: #26272c; border: 1px solid #3a3b42; border-radius: 6px; }
QListWidget#sources, QTreeWidget#groups { padding: 4px; }
QListWidget#sources::item { padding: 7px 6px; border-radius: 4px; }
QListWidget#sources::item:selected { background: #2f6fed; color: white; }
QTreeWidget#groups::item { padding: 4px 2px; }
QTreeWidget#groups::item:selected { background: #2f6fed; color: white; border-radius: 4px; }
QPushButton { padding: 6px 14px; border-radius: 5px; border: 1px solid #4a4b55; background: #34353c; color: #f0f0f3; }
QPushButton:hover { background: #41434d; }
QPushButton#primary { background: #2f6fed; color: white; border: none; font-size: 15px; font-weight: bold; padding: 10px 26px; }
QPushButton#primary:hover { background: #255bd0; }
QPushButton#primary:disabled { background: #2c3a5c; color: #8e96aa; }
QLineEdit, QComboBox, QTextBrowser, QTextEdit, QTableWidget { background: #26272c; border: 1px solid #3a3b42; border-radius: 4px; }
QHeaderView::section { background: #34353c; border: none; padding: 5px; }
QLabel#title { font-size: 16px; font-weight: bold; }
QLabel#hint { color: #a0a2ac; }
QFrame#drop { border: 2px dashed #5d6885; border-radius: 12px; background: #26272c; }
"""


def dark_palette() -> QPalette:
    """Colours for everything the stylesheet does not cover (dialogs, menus, tooltips)."""
    p = QPalette()
    for role, color in (
        (QPalette.Window, "#1e1f23"), (QPalette.WindowText, "#e6e6ea"), (QPalette.Base, "#26272c"),
        (QPalette.AlternateBase, "#2c2d33"), (QPalette.Text, "#e6e6ea"), (QPalette.Button, "#34353c"),
        (QPalette.ButtonText, "#f0f0f3"), (QPalette.ToolTipBase, "#34353c"), (QPalette.ToolTipText, "#f0f0f3"),
        (QPalette.PlaceholderText, "#8a8c96"), (QPalette.Highlight, "#2f6fed"),
        (QPalette.HighlightedText, "#ffffff"), (QPalette.Link, "#7aa7ff"),
    ):
        p.setColor(role, QColor(color))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        p.setColor(QPalette.Disabled, role, QColor("#75767f"))
    return p


# ---------------------------------------------------------------------------------------------
# background work
# ---------------------------------------------------------------------------------------------
class _Signals(QObject):
    done = Signal(object)
    failed = Signal(str)


class _Job(QRunnable):
    def __init__(self, fn: Callable[[], Any]):
        super().__init__()
        self.fn = fn
        self.signals = _Signals()

    def run(self):
        try:
            try:
                res = self.fn()
            except Exception as e:
                log.exception("background job failed")
                self.signals.failed.emit(f"{e}\n\n{traceback.format_exc(limit=3)}")
            else:
                self.signals.done.emit(res)
        except RuntimeError:  # receiver already gone (app shutting down)
            log.debug("background job finished after shutdown")


_jobs: set = set()


def run_bg(fn: Callable[[], Any], on_done: Callable[[Any], None], on_fail: Optional[Callable[[str], None]] = None):
    job = _Job(fn)
    _jobs.add(job.signals)

    def finish(*_):
        _jobs.discard(job.signals)

    job.signals.done.connect(on_done)
    job.signals.done.connect(finish)
    job.signals.failed.connect(on_fail or (lambda msg: QMessageBox.warning(None, "Something went wrong", msg)))
    job.signals.failed.connect(finish)
    QThreadPool.globalInstance().start(job)


# ---------------------------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------------------------
def pil_to_pixmap(img: Image.Image, size: int = THUMB) -> QPixmap:
    """GUI thread only; workers use ``pil_to_qimage``."""
    return QPixmap.fromImage(pil_to_qimage(img, size))


def result_dialog(parent, ok: bool, message: str, files: list[Path]):
    box = QMessageBox(parent)
    box.setWindowTitle("Done" if ok else "Not completely successful")
    box.setIcon(QMessageBox.Information if ok else QMessageBox.Warning)
    box.setText(message)
    if files:
        box.setDetailedText("\n".join(str(f) for f in files))
        btn = box.addButton("Show in folder", QMessageBox.ActionRole)
    else:
        btn = None
    box.addButton("OK", QMessageBox.AcceptRole)
    box.exec()
    if btn is not None and box.clickedButton() is btn:
        open_in_explorer(Path(files[0]))


# ---------------------------------------------------------------------------------------------
# Page 1: move brushes
# ---------------------------------------------------------------------------------------------
class TransferPage(QWidget):
    def __init__(self, win: "MainWindow"):
        super().__init__()
        self.win = win
        self.detected: list[DetectedApp] = []
        self.files: list[OpenedFile] = []
        self.source_token = 0
        self.thumb_loader = ThumbnailLoader(pil_to_qimage, max_threads=2, parent=self)
        self.thumb_cache = PixmapCache(2000)
        self.model = BrushListModel(self.thumb_loader, self.thumb_cache, self)
        self.model.checkedChanged.connect(self._update_count)

        root = QHBoxLayout(self)
        split = QSplitter(Qt.Horizontal)
        root.addWidget(split)

        # --- left: sources
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        t = QLabel("① Pick a brush source")
        t.setObjectName("title")
        lv.addWidget(t)
        self.sources = QListWidget()
        self.sources.setObjectName("sources")
        self.sources.currentItemChanged.connect(self._source_changed)
        lv.addWidget(self.sources, 1)
        add = QPushButton("+ Open brush files…")
        add.clicked.connect(self._open_dialog)
        lv.addWidget(add)
        h = QLabel("Tip: you can also drag brush\nfiles or folders into this window\n(e.g. Procreate brushes sent\nfrom an iPad).")
        h.setObjectName("hint")
        lv.addWidget(h)
        split.addWidget(left)

        # --- right: brushes + target
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        head = QHBoxLayout()
        self.title = QLabel("② Check the brushes to move")
        self.title.setObjectName("title")
        head.addWidget(self.title, 1)
        self.search = QLineEdit()
        self.search.setPlaceholderText("🔍 Search brushes")
        self.search.textChanged.connect(self._filter)
        self.search.setMaximumWidth(220)
        head.addWidget(self.search)
        rv.addLayout(head)

        self.grid = BrushGridView(self.model, parent=self)
        self.grid.setObjectName("grid")
        self.grid.checkAllRequested.connect(lambda: self._check_all(True))
        self.proxy = self.grid.proxy
        self.group = GroupTree()
        self.group.groupChanged.connect(self._filter)
        self.group.setVisible(False)
        body = QSplitter(Qt.Horizontal)
        body.setChildrenCollapsible(False)
        body.addWidget(self.group)
        body.addWidget(self.grid)
        body.setStretchFactor(1, 1)
        body.setSizes([210, 700])
        rv.addWidget(body, 1)
        self.status = QLabel("")
        self.status.setObjectName("hint")
        rv.addWidget(self.status)

        sel = QHBoxLayout()
        for text, fn, tip in (("Select all", lambda: self._check_all(True), "Check every brush currently shown"),
                              ("Select none", lambda: self._check_all(False), "Uncheck every brush currently shown"),
                              ("Invert", self._invert, "Invert the check state of the brushes currently shown")):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            sel.addWidget(b)
        sel.addStretch(1)
        self.count = QLabel("0 selected")
        sel.addWidget(self.count)
        rv.addLayout(sel)

        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        rv.addWidget(line)
        tgt = QHBoxLayout()
        t3 = QLabel("③ Import into")
        t3.setObjectName("title")
        tgt.addWidget(t3)
        self.target = QComboBox()
        self.target.setMinimumWidth(320)
        self.target.setMinimumHeight(34)
        tgt.addWidget(self.target, 1)
        self.go = QPushButton("Start import")
        self.go.setObjectName("primary")
        self.go.clicked.connect(self._go)
        tgt.addWidget(self.go)
        rv.addLayout(tgt)
        split.addWidget(right)
        split.setSizes([260, 900])

    # sources ---------------------------------------------------------------------------------
    def set_detected(self, detected: list[DetectedApp]):
        self.detected = detected
        self._rebuild_sources()
        self._rebuild_targets()

    def _header(self, text: str):
        it = QListWidgetItem(text)
        it.setFlags(Qt.NoItemFlags)
        f = it.font()
        f.setBold(True)
        it.setFont(f)
        it.setForeground(QColor("#a0a2ac"))
        self.sources.addItem(it)

    def _rebuild_sources(self):
        cur = self.sources.currentItem().data(ROLE_SRC) if self.sources.currentItem() else None
        self.sources.blockSignals(True)
        self.sources.clear()
        self._header("Painting apps on this computer")
        for d in self.detected:
            if d.install is None:
                continue
            status = " (running)" if d.install.running else ""
            label = d.install.label if d.adapter.desktop else f"{d.adapter.name} files found here"
            it = QListWidgetItem(f"{label}{status}")
            it.setData(ROLE_SRC, ("app", d))
            it.setToolTip(str(d.install.data_dir or d.install.exe or ""))
            self.sources.addItem(it)
        if self.files:
            self._header("Opened files")
            for f in self.files:
                n = f.info.brush_count if f.info else 0
                it = QListWidgetItem(f"📄 {f.path.name}" + (f" ({n})" if n >= 0 else ""))
                it.setData(ROLE_SRC, ("file", f))
                it.setToolTip(str(f.path))
                self.sources.addItem(it)
        self.sources.blockSignals(False)
        for i in range(self.sources.count()):
            if cur is not None and self.sources.item(i).data(ROLE_SRC) is not None and \
                    self.sources.item(i).data(ROLE_SRC)[1] is cur[1]:
                self.sources.setCurrentRow(i)
                return

    @staticmethod
    def _target_key(data) -> Optional[tuple]:
        if not data:
            return None
        kind, obj = data
        if kind == "codec":
            return kind, obj.id
        return kind, obj.adapter.id, obj.label

    def _rebuild_targets(self):
        prev = self._target_key(self.target.currentData())
        self.target.blockSignals(True)
        self.target.clear()
        for d in self.detected:
            if not d.adapter.desktop:
                self.target.addItem(f"→ {d.adapter.name} (create a file, then open it on the iPad)", ("app", d))
            elif d.install is not None and d.adapter.id == "csp":
                self.target.addItem(f"→ {d.install.label} (create files to drag into the Sub Tool palette)", ("app", d))
                self.target.addItem(f"→ {d.install.label} (experimental: write directly; close CSP first, auto backup)", ("app_direct", d))
            elif d.install is not None:
                self.target.addItem(f"→ {d.install.label} (automatic import)", ("app", d))
        for c in codecs():
            if c.can_write:
                self.target.addItem(f"💾 Export to file: {codec_label(c)}", ("codec", c))
        if prev is not None:  # keep the artist's choice across re-detection (e.g. after a transfer)
            for i in range(self.target.count()):
                if self._target_key(self.target.itemData(i)) == prev:
                    self.target.setCurrentIndex(i)
                    break
        self.target.blockSignals(False)

    def add_files(self, paths: list[Path]):
        paths = convert.expand_paths(paths)
        if not paths:
            return
        self.win.busy(f"Reading {len(paths)} file{'s' if len(paths) != 1 else ''}…")

        def work():
            return [convert.open_file(p) for p in paths]

        def done(opened: list[OpenedFile]):
            self.win.idle()
            bad = [o for o in opened if o.error]
            good = [o for o in opened if not o.error]
            known = {str(f.path) for f in self.files}
            self.files += [g for g in good if str(g.path) not in known]
            self._rebuild_sources()
            if good:
                for i in range(self.sources.count()):
                    src = self.sources.item(i).data(ROLE_SRC)
                    if src and src[0] == "file" and src[1].path == good[-1].path:
                        self.sources.setCurrentRow(i)
            if bad:
                QMessageBox.warning(self, "Some files couldn't be opened", "\n".join(f"{b.path.name}: {b.error}" for b in bad))

        run_bg(work, done, lambda m: (self.win.idle(), QMessageBox.warning(self, "Something went wrong", m)))

    def _open_dialog(self):
        exts = " ".join(f"*{e}" for c in codecs() for e in c.extensions)
        files, _ = QFileDialog.getOpenFileNames(self, "Choose brush files", str(Path.home() / "Downloads"),
                                                f"Brush files ({exts});;All files (*)")
        if files:
            self.add_files([Path(f) for f in files])

    def _source_changed(self, cur: QListWidgetItem, _prev=None):
        if cur is None or cur.data(ROLE_SRC) is None:
            return
        kind, obj = cur.data(ROLE_SRC)
        self.source_token += 1
        token = self.source_token
        self.model.set_refs([], None)
        self.title.setText(f"② Check the brushes to move — {cur.text()}")
        self.status.setText("Reading brush list…")

        def work():
            if kind == "app":
                return obj.adapter.list_brushes(obj.install)
            return obj.refs

        def done(refs):
            if token != self.source_token:
                return
            self._show_refs(refs, kind, obj)

        run_bg(work, done, lambda m: self.status.setText("Read failed: " + m.splitlines()[0]))

    @property
    def refs(self) -> list[BrushRef]:
        return self.model.refs

    @staticmethod
    def _source_ns(kind: str, obj) -> tuple:
        """Stable identity of a brush source, so thumbnails stay cached when switching back."""
        if kind == "app" and obj is not None:
            inst = obj.install
            return ("app", obj.adapter.id, inst.label if inst else "", str(inst.data_dir) if inst else "")
        if kind == "file" and obj is not None:
            try:
                mtime = obj.path.stat().st_mtime_ns
            except OSError:
                mtime = 0
            return ("file", str(obj.path), mtime)
        return ("other", id(obj))

    def _show_refs(self, refs: list[BrushRef], kind: str, obj):
        ns = self._source_ns(kind, obj) if obj is not None else None
        self.model.set_refs(refs, ns)
        log.info("showing %d brushes from %s", len(refs), ns)
        self.group.set_groups(r.group for r in refs)
        self.group.setVisible(self.group.has_groups)
        self.empty_msg = "No brushes found."
        if not refs and kind == "app" and obj is not None and obj.adapter.id == "procreate":
            self.empty_msg = "Procreate runs only on iPad: share brushes on the iPad, copy the .brushset / .brush files to this computer and drag them in."
        self._update_count()
        self._filter()
        self.grid.scrollToTop()

    # selection -------------------------------------------------------------------------------
    def _filter(self, *_):
        self.proxy.set_filter(self.search.text(), self.group.current_group())
        total, shown = len(self.refs), self.proxy.rowCount()
        if not total:
            self.status.setText(getattr(self, "empty_msg", "No brushes found."))
        else:
            head = f"{total} brush{'es' if total != 1 else ''}" + (f", {shown} shown" if shown != total else "")
            self.status.setText(f"{head}. Click a brush to check/uncheck it; Shift-click to check a range.")
        self.grid.schedule_visible()

    def _check_all(self, on: bool):
        self.model.set_checked(self.proxy.source_rows(), on)

    def _invert(self):
        self.model.invert(self.proxy.source_rows())

    def checked_refs(self) -> list[BrushRef]:
        return self.model.checked_refs()

    def _update_count(self, *_):
        n = len(self.model.checked)
        self.count.setText(f"{n} selected")
        self.go.setText(f"Start import ({n})" if n else "Start import")

    # go --------------------------------------------------------------------------------------
    def _go(self):
        refs = self.checked_refs()
        if not refs:
            QMessageBox.information(self, "No brushes selected", "Check the brushes you want to move in the middle panel first.")
            return
        data = self.target.currentData()
        if not data:
            return
        kind, obj = data
        if kind == "codec":
            ext = obj.extensions[0] if obj.extensions else ""
            default = export_dir("Export") / (refs[0].name if len(refs) == 1 else f"BrushBridge_{len(refs)}_brushes")
            path, _ = QFileDialog.getSaveFileName(self, "Export as", str(default) + ext, f"{codec_label(obj)} (*{ext})")
            if not path:
                return
            opts = {}
            if obj.id in EXPORT_VERSIONS:
                app_name, key, choices = EXPORT_VERSIONS[obj.id]
                label, ok = QInputDialog.getItem(self, "Target app version", f"Which version of {app_name} will you use it in?",
                                                 [c[0] for c in choices], 0, False)
                if not ok:
                    return
                value = dict(choices)[label]
                if value:
                    opts[key] = value
            self._run_transfer(refs, lambda brushes: self._export(obj, brushes, Path(path), **opts))
        else:
            target: DetectedApp = obj
            if target.install and target.adapter.is_running(target.install) and \
                    getattr(target.adapter, "requires_closed", False):
                QMessageBox.information(self, "Close the app first",
                                        f"{target.label} must be closed before importing into it.\nSave your work, close {target.adapter.name}, then click 'Start import' again.")
                return
            opts = {"direct": True} if kind == "app_direct" else {}
            if opts and QMessageBox.question(
                    self, "Experimental feature",
                    f"This modifies {target.label}'s tool settings directly (they are backed up first).\nMake sure you've saved your work and closed the app. Continue?"
            ) != QMessageBox.Yes:
                return
            self._run_transfer(refs, lambda brushes: self._install(target, brushes, **opts))

    def _export(self, c, brushes, path: Path, **opts):
        files = convert.export(brushes, c.id, path, **opts)
        notes = sorted({n for b in brushes for n in b.notes})
        msg = f"Exported {len(brushes)} brush{'es' if len(brushes) != 1 else ''}."
        if notes:
            msg += "\n\nConversion notes:\n· " + "\n· ".join(notes)
        return True, msg, files, False

    def _install(self, target: DetectedApp, brushes, **opts):
        res = convert.install(target, brushes, **opts)
        return res.ok, res.message, res.files, res.needs_app_closed

    def _run_transfer(self, refs, action):
        self.win.busy(f"Moving {len(refs)} brush{'es' if len(refs) != 1 else ''}…")
        self.go.setEnabled(False)

        def work():
            brushes, errors = convert.load_brushes(refs)
            if not brushes:
                return False, "None of the selected brushes could be read:\n" + "\n".join(errors), [], False
            ok, msg, files, needs_closed = action(brushes)
            if errors:
                msg += "\n\nThese brushes couldn't be read:\n" + "\n".join(errors)
            return ok, msg, files, needs_closed

        def done(res):
            self.win.idle()
            self.go.setEnabled(True)
            ok, msg, files, needs_closed = res
            if needs_closed:
                QMessageBox.information(self, "Close the app first", msg)
                return
            result_dialog(self, ok, msg, [Path(f) for f in files])
            self.win.refresh_apps(quiet=True)

        def fail(m):
            self.win.idle()
            self.go.setEnabled(True)
            QMessageBox.warning(self, "Something went wrong", m)

        run_bg(work, done, fail)


# ---------------------------------------------------------------------------------------------
# Page 2: installed software
# ---------------------------------------------------------------------------------------------
class AppsPage(QWidget):
    def __init__(self, win: "MainWindow"):
        super().__init__()
        self.win = win
        v = QVBoxLayout(self)
        head = QHBoxLayout()
        t = QLabel("Painting apps on this computer")
        t.setObjectName("title")
        head.addWidget(t, 1)
        b = QPushButton("Detect again")
        b.clicked.connect(lambda: win.refresh_apps())
        head.addWidget(b)
        v.addLayout(head)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["App", "Version", "Status", "Brush folder / Notes"])
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.cellDoubleClicked.connect(self._open)
        v.addWidget(self.table, 1)
        h = QLabel("Double-click a row to open that app's brush folder.")
        h.setObjectName("hint")
        v.addWidget(h)
        self.rows: list[DetectedApp] = []

    def set_detected(self, detected: list[DetectedApp]):
        self.rows = detected
        self.table.setRowCount(len(detected))
        for r, d in enumerate(detected):
            i = d.install
            name = i.name if i else d.adapter.name
            ver = (i.version or "Unknown") if i else "—"
            if not d.adapter.desktop:
                status = "📱 iPad"
            elif i:
                status = "🟢 Running" if i.running else "Installed"
            else:
                status = "Not installed"
            where = str(i.data_dir) if i and i.data_dir else d.note
            for c, text in enumerate((name, ver, status, where)):
                item = QTableWidgetItem(text)
                if not i and d.adapter.desktop:
                    item.setForeground(QColor("#75767f"))
                self.table.setItem(r, c, item)

    def _open(self, row: int, _col: int):
        d = self.rows[row]
        if d.install and d.install.data_dir and Path(d.install.data_dir).exists():
            os.startfile(str(d.install.data_dir))  # noqa: S606


# ---------------------------------------------------------------------------------------------
# Page 3: diagnose & fix
# ---------------------------------------------------------------------------------------------
class DropZone(QFrame):
    dropped = Signal(list)

    def __init__(self, text: str):
        super().__init__()
        self.setObjectName("drop")
        self.setAcceptDrops(True)
        self.setMinimumHeight(140)
        lay = QVBoxLayout(self)
        lab = QLabel(text)
        lab.setAlignment(Qt.AlignCenter)
        f = lab.font()
        f.setPointSize(13)
        lab.setFont(f)
        lay.addWidget(lab)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.dropped.emit([Path(u.toLocalFile()) for u in e.mimeData().urls() if u.isLocalFile()])
        e.acceptProposedAction()


class DiagnosePage(QWidget):
    def __init__(self, win: "MainWindow"):
        super().__init__()
        self.win = win
        self.info: Optional[FileInfo] = None
        v = QVBoxLayout(self)
        t = QLabel("Brush won't import? Check and repair it here")
        t.setObjectName("title")
        v.addWidget(t)
        self.zone = DropZone("Drag the brush file that failed to import here\n(or click the button below to choose a file)")
        self.zone.dropped.connect(lambda ps: ps and self.check(ps[0]))
        v.addWidget(self.zone)
        pick = QPushButton("Choose file…")
        pick.clicked.connect(self._pick)
        v.addWidget(pick, 0, Qt.AlignLeft)
        self.report = QTextBrowser()
        v.addWidget(self.report, 1)
        self.fixes = QHBoxLayout()
        v.addLayout(self.fixes)

    def _pick(self):
        f, _ = QFileDialog.getOpenFileName(self, "Choose a brush file", str(Path.home() / "Downloads"))
        if f:
            self.check(Path(f))

    def check(self, path: Path):
        self.report.setHtml(f"<p>Checking {path.name} …</p>")
        detected = self.win.detected

        def work():
            return convert.diagnose(path, detected)

        run_bg(work, lambda info: self._show(path, info))

    def _show(self, path: Path, info: Optional[FileInfo]):
        while self.fixes.count():
            w = self.fixes.takeAt(0).widget()
            if w:
                w.deleteLater()
        if info is None:
            self.report.setHtml(f"<h3>{path.name}</h3><p>❌ This file isn't recognized. Supported formats:</p><ul>" +
                                "".join(f"<li>{c.name}</li>" for c in codecs()) + "</ul>")
            return
        rows = "".join(f"<tr><td style='color:#a0a2ac;padding-right:12px'>{k}</td><td>{v}</td></tr>" for k, v in
                       [("Format", info.format_name), ("Version", info.version or "—"),
                        ("Brush count", str(info.brush_count) if info.brush_count >= 0 else "—"), *info.details.items()])
        html = f"<h3>{path.name}</h3><table>{rows}</table>"
        if info.problems:
            html += "<h4>⚠️ Problems found</h4><ul>" + "".join(f"<li>{p}</li>" for p in info.problems) + "</ul>"
        else:
            html += "<p>✅ No compatibility problems found. If importing still fails, make sure you dragged it to the right palette (e.g. in CSP, the Sub Tool palette).</p>"
        if info.fixes:
            html += "<p>Click a button below to fix it automatically:</p>"
        self.report.setHtml(html)
        for fx in info.fixes:
            b = QPushButton(f"🔧 {fx.title}")
            b.setToolTip(fx.description)
            b.clicked.connect(lambda _=False, fx=fx: self._apply(path, fx))
            self.fixes.addWidget(b)
        self.fixes.addStretch(1)

    def _apply(self, path: Path, fx):
        out = export_dir("Fixed brushes")
        self.win.busy("Fixing…")

        def done(files):
            self.win.idle()
            result_dialog(self, True, f"A fixed file was created. Import this new file:\n{files[0].name}" if files else "Done", files)

        run_bg(lambda: fx.apply(path, out), done, lambda m: (self.win.idle(), QMessageBox.warning(self, "Fix failed", m)))


# ---------------------------------------------------------------------------------------------
# Main window
# ---------------------------------------------------------------------------------------------
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"Brush Bridge {__version__} — move brushes between painting apps")
        self.resize(1200, 760)
        self.setAcceptDrops(True)
        self.detected: list[DetectedApp] = []
        self.tabs = QTabWidget()
        self.transfer = TransferPage(self)
        self.apps_page = AppsPage(self)
        self.diag = DiagnosePage(self)
        self.tabs.addTab(self.transfer, "🖌 Move brushes")
        self.tabs.addTab(self.apps_page, "💻 My apps")
        self.tabs.addTab(self.diag, "🔧 Fix import problems")
        self.setCentralWidget(self.tabs)
        self.statusBar().showMessage("Detecting painting apps on this computer…")
        QTimer.singleShot(50, self.refresh_apps)

    def busy(self, text: str):
        self.statusBar().showMessage(text)
        QApplication.setOverrideCursor(Qt.BusyCursor)

    def idle(self, text: str = "Ready"):
        self.statusBar().showMessage(text)
        while QApplication.overrideCursor() is not None:
            QApplication.restoreOverrideCursor()

    def refresh_apps(self, quiet: bool = False):
        if not quiet:
            self.statusBar().showMessage("Detecting painting apps on this computer…")

        def done(detected):
            self.detected = detected
            self.transfer.set_detected(detected)
            self.apps_page.set_detected(detected)
            n = sum(1 for d in detected if d.install)
            self.statusBar().showMessage(f"Found {n} painting app{'s' if n != 1 else ''}.")
            if not quiet and self.transfer.sources.currentRow() < 0:
                for i in range(self.transfer.sources.count()):
                    if self.transfer.sources.item(i).data(ROLE_SRC):
                        self.transfer.sources.setCurrentRow(i)
                        break

        run_bg(convert.detect_all, done)

    def closeEvent(self, e):
        self.transfer.thumb_loader.shutdown()  # don't make the app wait for queued thumbnails
        super().closeEvent(e)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        paths = [Path(u.toLocalFile()) for u in e.mimeData().urls() if u.isLocalFile()]
        if not paths:
            return
        if self.tabs.currentWidget() is self.diag:
            self.diag.check(paths[0])
        else:
            self.tabs.setCurrentWidget(self.transfer)
            self.transfer.add_files(paths)
        e.acceptProposedAction()


def _setup_logging():
    base = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "BrushBridge"
    base.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=base / "brush-bridge.log", level=logging.INFO, encoding="utf-8",
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def main(argv: Optional[list[str]] = None) -> int:
    _setup_logging()
    # Brush decoders used for thumbnails are mostly pure Python and run on worker threads; a short
    # GIL switch interval keeps painting/scrolling responsive while they work (default is 5 ms).
    sys.setswitchinterval(0.0005)
    argv = sys.argv if argv is None else argv
    app = QApplication(argv)
    app.setApplicationName("Brush Bridge")
    f = QFont("Microsoft YaHei UI")
    f.setPointSize(10)
    app.setFont(f)
    app.setStyle("Fusion")  # ignores the Windows theme, so colours stay consistent
    app.setPalette(dark_palette())
    app.setStyleSheet(STYLE)
    icon = Path(__file__).with_name("icon.png")
    if icon.exists():
        app.setWindowIcon(QIcon(str(icon)))
    load_plugins()
    w = MainWindow()
    for page in (w.transfer, w.apps_page, w.diag):  # Fusion would otherwise paint tab pages grey
        page.setAutoFillBackground(False)
    w.show()
    files = [Path(a) for a in argv[1:] if Path(a).exists()]
    if files:
        QTimer.singleShot(300, lambda: w.transfer.add_files(files))
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
