"""UV measurement and operator helpers shared by unwrap.py, uv_gate.py and bake.py (a module, not a gate).

Usage: import uvkit from a script in the same folder.
    rows = uvkit.layout_gate(report, objs, texture_px=1024, margin_px=8, atlas=False)

Everything is measured on the evaluated mesh, with world scale, by rasterising the UV triangles: a pixel covered twice is
an overlap, two islands closer than the margin will bleed into each other.
"""
import math

import bpy
import numpy as np

import gauge

MAX_TRIS = 200_000
MAX_RASTER = 1024


# ----------------------------------------------------------------------------- reading UVs

def triangles(obj):
    """World-space corners (n,3,3), UV corners (n,3,2) and island id per triangle, or None without UVs / faces."""
    dg = bpy.context.evaluated_depsgraph_get()
    ev = obj.evaluated_get(dg)
    me = ev.to_mesh()
    try:
        lay = me.uv_layers.active
        if lay is None or not me.polygons:
            return None
        me.calc_loop_triangles()
        n = len(me.loop_triangles)
        if n > MAX_TRIS:
            raise ValueError(f"{obj.name}: {n} triangles, more than {MAX_TRIS}")
        loops, verts = np.empty(n * 3, np.int32), np.empty(n * 3, np.int32)
        me.loop_triangles.foreach_get("loops", loops)
        me.loop_triangles.foreach_get("vertices", verts)
        co = np.empty(len(me.vertices) * 3, np.float32)
        me.vertices.foreach_get("co", co)
        uv = np.empty(len(me.loops) * 2, np.float32)
        lay.uv.foreach_get("vector", uv)
        mw = np.array(ev.matrix_world)
        co = co.reshape(-1, 3).astype(np.float64) @ mw[:3, :3].T + mw[:3, 3]
        uv = uv.reshape(-1, 2).astype(np.float64)
        return co[verts].reshape(n, 3, 3), uv[loops].reshape(n, 3, 2), _islands(verts, uv[loops], n)
    finally:
        ev.to_mesh_clear()


def _islands(verts, uv, n):
    """Triangles are in one island when they share a vertex at the same UV position."""
    key = np.column_stack([verts, np.round(uv * 1e5)]).astype(np.int64)
    ids = np.unique(key, axis=0, return_inverse=True)[1].reshape(n, 3).tolist()
    parent = list(range(max(map(max, ids)) + 1))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a, b, c in ids:
        ra = root(a)
        parent[root(b)] = ra
        parent[root(c)] = ra
    return np.unique([root(t[0]) for t in ids], return_inverse=True)[1].reshape(-1)


# ----------------------------------------------------------------------------- measuring

def raster(uv, island, res):
    """(count, island id + 1) maps of res x res, bottom row first like image.pixels. A pixel counts when its centre is
    strictly inside a triangle, so neighbours that share an edge never count twice."""
    count = np.zeros((res, res), np.uint16)
    owner = np.zeros((res, res), np.int32)
    p = uv * res - 0.5
    lo = np.clip(np.ceil(p.min(1)), 0, res).astype(int)
    hi = np.clip(np.floor(p.max(1)), -1, res - 1).astype(int)
    for i in range(len(p)):
        (x0, y0), (x1, y1) = lo[i], hi[i]
        if x1 < x0 or y1 < y0:
            continue
        a, b, c = p[i]
        det = (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])
        if abs(det) < 1e-9:
            continue
        x, y = np.arange(x0, x1 + 1)[None, :] - a[0], np.arange(y0, y1 + 1)[:, None] - a[1]
        u = (x * (c[1] - a[1]) - y * (c[0] - a[0])) / det
        v = (y * (b[0] - a[0]) - x * (b[1] - a[1])) / det
        inside = (u > 1e-6) & (v > 1e-6) & (u + v < 1 - 1e-6)
        count[y0:y1 + 1, x0:x1 + 1] += inside
        owner[y0:y1 + 1, x0:x1 + 1][inside] = island[i] + 1
    return count, owner


