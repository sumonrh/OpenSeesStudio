"""Interactive 3D moving-load envelope results viewer and post-processor."""

from __future__ import annotations

import csv
from typing import List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QFileDialog, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QMessageBox, QPushButton, QTableWidget,
    QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from . import theme
from .live_load import MovingLoad3DResults
from .model import Project, fmt
from .units import UNITS

_COMPONENTS = ("My", "Vz", "Mz", "Vy", "Fx", "Mx")
_MOMENT_COMPS = {"Mx", "My", "Mz"}


def _fmt_comp(val: float, comp: str) -> str:
    return fmt(UNITS.moment(val) if comp in _MOMENT_COMPS else UNITS.force(val), 3)


def _comp_unit(comp: str) -> str:
    return UNITS.moment_unit if comp in _MOMENT_COMPS else UNITS.force_unit


def _fmt_gov(gov: dict) -> str:
    if not gov:
        return "—"
    parts: List[str] = []
    kind = gov.get("load_kind", "")
    if kind:
        parts.append(str(kind))
    mpf = gov.get("mpf")
    if mpf is not None and abs(float(mpf) - 1.0) > 1e-3:
        parts.append(f"MPF={float(mpf):.2f}")
    placements = gov.get("placements") or []
    for pl in placements:
        lt = pl.get("lane_tag", "?")
        head = pl.get("head_station_mm")
        pos = f"{float(head) / 1000.0:.2f} m" if head is not None else "?"
        d = pl.get("direction", "")
        parts.append(f"L{lt}@{pos}({d})")
    return ", ".join(parts) if parts else "—"


def _ro_item(text: str, align=Qt.AlignRight | Qt.AlignVCenter, user=None) -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
    item.setTextAlignment(align)
    if user is not None:
        item.setData(Qt.UserRole, user)
    return item


