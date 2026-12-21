"""OpenSees-backed shell meshing, solid meshing, and 3D line intersection tools."""

from __future__ import annotations

import math
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .model import (
    BRICK_KINDS,
    Element,
    ElementLoad,
    Node,
    Project,
    SHELL_QUAD_TYPES,
    SHELL_TRI_TYPES,
    SHELL_TYPES,
    SOLID_KINDS,
    SOLID_OPENSEES,
    TET_KINDS,
    flip_solid_nodes,
)

Vec3 = Tuple[float, float, float]

LINE_ELEMENT_KINDS = ("beam", "truss", "cable", "force_beam", "disp_beam")


# --------------------------------------------------------------------------- #
# 3D geometry helpers
# --------------------------------------------------------------------------- #
def _sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _scale(a: Vec3, s: float) -> Vec3:
    return (a[0] * s, a[1] * s, a[2] * s)


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a: Vec3, b: Vec3) -> Vec3:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _norm(a: Vec3) -> float:
    return math.sqrt(_dot(a, a))


def _unit(a: Vec3) -> Vec3:
    n = _norm(a)
    if n <= 1e-12:
        return (1.0, 0.0, 0.0)
    return (a[0] / n, a[1] / n, a[2] / n)


def _local_plane(points: Sequence[Vec3]) -> Tuple[Vec3, Vec3, Vec3, Vec3]:
    """Return (origin, ex, ey, normal) for a planar 3D polygon."""
    p0 = points[0]
    ex = _unit(_sub(points[1], p0))
    normal = (0.0, 0.0, 1.0)
    for pt in points[2:]:
        c = _cross(_sub(points[1], p0), _sub(pt, p0))
        if _norm(c) > 1e-9:
            normal = _unit(c)
            break
    ey = _unit(_cross(normal, ex))
    return p0, ex, ey, normal


class _NodeMerger:
    """Reuse existing nodes within tolerance when inserting meshed nodes."""

    def __init__(self, project: Project, tol: float = 1e-2) -> None:
        self.project = project
        self.tol = max(float(tol), 1e-6)
        self.inv = 1.0 / max(self.tol * 2.0, 1e-6)
        self.buckets: Dict[Tuple[int, int, int], List[int]] = {}
        self.created_nodes: List[int] = []
        for tag, n in project.nodes.items():
            self._index(tag, n.xyz)

    def _cell(self, xyz: Vec3) -> Tuple[int, int, int]:
        return (
            int(math.floor(xyz[0] * self.inv)),
            int(math.floor(xyz[1] * self.inv)),
            int(math.floor(xyz[2] * self.inv)),
        )

    def _index(self, tag: int, xyz: Vec3) -> None:
        self.buckets.setdefault(self._cell(xyz), []).append(tag)

    def get_or_create(self, xyz: Vec3) -> int:
        cx, cy, cz = self._cell(xyz)
        best_tag = None
        best_d = self.tol
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for tag in self.buckets.get((cx + dx, cy + dy, cz + dz), ()):
                        n = self.project.nodes.get(tag)
                        if n is None:
                            continue
                        d = math.dist(n.xyz, xyz)
                        if d <= best_d:
                            best_d = d
                            best_tag = tag
        if best_tag is not None:
            return best_tag
        tag = self.project.next_node()
        self.project.nodes[tag] = Node(tag, float(xyz[0]), float(xyz[1]), float(xyz[2]))
        self._index(tag, xyz)
        self.created_nodes.append(tag)
        return tag


# --------------------------------------------------------------------------- #
# Line-element intermediate nodes & 3D segment intersection
# --------------------------------------------------------------------------- #
def intermediate_nodes_on_segment(
    project: Project,
    start: int,
    end: int,
    tol: Optional[float] = None,
) -> List[int]:
    """Return existing node tags strictly on the 3D segment ``start -> end``, ordered by t."""
    if start not in project.nodes or end not in project.nodes or start == end:
        return []
    p0 = project.node_xyz(start)
    p1 = project.node_xyz(end)
    v = _sub(p1, p0)
    length = _norm(v)
    if length <= 1e-9:
        return []
    eps = max(1e-2, 1e-5 * length) if tol is None else max(float(tol), 1e-6)
    inv_l2 = 1.0 / (length * length)
    found: List[Tuple[float, int]] = []
    for tag, n in project.nodes.items():
        if tag == start or tag == end:
            continue
        w = _sub(n.xyz, p0)
        t = _dot(w, v) * inv_l2
        if t * length <= eps or (1.0 - t) * length <= eps:
            continue
        proj = _add(p0, _scale(v, t))
        if math.dist(n.xyz, proj) <= eps:
            found.append((t, tag))
    found.sort(key=lambda item: item[0])
    return [tag for _t, tag in found]


def _segment_segment_intersection(
    a0: Vec3, a1: Vec3, b0: Vec3, b1: Vec3, tol: float
) -> Optional[Tuple[float, float, Vec3]]:
    """Return ``(s, t, point)`` if 3D segments intersect within ``tol`` (non-parallel)."""
    u = _sub(a1, a0)
    v = _sub(b1, b0)
    w = _sub(a0, b0)
    a = _dot(u, u)
    b = _dot(u, v)
    c = _dot(v, v)
    d = _dot(u, w)
    e = _dot(v, w)
    denom = a * c - b * b
    if a <= 1e-12 or c <= 1e-12:
        return None
    if denom <= 1e-12 * a * c:
        return None  # parallel or collinear; handled separately
    s = (b * e - c * d) / denom
    t = (a * e - b * d) / denom
    la = math.sqrt(a)
    lb = math.sqrt(c)
    s_tol = tol / la
    t_tol = tol / lb
    if s < -s_tol or s > 1.0 + s_tol or t < -t_tol or t > 1.0 + t_tol:
        return None
    s_clamped = min(max(s, 0.0), 1.0)
    t_clamped = min(max(t, 0.0), 1.0)
    pa = _add(a0, _scale(u, s_clamped))
    pb = _add(b0, _scale(v, t_clamped))
    if math.dist(pa, pb) > tol:
        return None
    mid = (0.5 * (pa[0] + pb[0]), 0.5 * (pa[1] + pb[1]), 0.5 * (pa[2] + pb[2]))
    return s_clamped, t_clamped, mid


def _point_param_on_segment(pt: Vec3, a0: Vec3, a1: Vec3, tol: float) -> Optional[float]:
    v = _sub(a1, a0)
    l2 = _dot(v, v)
    if l2 <= 1e-12:
        return None
    length = math.sqrt(l2)
    t = _dot(_sub(pt, a0), v) / l2
    if t * length <= tol or (1.0 - t) * length <= tol:
        return None
    proj = _add(a0, _scale(v, t))
    if math.dist(pt, proj) <= tol:
        return t
    return None


def _split_element_at_chain(
    project: Project,
    elem_tag: int,
    chain: List[int],
) -> List[int]:
    """Replace 2-node element ``elem_tag`` with segments along ``chain`` preserving loads."""
    e = project.elements[elem_tag]
    p0 = project.node_xyz(chain[0])
    total = max(project.element_length(e), 1e-9)
    fracs = [0.0]
    for node_tag in chain[1:-1]:
        fracs.append(min(max(math.dist(p0, project.node_xyz(node_tag)) / total, 0.0), 1.0))
    fracs.append(1.0)

    loads = [ld for ld in project.elem_loads if ld.elem == elem_tag]
    new_tags: List[int] = []
    for i in range(len(chain) - 1):
        new_tag = project.next_element()
        project.elements[new_tag] = Element(
            new_tag, e.kind, [chain[i], chain[i + 1]], e.mat, e.sec,
            list(e.vecxz) if e.vecxz else None, e.thickness, e.group,
            e.behavior, dict(e.device), e.integration, e.integration_points,
            e.shell_type,
        )
        new_tags.append(new_tag)

    project.elements.pop(elem_tag, None)
    project.elem_loads = [ld for ld in project.elem_loads if ld.elem != elem_tag]

    for load in loads:
        if load.kind == "point":
            pos = min(max(float(load.position), 0.0), 1.0)
            idx = len(new_tags) - 1
            for i in range(len(new_tags)):
                if pos <= fracs[i + 1] + 1e-9:
                    idx = i
                    break
            span = max(fracs[idx + 1] - fracs[idx], 1e-9)
            local = min(max((pos - fracs[idx]) / span, 0.0), 1.0)
            project.elem_loads.append(ElementLoad(
                project.next_load(), new_tags[idx], load.case, "point",
                load.direction, load.value, load.value2, local, False))
            continue
        trapezoid = bool(load.trapezoid)
        for i, new_tag in enumerate(new_tags):
            start_v = load.value
            end_v = load.value2
            if trapezoid:
                f0, f1 = fracs[i], fracs[i + 1]
                start_v = load.value + (load.value2 - load.value) * f0
                end_v = load.value + (load.value2 - load.value) * f1
            project.elem_loads.append(ElementLoad(
                project.next_load(), new_tag, load.case, "uniform",
                load.direction, start_v, end_v, load.position, trapezoid))

    # Update structure groups, hinge assignments & traffic lane chains cleanly
    for gname, members in project.structure_groups.items():
        if elem_tag in members:
            updated = [m for m in members if m != elem_tag] + new_tags
            project.structure_groups[gname] = sorted(set(updated))
    if elem_tag in project.hinge_assignments:
        hinge = project.hinge_assignments.pop(elem_tag)
        for new_tag in new_tags:
            project.hinge_assignments[new_tag] = hinge
    for lane in project.lanes.values():
        if elem_tag in lane.element_tags:
            idx = lane.element_tags.index(elem_tag)
            p_prev = project.node_xyz(chain[0])
            ordered = list(new_tags)
            if idx > 0 and lane.element_tags[idx - 1] in project.elements:
                prev_e = project.elements[lane.element_tags[idx - 1]]
                if set(prev_e.nodes) & set(project.elements[new_tags[-1]].nodes):
                    ordered.reverse()
            elif idx + 1 < len(lane.element_tags) and lane.element_tags[idx + 1] in project.elements:
                nxt_e = project.elements[lane.element_tags[idx + 1]]
                if set(nxt_e.nodes) & set(project.elements[new_tags[0]].nodes):
                    ordered.reverse()
            lane.element_tags = (
                lane.element_tags[:idx] + ordered + lane.element_tags[idx + 1:]
            )
        if elem_tag in lane.distribution_elements:
            updated = [m for m in lane.distribution_elements if m != elem_tag] + new_tags
            lane.distribution_elements = sorted(set(updated))

    return new_tags


