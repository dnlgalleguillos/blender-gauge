---
name: gauge-uv-bake
description: Unwrap UVs and bake texture maps in Blender, verified with numbers - overlaps, island spacing in pixels, stretch, texel density, rays that missed, wrong-side normals. Use for UV unwrapping, atlases, high to low poly normal or AO bakes, and turning procedural materials into textures.
---

# Gauge UV and bake

Order: finished mesh -> unwrap -> UV gate -> bake -> look at it. A bake on a bad layout wastes minutes, so `bake.py` refuses to start on one.

## Unwrap
```
run_blender_script path=skills/gauge-uv-bake/scripts/unwrap.py args={"collection": "Crate_low", "texture_px": 2048, "margin_px": 8}
```
| Need | Args |
|---|---|
| Hard surface, props (default) | `method="smart"`, `angle` 50: lower = less stretch, more islands |
| Clean, planned islands | mark seams first, then `method="seams"`; `mark_seams=true` adds the edges sharper than `angle` |
| Several objects on one texture | `atlas=true` (same px per metre everywhere) |
| The mesh already has UVs | refused until `replace=true`, or `layer="Bake"` to write a new map and keep the old one |

Closed round shapes (cylinder, sphere) need a seam to open them: `mark_seams` alone does not add one on a smooth side.

## UV gate
`scripts/uv_gate.py` -> gate `uv-layout` (read only; `unwrap.py` runs the same checks). It rasterises the active UV map of the evaluated mesh, in world scale.

| Check | Fails when | Typical fix |
|---|---|---|
| `has_uv`, `zero_uv_faces`, `out_of_bounds_faces` | any | unwrap, pack |
| `overlap` | > 0.1 % of the used pixels are shared | pack; apply Mirror / Array first. Raise `max_overlap` if you stack islands on purpose |
| `island_gap_px` | islands closer than `margin_px` | pack with more margin, larger texture |
| `stretch_p95` | > 1.5 (1 = no distortion) | lower `angle`, add seams, apply object scale |
| `density_cv` | > 0.25 | average islands scale |
| `flipped_faces` | any, unless `allow_flipped` | flip the island; check the mesh normals too |
| `px_per_m` | below `min_px_per_m` (opt-in) | larger texture |
| `usage` | < 40 % (advice) | fewer, straighter islands |

`island_gap_px` stops counting at `margin_px`: a value equal to the limit means "at least".

## Bake
```
run_blender_script path=skills/gauge-uv-bake/scripts/bake.py timeout_s=900
  args={"target": "Crate_low", "source": "Crate_high", "maps": ["normal", "ao"], "size": 2048, "out": "/abs/textures"}
```
- With `source`: high to low. Without it: the target's own materials become textures (procedural -> image).
- Maps: `normal` (tangent, OpenGL Y+), `ao`, `color`, `roughness`, `metallic`, `emission`. PNG, 8 bit.
- `color`, `roughness` and `metallic` are read from the Principled BSDF inputs, so metals keep their colour (Cycles' own diffuse bake returns black for them).
- Other objects are hidden while baking so they do not darken the AO. Materials, selection, engine and samples are put back.
- `assign=true` replaces the target's materials with one that uses the files, only when every check passed.

| Check (gate `bake`) | Fails when | Typical fix |
|---|---|---|
| `<map>_missed` | > 0.5 % of the pixels got no ray hit | raise `extrusion` and `ray_distance`; same position for both objects |
| `normal_backfacing` | > 1 % of normals point inwards | lower `extrusion` / `ray_distance`, bake parts separately, fix flipped source normals |
| `normal_length_error` | not unit vectors | colour transform on a data map |
| `normal_detail` | flat map (advice) | source has no extra detail or is not the right object |
| `ao_mean` | almost black | target buried in other geometry |
| `<map>_principled` | surface is not a Principled BSDF | rebuild that material, see `gauge-materials` |
| `<map>_file_error` | PNG differs from the baked values | colour space |

Tune at `size=256` first (seconds), then bake at full size. `extrusion` defaults to 2 % of the target's diagonal and `ray_distance` to three times that: both must exceed the largest gap between low and high.

## Rules
- Unwrap after the shape is final: any topology change invalidates UVs and bakes.
- For normal maps put a seam on every hard edge; smooth shading across a 90 degree edge bakes gradients.
- `margin_px` 8 for 1K, 16 for 2K and up when the engine uses mipmaps.
- Baking blocks Blender. Above 2K or with heavy sources, save a copy and run headless.
- Afterwards: `look` with `textured` shading, then `gauge-export` with its texture budget.

## Limits
Square textures, one UV tile (no UDIM), up to 200k triangles per target. Materials set inside Geometry Nodes, alpha and displacement are not baked.
