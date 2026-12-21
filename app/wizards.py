"""Structure wizards: frame, truss and girder-bridge templates."""

from __future__ import annotations

import math
from typing import Dict, List, Tuple

from .model import (BRICK_KINDS, Element, Lane, LiveLoadCase, LiveLoadSubCase,
                    Node, Project, Vehicle)

WIZARDS = {
    "frame2d": ("2D Frame", "Moment frame in the X-Z plane."),
    "frame3d": ("3D Frame", "Moment frame with bays in X and Y."),
    "truss2d": ("2D Truss", "Simply supported planar truss with parallel chords."),
    "truss3d": ("3D Truss", "Rectangular space truss with four chords."),
    "bridge": ("Girder Bridge", "Multi-span concrete or steel girder bridge grillage."),
    "solid_block": ("3D Solid Block", "Meshed 3D solid block using 8-node bricks or 4-node tetrahedra."),
}


class _Builder:
    """Appends nodes, beams and supports to a project with fresh tags."""

    def __init__(self, project: Project) -> None:
        self.p = project
        self._next_node_tag = project.next_node()
        self._next_element_tag = project.next_element()
        self.nodes: Dict[Tuple[float, float, float], int] = {}
        self.node_count = 0
        self.element_count = 0

    def node(self, x: float, y: float, z: float) -> int:
        key = (round(x, 3), round(y, 3), round(z, 3))
        tag = self.nodes.get(key)
        if tag is not None:
            return tag
        tag = self._next_node_tag
        self._next_node_tag += 1
        self.p.nodes[tag] = Node(tag, x, y, z)
        self.nodes[key] = tag
        self.node_count += 1
        return tag

    def beam(self, i: int, j: int, mat: int, sec: int,
             vecxz: List[float] | None, kind: str = "beam") -> None:
        tag = self._next_element_tag
        self._next_element_tag += 1
        self.p.elements[tag] = Element(tag, kind, [i, j], mat, sec,
                                       list(vecxz) if vecxz else None)
        self.element_count += 1

    def shell(self, nodes: List[int], mat: int, sec: int,
              thickness: float = 225.0, shell_type: str = "ShellDKGQ") -> int:
        tag = self._next_element_tag
        self._next_element_tag += 1
        self.p.elements[tag] = Element(
            tag, "shell", list(nodes), mat, sec, None,
            thickness=float(thickness), shell_type=str(shell_type or "ShellDKGQ"))
        self.element_count += 1
        return tag

    def solid(self, nodes: List[int], mat: int, sec: int, kind: str) -> None:
        tag = self._next_element_tag
        self._next_element_tag += 1
        self.p.elements[tag] = Element(tag, kind, list(nodes), mat, sec, None)
        self.element_count += 1

    def support(self, tag: int, dx=False, dy=False, dz=False,
                rx=False, ry=False, rz=False) -> None:
        self.p.nodes[tag].support = [dx, dy, dz, rx, ry, rz]


def _frame(p: Project, b: _Builder, spec: dict) -> None:
    bw = spec["bay_width"]
    bd = spec["bay_depth"]
    sh = spec["storey_height"]
    xs = [i * bw for i in range(spec["bays_x"] + 1)]
    ys = [j * bd for j in range(spec["bays_y"] + 1)]
    zs = [k * sh for k in range(spec["storeys"] + 1)]
    mat = spec["mat"]
    col, beam = spec["col_sec"], spec["beam_sec"]

    for x in xs:
        for y in ys:
            for k in range(len(zs) - 1):
                b.beam(b.node(x, y, zs[k]), b.node(x, y, zs[k + 1]),
                       mat, col, [1.0, 0.0, 0.0])
    for z in zs[1:]:
        for y in ys:
            for a, c in zip(xs, xs[1:]):
                b.beam(b.node(a, y, z), b.node(c, y, z), mat, beam, [0.0, 0.0, 1.0])
        for x in xs:
            for a, c in zip(ys, ys[1:]):
                b.beam(b.node(x, a, z), b.node(x, c, z), mat, beam, [0.0, 0.0, 1.0])
    for x in xs:
        for y in ys:
            b.support(b.node(x, y, 0.0), True, True, True, True, True, True)