def intersect_line_elements(
    project: Project,
    elem_tags: Sequence[int],
    tol: Optional[float] = None,
) -> Tuple[List[int], List[int], List[int]]:
    """Find 3D intersections among selected line elements, insert nodes, and split elements.

    Returns ``(new_node_tags, split_original_elem_tags, created_elem_tags)``.
    """
    eligible: List[int] = []
    for tag in sorted(set(int(t) for t in elem_tags)):
        e = project.elements.get(tag)
        if (e is not None and e.kind in LINE_ELEMENT_KINDS and len(e.nodes) == 2
                and all(n in project.nodes for n in e.nodes)
                and project.element_length(e) > 1e-9):
            eligible.append(tag)
    if len(eligible) < 2:
        return [], [], []

    lengths = {t: project.element_length(project.elements[t]) for t in eligible}
    max_len = max(lengths.values(), default=1.0)
    eps = max(1e-2, 1e-5 * max_len) if tol is None else max(float(tol), 1e-6)

    merger = _NodeMerger(project, tol=eps)
    splits: Dict[int, List[Tuple[float, int]]] = {t: [] for t in eligible}

    for i in range(len(eligible)):
        t1 = eligible[i]
        e1 = project.elements[t1]
        a0, a1 = project.node_xyz(e1.nodes[0]), project.node_xyz(e1.nodes[1])
        l1 = lengths[t1]
        for j in range(i + 1, len(eligible)):
            t2 = eligible[j]
            e2 = project.elements[t2]
            if set(e1.nodes) & set(e2.nodes):
                continue
            b0, b1 = project.node_xyz(e2.nodes[0]), project.node_xyz(e2.nodes[1])
            l2 = lengths[t2]

            hit = _segment_segment_intersection(a0, a1, b0, b1, eps)
            if hit is not None:
                s, t, pt = hit
                s_in = s * l1 > eps and (1.0 - s) * l1 > eps
                t_in = t * l2 > eps and (1.0 - t) * l2 > eps
                if not (s_in or t_in):
                    continue
                if not s_in:
                    node_tag = e1.nodes[0] if s < 0.5 else e1.nodes[1]
                elif not t_in:
                    node_tag = e2.nodes[0] if t < 0.5 else e2.nodes[1]
                else:
                    node_tag = merger.get_or_create(pt)
                if s_in:
                    splits[t1].append((s, node_tag))
                if t_in:
                    splits[t2].append((t, node_tag))
                continue

            # Collinear / endpoint-on-interior checks
            for ntag in e2.nodes:
                s_hit = _point_param_on_segment(project.node_xyz(ntag), a0, a1, eps)
                if s_hit is not None:
                    splits[t1].append((s_hit, ntag))
            for ntag in e1.nodes:
                t_hit = _point_param_on_segment(project.node_xyz(ntag), b0, b1, eps)
                if t_hit is not None:
                    splits[t2].append((t_hit, ntag))

    split_originals: List[int] = []
    created_elems: List[int] = []
    for tag in eligible:
        pts = splits[tag]
        if not pts:
            continue
        e = project.elements[tag]
        pts.sort(key=lambda item: item[0])
        chain = [e.nodes[0]]
        for _param, ntag in pts:
            if ntag != chain[-1] and ntag != e.nodes[1]:
                chain.append(ntag)
        chain.append(e.nodes[1])
        if len(chain) <= 2:
            continue
        new_tags = _split_element_at_chain(project, tag, chain)
        split_originals.append(tag)
        created_elems.extend(new_tags)

    return merger.created_nodes, split_originals, created_elems


# --------------------------------------------------------------------------- #
# OpenSees shell meshing (block2D, mesh('quad'), mesh('tri'), structured tri)
# --------------------------------------------------------------------------- #
def _run_ops_block2d(
    corners: Sequence[Vec3], nx: int, ny: int, shell_type: str
) -> Tuple[Dict[int, Vec3], List[List[int]]]:
    """Generate a quad shell mesh using OpenSees ``block2D``."""
    import openseespy.opensees as ops

    if len(corners) != 4:
        raise ValueError("block2D requires 4 corner points.")
    et = shell_type if shell_type in SHELL_QUAD_TYPES else "ShellDKGQ"
    ops.wipe()
    try:
        ops.model("basic", "-ndm", 3, "-ndf", 6)
        ops.nDMaterial("ElasticIsotropic", 1, 30.0, 0.2)
        ops.section("PlateFiber", 1, 1, 200.0)
        coords_args: List[object] = []
        for idx, pt in enumerate(corners, start=1):
            coords_args.extend([idx, float(pt[0]), float(pt[1]), float(pt[2])])
        ops.block2D(int(nx), int(ny), 1, 1, et, 1, *coords_args)
        nodes = {int(t): tuple(float(v) for v in ops.nodeCoord(t)[:3])
                 for t in ops.getNodeTags()}
        elems = [[int(n) for n in ops.eleNodes(t)] for t in ops.getEleTags()]
        return nodes, elems
    finally:
        ops.wipe()


def _run_ops_mesh_surface(
    corners: Sequence[Vec3], mesh_size: float, mesh_kind: str, shell_type: str
) -> Tuple[Dict[int, Vec3], List[List[int]]]:
    """Generate a shell mesh using OpenSees ``mesh('quad')`` or ``mesh('tri')``.

    Projects planar 3D corners onto a local 2D plane so OpenSees's Triangle /
    QuadMesh works reliably on horizontal, vertical, and arbitrarily tilted 3D
    surfaces, then maps all generated nodes back into 3D.
    """
    import openseespy.opensees as ops

    if len(corners) < 3:
        raise ValueError("Surface mesh requires at least 3 corner points.")
    size = max(float(mesh_size), 1e-3)
    origin, ex, ey, _normal = _local_plane(corners)

    def to_2d(pt: Vec3) -> Tuple[float, float]:
        d = _sub(pt, origin)
        return (_dot(d, ex), _dot(d, ey))

    def to_3d(u: float, v: float) -> Vec3:
        return (
            origin[0] + u * ex[0] + v * ey[0],
            origin[1] + u * ex[1] + v * ey[1],
            origin[2] + u * ex[2] + v * ey[2],
        )

    if mesh_kind == "tri":
        et = shell_type if shell_type in SHELL_TRI_TYPES else "ShellDKGT"
    else:
        et = shell_type if shell_type in SHELL_QUAD_TYPES else "ShellDKGQ"

    ops.wipe()
    try:
        ops.model("basic", "-ndm", 3, "-ndf", 6)
        ops.nDMaterial("ElasticIsotropic", 1, 30.0, 0.2)
        ops.section("PlateFiber", 1, 1, 200.0)
        n_corners = len(corners)
        for idx, pt in enumerate(corners, start=1):
            u, v = to_2d(pt)
            ops.node(idx, float(u), float(v), 0.0)
        line_tags: List[int] = []
        for idx in range(1, n_corners + 1):
            nxt = (idx % n_corners) + 1
            ops.mesh("line", idx, 2, idx, nxt, 1, 6, size)
            line_tags.append(idx)
        ops.mesh(mesh_kind, 100, len(line_tags), *line_tags, 1, 6, size, et, 1)
        nodes = {}
        for t in ops.getNodeTags():
            c = ops.nodeCoord(t)
            nodes[int(t)] = to_3d(float(c[0]), float(c[1]))
        elems = [[int(n) for n in ops.eleNodes(t)] for t in ops.getEleTags()]
        return nodes, elems
    finally:
        ops.wipe()


def _structured_tri_patch(
    corners: Sequence[Vec3], nx: int, ny: int
) -> Tuple[Dict[int, Vec3], List[List[int]]]:
    """Subdivide a 4-corner patch into ``nx x ny`` cells, 2 triangles per cell."""
    p0, p1, p2, p3 = corners[:4]
    nodes: Dict[int, Vec3] = {}
    grid: List[List[int]] = []
    nid = 1
    for j in range(ny + 1):
        v = j / ny
        row: List[int] = []
        for i in range(nx + 1):
            u = i / nx
            xyz = tuple(
                (1 - u) * (1 - v) * p0[k]
                + u * (1 - v) * p1[k]
                + u * v * p2[k]
                + (1 - u) * v * p3[k]
                for k in range(3)
            )
            nodes[nid] = xyz
            row.append(nid)
            nid += 1
        grid.append(row)
    elems: List[List[int]] = []
    for j in range(ny):
        for i in range(nx):
            n00 = grid[j][i]
            n10 = grid[j][i + 1]
            n11 = grid[j + 1][i + 1]
            n01 = grid[j + 1][i]
            if (i + j) % 2 == 0:
                elems.append([n00, n10, n11])
                elems.append([n00, n11, n01])
            else:
                elems.append([n00, n10, n01])
                elems.append([n10, n11, n01])
    return nodes, elems


def _graded_params(n: int, bias: float = 1.0) -> List[float]:
    """Return ``n + 1`` monotonically increasing parameters in ``[0, 1]``."""
    n = max(1, int(n))
    b = float(bias or 1.0)
    if not math.isfinite(b) or b <= 0.0 or abs(b - 1.0) < 1e-6:
        return [i / n for i in range(n + 1)]
    # Geometric ratio r such that r^(n-1) = bias (ratio of last/first interval)
    if n == 1:
        return [0.0, 1.0]
    r = b ** (1.0 / (n - 1))
    steps = [r ** i for i in range(n)]
    total = sum(steps)
    out = [0.0]
    acc = 0.0
    for s in steps:
        acc += s / total
        out.append(min(1.0, acc))
    out[-1] = 1.0
    return out


def circle_polygon(
    center: Vec3, radius: float, n_seg: int = 16, plane: str = "xy"
) -> List[Vec3]:
    """Return a closed-order list of 3D vertices approximating a circle."""
    n = max(6, int(n_seg))
    r = max(float(radius), 1e-3)
    cx, cy, cz = (float(c) for c in center)
    pts: List[Vec3] = []
    for i in range(n):
        ang = 2.0 * math.pi * i / n
        ca, sa = math.cos(ang) * r, math.sin(ang) * r
        if plane == "xz":
            pts.append((cx + ca, cy, cz + sa))
        elif plane == "yz":
            pts.append((cx, cy + ca, cz + sa))
        else:
            pts.append((cx + ca, cy + sa, cz))
    return pts


def _poly_signed_area_2d(pts: Sequence[Tuple[float, float]]) -> float:
    s = 0.0
    n = len(pts)
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        s += x0 * y1 - x1 * y0
    return 0.5 * s


def _point_in_poly_2d(px: float, py: float, poly: Sequence[Tuple[float, float]]) -> bool:
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / (yj - yi + 1e-30) + xi):
            inside = not inside
        j = i
    return inside


def _orient2d(a: Tuple[float, float], b: Tuple[float, float], c: Tuple[float, float]) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _segs_properly_intersect(
    a: Tuple[float, float], b: Tuple[float, float],
    c: Tuple[float, float], d: Tuple[float, float],
) -> bool:
    o1 = _orient2d(a, b, c)
    o2 = _orient2d(a, b, d)
    o3 = _orient2d(c, d, a)
    o4 = _orient2d(c, d, b)
    eps = 1e-9
    return ((o1 > eps and o2 < -eps) or (o1 < -eps and o2 > eps)) and (
        (o3 > eps and o4 < -eps) or (o3 < -eps and o4 > eps)
    )


def _circumcircle_2d(
    a: Tuple[float, float], b: Tuple[float, float], c: Tuple[float, float]
) -> Optional[Tuple[float, float, float]]:
    """Return ``(ux, uy, r2)`` of triangle circumcircle, or None if collinear."""
    ax, ay = a
    bx, by = b
    cx, cy = c
    d = 2.0 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-12:
        return None
    a2 = ax * ax + ay * ay
    b2 = bx * bx + by * by
    c2 = cx * cx + cy * cy
    ux = (a2 * (by - cy) + b2 * (cy - ay) + c2 * (ay - by)) / d
    uy = (a2 * (cx - bx) + b2 * (ax - cx) + c2 * (bx - ax)) / d
    r2 = (ux - ax) ** 2 + (uy - ay) ** 2
    return (ux, uy, r2)


