# Changelog

## Unreleased
- `gauge-uv-bake`: ninth skill. Unwrap and atlas packing, a UV layout gate (overlap, island gap in pixels, stretch, texel density) and a bake script that checks missed rays, normal direction and the written files. 16 tests.
- Fixed `kit.cylinder` with a bevel: the vertical edges were bevelled too, which left inward-facing faces at the rims.
- `examples/wavy-cubes`: a full procedural scene (instanced bevelled cubes, noise-lifted grid, attribute-driven two-colour material, grazing camera with DoF) with its render, README and 3 tests.
- CI: GitHub Actions runs the static checks on every push and pull request.

## 0.1.0
First release. Written from scratch.
- `lib/gauge.py`: reports with value / limit / hint, parameter handling, mesh and scene measurements, camera framing, image statistics and comparison, node-tree dump / build / text, Geometry Nodes helpers (`gn_make`, `gn_set`, `instance_count`), isolated workspaces.
- Eight skills: `gauge-core`, `gauge-scene`, `gauge-modeling`, `gauge-materials`, `gauge-geonodes`, `gauge-light-render`, `gauge-reference`, `gauge-export`.
- Gallery of renders produced by the skills' own scripts, each with its gate results (`assets/gallery/gates.json`).
- Tooling: `tools/check_repo.py`, `tools/run_tests.py`, `tools/sync_lib.py`, `tools/install.py`.
