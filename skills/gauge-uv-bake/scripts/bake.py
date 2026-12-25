"""Bake maps to PNG with Cycles (high to low poly, or an object's own materials) and gate the pixels, not the operator.

Usage (live):  run_blender_script path=skills/gauge-uv-bake/scripts/bake.py timeout_s=900
               args={"target": "Crate_low", "source": "Crate_high", "maps": ["normal", "ao"], "out": "/tmp/bake"}
Usage (file):  python run_headless.py bake.py --blend asset.blend target=Crate_low source=Crate_high out=/tmp/bake
Args: target (object or collection that receives the maps, required; several objects share one atlas), source (high-poly
      object or collection; default none, bakes the target's own materials), maps (list of normal, ao, color, roughness,
      metallic, emission; default normal + ao), out (folder; default //textures next to the .blend), size (1024),
      margin_px (8), samples (default 64 for ao, 8 for the rest), extrusion (metres, default 2 % of the target's
      diagonal), ray_distance (metres, default 3 x extrusion), max_missed (0.005), max_backfacing (0.01),
      assign (bool, false: also replace the target's materials with one that uses the baked maps).
Refuses to bake when the UV layout is broken. Materials, selection and render settings are restored. Files with the same
name in `out` are replaced. Prints one GAUGE_JSON line, gate "bake".
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bpy
import numpy as np

import gauge
import uvkit

# map -> (Cycles bake type, Principled input rerouted through emission, stored as colour)
MAPS = {"normal": ("NORMAL", None, False), "ao": ("AO", None, False), "emission": ("EMIT", None, True),
        "color": ("EMIT", "Base Color", True), "roughness": ("EMIT", "Roughness", False),
        "metallic": ("EMIT", "Metallic", False)}


# ----------------------------------------------------------------------------- temporary materials

def surface_shader(tree):
    out = tree.get_output_node("CYCLES")
    link = out.inputs["Surface"].links[0] if out and out.inputs["Surface"].is_linked else None
    return out, link.from_node if link else None


def reroute(tree, socket):
    """Send one Principled input straight to the output as emission. False when the surface is not a Principled BSDF.
    (The DIFFUSE bake would return black for metals, this returns the value that was authored.)"""
    out, bsdf = surface_shader(tree)
    if bsdf is None or bsdf.bl_idname != "ShaderNodeBsdfPrincipled":
        return False
    em, inp = tree.nodes.new("ShaderNodeEmission"), bsdf.inputs[socket]
    if inp.is_linked:
        tree.links.new(inp.links[0].from_socket, em.inputs["Color"])
    elif socket == "Base Color":
        em.inputs["Color"].default_value = inp.default_value
    else:
        em.inputs["Color"].default_value = (inp.default_value,) * 3 + (1.0,)
    tree.links.new(em.outputs[0], out.inputs["Surface"])
    return True


class TempMaterials:
    """Swap every slot for a copy while baking, so the user's materials are never edited."""

    def __init__(self, objs):
        self.objs, self.saved, self.added, self.copies = objs, [], [], {}

    def __enter__(self):
        try:
            for ob in self.objs:
                if not ob.material_slots:
                    ob.data.materials.append(None)
                    self.added.append(ob)
                for s in ob.material_slots:
                    self.saved.append((s, s.material))
                    key = s.material.name if s.material else None
                    if key not in self.copies:
                        self.copies[key] = s.material.copy() if s.material else bpy.data.materials.new("gauge_bake_tmp")
                    s.material = self.copies[key]
        except BaseException:
            self.__exit__()
            raise
        return self

    def of(self, objs):
        return {s.material for ob in objs for s in ob.material_slots if s.material}

    def __exit__(self, *exc):
        for s, m in self.saved:
            s.material = m
        for ob in self.added:
            ob.data.materials.pop(index=0)
        for m in self.copies.values():
            bpy.data.materials.remove(m)
        return False


# ----------------------------------------------------------------------------- pixels

def read(img):
    a = np.empty(img.size[0] * img.size[1] * 4, np.float32)
    img.pixels.foreach_get(a)
    return a.reshape(img.size[1], img.size[0], 4)


def fill_margin(px, known, steps):
    """Grow the known pixels outwards so filtering and mipmaps do not pick up the background."""
    px, known = px.copy(), known.copy()
    for _ in range(steps):
        total, n = np.zeros_like(px), np.zeros(known.shape, np.float32)
        for dy, dx in ((0, 1), (0, -1), (1, 0), (-1, 0), (1, 1), (1, -1), (-1, 1), (-1, -1)):
            dst = (slice(max(0, dy), known.shape[0] + min(0, dy)), slice(max(0, dx), known.shape[1] + min(0, dx)))
            src = (slice(max(0, -dy), known.shape[0] - max(0, dy)), slice(max(0, -dx), known.shape[1] - max(0, dx)))
            total[dst] += px[src] * known[src][..., None]
            n[dst] += known[src]
        new = ~known & (n > 0)
        px[new] = total[new] / n[new][:, None]
        known |= new
    return px