def _min_tri_angle_deg(
    a: Tuple[float, float], b: Tuple[float, float], c: Tuple[float, float]
) -> float:
    la = math.hypot(b[0] - c[0], b[1] - c[1])
    lb = math.hypot(a[0] - c[0], a[1] - c[1])
    lc = math.hypot(a[0] - b[0], a[1] - b[1])
    if la <= 1e-12 or lb <= 1e-12 or lc <= 1e-12:
        return 0.0
    def _ang(opp: float, s1: float, s2: float) -> float:
        cosv = max(-1.0, min(1.0, (s1 * s1 + s2 * s2 - opp * opp) / (2.0 * s1 * s2)))
        return math.degrees(math.acos(cosv))
    return min(_ang(la, lb, lc), _ang(lb, la, lc), _ang(lc, la, lb))


def _quad_quality(
    p0: Tuple[float, float], p1: Tuple[float, float],
    p2: Tuple[float, float], p3: Tuple[float, float],
) -> float:
    """Return quality in ``(0, 1]`` for a 2D quad, or ``-1`` if concave/degenerate."""
    pts = (p0, p1, p2, p3)
    crosses = []
    angs = []
    edges = []
    for i in range(4):
        a, b, c = pts[i - 1], pts[i], pts[(i + 1) % 4]
        v1 = (a[0] - b[0], a[1] - b[1])
        v2 = (c[0] - b[0], c[1] - b[1])
        l1 = math.hypot(v1[0], v1[1])
        l2 = math.hypot(v2[0], v2[1])
        if l1 <= 1e-9 or l2 <= 1e-9:
            return -1.0
        cr = v2[0] * v1[1] - v2[1] * v1[0]
        crosses.append(cr)
        cosv = max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / (l1 * l2)))
        angs.append(math.degrees(math.acos(cosv)))
        edges.append(l2)
    if not (all(cr > 1e-9 for cr in crosses) or all(cr < -1e-9 for cr in crosses)):
        return -1.0
    min_a, max_a = min(angs), max(angs)
    if min_a < 32.0 or max_a > 148.0:
        return -1.0
    ang_score = 1.0 - max(abs(90.0 - min_a), abs(max_a - 90.0)) / 90.0
    ar = max(edges) / max(min(edges), 1e-9)
    ar_score = 1.0 / max(1.0, ar)
    return max(0.0, 0.7 * ang_score + 0.3 * ar_score)


def _discretize_loop_2d(
    loop: Sequence[Tuple[float, float]], target_size: float
) -> List[Tuple[float, float]]:
    out: List[Tuple[float, float]] = []
    n = len(loop)
    for i in range(n):
        a = loop[i]
        b = loop[(i + 1) % n]
        dist = math.hypot(b[0] - a[0], b[1] - a[1])
        if dist <= 1e-9:
            continue
        ndiv = max(1, int(math.ceil(dist / max(target_size, 1e-3) - 1e-6)))
        for k in range(ndiv):
            t = k / ndiv
            out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
    return out


def _bowyer_watson_insert(
    pts: List[Tuple[float, float]], tris: List[Tuple[int, int, int]], pidx: int
) -> List[Tuple[int, int, int]]:
    px, py = pts[pidx]
    bad: List[int] = []
    for ti, (a, b, c) in enumerate(tris):
        cc = _circumcircle_2d(pts[a], pts[b], pts[c])
        if cc is not None:
            ux, uy, r2 = cc
            if (px - ux) ** 2 + (py - uy) ** 2 <= r2 * (1.0 + 1e-10) + 1e-12:
                bad.append(ti)
    if not bad:
        return tris
    bad_set = set(bad)
    edge_counts: Dict[Tuple[int, int], int] = {}
    for ti in bad:
        a, b, c = tris[ti]
        for u, v in ((a, b), (b, c), (c, a)):
            key = (u, v) if u < v else (v, u)
            edge_counts[key] = edge_counts.get(key, 0) + 1
    boundary = [e for e, cnt in edge_counts.items() if cnt == 1]
    new_tris = [t for ti, t in enumerate(tris) if ti not in bad_set]
    for u, v in boundary:
        if _orient2d(pts[u], pts[v], pts[pidx]) >= 0.0:
            new_tris.append((u, v, pidx))
        else:
            new_tris.append((v, u, pidx))
    return new_tris


def _recover_constraint_edges(
    pts: List[Tuple[float, float]],
    tris: List[Tuple[int, int, int]],
    constraints: Sequence[Tuple[int, int]],
) -> List[Tuple[int, int, int]]:
    """Iteratively flip diagonals to enforce every constrained boundary edge."""
    tris = list(tris)
    for cu, cv in constraints:
        ckey = (cu, cv) if cu < cv else (cv, cu)
        for _attempt in range(len(tris) * 2 + 16):
            # Build edge -> triangle list
            edge_map: Dict[Tuple[int, int], List[int]] = {}
            found = False
            for ti, (a, b, c) in enumerate(tris):
                for u, v in ((a, b), (b, c), (c, a)):
                    ek = (u, v) if u < v else (v, u)
                    if ek == ckey:
                        found = True
                    edge_map.setdefault(ek, []).append(ti)
            if found:
                break
            # Find a crossing edge between two adjacent triangles whose quad is convex
            flipped = False
            for ek, tlist in edge_map.items():
                if len(tlist) != 2:
                    continue
                eu, ev = ek
                if eu in (cu, cv) or ev in (cu, cv):
                    continue
                if not _segs_properly_intersect(pts[cu], pts[cv], pts[eu], pts[ev]):
                    continue
                t0, t1 = tris[tlist[0]], tris[tlist[1]]
                opp0 = [x for x in t0 if x != eu and x != ev][0]
                opp1 = [x for x in t1 if x != eu and x != ev][0]
                # Check strict convexity of quad (opp0, eu, opp1, ev)
                o1 = _orient2d(pts[opp0], pts[opp1], pts[eu])
                o2 = _orient2d(pts[opp0], pts[opp1], pts[ev])
                if o1 * o2 >= -1e-12:
                    continue
                if _orient2d(pts[opp0], pts[opp1], pts[eu]) > 0:
                    tris[tlist[0]] = (opp0, opp1, eu)
                    tris[tlist[1]] = (opp1, opp0, ev)
                else:
                    tris[tlist[0]] = (opp0, eu, opp1)
                    tris[tlist[1]] = (opp1, ev, opp0)
                flipped = True
                break
            if not flipped:
                break
    return tris


def _smooth_mesh_2d(
    pts: List[Tuple[float, float]],
    elems: List[List[int]],
    boundary_set: set,
    iters: int = 4,
) -> None:
    """Smart Laplacian smoothing on interior 2D vertices (rejects inverted moves)."""
    adj: Dict[int, set] = {}
    inc: Dict[int, List[int]] = {}
    for ei, el in enumerate(elems):
        m = len(el)
        for i in range(m):
            u, v = el[i], el[(i + 1) % m]
            adj.setdefault(u, set()).add(v)
            adj.setdefault(v, set()).add(u)
            inc.setdefault(u, []).append(ei)

    def _elem_ok(el: Sequence[int]) -> bool:
        if len(el) == 3:
            return _orient2d(pts[el[0]], pts[el[1]], pts[el[2]]) > 1e-9
        return _quad_quality(pts[el[0]], pts[el[1]], pts[el[2]], pts[el[3]]) > 0.0

    for _ in range(iters):
        for vi, nbrs in adj.items():
            if vi in boundary_set or not nbrs:
                continue
            old = pts[vi]
            nx = sum(pts[nb][0] for nb in nbrs) / len(nbrs)
            ny = sum(pts[nb][1] for nb in nbrs) / len(nbrs)
            cand = (old[0] + 0.65 * (nx - old[0]), old[1] + 0.65 * (ny - old[1]))
            pts[vi] = cand
            if not all(_elem_ok(elems[ei]) for ei in inc.get(vi, ())):
                pts[vi] = old


