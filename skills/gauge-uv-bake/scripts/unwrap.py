"""Unwrap meshes, even out texel density, pack with a margin given in pixels, then gate the result.

Usage (live):  run_blender_script path=skills/gauge-uv-bake/scripts/unwrap.py args={"collection": "Crate", "texture_px": 2048}
Usage (file):  python run_headless.py unwrap.py --blend asset.blend collection=Crate atlas=true
Args: collection (object or collection name, required), method ("smart" or "seams": uses the seams in the mesh),
      angle (degrees, 50: smart-project limit; with "seams" and mark_seams=true, edges sharper than this become seams),
      mark_seams (bool, false), texture_px (1024), margin_px (8), atlas (bool, false: pack all objects on one texture),
      layer (UV map to write; default the active one, "UVMap" when there is none), replace (bool, false: needed to
      overwrite a UV map that already exists), max_stretch (1.5), max_density_cv (0.25).
Never overwrites existing UVs or meshes shared with objects outside the selection unless told to. Restores selection and
mode. Prints one GAUGE_JSON line, gate "uv-unwrap" (the uv-layout checks run on the result).
"""
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bpy

import gauge
import uvkit


def unwrap(objs, P):
    with uvkit.Selection(objs, objs[0]):
        for ob in objs:
            uvs = ob.data.uv_layers
            name = P["layer"] or (uvs.active.name if uvs.active else "UVMap")
            uvs.active = uvs.get(name) or uvs.new(name=name)
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.reveal(select=False)
        bpy.ops.mesh.select_all(action="SELECT")
        # a small margin now: islands that touch by chance would be welded into one by the packer and lose their seam
        if P["method"] == "seams":
            if P["mark_seams"]:
                bpy.ops.mesh.select_all(action="DESELECT")
                bpy.ops.mesh.select_mode(type="EDGE")
                bpy.ops.mesh.edges_select_sharp(sharpness=math.radians(P["angle"]))
                bpy.ops.mesh.mark_seam(clear=False)
                bpy.ops.mesh.select_all(action="SELECT")
            bpy.ops.uv.unwrap(method="ANGLE_BASED", margin=0.005)
        else:
            bpy.ops.uv.smart_project(angle_limit=math.radians(P["angle"]), island_margin=0.005)
        bpy.ops.uv.select_all(action="SELECT")
        bpy.ops.uv.average_islands_scale()
        # one extra pixel each way: island edges rarely fall on pixel borders
        margin = (P["margin_px"] + 2) / P["texture_px"]
        if P["atlas"] or len(objs) == 1:
            bpy.ops.uv.pack_islands(margin_method="FRACTION", margin=margin, rotate=True, shape_method="AABB")
        bpy.ops.object.mode_set(mode="OBJECT")
    if not P["atlas"] and len(objs) > 1:  # every object gets the whole 0-1 square
        for ob in objs:
            with uvkit.Selection([ob], ob):
                bpy.ops.object.mode_set(mode="EDIT")
                bpy.ops.mesh.select_all(action="SELECT")
                bpy.ops.uv.select_all(action="SELECT")
                bpy.ops.uv.pack_islands(margin_method="FRACTION", margin=margin, rotate=True, shape_method="AABB")
                bpy.ops.object.mode_set(mode="OBJECT")


def main():
    P = gauge.params(globals(), collection=None, method="smart", angle=50.0, mark_seams=False, texture_px=1024, margin_px=8,
                     atlas=False, layer=None, replace=False, max_stretch=1.5, max_density_cv=0.25)
    r = gauge.Report("uv-unwrap")
    objs = [o for o in gauge.pick(P["collection"]) if o.data.polygons] if P["collection"] else []
    if not r.check("meshes_found", len(objs), len(objs) > 0, "> 0", "pass collection=<object or collection with meshes>"):
        return r.emit()
    ok = r.check("method", P["method"], P["method"] in ("smart", "seams"), "smart or seams", "use one of the two methods")
    bpy.context.view_layer.update()  # visibility of objects created by a script is stale until then
    hidden = [o.name for o in objs if not uvkit.selectable(o)]
    ok &= r.check("reachable", hidden[:8], not hidden, "all visible", "unhide them in the viewport, operators skip hidden objects")
    users = {}
    for o in objs:
        users.setdefault(o.data, []).append(o)
    shared = [o.name for me, us in users.items() if me.users - me.use_fake_user > len(us) or (P["atlas"] and len(us) > 1)
              for o in us]
    ok &= r.check("shared_mesh", shared[:8], not shared, "none", "other objects use this mesh too: include them in the selection "
                  "(without atlas) or make the mesh single-user")
    kept = [] if P["replace"] else [o.name for o in objs if (o.data.uv_layers.get(P["layer"]) if P["layer"] else o.data.uv_layers)]
    ok &= r.check("existing_uvs", kept[:8], not kept, "none", "these already have UVs: pass replace=true to overwrite, or "
                  "layer=<new name> to keep them")
    if not ok:
        return r.emit()
    unwrap([us[0] for us in users.values()], P)
    uvkit.layout_gate(r, objs, texture_px=P["texture_px"], margin_px=P["margin_px"], atlas=P["atlas"],
                      max_stretch=P["max_stretch"], max_density_cv=P["max_density_cv"])
    r.emit()


main()
