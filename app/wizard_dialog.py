"""Parameter dialogs for the structure wizards."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QLineEdit

from .dialogs import BaseDialog, hint, int_spin, spin
from .model import Project
from .units import UNITS
from .wizards import WIZARDS


class StructureWizard(BaseDialog):
    """Parameter dialog for one of the structure templates."""

    def __init__(self, project: Project, kind: str, parent=None) -> None:
        title, subtitle = WIZARDS[kind]
        super().__init__(title, parent, 460)
        self.project = project
        self.kind = kind
        self.body.addWidget(hint(subtitle))
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)

        self.material = self._combo(project.materials, "No materials")
        form.addRow("Material", self.material)

        if kind in ("frame2d", "frame3d"):
            self.bays_x = int_spin(3, 1, 50)
            self.bays_y = int_spin(2, 1, 50)
            self.bay_width = self._length(6000.0, "Bay width X")
            self.bay_depth = self._length(6000.0, "Bay width Y")
            self.storeys = int_spin(3, 1, 100)
            self.storey_height = self._length(3500.0, "Storey height")
            self.col_section = self._combo(project.sections, "No sections")
            self.beam_section = self._combo(project.sections, "No sections",
                                            prefer=1)
            form.addRow("Bays X", self.bays_x)
            if kind == "frame3d":
                form.addRow("Bays Y", self.bays_y)
            form.addRow("Bay width X", self.bay_width)
            if kind == "frame3d":
                form.addRow("Bay width Y", self.bay_depth)
            form.addRow("Storeys", self.storeys)
            form.addRow("Storey height", self.storey_height)
            form.addRow("Column section", self.col_section)
            form.addRow("Beam section", self.beam_section)
        elif kind in ("truss2d", "truss3d"):
            self.panels = int_spin(6, 1, 60)
            self.panel_width = self._length(4000.0, "Panel width")
            self.height = self._length(4000.0, "Truss height")
            self.width = self._length(4000.0, "Truss width")
            self.section = self._combo(project.sections, "No sections", prefer=1)
            form.addRow("Panels", self.panels)
            form.addRow("Panel width", self.panel_width)
            form.addRow("Truss height", self.height)
            if kind == "truss3d":
                form.addRow("Truss width", self.width)
            form.addRow("Section", self.section)
        elif kind == "solid_block":
            self.solid_kind = QComboBox()
            self.solid_kind.addItem("3D Brick (stdBrick, 8 nodes)", "brick")
            self.solid_kind.addItem("3D Brick (bbarBrick, 8 nodes)", "bbar_brick")
            self.solid_kind.addItem("3D Brick (SSPbrick, 8 nodes)", "ssp_brick")
            self.solid_kind.addItem("3D Tetrahedron (FourNodeTetrahedron, 4 nodes)", "tet")
            self.lx = self._length(4000.0, "Block length X")
            self.ly = self._length(2000.0, "Block width Y")
            self.lz = self._length(2000.0, "Block height Z")
            self.nx = int_spin(4, 1, 30)
            self.ny = int_spin(2, 1, 30)
            self.nz = int_spin(2, 1, 30)
            self.base_support = QComboBox()
            self.base_support.addItem("Fixed base (Z = 0)", "fixed")
            self.base_support.addItem("No supports", "none")
            form.addRow("Element type", self.solid_kind)
            form.addRow("Length X", self.lx)
            form.addRow("Width Y", self.ly)
            form.addRow("Height Z", self.lz)
            form.addRow("Divisions X", self.nx)
            form.addRow("Divisions Y", self.ny)
            form.addRow("Divisions Z", self.nz)
            form.addRow("Base boundary", self.base_support)
        else:
            self.spans = int_spin(3, 1, 20)
            self.span_length = self._length(30000.0, "Span length")
            self.span_lengths_edit = QLineEdit()
            self.span_lengths_edit.setPlaceholderText("Optional, e.g. 24, 32, 24 (overrides uniform spans)")
            self.width = self._length(12000.0, "Deck width")
            self.girders = int_spin(5, 1, 20)
            self.cross_spacing = self._length(5000.0, "Cross-beam spacing")
            self.skew_deg = spin(0.0, -60.0, 60.0, 1, 5.0, "deg")
            self.crest_sag = spin(0.0, -UNITS.length(50000.0), UNITS.length(50000.0),
                                  UNITS.length_decimals, UNITS.length(100.0), UNITS.length_unit)
            self.overhang = spin(0.0, 0.0, UNITS.length(5000.0),
                                 UNITS.length_decimals, UNITS.length(100.0), UNITS.length_unit)
            self.include_deck = QCheckBox("Generate composite ShellDKGQ deck")
            self.include_deck.setChecked(True)
            self.deck_thickness = self._length(225.0, "Deck thickness")
            self.auto_live_load = QCheckBox("Auto-generate traffic lanes & moving load case")
            self.auto_live_load.setChecked(True)
            self.num_lanes = int_spin(2, 1, 8)
            self.vehicle_preset = QComboBox()
            for vname in ("CL-625", "BCL-625", "CL-800"):
                self.vehicle_preset.addItem(vname, vname)
            self.generate_combos = QCheckBox("Generate CSA S6-19 bridge load combinations")
            self.generate_combos.setChecked(True)
            self.girder_section = self._combo(project.sections, "No sections",
                                              prefer=1)
            self.cross_section = self._combo(project.sections, "No sections")
            form.addRow("Spans", self.spans)
            form.addRow("Span length", self.span_length)
            form.addRow(f"Custom spans ({UNITS.length_unit})", self.span_lengths_edit)
            form.addRow("Deck width", self.width)
            form.addRow("Deck overhang (each side)", self.overhang)
            form.addRow("Girders", self.girders)
            form.addRow("Cross-beam spacing", self.cross_spacing)
            form.addRow("Skew angle", self.skew_deg)
            form.addRow("Vertical curve rise/sag", self.crest_sag)
            form.addRow("Girder section", self.girder_section)
            form.addRow("Cross-beam section", self.cross_section)
            form.addRow("", self.include_deck)
            form.addRow("Deck thickness", self.deck_thickness)
            form.addRow("", self.auto_live_load)
            form.addRow("Traffic lanes", self.num_lanes)
            form.addRow("Design vehicle", self.vehicle_preset)
            form.addRow("", self.generate_combos)

        self.body.addLayout(form)
        self.body.addWidget(hint(
            "Nodes, elements and supports are created for the current project. "
            "Material and section choices are taken from the libraries."))
        self.buttons("Generate")

    def _combo(self, items: dict, empty: str, prefer: int = 0) -> QComboBox:
        combo = QComboBox()
        for tag, item in sorted(items.items()):
            combo.addItem(f"{tag}   {item.name}", tag)
        if combo.count() == 0:
            combo.addItem(empty, 0)
        else:
            combo.setCurrentIndex(min(prefer, combo.count() - 1))
        return combo

    @staticmethod
    def _length(value_mm: float, tip: str):
        w = spin(UNITS.length(value_mm), 1e-6, 1e12, UNITS.length_decimals,
                 UNITS.length(1000.0), UNITS.length_unit)
        w.setToolTip(tip)
        return w

    def spec(self) -> dict:
        spec = {
            "kind": self.kind,
            "mat": int(self.material.currentData() or 0),
        }
        if self.kind in ("frame2d", "frame3d"):
            spec.update({
                "bays_x": self.bays_x.value(),
                "bays_y": self.bays_y.value() if self.kind == "frame3d" else 0,
                "bay_width": UNITS.length_base(self.bay_width.value()),
                "bay_depth": (UNITS.length_base(self.bay_depth.value())
                              if self.kind == "frame3d" else 0.0),
                "storeys": self.storeys.value(),
                "storey_height": UNITS.length_base(self.storey_height.value()),
                "col_sec": int(self.col_section.currentData() or 0),
                "beam_sec": int(self.beam_section.currentData() or 0),
            })
        elif self.kind in ("truss2d", "truss3d"):
            spec.update({
                "panels": self.panels.value(),
                "panel_width": UNITS.length_base(self.panel_width.value()),
                "height": UNITS.length_base(self.height.value()),
                "width": (UNITS.length_base(self.width.value())
                          if self.kind == "truss3d" else 0.0),
                "sec": int(self.section.currentData() or 0),
            })
        elif self.kind == "solid_block":
            spec.update({
                "solid_kind": str(self.solid_kind.currentData() or "brick"),
                "lx": UNITS.length_base(self.lx.value()),
                "ly": UNITS.length_base(self.ly.value()),
                "lz": UNITS.length_base(self.lz.value()),
                "nx": self.nx.value(),
                "ny": self.ny.value(),
                "nz": self.nz.value(),
                "base_support": str(self.base_support.currentData() or "fixed"),
            })
        else:
            custom_spans = None
            raw_txt = self.span_lengths_edit.text().strip()
            if raw_txt:
                parts = [tok.strip() for tok in raw_txt.replace(";", ",").split(",") if tok.strip()]
                parsed = []
                for tok in parts:
                    try:
                        val = float(tok)
                        if val > 0:
                            parsed.append(UNITS.length_base(val))
                    except ValueError:
                        pass
                if parsed:
                    custom_spans = parsed
            spec.update({
                "spans": len(custom_spans) if custom_spans else self.spans.value(),
                "span_length": UNITS.length_base(self.span_length.value()),
                "span_lengths": custom_spans,
                "width": UNITS.length_base(self.width.value()),
                "girders": self.girders.value(),
                "cross_spacing": UNITS.length_base(self.cross_spacing.value()),
                "skew_deg": float(self.skew_deg.value()),
                "crest_sag_mm": UNITS.length_base(self.crest_sag.value()),
                "overhang_mm": UNITS.length_base(self.overhang.value()),
                "girder_sec": int(self.girder_section.currentData() or 0),
                "cross_sec": int(self.cross_section.currentData() or 0),
                "include_deck": bool(self.include_deck.isChecked()),
                "deck_thickness": UNITS.length_base(self.deck_thickness.value()),
                "deck_shell_type": "ShellDKGQ",
                "auto_live_load": bool(self.auto_live_load.isChecked()),
                "num_lanes": int(self.num_lanes.value()),
                "vehicle_preset": str(self.vehicle_preset.currentData() or "CL-625"),
                "generate_combos": bool(self.generate_combos.isChecked()),
            })
        return spec