def _delaunay_polygon_2d(
    outer_2d: Sequence[Tuple[float, float]],
    holes_2d: Sequence[Sequence[Tuple[float, float]]],
    mesh_size: float,
    refine: bool = True,
    max_steiner: int = 600,
) -> Tuple[List[Tuple[float, float]], List[Tuple[int, int, int]], set]:
    """Build a constrained, Ruppert-refined 2D Delaunay triangulation inside ``outer_2d \\ holes``."""
    outer_loop = list(outer_2d)
    if _poly_signed_area_2d(outer_loop) < 0:
        outer_loop.reverse()
    hole_loops = []
    for hl in holes_2d:
        h = list(hl)
        if len(h) < 3:
            continue
        if _poly_signed_area_2d(h) > 0:
            h.reverse()
        hole_loops.append(h)

    disc_outer = _discretize_loop_2d(outer_loop, mesh_size)
    if len(disc_outer) < 3:
        raise ValueError("Polygon boundary must have at least 3 distinct vertices.")

    pts: List[Tuple[float, float]] = []
    constraints: List[Tuple[int, int]] = []

    def _add_loop(loop_pts: Sequence[Tuple[float, float]]) -> None:
        start = len(pts)
        for p in loop_pts:
            pts.append(p)
        m = len(loop_pts)
        for i in range(m):
            constraints.append((start + i, start + (i + 1) % m))

    _add_loop(disc_outer)
    for hl in hole_loops:
        disc_h = _discretize_loop_2d(hl, mesh_size)
        if len(disc_h) >= 3:
            _add_loop(disc_h)

    n_bdy = len(pts)
    boundary_set = set(range(n_bdy))

    # Build super-triangle enclosing all points
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    span = max(x1 - x0, y1 - y0, 1.0)
    cx, cy = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
    s0 = len(pts)
    super_ids = {s0, s0 + 1, s0 + 2}
    pts.extend([
        (cx - 20.0 * span, cy - 10.0 * span),
        (cx + 20.0 * span, cy - 10.0 * span),
        (cx, cy + 20.0 * span),
    ])
    all_tris: List[Tuple[int, int, int]] = [(s0, s0 + 1, s0 + 2)]

    for pidx in range(n_bdy):
        all_tris = _bowyer_watson_insert(pts, all_tris, pidx)

    all_tris = _recover_constraint_edges(pts, all_tris, constraints)

    def _inside_domain(cx_t: float, cy_t: float) -> bool:
        if not _point_in_poly_2d(cx_t, cy_t, outer_loop):
            return False
        for hl in hole_loops:
            if _point_in_poly_2d(cx_t, cy_t, hl):
                return False
        return True

    def _filter(tlist: List[Tuple[int, int, int]]) -> List[Tuple[int, int, int]]:
        kept: List[Tuple[int, int, int]] = []
        for a, b, c in tlist:
            if a in super_ids or b in super_ids or c in super_ids:
                continue
            if _orient2d(pts[a], pts[b], pts[c]) < 0:
                a, b, c = a, c, b
            if abs(_orient2d(pts[a], pts[b], pts[c])) <= 1e-9:
                continue
            tx = (pts[a][0] + pts[b][0] + pts[c][0]) / 3.0
            ty = (pts[a][1] + pts[b][1] + pts[c][1]) / 3.0
            if _inside_domain(tx, ty):
                kept.append((a, b, c))
        return kept

    tris = _filter(all_tris)

    # Seed interior grid points for fast uniform spacing before Ruppert refinement
    if refine:
        step = max(float(mesh_size), 1e-3)
        pad = 0.25 * step
        y = y0 + step * 0.5
        row_i = 0
        min_d2 = (0.48 * step) ** 2
        added = 0
        while y < y1 - pad and added < max_steiner // 2:
            x = x0 + (step * 0.5 if row_i % 2 == 0 else step)
            while x < x1 - pad and added < max_steiner // 2:
                if _inside_domain(x, y):
                    ok = True
                    for pi, (px, py) in enumerate(pts):
                        if pi in super_ids:
                            continue
                        if (x - px) ** 2 + (y - py) ** 2 < min_d2:
                            ok = False
                            break
                    if ok:
                        pidx = len(pts)
                        pts.append((x, y))
                        all_tris = _bowyer_watson_insert(pts, all_tris, pidx)
                        added += 1
                x += step
            y += step * 0.866
            row_i += 1
        all_tris = _recover_constraint_edges(pts, all_tris, constraints)
        tris = _filter(all_tris)

        # Bounded Ruppert circumcenter refinement for skinny / oversized triangles
        max_area = 0.65 * (step * step)
        min_ang = 22.0
        for _ in range(max_steiner - added):
            worst_idx = -1
            worst_score = 0.0
            worst_cc = None
            for ti, (a, b, c) in enumerate(tris):
                area = 0.5 * abs(_orient2d(pts[a], pts[b], pts[c]))
                ang = _min_tri_angle_deg(pts[a], pts[b], pts[c])
                score = 0.0
                if area > max_area:
                    score = max(score, area / max_area)
                if ang < min_ang and area > 0.05 * max_area:
                    score = max(score, (min_ang - ang) / 10.0)
                if score > worst_score:
                    cc = _circumcircle_2d(pts[a], pts[b], pts[c])
                    if cc is not None and _inside_domain(cc[0], cc[1]):
                        if all(pi in super_ids or (cc[0] - pts[pi][0]) ** 2 + (cc[1] - pts[pi][1]) ** 2 > min_d2 * 0.35
                               for pi in range(len(pts))):
                            worst_score = score
                            worst_idx = ti
                            worst_cc = (cc[0], cc[1])
            if worst_idx < 0 or worst_cc is None:
                break
            pidx = len(pts)
            pts.append(worst_cc)
            all_tris = _bowyer_watson_insert(pts, all_tris, pidx)
            all_tris = _recover_constraint_edges(pts, all_tris, constraints)
            tris = _filter(all_tris)

    # Compact unused vertices (including super-triangle vertices)
    used_map: Dict[int, int] = {}
    new_pts: List[Tuple[float, float]] = []
    new_bdy: set = set()
    new_tris: List[Tuple[int, int, int]] = []
    for a, b, c in tris:
        mapped = []
        for idx in (a, b, c):
            if idx not in used_map:
                used_map[idx] = len(new_pts)
                new_pts.append(pts[idx])
                if idx in boundary_set:
                    new_bdy.add(used_map[idx])
            mapped.append(used_map[idx])
        new_tris.append((mapped[0], mapped[1], mapped[2]))
    return new_pts, new_tris, new_bdy


def _tri_to_paving_quads(
    pts: List[Tuple[float, float]],
    tris: List[Tuple[int, int, int]],
    boundary_set: set,
    all_quad: bool = False,
) -> Tuple[List[Tuple[float, float]], List[List[int]]]:
    """Convert triangles to quad-dominant or guaranteed 100% all-quad mesh."""
    edge_tris: Dict[Tuple[int, int], List[int]] = {}
    for ti, (a, b, c) in enumerate(tris):
        for u, v in ((a, b), (b, c), (c, a)):
            ek = (u, v) if u < v else (v, u)
            edge_tris.setdefault(ek, []).append(ti)

    candidates: List[Tuple[float, int, int, List[int]]] = []
    for ek, tlist in edge_tris.items():
        if len(tlist) != 2:
            continue
        t0, t1 = tris[tlist[0]], tris[tlist[1]]
        eu, ev = ek
        opp0 = [x for x in t0 if x != eu and x != ev][0]
        opp1 = [x for x in t1 if x != eu and x != ev][0]
        quad = [opp0, eu, opp1, ev]
        if _orient2d(pts[quad[0]], pts[quad[1]], pts[quad[2]]) < 0:
            quad = [opp0, ev, opp1, eu]
        q = _quad_quality(pts[quad[0]], pts[quad[1]], pts[quad[2]], pts[quad[3]])
        if q > 0.0:
            candidates.append((q, tlist[0], tlist[1], quad))
    candidates.sort(key=lambda item: -item[0])

    used_tri = set()
    quads: List[List[int]] = []
    for _q, i0, i1, quad in candidates:
        if i0 in used_tri or i1 in used_tri:
            continue
        used_tri.add(i0)
        used_tri.add(i1)
        quads.append(quad)
    leftover_tris = [list(t) for ti, t in enumerate(tris) if ti not in used_tri]

    if not all_quad:
        elems = quads + leftover_tris
        _smooth_mesh_2d(pts, elems, boundary_set, iters=4)
        return pts, elems

    # Guaranteed 100% all-quad conforming Catmull-Clark / midpoint split
    pts_out = list(pts)
    new_bdy = set(boundary_set)
    edge_mid: Dict[Tuple[int, int], int] = {}

    def _mid(u: int, v: int) -> int:
        key = (u, v) if u < v else (v, u)
        if key not in edge_mid:
            mx = 0.5 * (pts_out[u][0] + pts_out[v][0])
            my = 0.5 * (pts_out[u][1] + pts_out[v][1])
            idx = len(pts_out)
            pts_out.append((mx, my))
            edge_mid[key] = idx
            if u in boundary_set and v in boundary_set:
                new_bdy.add(idx)
        return edge_mid[key]

    all_quads: List[List[int]] = []
    for q in quads:
        n0, n1, n2, n3 = q
        m01, m12, m23, m30 = _mid(n0, n1), _mid(n1, n2), _mid(n2, n3), _mid(n3, n0)
        cx = 0.25 * sum(pts_out[n][0] for n in q)
        cy = 0.25 * sum(pts_out[n][1] for n in q)
        cidx = len(pts_out)
        pts_out.append((cx, cy))
        all_quads.extend([
            [n0, m01, cidx, m30],
            [m01, n1, m12, cidx],
            [cidx, m12, n2, m23],
            [m30, cidx, m23, n3],
        ])
    for t in leftover_tris:
        n0, n1, n2 = t
        m01, m12, m20 = _mid(n0, n1), _mid(n1, n2), _mid(n2, n0)
        cx = (pts_out[n0][0] + pts_out[n1][0] + pts_out[n2][0]) / 3.0
        cy = (pts_out[n0][1] + pts_out[n1][1] + pts_out[n2][1]) / 3.0
        cidx = len(pts_out)
        pts_out.append((cx, cy))
        all_quads.extend([
            [n0, m01, cidx, m20],
            [n1, m12, cidx, m01],
            [n2, m20, cidx, m12],
        ])
    _smooth_mesh_2d(pts_out, all_quads, new_bdy, iters=4)
    return pts_out, all_quads


def _coons_patch_3d(
    corners: Sequence[Vec3],
    nx: int,
    ny: int,
    mid_edges: Optional[Sequence[Optional[Vec3]]] = None,
    bias_x: float = 1.0,
    bias_y: float = 1.0,
) -> Tuple[Dict[int, Vec3], List[List[int]]]:
    """Transfinite bilinear Coons patch with optional quadratic mid-edge curvature."""
    p0, p1, p2, p3 = corners[:4]
    me = list(mid_edges) if mid_edges else [None, None, None, None]
    while len(me) < 4:
        me.append(None)

    def _quad_curve(a: Vec3, b: Vec3, m: Optional[Vec3], t: float) -> Vec3:
        if m is None:
            return (a[0] + (b[0] - a[0]) * t,
                    a[1] + (b[1] - a[1]) * t,
                    a[2] + (b[2] - a[2]) * t)
        # Quadratic Lagrange interpolation at t = 0, 0.5, 1
        l0 = (1.0 - t) * (1.0 - 2.0 * t)
        lm = 4.0 * t * (1.0 - t)
        l1 = t * (2.0 * t - 1.0)
        return (l0 * a[0] + lm * m[0] + l1 * b[0],
                l0 * a[1] + lm * m[1] + l1 * b[1],
                l0 * a[2] + lm * m[2] + l1 * b[2])

    us = _graded_params(nx, bias_x)
    vs = _graded_params(ny, bias_y)
    nodes: Dict[int, Vec3] = {}
    grid: List[List[int]] = []
    nid = 1
    for v in vs:
        row: List[int] = []
        c_l = _quad_curve(p0, p3, me[3], v)
        c_r = _quad_curve(p1, p2, me[1], v)
        for u in us:
            c_b = _quad_curve(p0, p1, me[0], u)
            c_t = _quad_curve(p3, p2, me[2], u)
            pt = tuple(
                (1.0 - v) * c_b[k] + v * c_t[k]
                + (1.0 - u) * c_l[k] + u * c_r[k]
                - ((1.0 - u) * (1.0 - v) * p0[k]
                   + u * (1.0 - v) * p1[k]
                   + u * v * p2[k]
                   + (1.0 - u) * v * p3[k])
                for k in range(3)
            )
            nodes[nid] = pt
            row.append(nid)
            nid += 1
        grid.append(row)
    elems: List[List[int]] = []
    for j in range(ny):
        for i in range(nx):
            elems.append([grid[j][i], grid[j][i + 1], grid[j + 1][i + 1], grid[j + 1][i]])
    return nodes, elems


def conform_boundary_beams(
    project: Project,
    node_tags: Sequence[int],
    tol: float = 2.0,
) -> Tuple[List[int], List[int]]:
    """Split existing 2-node frame/truss elements where ``node_tags`` lie along their interior.

    Returns ``(split_original_elem_tags, created_elem_tags)``.
    """
    candidates = [int(t) for t in set(node_tags) if int(t) in project.nodes]
    if not candidates:
        return [], []
    eps = max(float(tol), 1e-3)
    line_tags = [
        t for t, e in list(project.elements.items())
        if e.kind in LINE_ELEMENT_KINDS and len(e.nodes) == 2
        and all(n in project.nodes for n in e.nodes)
    ]
    split_originals: List[int] = []
    created_elems: List[int] = []
    for et in sorted(line_tags):
        e = project.elements.get(et)
        if e is None:
            continue
        a0, a1 = project.node_xyz(e.nodes[0]), project.node_xyz(e.nodes[1])
        hits: List[Tuple[float, int]] = []
        for ntag in candidates:
            if ntag in e.nodes:
                continue
            t = _point_param_on_segment(project.node_xyz(ntag), a0, a1, eps)
            if t is not None:
                hits.append((t, ntag))
        if not hits:
            continue
        hits.sort(key=lambda item: item[0])
        chain = [e.nodes[0]]
        for _t, nt in hits:
            if nt != chain[-1] and nt != e.nodes[1]:
                chain.append(nt)
        chain.append(e.nodes[1])
        if len(chain) <= 2:
            continue
        new_tags = _split_element_at_chain(project, et, chain)
        split_originals.append(et)
        created_elems.extend(new_tags)
    return split_originals, created_elems