class MovingLoadResultsDialog(QDialog):
    """Browse 3D moving-load element envelopes, reactions, and displacements."""

    plotEnvelopeRequested = Signal(str, str)
    showTruckRequested = Signal(int, str, str)
    exportStaticRequested = Signal(int, str, str)
    generateCombosRequested = Signal()

    def __init__(self, project: Project, results: MovingLoad3DResults,
                 parent=None) -> None:
        super().__init__(parent)
        self.project = project
        self.results = results
        self.setWindowTitle(f"Moving Load Results — {results.case_name}")
        self.resize(1040, 640)

        lay = QVBoxLayout(self)
        hdr = QLabel(
            f"<b>{results.case_name}</b> &nbsp;·&nbsp; "
            f"{len(results.element_max)} element(s) &nbsp;·&nbsp; "
            f"Peak |u| = {fmt(UNITS.length(results.max_disp), 3)} {UNITS.length_unit}")
        hdr.setStyleSheet(f"font-size: 13px; color: {theme.ACCENT_DARK};")
        lay.addWidget(hdr)

        self.tabs = QTabWidget()
        lay.addWidget(self.tabs, 1)

        self._build_envelope_tab()
        self._build_reactions_tab()
        self._build_displacements_tab()

        # Bottom action bar
        bar = QHBoxLayout()
        self.btn_plot = QPushButton("Plot in 3D")
        self.btn_plot.clicked.connect(self._emit_plot)
        self.btn_truck_max = QPushButton("Show Governing Truck (Max)")
        self.btn_truck_max.clicked.connect(lambda: self._emit_truck("max"))
        self.btn_truck_min = QPushButton("Show Governing Truck (Min)")
        self.btn_truck_min.clicked.connect(lambda: self._emit_truck("min"))
        self.btn_export_static = QPushButton("Export Governing to Static Case")
        self.btn_export_static.clicked.connect(self._emit_export_static)
        self.btn_combos = QPushButton("Generate S6-19 Bridge Combos")
        self.btn_combos.clicked.connect(self.generateCombosRequested.emit)
        self.btn_csv = QPushButton("Export CSV...")
        self.btn_csv.clicked.connect(self._export_csv)
        btn_close = QPushButton("Close")
        btn_close.clicked.connect(self.accept)

        for b in (self.btn_plot, self.btn_truck_max, self.btn_truck_min,
                  self.btn_export_static, self.btn_combos, self.btn_csv):
            bar.addWidget(b)
        bar.addStretch(1)
        bar.addWidget(btn_close)
        lay.addLayout(bar)

        self._populate_envelopes()
        self._populate_reactions()
        self._populate_displacements()

    # ------------------------------------------------------------------ tabs
    def _build_envelope_tab(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        top = QHBoxLayout()
        top.addWidget(QLabel("Component"))
        self.comp_combo = QComboBox()
        for c in _COMPONENTS:
            self.comp_combo.addItem(f"{c} ({_comp_unit(c)})", c)
        self.comp_combo.currentIndexChanged.connect(self._populate_envelopes)
        top.addWidget(self.comp_combo)
        top.addSpacing(12)
        top.addWidget(QLabel("Filter"))
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Element tag or governing text...")
        self.filter_edit.textChanged.connect(self._populate_envelopes)
        top.addWidget(self.filter_edit, 1)
        lay.addLayout(top)

        self.env_table = QTableWidget(0, 6)
        self.env_table.setHorizontalHeaderLabels([
            "Elem", "Max", "Min", "Abs Peak",
            "Governing Max Placement", "Governing Min Placement",
        ])
        self.env_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.env_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.env_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.env_table.verticalHeader().setVisible(False)
        self.env_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        self.env_table.horizontalHeader().setSectionResizeMode(5, QHeaderView.Stretch)
        self.env_table.setColumnWidth(0, 70)
        self.env_table.setColumnWidth(1, 105)
        self.env_table.setColumnWidth(2, 105)
        self.env_table.setColumnWidth(3, 105)
        lay.addWidget(self.env_table, 1)
        self.tabs.addTab(page, "Element Envelopes")

    def _build_reactions_tab(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        u = UNITS.force_unit
        self.react_table = QTableWidget(0, 7)
        self.react_table.setHorizontalHeaderLabels([
            "Node", f"FZ Max ({u})", f"FZ Min ({u})",
            f"FX Max ({u})", f"FX Min ({u})",
            f"FY Max ({u})", f"FY Min ({u})",
        ])
        self.react_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.react_table.verticalHeader().setVisible(False)
        self.react_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        lay.addWidget(self.react_table, 1)
        self.tabs.addTab(page, "Support Reactions")

    def _build_displacements_tab(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        u = UNITS.length_unit
        self.disp_table = QTableWidget(0, 7)
        self.disp_table.setHorizontalHeaderLabels([
            "Node", f"UZ Max ({u})", f"UZ Min ({u})",
            f"UX Max ({u})", f"UX Min ({u})",
            f"UY Max ({u})", f"UY Min ({u})",
        ])
        self.disp_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.disp_table.verticalHeader().setVisible(False)
        self.disp_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        lay.addWidget(self.disp_table, 1)
        self.tabs.addTab(page, "Nodal Displacements")

    # ------------------------------------------------------------ populate
    def _populate_envelopes(self) -> None:
        comp = str(self.comp_combo.currentData() or "My")
        unit = _comp_unit(comp)
        self.env_table.setHorizontalHeaderLabels([
            "Elem", f"Max ({unit})", f"Min ({unit})", f"Abs Peak ({unit})",
            "Governing Max Placement", "Governing Min Placement",
        ])
        needle = self.filter_edit.text().strip().lower()
        rows = self.results.envelope_summary_rows(comp)
        shown = []
        for row in rows:
            gmax_txt = _fmt_gov(row["gov_max"])
            gmin_txt = _fmt_gov(row["gov_min"])
            if needle and needle not in f"{row['elem']} {gmax_txt} {gmin_txt}".lower():
                continue
            shown.append((row, gmax_txt, gmin_txt))
        self.env_table.setRowCount(len(shown))
        for r, (row, gmax_txt, gmin_txt) in enumerate(shown):
            self.env_table.setItem(r, 0, _ro_item(str(row["elem"]), Qt.AlignCenter, user=int(row["elem"])))
            self.env_table.setItem(r, 1, _ro_item(_fmt_comp(row["max"], comp)))
            self.env_table.setItem(r, 2, _ro_item(_fmt_comp(row["min"], comp)))
            self.env_table.setItem(r, 3, _ro_item(_fmt_comp(row["abs_peak"], comp)))
            self.env_table.setItem(r, 4, _ro_item(gmax_txt, Qt.AlignLeft | Qt.AlignVCenter))
            self.env_table.setItem(r, 5, _ro_item(gmin_txt, Qt.AlignLeft | Qt.AlignVCenter))
        if shown:
            self.env_table.selectRow(0)

    def _populate_reactions(self) -> None:
        tags = sorted(set(self.results.reaction_max) | set(self.results.reaction_min))
        self.react_table.setRowCount(len(tags))
        for r, tag in enumerate(tags):
            rmx = self.results.reaction_max.get(tag, [0.0] * 6)
            rmn = self.results.reaction_min.get(tag, [0.0] * 6)
            vals = [rmx[2], rmn[2], rmx[0], rmn[0], rmx[1], rmn[1]]
            self.react_table.setItem(r, 0, _ro_item(str(tag), Qt.AlignCenter))
            for c, v in enumerate(vals, start=1):
                self.react_table.setItem(r, c, _ro_item(fmt(UNITS.force(v), 3)))

    def _populate_displacements(self) -> None:
        tags = sorted(set(self.results.disp_max) | set(self.results.disp_min))
        self.disp_table.setRowCount(len(tags))
        for r, tag in enumerate(tags):
            dmx = self.results.disp_max.get(tag, [0.0] * 6)
            dmn = self.results.disp_min.get(tag, [0.0] * 6)
            vals = [dmx[2], dmn[2], dmx[0], dmn[0], dmx[1], dmn[1]]
            self.disp_table.setItem(r, 0, _ro_item(str(tag), Qt.AlignCenter))
            for c, v in enumerate(vals, start=1):
                self.disp_table.setItem(r, c, _ro_item(fmt(UNITS.length(v), 4)))

    # ------------------------------------------------------------- actions
    def _selected_elem_tag(self) -> Optional[int]:
        row = self.env_table.currentRow()
        if row < 0:
            if self.env_table.rowCount() == 0:
                return None
            row = 0
        it = self.env_table.item(row, 0)
        return int(it.data(Qt.UserRole)) if it is not None else None

    def _emit_plot(self) -> None:
        comp = str(self.comp_combo.currentData() or "My")
        self.plotEnvelopeRequested.emit(comp, "both")

    def _emit_truck(self, extreme: str) -> None:
        tag = self._selected_elem_tag()
        if tag is None:
            QMessageBox.information(self, "Moving Load Results", "Select an element row first.")
            return
        comp = str(self.comp_combo.currentData() or "My")
        self.showTruckRequested.emit(tag, comp, extreme)

    def _emit_export_static(self) -> None:
        tag = self._selected_elem_tag()
        if tag is None:
            QMessageBox.information(self, "Moving Load Results", "Select an element row first.")
            return
        comp = str(self.comp_combo.currentData() or "My")
        row = max(0, self.env_table.currentRow())
        mx_txt = self.env_table.item(row, 1).text() if self.env_table.item(row, 1) else "0"
        mn_txt = self.env_table.item(row, 2).text() if self.env_table.item(row, 2) else "0"
        try:
            extreme = "max" if abs(float(mx_txt.replace(",", ""))) >= abs(float(mn_txt.replace(",", ""))) else "min"
        except ValueError:
            extreme = "max"
        self.exportStaticRequested.emit(tag, comp, extreme)

    def _export_csv(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Export Moving Load Envelopes",
            f"moving_load_{self.results.case_name}.csv", "CSV files (*.csv)")
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            comp = str(self.comp_combo.currentData() or "My")
            unit = _comp_unit(comp)
            w.writerow(["# Moving Load Case", self.results.case_name, "Component", comp])
            w.writerow(["Elem", f"Max ({unit})", f"Min ({unit})", f"Abs Peak ({unit})",
                        "Governing Max", "Governing Min"])
            for row in self.results.envelope_summary_rows(comp):
                w.writerow([
                    row["elem"],
                    UNITS.moment(row["max"]) if comp in _MOMENT_COMPS else UNITS.force(row["max"]),
                    UNITS.moment(row["min"]) if comp in _MOMENT_COMPS else UNITS.force(row["min"]),
                    UNITS.moment(row["abs_peak"]) if comp in _MOMENT_COMPS else UNITS.force(row["abs_peak"]),
                    _fmt_gov(row["gov_max"]),
                    _fmt_gov(row["gov_min"]),
                ])
            w.writerow([])
            fu = UNITS.force_unit
            w.writerow(["Node", f"FZ Max ({fu})", f"FZ Min ({fu})",
                        f"FX Max ({fu})", f"FX Min ({fu})", f"FY Max ({fu})", f"FY Min ({fu})"])
            for tag in sorted(set(self.results.reaction_max) | set(self.results.reaction_min)):
                rmx = self.results.reaction_max.get(tag, [0.0] * 6)
                rmn = self.results.reaction_min.get(tag, [0.0] * 6)
                w.writerow([tag, UNITS.force(rmx[2]), UNITS.force(rmn[2]),
                            UNITS.force(rmx[0]), UNITS.force(rmn[0]),
                            UNITS.force(rmx[1]), UNITS.force(rmn[1])])