def island_gap(owner, limit):
    """Empty pixels between the two closest islands, searched up to `limit` (returned when nothing is closer)."""
    h, w = owner.shape
    for d in range(1, limit + 1):
        ring = [(d, dy) for dy in range(-d, d + 1)] + [(dx, d) for dx in range(-d + 1, d)]
        for dx, dy in ring:  # half of the ring is enough: the other half is the same pair seen from the other side
            if d >= min(h, w):
                return limit
            a = owner[max(0, dy):h + min(0, dy), dx if dx > 0 else 0:w + min(0, dx)]
            b = owner[max(0, -dy):h - max(0, dy), max(0, -dx):w - max(0, dx)]
            if np.any((a != b) & (a > 0) & (b > 0)):
                return d - 1
    return limit


def _pct(values, weights, q):
    o = np.argsort(values)
    cum = np.cumsum(weights[o])
    return float(values[o][min(len(o) - 1, np.searchsorted(cum, q * cum[-1]))])


def shape(co, uv):
    """Per triangle: world area, signed UV area, stretch (1 = shape kept), density (UV units per metre)."""
    e1, e2 = co[:, 1] - co[:, 0], co[:, 2] - co[:, 0]
    l1 = np.linalg.norm(e1, axis=1)
    safe = np.maximum(l1, 1e-12)
    x2 = np.einsum("ij,ij->i", e1, e2) / safe
    y2 = np.linalg.norm(np.cross(e1, e2), axis=1) / safe
    area = 0.5 * l1 * y2
    d1, d2 = uv[:, 1] - uv[:, 0], uv[:, 2] - uv[:, 0]
    uv_area = 0.5 * (d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0])
    ok = area > 1e-12
    ju = d1 / safe[:, None]                                         # d(uv)/dx on the triangle's own plane
    jv = (d2 - ju * x2[:, None]) / np.maximum(y2, 1e-12)[:, None]   # d(uv)/dy
    a, b, c = (ju ** 2).sum(1), (ju * jv).sum(1), (jv ** 2).sum(1)
    mid, dif = (a + c) / 2, np.sqrt(((a - c) / 2) ** 2 + b ** 2)
    s1, s2 = np.sqrt(mid + dif), np.sqrt(np.maximum(mid - dif, 0))
    stretch = np.where(s2 > 1e-9, s1 / np.maximum(s2, 1e-9), 1e6)
    return area, uv_area, stretch, np.sqrt(np.abs(uv_area) / np.maximum(area, 1e-12)), ok


def measure(name, parts, texture_px, margin_px):
    """Layout facts for the triangles of one texture. parts = [(co, uv, island), ...], one per object."""
    offset, isl = 0, []
    for _, _, i in parts:
        isl.append(i + offset)
        offset += int(i.max()) + 1
    co, uv, isl = np.concatenate([p[0] for p in parts]), np.concatenate([p[1] for p in parts]), np.concatenate(isl)
    area, uv_area, stretch, dens, ok = shape(co, uv)
    zero = ok & (np.abs(uv_area) < 1e-12)
    use = ok & ~zero
    res = min(MAX_RASTER, int(texture_px))
    count, owner = raster(uv, isl, res)
    covered = int((count > 0).sum())
    scale = texture_px / res
    out = {"name": name, "triangles": len(co), "islands": offset, "zero_uv_faces": int(zero.sum()),
           "flipped_faces": int((uv_area[use] < 0).sum()),
           "out_of_bounds_faces": int(((uv < -1e-4) | (uv > 1 + 1e-4)).any(axis=(1, 2)).sum()),
           "overlap": float((count > 1).sum() / covered) if covered else 0.0,
           "usage": covered / res ** 2,
           "gap_px": island_gap(owner, max(1, math.ceil(margin_px / scale))) * scale}
    if use.any():
        w, d = area[use], dens[use]
        mean = float((d * w).sum() / w.sum())
        out["stretch_p95"] = _pct(stretch[use], w, 0.95)
        out["density_cv"] = float(np.sqrt((((d - mean) ** 2) * w).sum() / w.sum()) / mean)
        out["px_per_m"] = mean * texture_px
    return out