def generate_shell_mesh(
    project: Project,
    corners: Sequence[Vec3],
    method: str = "block2d",
    nx: int = 4,
    ny: int = 4,
    mesh_size: float = 500.0,
    mat: int = 1,
    thickness: float = 200.0,
    shell_type: str = "ShellDKGQ",
    sec: int = 1,
    merger: Optional[_NodeMerger] = None,
    holes: Optional[Sequence[Sequence[Vec3]]] = None,
    mid_edges: Optional[Sequence[Optional[Vec3]]] = None,
    conform_beams: bool = False,
    bias_x: float = 1.0,
    bias_y: float = 1.0,
) -> Tuple[List[int], List[int]]:
    """Mesh a 3D planar or curved shell region.

    Methods:
      - ``"block2d"``: OpenSees ``block2D`` structured quad mesh (``nx × ny``)
      - ``"mesh_quad"``: OpenSees ``mesh('quad')`` mapped quad mesh (target size)
      - ``"mesh_tri"``: OpenSees ``mesh('tri')`` Delaunay triangular mesh (target size)
      - ``"structured_tri"``: structured ``nx × ny`` diagonal-split triangular mesh
      - ``"delaunay_tri"``: pure-Python Constrained Delaunay + Ruppert refinement (arbitrary N-gon + holes)
      - ``"paving_quad"``: quad-dominant paving from Constrained Delaunay (arbitrary N-gon + holes)
      - ``"auto_quad"``: guaranteed 100% conforming all-quad mesh (arbitrary N-gon + holes)
      - ``"coons_patch"``: transfinite bilinear/quadratic Coons patch for curved 4-sided decks/walls
    """
    nx = max(1, int(nx))
    ny = max(1, int(ny))
    if method == "block2d":
        st = shell_type if shell_type in SHELL_QUAD_TYPES else "ShellDKGQ"
        raw_nodes, raw_elems = _run_ops_block2d(corners, nx, ny, st)
    elif method == "mesh_quad":
        st = shell_type if shell_type in SHELL_QUAD_TYPES else "ShellDKGQ"
        raw_nodes, raw_elems = _run_ops_mesh_surface(corners, mesh_size, "quad", st)
    elif method == "mesh_tri":
        st = shell_type if shell_type in SHELL_TRI_TYPES else "ShellDKGT"
        raw_nodes, raw_elems = _run_ops_mesh_surface(corners, mesh_size, "tri", st)
    elif method == "structured_tri":
        st = shell_type if shell_type in SHELL_TRI_TYPES else "ShellDKGT"
        raw_nodes, raw_elems = _structured_tri_patch(corners, nx, ny)
    elif method == "coons_patch":
        st = shell_type if shell_type in SHELL_QUAD_TYPES else "ShellDKGQ"
        raw_nodes, raw_elems = _coons_patch_3d(
            corners, nx, ny, mid_edges=mid_edges, bias_x=bias_x, bias_y=bias_y
        )
    elif method in ("delaunay_tri", "paving_quad", "auto_quad"):
        if len(corners) < 3:
            raise ValueError(f"{method} requires at least 3 polygon vertices.")
        origin, ex, ey, _normal = _local_plane(corners)
        def _to2(pt: Vec3) -> Tuple[float, float]:
            d = _sub(pt, origin)
            return (_dot(d, ex), _dot(d, ey))
        def _to3(u: float, v: float) -> Vec3:
            return (
                origin[0] + u * ex[0] + v * ey[0],
                origin[1] + u * ex[1] + v * ey[1],
                origin[2] + u * ex[2] + v * ey[2],
            )
        outer_2d = [_to2(p) for p in corners]
        holes_2d = [[_to2(p) for p in h] for h in (holes or ())]
        pts2, tris, bdy = _delaunay_polygon_2d(outer_2d, holes_2d, mesh_size)
        if method == "delaunay_tri":
            st = shell_type if shell_type in SHELL_TRI_TYPES else "ShellDKGT"
            elems2 = [list(t) for t in tris]
            _smooth_mesh_2d(pts2, elems2, bdy, iters=3)
        elif method == "paving_quad":
            st = shell_type if shell_type in SHELL_QUAD_TYPES else "ShellDKGQ"
            pts2, elems2 = _tri_to_paving_quads(pts2, tris, bdy, all_quad=False)
        else:
            st = shell_type if shell_type in SHELL_QUAD_TYPES else "ShellDKGQ"
            pts2, elems2 = _tri_to_paving_quads(pts2, tris, bdy, all_quad=True)
        raw_nodes = {i + 1: _to3(p[0], p[1]) for i, p in enumerate(pts2)}
        raw_elems = [[idx + 1 for idx in el] for el in elems2]
    else:
        raise ValueError(f"Unknown shell mesh method: {method}")

    if not raw_elems:
        raise ValueError("Generated 0 shell elements for the given parameters.")

    if merger is None:
        merger = _NodeMerger(project, tol=1e-2)
    before = len(merger.created_nodes)
    tag_map: Dict[int, int] = {}
    for nid, xyz in raw_nodes.items():
        tag_map[nid] = merger.get_or_create(xyz)

    created_elems: List[int] = []
    touched_nodes: List[int] = []
    for enodes in raw_elems:
        mapped = [tag_map[n] for n in enodes]
        if len(set(mapped)) != len(mapped):
            continue
        if len(mapped) == 3:
            el_st = shell_type if shell_type in SHELL_TRI_TYPES else "ShellDKGT"
        else:
            el_st = st if st in SHELL_QUAD_TYPES else "ShellDKGQ"
        etag = project.next_element()
        project.elements[etag] = Element(
            etag, "shell", mapped, int(mat), int(sec),
            None, float(thickness), shell_type=el_st,
        )
        created_elems.append(etag)
        touched_nodes.extend(mapped)

    if conform_beams and touched_nodes:
        conform_boundary_beams(project, touched_nodes, tol=2.0)

    return merger.created_nodes[before:], created_elems


def mesh_selected_shells(
    project: Project,
    elem_tags: Sequence[int],
    method: str = "block2d",
    nx: int = 2,
    ny: int = 2,
    mesh_size: float = 500.0,
    shell_type: str = "ShellDKGQ",
    conform_beams: bool = False,
) -> Tuple[List[int], List[int], List[int]]:
    """Mesh selected shell elements in-place, replacing each with finer shell elements."""
    targets = []
    for tag in sorted(set(int(t) for t in elem_tags)):
        e = project.elements.get(tag)
        if e is not None and e.kind == "shell" and len(e.nodes) >= 3:
            if all(n in project.nodes for n in e.nodes):
                targets.append(tag)
    if not targets:
        return [], [], []

    merger = _NodeMerger(project, tol=1e-2)
    created_nodes: List[int] = []
    created_elems: List[int] = []
    replaced: List[int] = []

    for tag in targets:
        e = project.elements[tag]
        corners = [project.node_xyz(n) for n in e.nodes]
        eff_method = method
        if len(corners) == 3 and eff_method in ("block2d", "mesh_quad", "structured_tri"):
            eff_method = "mesh_tri"
        new_n, new_e = generate_shell_mesh(
            project, corners, method=eff_method, nx=nx, ny=ny,
            mesh_size=mesh_size, mat=e.mat, thickness=e.thickness,
            shell_type=shell_type, sec=e.sec, merger=merger,
            conform_beams=conform_beams,
        )
        if not new_e:
            continue
        # Transfer uniform shell pressure loads onto child shells
        old_loads = [ld for ld in project.elem_loads if ld.elem == tag]
        project.elements.pop(tag, None)
        project.elem_loads = [ld for ld in project.elem_loads if ld.elem != tag]
        for ld in old_loads:
            for ce in new_e:
                project.elem_loads.append(ElementLoad(
                    project.next_load(), ce, ld.case, ld.kind, ld.direction,
                    ld.value, ld.value2, ld.position, ld.trapezoid,
                ))
        for gname, members in project.structure_groups.items():
            if tag in members:
                project.structure_groups[gname] = sorted(
                    set([m for m in members if m != tag] + new_e))
        replaced.append(tag)
        created_nodes.extend(new_n)
        created_elems.extend(new_e)

    return created_nodes, replaced, created_elems


# --------------------------------------------------------------------------- #
# OpenSees solid meshing (block3D, 5-tet Kuhn, 6-tet Freudenthal, 1->8 tet)
# --------------------------------------------------------------------------- #
def _run_ops_block3d(
    corners8: Sequence[Vec3], nx: int, ny: int, nz: int, solid_kind: str
) -> Tuple[Dict[int, Vec3], List[List[int]]]:
    """Generate an 8-node brick mesh using OpenSees ``block3D``."""
    import openseespy.opensees as ops

    if len(corners8) != 8:
        raise ValueError("block3D requires 8 corner points.")
    et = SOLID_OPENSEES.get(solid_kind, "stdBrick")
    if et not in ("stdBrick", "bbarBrick", "SSPbrick"):
        et = "stdBrick"
    ops.wipe()
    try:
        ops.model("basic", "-ndm", 3, "-ndf", 3)
        ops.nDMaterial("ElasticIsotropic", 1, 30.0, 0.2)
        coords_args: List[object] = []
        for idx, pt in enumerate(corners8, start=1):
            coords_args.extend([idx, float(pt[0]), float(pt[1]), float(pt[2])])
        ops.block3D(int(nx), int(ny), int(nz), 1, 1, et, 1, *coords_args)
        nodes = {int(t): tuple(float(v) for v in ops.nodeCoord(t)[:3])
                 for t in ops.getNodeTags()}
        elems = [[int(n) for n in ops.eleNodes(t)] for t in ops.getEleTags()]
        return nodes, elems
    finally:
        ops.wipe()


def _trilinear_hex_point(c: Sequence[Vec3], u: float, v: float, w: float) -> Vec3:
    """Trilinear interpolation over 8 brick corners (bottom CCW 0..3, top CCW 4..7)."""
    weights = (
        (1 - u) * (1 - v) * (1 - w),
        u * (1 - v) * (1 - w),
        u * v * (1 - w),
        (1 - u) * v * (1 - w),
        (1 - u) * (1 - v) * w,
        u * (1 - v) * w,
        u * v * w,
        (1 - u) * v * w,
    )
    return (
        sum(wt * c[k][0] for k, wt in enumerate(weights)),
        sum(wt * c[k][1] for k, wt in enumerate(weights)),
        sum(wt * c[k][2] for k, wt in enumerate(weights)),
    )