def inner(owner):
    """Pixels whose eight neighbours belong to the same island: Cycles must have written every one of them."""
    m = owner > 0
    for ax in (0, 1):
        for d in (1, -1):
            m &= np.roll(owner, d, ax) == owner
    return m


def new_image(name, size, is_color):
    img = bpy.data.images.new(name, size, size, alpha=True, is_data=not is_color)
    img.pixels.foreach_set(np.zeros(size * size * 4, np.float32))  # alpha 0 = never written
    img.update()
    return img


# ----------------------------------------------------------------------------- baking

def bake_map(kind, targets, sources, P, dist):
    """Bake one map over all targets. Returns (pixels with alpha 0 where nothing was written, unsupported materials)."""
    bake_type, socket, is_color = MAPS[kind]
    img = new_image(f"gauge_bake_{kind}", P["size"], is_color)
    try:
        with TempMaterials(list(dict.fromkeys(targets + sources))) as tmp:
            bad = []
            for m in tmp.of(sources or targets) if socket else ():
                if not reroute(m.node_tree, socket):
                    bad.append(next((k or "(no material)") for k, c in tmp.copies.items() if c == m))
            if bad:
                return None, sorted(bad)
            for m in tmp.of(targets):
                node = m.node_tree.nodes.new("ShaderNodeTexImage")
                node.image = img
                m.node_tree.nodes.active = node
            bpy.context.scene.cycles.samples = P["samples"] or (64 if kind == "ao" else 8)
            for ob in targets:
                with uvkit.Selection(sources + [ob], ob):
                    kw = dict(type=bake_type, margin=0, use_clear=False, target="IMAGE_TEXTURES", save_mode="INTERNAL")
                    if sources:
                        kw.update(use_selected_to_active=True, cage_extrusion=dist[0], max_ray_distance=dist[1])
                    bpy.ops.object.bake(**kw)
            return read(img), []
    finally:
        bpy.data.images.remove(img)


def save_map(px, path, is_color):
    img = new_image("gauge_bake_out", px.shape[0], is_color)
    try:
        img.pixels.foreach_set(px.astype(np.float32).ravel())
        img.filepath_raw, img.file_format = path, "PNG"
        img.save()
    finally:
        bpy.data.images.remove(img)


def gate_map(r, kind, px, own, P, sources):
    """Checks on what Cycles wrote, before the margin is added."""
    want = inner(own)
    known = px[..., 3] > 0.5
    missed = float((want & ~known).sum() / max(1, want.sum()))
    r.le(f"{kind}_missed", missed, P["max_missed"], hint="rays from the target did not reach the source: raise extrusion and "
         "ray_distance, and check that both objects are in the same place" if sources else "part of the target was not baked")
    v = px[want & known][:, :3].astype(np.float64)
    if not len(v):
        return
    r.info["maps"][kind] = {"mean": v.mean(0).tolist(), "std": v.std(0).tolist()}
    if kind == "normal":
        n = v * 2 - 1
        r.le("normal_backfacing", float((n[:, 2] < 0).mean()), P["max_backfacing"], hint="rays hit the wrong side of the source: "
             "lower extrusion / ray_distance, or bake separate parts one by one")
        r.le("normal_length_error", float(np.abs(np.median(np.linalg.norm(n, axis=1)) - 1)), 0.05,
             hint="these are not unit normals: the map was changed by a colour transform")
        r.check("normal_detail", float(v[:, :2].std()), not sources or v[:, :2].std() > 0.002, "> 0.002",
                "the map is flat: no detail came from the source", severity="warn")
    elif kind == "ao":
        r.ge("ao_mean", float(v.mean()), 0.1, hint="almost black: the target is inside other geometry or the source covers it")


def assign_material(targets, files):
    """One Principled material that reads the baked files; ao is left as an unconnected node for the export step."""
    name = f"{targets[0].name}_baked"
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    t = mat.node_tree
    t.nodes.clear()
    out, bsdf = t.nodes.new("ShaderNodeOutputMaterial"), t.nodes.new("ShaderNodeBsdfPrincipled")
    out.location, bsdf.location = (400, 0), (0, 0)
    t.links.new(bsdf.outputs[0], out.inputs["Surface"])
    for i, (kind, path) in enumerate(files.items()):
        node = t.nodes.new("ShaderNodeTexImage")
        node.name = node.label = kind
        node.location = (-700, 300 - 300 * i)
        node.image = bpy.data.images.load(path, check_existing=True)
        node.image.reload()
        node.image.colorspace_settings.name = "sRGB" if MAPS[kind][2] else "Non-Color"
        if kind == "normal":
            nm = t.nodes.new("ShaderNodeNormalMap")
            nm.location = (-300, 300 - 300 * i)
            t.links.new(node.outputs["Color"], nm.inputs["Color"])
            t.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])
        elif kind == "emission":
            t.links.new(node.outputs["Color"], bsdf.inputs["Emission Color"])
            bsdf.inputs["Emission Strength"].default_value = 1.0
        elif kind != "ao":
            t.links.new(node.outputs["Color"], bsdf.inputs[MAPS[kind][1]])
    for ob in targets:
        ob.data.materials.clear()
        ob.data.materials.append(mat)
    return name