def _planar_truss(b: _Builder, xs: List[float], y: float, height: float,
                  mat: int, sec: int) -> None:
    bottom = [b.node(x, y, 0.0) for x in xs]
    top = [b.node(x, y, height) for x in xs]
    n = len(xs) - 1
    for i in range(n):
        b.beam(bottom[i], bottom[i + 1], mat, sec, None, "truss")
        b.beam(top[i], top[i + 1], mat, sec, None, "truss")
    for i in range(n + 1):
        b.beam(bottom[i], top[i], mat, sec, None, "truss")
    for i in range(n):
        if i < n / 2:
            b.beam(bottom[i], top[i + 1], mat, sec, None, "truss")
        else:
            b.beam(top[i], bottom[i + 1], mat, sec, None, "truss")


def _truss(p: Project, b: _Builder, spec: dict) -> None:
    xs = [i * spec["panel_width"] for i in range(spec["panels"] + 1)]
    height = spec["height"]
    mat, sec = spec["mat"], spec["sec"]
    _planar_truss(b, xs, 0.0, height, mat, sec)

    if spec["kind"] == "truss3d":
        width = spec["width"]
        _planar_truss(b, xs, width, height, mat, sec)
        for x in xs:
            b.beam(b.node(x, 0.0, 0.0), b.node(x, width, 0.0), mat, sec, None, "truss")
            b.beam(b.node(x, 0.0, height), b.node(x, width, height),
                   mat, sec, None, "truss")
        for i in range(len(xs) - 1):
            b.beam(b.node(xs[i], 0.0, 0.0), b.node(xs[i + 1], width, 0.0),
                   mat, sec, None, "truss")
            b.beam(b.node(xs[i + 1], 0.0, 0.0), b.node(xs[i], width, 0.0),
                   mat, sec, None, "truss")
            b.beam(b.node(xs[i], 0.0, height), b.node(xs[i + 1], width, height),
                   mat, sec, None, "truss")
            b.beam(b.node(xs[i + 1], 0.0, height), b.node(xs[i], width, height),
                   mat, sec, None, "truss")
        b.support(b.node(xs[0], 0.0, 0.0), True, True, True)
        b.support(b.node(xs[0], width, 0.0), False, True, True)
        b.support(b.node(xs[-1], 0.0, 0.0), True, False, True)
        b.support(b.node(xs[-1], width, 0.0), False, False, True)
    else:
        b.support(b.node(xs[0], 0.0, 0.0), True, True, True)
        b.support(b.node(xs[-1], 0.0, 0.0), False, True, True)
    planar = spec["kind"] == "truss2d"
    for tag in b.nodes.values():
        node = p.nodes[tag]
        node.support = [node.support[0], node.support[1] or planar,
                        node.support[2], True, True, True]


