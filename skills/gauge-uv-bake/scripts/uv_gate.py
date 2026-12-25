"""Gate a UV layout: overlaps, island spacing in pixels, stretch, even texel density, flipped or out-of-range faces.

Usage (live):  run_blender_script path=skills/gauge-uv-bake/scripts/uv_gate.py args={"collection": "Props", "texture_px": 2048}
Usage (file):  python run_headless.py uv_gate.py --blend asset.blend collection=Props atlas=true
Args: collection (object or collection name, default whole scene), texture_px (1024), margin_px (8), atlas (bool, false:
      true when all objects share one texture), max_stretch (1.5), max_density_cv (0.25), max_overlap (0.001),
      min_usage (0.4, advice), min_px_per_m (opt-in), allow_flipped (bool, false).
Measures the active UV map of the evaluated mesh. Read only. Prints one GAUGE_JSON line, gate "uv-layout".
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gauge
import uvkit

P = gauge.params(globals(), collection=None, texture_px=1024, margin_px=8, atlas=False, max_stretch=1.5,
                 max_density_cv=0.25, max_overlap=0.001, min_usage=0.4, min_px_per_m=None, allow_flipped=False)
r = gauge.Report("uv-layout")
objs = gauge.pick(P["collection"])
r.check("meshes_found", len(objs), len(objs) > 0, "> 0", "nothing to measure: check the collection name")
if objs:
    uvkit.layout_gate(r, objs, **{k: P[k] for k in ("texture_px", "margin_px", "atlas", "max_stretch", "max_density_cv",
                                                   "max_overlap", "min_usage", "min_px_per_m", "allow_flipped")})
r.emit()