def preflight(r, P, targets, sources):
    """Everything that would make Cycles fail or bake garbage. False = do not bake."""
    ok = r.check("targets_found", len(targets), len(targets) > 0, "> 0", "pass target=<object or collection with meshes>")
    if P["source"]:
        ok &= r.check("sources_found", len(sources), len(sources) > 0, "> 0", "source names no mesh besides the target")
    bad = [m for m in P["maps"] if m not in MAPS]
    ok &= r.check("maps_known", bad, not bad and bool(P["maps"]), "known maps", f"use {', '.join(MAPS)}")
    folder = P["out"] or ("//textures" if bpy.data.filepath else None)
    ok &= r.check("out_folder", folder, folder is not None, "a folder", "the .blend is not saved: pass out=<folder>")
    ok &= r.check("cycles", "cycles", hasattr(bpy.context.scene, "cycles"), "enabled", "enable the Cycles add-on")
    bpy.context.view_layer.update()
    hidden = [o.name for o in targets + sources if o.hide_render or not uvkit.selectable(o)]
    ok &= r.check("reachable", hidden[:8], not hidden, "all visible", "unhide them in the viewport and in renders")
    if not ok:
        return None
    seen = len(r.checks)
    uvkit.layout_gate(r, targets, texture_px=P["size"], margin_px=2, atlas=True, max_stretch=1e9, max_density_cv=1e9,
                      min_usage=0, allow_flipped=True)
    return bpy.path.abspath(folder) if all(c["ok"] for c in r.checks[seen:]) else None


def main():
    P = gauge.params(globals(), target=None, source=None, maps=["normal", "ao"], out=None, size=1024, margin_px=8, samples=None,
                     extrusion=None, ray_distance=None, max_missed=0.005, max_backfacing=0.01, assign=False)
    if isinstance(P["maps"], str):
        P["maps"] = [m.strip() for m in P["maps"].split(",")]
    r = gauge.Report("bake")
    r.info["maps"], r.info["files"] = {}, {}
    targets = gauge.pick(P["target"]) if P["target"] else []
    sources = [o for o in gauge.pick(P["source"]) if o not in targets] if P["source"] else []
    folder = preflight(r, P, targets, sources)
    if folder is None:
        return r.emit()
    diagonal = float(np.linalg.norm(gauge.size_of(targets)))
    extrusion = diagonal * 0.02 if P["extrusion"] is None else P["extrusion"]
    dist = (extrusion, extrusion * 3 if P["ray_distance"] is None else P["ray_distance"])
    r.info.update(extrusion_m=dist[0], ray_distance_m=dist[1], size=P["size"])
    tris = [uvkit.triangles(o) for o in targets]
    own = uvkit.raster(np.concatenate([t[1] for t in tris]),
                       np.concatenate([t[2] + 100_000 * i for i, t in enumerate(tris)]), P["size"])[1]
    os.makedirs(folder, exist_ok=True)
    sc = bpy.context.scene
    keep = (sc.render.engine, sc.cycles.samples)
    hide = [o for o in sc.objects if not o.hide_render and o not in targets + sources]  # neighbours would darken the AO
    try:
        sc.render.engine = "CYCLES"
        for o in hide:
            o.hide_render = True
        for kind in P["maps"]:
            px, bad = bake_map(kind, targets, sources, P, dist)
            if bad:
                r.check(f"{kind}_principled", bad[:8], False, "Principled BSDF", "these materials have another shader on the "
                        "surface, so there is no such value to read: rebuild them on a Principled BSDF")
                continue
            gate_map(r, kind, px, own, P, sources)
            px = fill_margin(px, px[..., 3] > 0.5, P["margin_px"])
            px[..., 3] = 1.0
            path = os.path.join(folder, f"{P['target'] if isinstance(P['target'], str) else targets[0].name}_{kind}.png")
            save_map(px, path, MAPS[kind][2])
            back = gauge.load_pixels(path)[::-1]
            err = float(np.abs(back[..., :3] - np.clip(px[..., :3], 0, 1)).max())
            r.le(f"{kind}_file_error", err, 0.01, hint="the PNG does not hold the baked values: check the image colour space")
            r.info["files"][kind] = path
    finally:
        for o in hide:
            o.hide_render = False
        sc.cycles.samples = keep[1]
        sc.render.engine = keep[0]
    if P["assign"]:
        if r.check("assigned", r.ok, r.ok, "all checks pass", "materials were left alone because a check failed"):
            r.info["material"] = assign_material(targets, r.info["files"])
    r.emit()


main()