def _bridge(p: Project, b: _Builder, spec: dict) -> None:
    spans = max(1, int(spec.get("spans", 1)))
    raw_lengths = spec.get("span_lengths")
    if raw_lengths and isinstance(raw_lengths, (list, tuple)):
        span_lengths = [max(1.0, float(v)) for v in raw_lengths]
        spans = len(span_lengths)
    else:
        span_lengths = [max(1.0, float(spec.get("span_length", 30000.0)))] * spans
    total_len = sum(span_lengths)
    width = max(1.0, float(spec.get("width", 12000.0)))
    girders = max(1, int(spec.get("girders", 5)))
    spacing = max(1.0, float(spec.get("cross_spacing", 5000.0)))
    mat = int(spec["mat"])
    skew_deg = float(spec.get("skew_deg", 0.0) or 0.0)
    skew_tan = math.tan(math.radians(max(-60.0, min(60.0, skew_deg))))
    crest_sag = float(spec.get("crest_sag_mm", 0.0) or 0.0)
    overhang = max(0.0, float(spec.get("overhang_mm", 0.0) or 0.0))
    include_deck = bool(spec.get("include_deck", False))
    deck_thickness = max(10.0, float(spec.get("deck_thickness", 225.0) or 225.0))
    deck_shell_type = str(spec.get("deck_shell_type") or "ShellDKGQ")
    auto_live_load = bool(spec.get("auto_live_load", False))
    num_lanes = max(1, int(spec.get("num_lanes", 2) or 2))
    vehicle_preset = str(spec.get("vehicle_preset") or "CL-625")
    generate_combos = bool(spec.get("generate_combos", False))

    if girders == 1:
        ys = [0.5 * width]
    else:
        ys = [j * width / (girders - 1) for j in range(girders)]
    y_center = 0.5 * width

    pier_xs: List[float] = [0.0]
    acc = 0.0
    for sl in span_lengths:
        acc += sl
        pier_xs.append(round(acc, 6))

    xs: List[float] = [0.0]
    for s_start, sl in zip(pier_xs[:-1], span_lengths):
        parts = max(1, math.ceil(sl / max(spacing, 1e-6)))
        for i in range(1, parts + 1):
            xs.append(round(s_start + i * sl / parts, 6))
    xs = sorted(set(xs))

    def _xyz(x_base: float, y_val: float):
        u = (x_base / total_len) if total_len > 1e-6 else 0.0
        z_val = 4.0 * crest_sag * u * (1.0 - u)
        x_val = x_base + (y_val - y_center) * skew_tan
        return (x_val, y_val, z_val)

    for y in ys:
        for a, c in zip(xs, xs[1:]):
            p1 = _xyz(a, y)
            p2 = _xyz(c, y)
            b.beam(b.node(*p1), b.node(*p2),
                   mat, spec["girder_sec"], [0.0, 0.0, 1.0])
    for x in xs:
        for a, c in zip(ys, ys[1:]):
            p1 = _xyz(x, a)
            p2 = _xyz(x, c)
            b.beam(b.node(*p1), b.node(*p2),
                   mat, spec["cross_sec"], [0.0, 0.0, 1.0])

    if include_deck:
        deck_ys = list(ys)
        if overhang > 1e-3:
            deck_ys = [ys[0] - overhang] + deck_ys + [ys[-1] + overhang]
        for a, c in zip(xs, xs[1:]):
            for ya, yb in zip(deck_ys, deck_ys[1:]):
                n0 = b.node(*_xyz(a, ya))
                n1 = b.node(*_xyz(c, ya))
                n2 = b.node(*_xyz(c, yb))
                n3 = b.node(*_xyz(a, yb))
                b.shell([n0, n1, n2, n3], mat, spec["girder_sec"],
                        thickness=deck_thickness, shell_type=deck_shell_type)

    supports = sorted(set(pier_xs))
    for x in supports:
        for y in ys:
            b.support(b.node(*_xyz(x, y)), False, False, True)
        if x == 0.0:
            b.support(b.node(*_xyz(x, ys[0])), True, True, True)
        else:
            b.support(b.node(*_xyz(x, ys[0])), False, True, True)

    if auto_live_load:
        from .live_load import VEHICLE_PRESETS, preset_axles
        preset = vehicle_preset if vehicle_preset in VEHICLE_PRESETS else "CL-625"
        axles = [(a.load, a.spacing) for a in preset_axles(preset)]
        vtag = max(p.vehicles, default=0) + 1
        p.vehicles[vtag] = Vehicle(
            tag=vtag, name=preset, model=preset, axles=axles,
            wheel_gauge=1800.0, clearance_width=3000.0,
            lane_udl=9.0, lane_truck_factor=0.80,
            variable_axle=2 if preset == "BCL-625" else None,
        )
        lane_width = 3500.0 if (width + 2.0 * overhang) >= num_lanes * 3500.0 else (width + 2.0 * overhang) / num_lanes
        total_deck_w = width + 2.0 * overhang
        spine_pts = [_xyz(x, y_center) for x in xs]
        lane_tags: List[int] = []
        dist_mode = "direct_3d" if include_deck else "lever_rule"
        for k in range(num_lanes):
            # Evenly distribute lanes transversely across the deck width
            offset = -0.5 * total_deck_w + (k + 0.5) * (total_deck_w / num_lanes)
            ltag = max(p.lanes, default=0) + 1
            p.lanes[ltag] = Lane(
                tag=ltag,
                name=f"Lane {k + 1}",
                start=spine_pts[0],
                end=spine_pts[-1],
                offset=offset,
                width=lane_width,
                points=list(spine_pts),
                wheel_spacing=1800.0,
                direction_mode="both",
                distribution_mode=dist_mode,
            )
            lane_tags.append(ltag)
        p.live_load_cases["LL_CSA"] = LiveLoadCase(
            name="LL_CSA",
            vehicle_tag=vtag,
            lane_tag=lane_tags[0],
            lane_udl=9.0,
            subcases=[LiveLoadSubCase(
                vehicle_tag=vtag,
                lane_tags=lane_tags,
                scale_factor=1.0,
                min_loaded=1,
                max_loaded=len(lane_tags),
            )],
            load_mode="envelope",
            scale_factor=1.0,
            solver_mode="3d_opensees",
            sweep_increment=1.0,
        )

    if generate_combos:
        from .opsgen import generate_bridge_s6_19_combos
        generate_bridge_s6_19_combos(p)