def layout_gate(r, objs, texture_px=1024, margin_px=8, atlas=False, max_stretch=1.5, max_density_cv=0.25,
                max_overlap=0.001, min_usage=0.4, min_px_per_m=None, allow_flipped=False):
    """Add the UV checks to report `r`. atlas=True measures all objects on one texture. Returns the measured rows."""
    parts, no_uv, heavy = {}, [], []
    for ob in objs:
        try:
            t = triangles(ob)
        except ValueError as e:
            heavy.append(str(e))
            continue
        if t is None:
            no_uv.append(ob.name)
        else:
            parts[ob.name] = t
    r.check("has_uv", no_uv[:8], not no_uv, "all", "run unwrap.py on these objects")
    if heavy:
        r.check("measurable", heavy[:4], False, f"<= {MAX_TRIS} triangles", "unwrap and bake a low-poly version instead")
    if not parts:
        return []
    if atlas:
        rows = [measure("atlas", list(parts.values()), texture_px, margin_px)]
    else:
        rows = [measure(n, [t], texture_px, margin_px) for n, t in parts.items()]

    def worst(key, fn=max, default=0):
        return fn((m[key] for m in rows if key in m), default=default)

    def who(key, bad):
        return ", ".join(m["name"] for m in rows if key in m and bad(m[key]))[:120]

    r.check("zero_uv_faces", worst("zero_uv_faces"), worst("zero_uv_faces") == 0, 0,
            f"faces with no UV area, unwrap again: {who('zero_uv_faces', lambda v: v > 0)}")
    r.check("out_of_bounds_faces", worst("out_of_bounds_faces"), worst("out_of_bounds_faces") == 0, 0,
            f"pack the islands into 0-1: {who('out_of_bounds_faces', lambda v: v > 0)}")
    r.le("overlap", worst("overlap"), max_overlap, hint="two faces share the same pixels, unwrap or pack again (Mirror and "
         f"Array modifiers also do this, apply them first): {who('overlap', lambda v: v > max_overlap)}")
    if not allow_flipped:
        r.check("flipped_faces", worst("flipped_faces"), worst("flipped_faces") == 0, 0,
                f"mirrored islands show text backwards, flip them in U: {who('flipped_faces', lambda v: v > 0)}")
    r.ge("island_gap_px", worst("gap_px", min, margin_px), margin_px,
         hint="islands would bleed into each other, pack with a larger margin_px or use a larger texture")
    r.le("stretch_p95", worst("stretch_p95"), max_stretch, hint="lower the smart-project angle, add seams, or apply the "
         f"object scale: {who('stretch_p95', lambda v: v > max_stretch)}")
    r.le("density_cv", worst("density_cv"), max_density_cv,
         hint=f"average the island scale and pack again: {who('density_cv', lambda v: v > max_density_cv)}")
    r.check("usage", worst("usage", min, 0), worst("usage", min, 0) >= min_usage, f">= {min_usage}",
            "much of the texture is empty, fewer or straighter islands pack better", severity="warn")
    if min_px_per_m is not None:
        r.ge("px_per_m", worst("px_per_m", min, 0), min_px_per_m, hint="use a larger texture or split the object")
    r.info.update(texture_px=texture_px, layouts=rows[:40])
    return rows


# ----------------------------------------------------------------------------- operators without side effects

class Selection:
    """Context manager: object mode and only `objs` selected inside, the user's mode / selection / active object after."""

    def __init__(self, objs, active):
        self.objs, self.active = objs, active

    def __enter__(self):
        vl = bpy.context.view_layer
        self.prev_active = vl.objects.active
        self.prev_mode = self.prev_active.mode if self.prev_active else "OBJECT"
        if self.prev_mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        self.prev = [o for o in vl.objects if o.select_get()]
        self._select(self.objs, self.active)
        return self

    def _select(self, objs, active):
        vl = bpy.context.view_layer
        for o in vl.objects:
            o.select_set(False)
        for o in objs:
            o.select_set(True)
        vl.objects.active = active

    def __exit__(self, *exc):
        cur = bpy.context.view_layer.objects.active
        if cur and cur.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        self._select(self.prev, self.prev_active)
        if self.prev_active and self.prev_mode != "OBJECT":
            bpy.ops.object.mode_set(mode=self.prev_mode)
        return False


def selectable(ob):
    """Operators only reach objects that are in the view layer and visible."""
    return ob.name in bpy.context.view_layer.objects and ob.visible_get()