def _hex_grid_to_tets(
    corners8: Sequence[Vec3], nx: int, ny: int, nz: int, split: str = "kuhn5",
    bias_x: float = 1.0, bias_y: float = 1.0, bias_z: float = 1.0,
) -> Tuple[Dict[int, Vec3], List[List[int]]]:
    """Subdivide an 8-corner hexahedron into conforming 4-node tetrahedra."""
    us = _graded_params(nx, bias_x)
    vs = _graded_params(ny, bias_y)
    ws = _graded_params(nz, bias_z)
    nodes: Dict[int, Vec3] = {}
    grid: List[List[List[int]]] = []
    nid = 1
    for u in us:
        plane: List[List[int]] = []
        for v in vs:
            col: List[int] = []
            for w in ws:
                nodes[nid] = _trilinear_hex_point(corners8, u, v, w)
                col.append(nid)
                nid += 1
            plane.append(col)
        grid.append(plane)

    elems: List[List[int]] = []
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
                if split == "freudenthal6":
                    tets = (
                        (n0, n1, n2, n6),
                        (n0, n2, n3, n6),
                        (n0, n3, n7, n6),
                        (n0, n7, n4, n6),
                        (n0, n4, n5, n6),
                        (n0, n5, n1, n6),
                    )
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
                elems.extend(list(tet) for tet in tets)
    return nodes, elems


def _hex_grid_graded_bricks(
    corners8: Sequence[Vec3], nx: int, ny: int, nz: int,
    bias_x: float = 1.0, bias_y: float = 1.0, bias_z: float = 1.0,
) -> Tuple[Dict[int, Vec3], List[List[int]]]:
    us = _graded_params(nx, bias_x)
    vs = _graded_params(ny, bias_y)
    ws = _graded_params(nz, bias_z)
    nodes: Dict[int, Vec3] = {}
    grid: List[List[List[int]]] = []
    nid = 1
    for u in us:
        plane: List[List[int]] = []
        for v in vs:
            col: List[int] = []
            for w in ws:
                nodes[nid] = _trilinear_hex_point(corners8, u, v, w)
                col.append(nid)
                nid += 1
            plane.append(col)
        grid.append(plane)
    elems: List[List[int]] = []
    for ix in range(nx):
        for iy in range(ny):
            for iz in range(nz):
                elems.append([
                    grid[ix][iy][iz], grid[ix + 1][iy][iz],
                    grid[ix + 1][iy + 1][iz], grid[ix][iy + 1][iz],
                    grid[ix][iy][iz + 1], grid[ix + 1][iy][iz + 1],
                    grid[ix + 1][iy + 1][iz + 1], grid[ix][iy + 1][iz + 1],
                ])
    return nodes, elems


def generate_solid_mesh(
    project: Project,
    corners8: Sequence[Vec3],
    method: str = "block3d",
    nx: int = 2,
    ny: int = 2,
    nz: int = 2,
    mat: int = 1,
    solid_kind: str = "brick",
    sec: int = 1,
    merger: Optional[_NodeMerger] = None,
    bias_x: float = 1.0,
    bias_y: float = 1.0,
    bias_z: float = 1.0,
) -> Tuple[List[int], List[int]]:
    """Mesh an 8-corner 3D solid region using OpenSees ``block3D`` or conforming tetrahedra.

    Methods:
      - ``"block3d"``: OpenSees ``block3D`` hexahedral mesh (``brick``, ``bbar_brick``, ``ssp_brick``)
      - ``"tet_kuhn5"``: 5-tet alternating Kuhn decomposition into ``FourNodeTetrahedron``
      - ``"tet_freudenthal6"``: 6-tet Freudenthal decomposition into ``FourNodeTetrahedron``
    """
    nx = max(1, int(nx))
    ny = max(1, int(ny))
    nz = max(1, int(nz))

    graded = (abs(bias_x - 1.0) > 1e-6 or abs(bias_y - 1.0) > 1e-6 or abs(bias_z - 1.0) > 1e-6)
    if method == "block3d":
        kind = solid_kind if solid_kind in BRICK_KINDS else "brick"
        if graded:
            raw_nodes, raw_elems = _hex_grid_graded_bricks(
                corners8, nx, ny, nz, bias_x=bias_x, bias_y=bias_y, bias_z=bias_z
            )
        else:
            raw_nodes, raw_elems = _run_ops_block3d(corners8, nx, ny, nz, kind)
    elif method in ("tet_kuhn5", "tet_freudenthal6"):
        kind = "tet"
        split = "freudenthal6" if method == "tet_freudenthal6" else "kuhn5"
        raw_nodes, raw_elems = _hex_grid_to_tets(
            corners8, nx, ny, nz, split=split,
            bias_x=bias_x, bias_y=bias_y, bias_z=bias_z,
        )
    else:
        raise ValueError(f"Unknown solid mesh method: {method}")

    if not raw_elems:
        raise ValueError("Generated 0 solid elements for the given parameters.")

    if merger is None:
        merger = _NodeMerger(project, tol=1e-2)
    before = len(merger.created_nodes)
    tag_map: Dict[int, int] = {}
    for nid, xyz in raw_nodes.items():
        tag_map[nid] = merger.get_or_create(xyz)

    created_elems: List[int] = []
    for enodes in raw_elems:
        mapped = [tag_map[n] for n in enodes]
        if len(set(mapped)) != len(mapped):
            continue
        probe = Element(0, kind, mapped, int(mat), int(sec))
        if project.element_signed_volume(probe) < 0.0:
            mapped = flip_solid_nodes(kind, mapped)
        etag = project.next_element()
        project.elements[etag] = Element(etag, kind, mapped, int(mat), int(sec))
        created_elems.append(etag)

    return merger.created_nodes[before:], created_elems


def _bey_refine_tet(
    project: Project,
    nodes4: Sequence[int],
    merger: _NodeMerger,
) -> List[List[int]]:
    """1-to-8 Bey refinement of a single 4-node tetrahedron (shared edge midpoints)."""
    n0, n1, n2, n3 = nodes4[:4]
    p = [project.node_xyz(t) for t in (n0, n1, n2, n3)]

    def mid(i: int, j: int) -> int:
        a, b = p[i], p[j]
        return merger.get_or_create((0.5 * (a[0] + b[0]),
                                     0.5 * (a[1] + b[1]),
                                     0.5 * (a[2] + b[2])))

    m01 = mid(0, 1)
    m02 = mid(0, 2)
    m03 = mid(0, 3)
    m12 = mid(1, 2)
    m13 = mid(1, 3)
    m23 = mid(2, 3)

    # 4 corner tets + 4 interior octahedron tets split along shortest diagonal
    d_01_23 = math.dist(project.node_xyz(m01), project.node_xyz(m23))
    d_02_13 = math.dist(project.node_xyz(m02), project.node_xyz(m13))
    d_03_12 = math.dist(project.node_xyz(m03), project.node_xyz(m12))

    corners = [
        [n0, m01, m02, m03],
        [m01, n1, m12, m13],
        [m02, m12, n2, m23],
        [m03, m13, m23, n3],
    ]
    if d_01_23 <= d_02_13 and d_01_23 <= d_03_12:
        inner = [
            [m01, m23, m02, m03],
            [m01, m23, m03, m13],
            [m01, m23, m13, m12],
            [m01, m23, m12, m02],
        ]
    elif d_02_13 <= d_03_12:
        inner = [
            [m02, m13, m01, m03],
            [m02, m13, m03, m23],
            [m02, m13, m23, m12],
            [m02, m13, m12, m01],
        ]
    else:
        inner = [
            [m03, m12, m01, m02],
            [m03, m12, m02, m23],
            [m03, m12, m23, m13],
            [m03, m12, m13, m01],
        ]
    return corners + inner


def mesh_selected_solids(
    project: Project,
    elem_tags: Sequence[int],
    method: str = "block3d",
    nx: int = 2,
    ny: int = 2,
    nz: int = 2,
    solid_kind: str = "brick",
    tet_levels: int = 1,
) -> Tuple[List[int], List[int], List[int]]:
    """Mesh/refine selected 8-node brick and/or 4-node tetrahedral solid elements."""
    targets = []
    for tag in sorted(set(int(t) for t in elem_tags)):
        e = project.elements.get(tag)
        if e is not None and e.kind in SOLID_KINDS and all(n in project.nodes for n in e.nodes):
            targets.append(tag)
    if not targets:
        return [], [], []

    merger = _NodeMerger(project, tol=1e-2)
    created_nodes: List[int] = []
    created_elems: List[int] = []
    replaced: List[int] = []

    for tag in targets:
        e = project.elements[tag]
        if e.kind in BRICK_KINDS and len(e.nodes) >= 8:
            corners8 = [project.node_xyz(n) for n in e.nodes[:8]]
            new_n, new_e = generate_solid_mesh(
                project, corners8, method=method, nx=nx, ny=ny, nz=nz,
                mat=e.mat, solid_kind=solid_kind, sec=e.sec, merger=merger,
            )
            if not new_e:
                continue
            project.elements.pop(tag, None)
            project.elem_loads = [ld for ld in project.elem_loads if ld.elem != tag]
            for gname, members in project.structure_groups.items():
                if tag in members:
                    project.structure_groups[gname] = sorted(
                        set([m for m in members if m != tag] + new_e))
            replaced.append(tag)
            created_nodes.extend(new_n)
            created_elems.extend(new_e)
        elif e.kind in TET_KINDS and len(e.nodes) >= 4:
            before = len(merger.created_nodes)
            tets = [list(e.nodes[:4])]
            levels = max(1, min(3, int(tet_levels)))
            for _ in range(levels):
                nxt: List[List[int]] = []
                for tet in tets:
                    nxt.extend(_bey_refine_tet(project, tet, merger))
                tets = nxt
            new_e: List[int] = []
            for tet in tets:
                probe = Element(0, "tet", tet, e.mat, e.sec)
                if project.element_signed_volume(probe) < 0.0:
                    tet = flip_solid_nodes("tet", tet)
                etag = project.next_element()
                project.elements[etag] = Element(etag, "tet", tet, e.mat, e.sec)
                new_e.append(etag)
            project.elements.pop(tag, None)
            project.elem_loads = [ld for ld in project.elem_loads if ld.elem != tag]
            for gname, members in project.structure_groups.items():
                if tag in members:
                    project.structure_groups[gname] = sorted(
                        set([m for m in members if m != tag] + new_e))
            replaced.append(tag)
            created_nodes.extend(merger.created_nodes[before:])
            created_elems.extend(new_e)

    return created_nodes, replaced, created_elems