def _solid_block(p: Project, b: _Builder, spec: dict) -> None:
    nx = max(1, int(spec.get("nx", 4)))
    ny = max(1, int(spec.get("ny", 2)))
    nz = max(1, int(spec.get("nz", 2)))
    lx = max(float(spec.get("lx", 4000.0)), 1e-6)
    ly = max(float(spec.get("ly", 2000.0)), 1e-6)
    lz = max(float(spec.get("lz", 2000.0)), 1e-6)
    mat = int(spec.get("mat", 1))
    sec = next(iter(p.sections), 1)
    solid_kind = str(spec.get("solid_kind", "brick"))
    base_support = str(spec.get("base_support", "fixed"))

    xs = [i * lx / nx for i in range(nx + 1)]
    ys = [j * ly / ny for j in range(ny + 1)]
    zs = [k * lz / nz for k in range(nz + 1)]
    grid = [[[b.node(x, y, z) for z in zs] for y in ys] for x in xs]

    for ix in range(nx):
        for iy in range(ny):
            for iz in range(nz):
                n0 = grid[ix][iy][iz]
                n1 = grid[ix + 1][iy][iz]
                n2 = grid[ix + 1][iy + 1][iz]
                n3 = grid[ix][iy + 1][iz]
                n4 = grid[ix][iy][iz + 1]
                n5 = grid[ix + 1][iy][iz + 1]
                n6 = grid[ix + 1][iy + 1][iz + 1]
                n7 = grid[ix][iy + 1][iz + 1]
                if solid_kind in BRICK_KINDS:
                    b.solid([n0, n1, n2, n3, n4, n5, n6, n7], mat, sec, solid_kind)
                else:
                    if (ix + iy + iz) % 2 == 0:
                        tets = (
                            (n0, n1, n3, n4),
                            (n1, n2, n3, n6),
                            (n1, n4, n5, n6),
                            (n3, n4, n6, n7),
                            (n1, n3, n4, n6),
                        )
                    else:
                        tets = (
                            (n0, n1, n2, n5),
                            (n0, n2, n3, n7),
                            (n0, n4, n5, n7),
                            (n2, n5, n6, n7),
                            (n0, n5, n2, n7),
                        )
                    for tet in tets:
                        b.solid(list(tet), mat, sec, "tet")

    if base_support == "fixed":
        for ix in range(nx + 1):
            for iy in range(ny + 1):
                b.support(grid[ix][iy][0], True, True, True)


def generate(project: Project, spec: dict) -> Tuple[int, int]:
    """Create the wizard geometry in ``project``; returns node, element counts."""
    b = _Builder(project)
    if spec["kind"] in ("frame2d", "frame3d"):
        _frame(project, b, spec)
    elif spec["kind"] in ("truss2d", "truss3d"):
        _truss(project, b, spec)
    elif spec["kind"] == "solid_block":
        _solid_block(project, b, spec)
    else:
        _bridge(project, b, spec)
    if "DL" in project.cases:
        project.self_weight.setdefault("DL", 1.0)
    return b.node_count, b.element_count