# --------------------------------------------------------------------------- #
# Auto-ordering 8-node bricks, 3D Swept/Extruded Meshing & Quality Diagnostics
# --------------------------------------------------------------------------- #
def auto_order_brick_nodes(project: Project, node_tags: Sequence[int]) -> List[int]:
    """Order 8 arbitrary distinct nodes into a positive-Jacobian brick topology.

    Finds the best opposing 4-node bottom/top face split, sorts bottom CCW about
    the bottom->top normal, pairs top vertices to their closest bottom vertices
    across all cyclic rotations, and flips if the signed volume is negative.
    """
    tags = list(dict.fromkeys(int(t) for t in node_tags))
    if len(tags) != 8:
        raise ValueError("auto_order_brick_nodes requires 8 distinct nodes.")
    pts = [project.node_xyz(t) for t in tags]
    cx = sum(p[0] for p in pts) / 8.0
    cy = sum(p[1] for p in pts) / 8.0
    cz = sum(p[2] for p in pts) / 8.0
    rel = [(p[0] - cx, p[1] - cy, p[2] - cz) for p in pts]

    # Pick dominant axis of minimum variance (thickness axis) via 3x3 covariance
    import numpy as np
    arr = np.asarray(rel, dtype=float)
    cov = arr.T @ arr / 8.0
    evals, evecs = np.linalg.eigh(cov)
    # Try eigenvectors from smallest variance to largest for a clean 4/4 split
    split_axis = (0.0, 0.0, 1.0)
    bot_idx: List[int] = []
    top_idx: List[int] = []
    for k in range(3):
        ax = (float(evecs[0, k]), float(evecs[1, k]), float(evecs[2, k]))
        proj = [_dot(r, ax) for r in rel]
        order = sorted(range(8), key=lambda i: proj[i])
        b_cand, t_cand = order[:4], order[4:]
        if proj[b_cand[-1]] < proj[t_cand[0]] - 1e-6:
            split_axis = ax
            bot_idx, top_idx = b_cand, t_cand
            break
    if not bot_idx:
        order = sorted(range(8), key=lambda i: pts[i][2])
        bot_idx, top_idx = order[:4], order[4:]
        split_axis = (0.0, 0.0, 1.0)

    # Ensure split_axis points roughly +Z if mostly vertical
    if abs(split_axis[2]) > 0.5 and split_axis[2] < 0:
        bot_idx, top_idx = top_idx, bot_idx
        split_axis = (-split_axis[0], -split_axis[1], -split_axis[2])

    b_center = (
        sum(pts[i][0] for i in bot_idx) / 4.0,
        sum(pts[i][1] for i in bot_idx) / 4.0,
        sum(pts[i][2] for i in bot_idx) / 4.0,
    )
    t_center = (
        sum(pts[i][0] for i in top_idx) / 4.0,
        sum(pts[i][1] for i in top_idx) / 4.0,
        sum(pts[i][2] for i in top_idx) / 4.0,
    )
    n_up = _unit(_sub(t_center, b_center))
    ref = (1.0, 0.0, 0.0) if abs(n_up[0]) < 0.9 else (0.0, 1.0, 0.0)
    eu = _unit(_cross(ref, n_up))
    ev = _unit(_cross(n_up, eu))

    def _angle(idx: int) -> float:
        d = _sub(pts[idx], b_center)
        return math.atan2(_dot(d, ev), _dot(d, eu))

    bot_sorted = sorted(bot_idx, key=_angle)

    # Find best permutation of top_idx matching bottom vertices (24 perms total!)
    import itertools
    best_perm = top_idx
    best_dist = float("inf")
    for perm in itertools.permutations(top_idx):
        dist = sum(math.dist(pts[b], pts[t]) for b, t in zip(bot_sorted, perm))
        if dist < best_dist:
            best_dist = dist
            best_perm = list(perm)

    ordered = [tags[i] for i in bot_sorted] + [tags[i] for i in best_perm]
    probe = Element(0, "brick", ordered, 1, 1)
    if project.element_signed_volume(probe) < 0.0:
        ordered = flip_solid_nodes("brick", ordered)
    return ordered


def _rotate_point_axis(pt: Vec3, origin: Vec3, axis: Vec3, angle_rad: float) -> Vec3:
    """Rodrigues rotation of ``pt`` around line ``(origin, axis)``."""
    k = _unit(axis)
    v = _sub(pt, origin)
    c, s = math.cos(angle_rad), math.sin(angle_rad)
    kv = _dot(k, v)
    kxv = _cross(k, v)
    out = (
        v[0] * c + kxv[0] * s + k[0] * kv * (1.0 - c),
        v[1] * c + kxv[1] * s + k[1] * kv * (1.0 - c),
        v[2] * c + kxv[2] * s + k[2] * kv * (1.0 - c),
    )
    return _add(origin, out)


def _prism_to_3_tets(bot3: Sequence[int], top3: Sequence[int]) -> List[List[int]]:
    """Conforming Dompierre 3-tet split of a triangular prism using global node ordering."""
    # Rotate triangle so bot3[0] has smallest global tag
    k = min(range(3), key=lambda i: bot3[i])
    v0, v1, v2 = bot3[k], bot3[(k + 1) % 3], bot3[(k + 2) % 3]
    v3, v4, v5 = top3[k], top3[(k + 1) % 3], top3[(k + 2) % 3]
    if min(v1, v5) < min(v2, v4):
        return [
            [v0, v1, v2, v5],
            [v0, v1, v5, v4],
            [v0, v4, v5, v3],
        ]
    return [
        [v0, v1, v2, v4],
        [v0, v4, v2, v5],
        [v0, v4, v5, v3],
    ]


def sweep_shells_to_solids(
    project: Project,
    shell_tags: Sequence[int],
    dx: float = 0.0,
    dy: float = 0.0,
    dz: float = 1000.0,
    n_layers: int = 2,
    solid_kind: str = "brick",
    mat: Optional[int] = None,
    sec: int = 1,
    bias: float = 1.0,
    mode: str = "translate",
    revolve_origin: Vec3 = (0.0, 0.0, 0.0),
    revolve_axis: Vec3 = (0.0, 0.0, 1.0),
    angle_deg: float = 90.0,
    remove_source: bool = False,
) -> Tuple[List[int], List[int]]:
    """Sweep existing 2D quad/tri shell elements into conforming 3D bricks or tetrahedra."""
    shells = [
        project.elements[int(t)] for t in sorted(set(shell_tags))
        if int(t) in project.elements and project.elements[int(t)].kind == "shell"
        and len(project.elements[int(t)].nodes) >= 3
        and all(n in project.nodes for n in project.elements[int(t)].nodes)
    ]
    if not shells:
        raise ValueError("No valid shell elements selected to sweep into solids.")

    n_layers = max(1, int(n_layers))
    params = _graded_params(n_layers, bias)
    merger = _NodeMerger(project, tol=1e-2)
    is_revolve = (str(mode).lower() == "revolve")
    ang_rad = math.radians(float(angle_deg))

    # Precompute node layers: layer_map[layer_idx][src_node_tag] = new_node_tag
    seed_nodes = sorted({n for e in shells for n in e.nodes})
    layer_map: List[Dict[int, int]] = [{n: n for n in seed_nodes}]
    for k in range(1, n_layers + 1):
        t = params[k]
        lmap: Dict[int, int] = {}
        for n in seed_nodes:
            p = project.node_xyz(n)
            if is_revolve:
                np_xyz = _rotate_point_axis(p, revolve_origin, revolve_axis, ang_rad * t)
            else:
                np_xyz = (p[0] + dx * t, p[1] + dy * t, p[2] + dz * t)
            lmap[n] = merger.get_or_create(np_xyz)
        layer_map.append(lmap)

    created_elems: List[int] = []
    use_tet = (solid_kind in TET_KINDS)
    b_kind = solid_kind if solid_kind in BRICK_KINDS else "brick"

    for e in shells:
        use_mat = int(mat if mat is not None else e.mat)
        for k in range(n_layers):
            m0 = layer_map[k]
            m1 = layer_map[k + 1]
            if len(e.nodes) == 3:
                bot3 = [m0[n] for n in e.nodes[:3]]
                top3 = [m1[n] for n in e.nodes[:3]]
                for tet in _prism_to_3_tets(bot3, top3):
                    if len(set(tet)) != 4:
                        continue
                    probe = Element(0, "tet", tet, use_mat, int(sec))
                    if project.element_signed_volume(probe) < 0.0:
                        tet = flip_solid_nodes("tet", tet)
                    etag = project.next_element()
                    project.elements[etag] = Element(etag, "tet", tet, use_mat, int(sec))
                    created_elems.append(etag)
            else:
                bot4 = [m0[n] for n in e.nodes[:4]]
                top4 = [m1[n] for n in e.nodes[:4]]
                if use_tet:
                    n0, n1, n2, n3 = bot4
                    n4, n5, n6, n7 = top4
                    if k % 2 == 0:
                        tets = ((n0, n1, n3, n4), (n1, n2, n3, n6),
                                (n1, n4, n5, n6), (n3, n4, n6, n7), (n1, n3, n4, n6))
                    else:
                        tets = ((n0, n1, n2, n5), (n0, n2, n3, n7),
                                (n0, n4, n5, n7), (n2, n5, n6, n7), (n0, n5, n2, n7))
                    for tet in tets:
                        tet_l = list(tet)
                        if len(set(tet_l)) != 4:
                            continue
                        probe = Element(0, "tet", tet_l, use_mat, int(sec))
                        if project.element_signed_volume(probe) < 0.0:
                            tet_l = flip_solid_nodes("tet", tet_l)
                        etag = project.next_element()
                        project.elements[etag] = Element(etag, "tet", tet_l, use_mat, int(sec))
                        created_elems.append(etag)
                else:
                    hex_n = bot4 + top4
                    if len(set(hex_n)) != 8:
                        continue
                    probe = Element(0, b_kind, hex_n, use_mat, int(sec))
                    if project.element_signed_volume(probe) < 0.0:
                        hex_n = flip_solid_nodes(b_kind, hex_n)
                    etag = project.next_element()
                    project.elements[etag] = Element(etag, b_kind, hex_n, use_mat, int(sec))
                    created_elems.append(etag)

    if remove_source:
        src_set = {e.tag for e in shells}
        for t in src_set:
            project.elements.pop(t, None)
        project.elem_loads = [ld for ld in project.elem_loads if ld.elem not in src_set]

    return merger.created_nodes, created_elems


def extrude_polygon_to_tets(
    project: Project,
    polygon: Sequence[Vec3],
    holes: Optional[Sequence[Sequence[Vec3]]] = None,
    mesh_size: float = 500.0,
    dx: float = 0.0,
    dy: float = 0.0,
    dz: float = 1000.0,
    n_layers: int = 2,
    mat: int = 1,
    sec: int = 1,
    bias: float = 1.0,
) -> Tuple[List[int], List[int]]:
    """Mesh an arbitrary N-gon (+ optional holes) and sweep into conforming 3D tets."""
    shell_nodes, shell_elems = generate_shell_mesh(
        project, polygon, method="delaunay_tri", mesh_size=mesh_size,
        mat=mat, thickness=100.0, shell_type="ShellDKGT", sec=sec, holes=holes,
    )
    solid_nodes, solid_elems = sweep_shells_to_solids(
        project, shell_elems, dx=dx, dy=dy, dz=dz, n_layers=n_layers,
        solid_kind="tet", mat=mat, sec=sec, bias=bias, remove_source=True,
    )
    return shell_nodes + solid_nodes, solid_elems


def extrude_entities(
    project: Project,
    mode: str = "line_to_shell",
    node_tags: Optional[Sequence[int]] = None,
    elem_tags: Optional[Sequence[int]] = None,
    transform: str = "translate",
    dx: float = 0.0,
    dy: float = 0.0,
    dz: float = 1000.0,
    n_steps: int = 1,
    revolve_origin: Vec3 = (0.0, 0.0, 0.0),
    revolve_axis: Vec3 = (0.0, 0.0, 1.0),
    angle_deg: float = 90.0,
    mat: int = 1,
    sec: int = 1,
    line_kind: str = "beam",
    shell_type: str = "ShellDKGQ",
    thickness: float = 200.0,
    solid_kind: str = "brick",
    remove_source: bool = False,
) -> Tuple[List[int], List[int]]:
    """Universal extrusion tool: Nodes->Lines, Lines->Shells, or Shells->Solids."""
    n_steps = max(1, int(n_steps))
    is_revolve = (str(transform).lower() == "revolve")
    ang_rad = math.radians(float(angle_deg))

    if mode == "shell_to_solid":
        return sweep_shells_to_solids(
            project, elem_tags or [], dx=dx, dy=dy, dz=dz, n_layers=n_steps,
            solid_kind=solid_kind, mat=mat, sec=sec, mode=transform,
            revolve_origin=revolve_origin, revolve_axis=revolve_axis,
            angle_deg=angle_deg, remove_source=remove_source,
        )

    merger = _NodeMerger(project, tol=1e-2)

    def _extrude_pt(p: Vec3, k: int) -> Vec3:
        if is_revolve:
            return _rotate_point_axis(p, revolve_origin, revolve_axis, ang_rad * k / n_steps)
        return (p[0] + dx * k, p[1] + dy * k, p[2] + dz * k)

    created_elems: List[int] = []
    if mode == "node_to_line":
        seed_nodes = [int(t) for t in sorted(set(node_tags or [])) if int(t) in project.nodes]
        if not seed_nodes:
            raise ValueError("Select at least one node to extrude into line elements.")
        lk = line_kind if line_kind in ("beam", "truss", "cable", "force_beam", "disp_beam") else "beam"
        for n in seed_nodes:
            p0 = project.node_xyz(n)
            prev = n
            for k in range(1, n_steps + 1):
                nxt = merger.get_or_create(_extrude_pt(p0, k))
                if nxt == prev:
                    continue
                etag = project.next_element()
                project.elements[etag] = Element(etag, lk, [prev, nxt], int(mat), int(sec))
                created_elems.append(etag)
                prev = nxt
        return merger.created_nodes, created_elems

    if mode == "line_to_shell":
        lines = [
            project.elements[int(t)] for t in sorted(set(elem_tags or []))
            if int(t) in project.elements and project.elements[int(t)].kind in LINE_ELEMENT_KINDS
            and len(project.elements[int(t)].nodes) >= 2
        ]
        if not lines:
            raise ValueError("Select at least one line element to extrude into shells.")
        st = shell_type if shell_type in SHELL_QUAD_TYPES else "ShellDKGQ"
        seed_nodes = sorted({n for e in lines for n in e.nodes[:2]})
        layer_map: List[Dict[int, int]] = [{n: n for n in seed_nodes}]
        for k in range(1, n_steps + 1):
            lmap = {n: merger.get_or_create(_extrude_pt(project.node_xyz(n), k)) for n in seed_nodes}
            layer_map.append(lmap)
        for e in lines:
            ni, nj = e.nodes[0], e.nodes[1]
            for k in range(n_steps):
                quad = [layer_map[k][ni], layer_map[k][nj],
                        layer_map[k + 1][nj], layer_map[k + 1][ni]]
                if len(set(quad)) != 4:
                    continue
                etag = project.next_element()
                project.elements[etag] = Element(
                    etag, "shell", quad, int(mat), int(sec),
                    None, float(thickness), shell_type=st,
                )
                created_elems.append(etag)
        if remove_source:
            src = {e.tag for e in lines}
            for t in src:
                project.elements.pop(t, None)
            project.elem_loads = [ld for ld in project.elem_loads if ld.elem not in src]
        return merger.created_nodes, created_elems

    raise ValueError(f"Unknown extrude mode: {mode}")


def check_mesh_quality(project: Project, tol: float = 2.0) -> dict:
    """Compute shell/solid mesh quality metrics and connectivity diagnostics."""
    eps = max(float(tol), 0.1)
    shell_count = 0
    max_shell_ar = 1.0
    min_shell_angle = 180.0
    max_shell_warpage = 0.0
    degenerate_shells: List[int] = []
    edge_uses: Dict[Tuple[int, int], int] = {}

    solid_count = 0
    max_solid_ar = 1.0
    inverted_solids: List[int] = []
    degenerate_solids: List[int] = []

    for tag, e in project.elements.items():
        if e.kind == "shell" and len(e.nodes) >= 3 and all(n in project.nodes for n in e.nodes):
            shell_count += 1
            pts = [project.node_xyz(n) for n in e.nodes]
            m = len(pts)
            elens = [math.dist(pts[i], pts[(i + 1) % m]) for i in range(m)]
            lo_e, hi_e = min(elens), max(elens)
            if lo_e <= 1e-6:
                degenerate_shells.append(tag)
            else:
                max_shell_ar = max(max_shell_ar, hi_e / lo_e)
            for i in range(m):
                a, b, c = pts[i - 1], pts[i], pts[(i + 1) % m]
                v1, v2 = _sub(a, b), _sub(c, b)
                l1, l2 = _norm(v1), _norm(v2)
                if l1 > 1e-9 and l2 > 1e-9:
                    cv = max(-1.0, min(1.0, _dot(v1, v2) / (l1 * l2)))
                    min_shell_angle = min(min_shell_angle, math.degrees(math.acos(cv)))
                ek = (min(e.nodes[i], e.nodes[(i + 1) % m]), max(e.nodes[i], e.nodes[(i + 1) % m]))
                edge_uses[ek] = edge_uses.get(ek, 0) + 1
            if m >= 4:
                n1 = _unit(_cross(_sub(pts[1], pts[0]), _sub(pts[2], pts[0])))
                n2 = _unit(_cross(_sub(pts[2], pts[0]), _sub(pts[3], pts[0])))
                dotn = max(-1.0, min(1.0, _dot(n1, n2)))
                max_shell_warpage = max(max_shell_warpage, math.degrees(math.acos(dotn)))
        elif e.kind in SOLID_KINDS and all(n in project.nodes for n in e.nodes):
            solid_count += 1
            sv = project.element_signed_volume(e)
            if abs(sv) <= 1e-6:
                degenerate_solids.append(tag)
            elif sv < 0.0:
                inverted_solids.append(tag)
            pts = [project.node_xyz(n) for n in e.nodes]
            if e.kind in BRICK_KINDS and len(pts) >= 8:
                pairs = ((0, 1), (1, 2), (2, 3), (3, 0),
                         (4, 5), (5, 6), (6, 7), (7, 4),
                         (0, 4), (1, 5), (2, 6), (3, 7))
            else:
                pairs = ((0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3))
            elens = [math.dist(pts[i], pts[j]) for i, j in pairs if j < len(pts)]
            if elens and min(elens) > 1e-6:
                max_solid_ar = max(max_solid_ar, max(elens) / min(elens))

    free_shell_edges = sum(1 for c in edge_uses.values() if c == 1)

    # Duplicate / coincident nodes (bucketed within 1.0 mm)
    dup_pairs: List[Tuple[int, int]] = []
    seen_buckets: Dict[Tuple[int, int, int], List[int]] = {}
    dup_tol = min(eps, 1.0)
    inv = 1.0 / max(dup_tol * 2.0, 1e-3)
    for t, n in project.nodes.items():
        cx = int(math.floor(n.x * inv))
        cy = int(math.floor(n.y * inv))
        cz = int(math.floor(n.z * inv))
        for dx_i in (-1, 0, 1):
            for dy_i in (-1, 0, 1):
                for dz_i in (-1, 0, 1):
                    for other in seen_buckets.get((cx + dx_i, cy + dy_i, cz + dz_i), ()):
                        if math.dist(n.xyz, project.nodes[other].xyz) <= dup_tol:
                            dup_pairs.append((other, t))
        seen_buckets.setdefault((cx, cy, cz), []).append(t)

    # Hanging T-junction nodes lying strictly on interior of any beam/line segment
    hanging_nodes: set = set()
    line_elems = [
        e for e in project.elements.values()
        if e.kind in LINE_ELEMENT_KINDS and len(e.nodes) == 2
        and all(n in project.nodes for n in e.nodes)
    ]
    if line_elems and len(project.nodes) <= 2500:
        for e in line_elems:
            p0, p1 = project.node_xyz(e.nodes[0]), project.node_xyz(e.nodes[1])
            mnx, mxx = min(p0[0], p1[0]) - eps, max(p0[0], p1[0]) + eps
            mny, mxy = min(p0[1], p1[1]) - eps, max(p0[1], p1[1]) + eps
            mnz, mxz = min(p0[2], p1[2]) - eps, max(p0[2], p1[2]) + eps
            for nt, n in project.nodes.items():
                if nt in e.nodes or nt in hanging_nodes:
                    continue
                if not (mnx <= n.x <= mxx and mny <= n.y <= mxy and mnz <= n.z <= mxz):
                    continue
                if _point_param_on_segment(n.xyz, p0, p1, eps) is not None:
                    hanging_nodes.add(nt)

    # Unrestrained solid rigid-body components
    unrestrained_clusters: List[List[int]] = []
    solid_elems = [e for e in project.elements.values() if e.kind in SOLID_KINDS]
    if solid_elems:
        adj_n: Dict[int, set] = {}
        for e in solid_elems:
            for a in e.nodes:
                adj_n.setdefault(a, set()).update(e.nodes)
        visited: set = set()
        for start in adj_n:
            if start in visited:
                continue
            comp: List[int] = []
            stack = [start]
            visited.add(start)
            while stack:
                cur = stack.pop()
                comp.append(cur)
                for nb in adj_n.get(cur, ()):
                    if nb not in visited:
                        visited.add(nb)
                        stack.append(nb)
            # Count unique restrained translational DOFs across the solid cluster
            rest_nodes = [
                t for t in comp if t in project.nodes and any(project.nodes[t].support[:3])
            ]
            if len(rest_nodes) < 3:
                # Check if attached to frame/shell nodes that are themselves restrained
                # (conservative: still warn if < 3 restrained nodes directly on solid)
                unrestrained_clusters.append(sorted(comp)[:8])

    return {
        "shell_count": shell_count,
        "max_shell_aspect_ratio": round(max_shell_ar, 3) if shell_count else 0.0,
        "min_shell_angle_deg": round(min_shell_angle, 2) if shell_count else 0.0,
        "max_shell_warpage_deg": round(max_shell_warpage, 2) if shell_count else 0.0,
        "degenerate_shells": degenerate_shells,
        "free_shell_edges": free_shell_edges,
        "solid_count": solid_count,
        "max_solid_aspect_ratio": round(max_solid_ar, 3) if solid_count else 0.0,
        "inverted_solids": inverted_solids,
        "degenerate_solids": degenerate_solids,
        "duplicate_node_pairs": dup_pairs,
        "hanging_nodes": sorted(hanging_nodes),
        "unrestrained_solid_components": unrestrained_clusters,
    }
