import os, sys; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import math
import tempfile

from common import *

UNWRAP, GATE, BAKE = (skill_script("gauge-uv-bake", n) for n in ("unwrap.py", "uv_gate.py", "bake.py"))
sys.path.insert(0, os.path.dirname(UNWRAP))
import uvkit  # noqa: E402

OUT = tempfile.mkdtemp(prefix="gauge_bake_")


def quad(name, uv=((.1, .1), (.9, .1), (.9, .9), (.1, .9)), slope=0.0, z=0.0, size=(1, 1)):
    """A 2 x 2 m plane (times size), tilted by `slope` radians along X, with the given UVs (None = no UV map)."""
    s = math.tan(slope)
    (x, y) = size
    ob = mesh_obj(name, [(-x, -y, z - s), (x, -y, z + s), (x, y, z + s), (-x, y, z - s)], [(0, 1, 2, 3)])
    if uv:
        lay = ob.data.uv_layers.new(name="UVMap")
        for i, v in enumerate(uv):
            lay.uv[i].vector = v
    return ob


def two_quads(uv_b, scale_b=1.0):
    """Two separate 1 m faces in one mesh: the first on UV 0.05-0.45, the second wherever the test wants it."""
    s = scale_b
    ob = mesh_obj("Two", [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (3, 0, 0), (3 + s, 0, 0), (3 + s, s, 0), (3, s, 0)],
                  [(0, 1, 2, 3), (4, 5, 6, 7)])
    lay = ob.data.uv_layers.new(name="UVMap")
    for i, v in enumerate([(.05, .05), (.45, .05), (.45, .45), (.05, .45)] + list(uv_b)):
        lay.uv[i].vector = v
    return ob


def square(x, y, w):
    return [(x, y), (x + w, y), (x + w, y + w), (x, y + w)]


def one(script, **args):
    g, _ = run_script(script, **args)
    assert len(g) == 1, f"{len(g)} GAUGE_JSON lines"
    return g[0]


def value(gate, name):
    return next(c["value"] for c in gate["checks"] if c["name"] == name)


# ----------------------------------------------------------------------------- uv_gate

@test
def gate_measures_a_known_layout():
    fresh()
    two_quads(square(.55, .05, .4))
    g = one(GATE, collection="Two", texture_px=1000)
    assert g["pass"], g["failed"]
    m = g["info"]["layouts"][0]
    assert m["islands"] == 2 and m["overlap"] == 0 and abs(m["stretch_p95"] - 1) < 1e-3 and m["density_cv"] < 1e-3, m
    assert abs(m["px_per_m"] - 400) < 0.5 and abs(m["usage"] - 0.32) < 0.005, m


@test
def gate_catches_each_defect():
    for label, uv, scale, expect in (
            ("overlap", square(.25, .05, .4), 1, "overlap"),
            ("gap", square(.453, .05, .4), 1, "island_gap_px"),
            ("diagonal gap", square(.453, .453, .4), 1, "island_gap_px"),
            ("bounds", square(.75, .05, .4), 1, "out_of_bounds_faces"),
            ("density", square(.55, .05, .4), 4, "density_cv"),
            ("flipped", square(.55, .05, .4)[::-1], 1, "flipped_faces"),
            ("zero", [(.6, .6)] * 4, 1, "zero_uv_faces"),
            ("stretch", [(.55, .05), (.95, .05), (.95, .15), (.55, .15)], 1, "stretch_p95")):
        fresh()
        two_quads(uv, scale)
        g = one(GATE, collection="Two", max_density_cv=0.7 if label == "stretch" else 0.25)
        assert g["failed"] == ([expect, "island_gap_px"] if label == "overlap" else [expect]), f"{label}: {g['failed']}"
        assert next(c for c in g["checks"] if c["name"] == expect)["hint"], label


@test
def gate_sees_scale_modifiers_and_missing_uvs():
    fresh()
    ob = quad("Q")
    assert one(GATE, collection="Q")["pass"]
    ob.scale = (3, 1, 1)
    bpy.context.view_layer.update()
    assert one(GATE, collection="Q")["failed"] == ["stretch_p95"]
    ob.scale = (1, 1, 1)
    ob.modifiers.new("Array", "ARRAY")
    assert "overlap" in one(GATE, collection="Q")["failed"]
    quad("NoUV", uv=None)
    assert one(GATE, collection="NoUV")["failed"] == ["has_uv"]
    assert one(GATE, collection="Missing")["failed"] == ["meshes_found"]


@test
def atlas_compares_objects_with_each_other():
    fresh()
    quad("A"), quad("B")
    assert one(GATE)["pass"], "each object on its own texture is fine"
    assert "overlap" in one(GATE, atlas=True)["failed"]


# ----------------------------------------------------------------------------- unwrap

@test
def unwrap_passes_its_gate_at_every_size():
    for px in (256, 1024, 4096):
        fresh()
        cube("Box")
        g = one(UNWRAP, collection="Box", texture_px=px)
        assert g["gate"] == "uv-unwrap" and g["pass"], (px, g["failed"])
        assert value(g, "island_gap_px") >= 8, px


@test
def unwrap_handles_curved_and_organic_meshes():
    fresh()
    bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=16, calc_uvs=False)
    bpy.context.object.name = "Ball"
    bpy.ops.mesh.primitive_monkey_add(calc_uvs=False)
    bpy.context.object.name = "Monkey"
    for name in ("Ball", "Monkey"):
        g = one(UNWRAP, collection=name, replace=True)
        assert g["pass"], (name, g["failed"])


@test
def unwrap_packs_an_atlas_with_even_density():
    fresh()
    cube("Big", 2.0), cube("Small", 0.5, (3, 0, 0))
    g = one(UNWRAP, collection=["Big", "Small"], atlas=True)
    assert g["pass"], g["failed"]
    assert len(g["info"]["layouts"]) == 1 and value(g, "density_cv") < 0.02
    fresh()
    cube("Big", 2.0), cube("Small", 0.5, (3, 0, 0))
    g = one(UNWRAP, collection=["Big", "Small"])
    assert g["pass"] and min(m["usage"] for m in g["info"]["layouts"]) > 0.4, g["info"]


@test
def unwrap_by_seams():
    fresh()
    ob = cube("Box")
    g = one(UNWRAP, collection="Box", method="seams", mark_seams=True)
    assert g["pass"], g["failed"]
    assert sum(e.use_seam for e in ob.data.edges) == 12 and g["info"]["layouts"][0]["islands"] == 6
    assert one(UNWRAP, collection="Box", method="magic", replace=True)["failed"] == ["method"]


@test
def unwrap_protects_existing_work():
    fresh()
    ob = quad("Q")
    before = [tuple(u.vector) for u in ob.data.uv_layers["UVMap"].uv]
    assert one(UNWRAP, collection="Q")["failed"] == ["existing_uvs"]
    g = one(UNWRAP, collection="Q", layer="Bake")
    assert g["pass"], g["failed"]
    assert [tuple(u.vector) for u in ob.data.uv_layers["UVMap"].uv] == before and ob.data.uv_layers.active.name == "Bake"
    a = cube("A")
    twin = bpy.data.objects.new("Twin", a.data)
    bpy.context.scene.collection.objects.link(twin)
    assert one(UNWRAP, collection="A")["failed"] == ["shared_mesh"] and not a.data.uv_layers
    twin.hide_set(True)
    assert "reachable" in one(UNWRAP, collection=["A", "Twin"])["failed"]
    assert one(UNWRAP)["failed"] == ["meshes_found"], "must not unwrap the whole scene by default"


@test
def unwrap_restores_selection_and_mode():
    fresh()
    cube("Box")
    other = cube("Other", loc=(5, 0, 0))
    bpy.context.view_layer.update()
    bpy.context.view_layer.objects.active = other
    other.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    assert one(UNWRAP, collection="Box")["pass"]
    assert bpy.context.view_layer.objects.active == other and other.mode == "EDIT"
    bpy.ops.object.mode_set(mode="OBJECT")
    assert other.select_get() and not bpy.data.objects["Box"].select_get() and not other.data.uv_layers


# ----------------------------------------------------------------------------- bake

@test
def baked_normal_matches_the_real_angle():
    fresh()
    quad("Lo"), quad("Hi", uv=None, slope=math.radians(10))
    g = one(BAKE, target="Lo", source="Hi", maps=["normal"], extrusion=0.3, size=128, out=OUT)
    assert g["pass"], g["failed"]
    want = [.5 - .5 * math.sin(math.radians(10)), .5, .5 + .5 * math.cos(math.radians(10))]
    got = g["info"]["maps"]["normal"]["mean"]
    assert max(abs(a - b) for a, b in zip(want, got)) < 0.004, (want, got)
    px = gauge.load_pixels(g["info"]["files"]["normal"])
    assert px.shape == (128, 128, 4) and px[..., 3].min() == 1
    edge = int(.1 * 128)  # UVs start at 0.1: the margin continues the colour, then the background starts
    assert abs(px[64, edge - 4, 2] - want[2]) < 0.01 and px[64, 1, 2] == 0, px[64, :edge + 2, 2]


@test
def bake_reports_missed_rays_and_wrong_side():
    fresh()
    quad("Lo"), quad("Hi", uv=None, slope=math.radians(10))
    g = one(BAKE, target="Lo", source="Hi", maps=["normal"], extrusion=0.01, size=128, out=OUT)
    assert g["failed"] == ["normal_missed"], g["failed"]
    fresh()
    quad("Lo")
    hi = quad("Hi", uv=None, z=0.01)
    hi.data.flip_normals()
    g = one(BAKE, target="Lo", source="Hi", maps=["normal"], extrusion=0.1, size=128, out=OUT)
    assert "normal_backfacing" in g["failed"], g


@test
def bake_reads_authored_material_values_even_on_metal():
    fresh()
    ob = quad("M")
    mat = bpy.data.materials.new("Gold")
    ob.data.materials.append(mat)
    b = mat.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (.5, .2, .05, 1)
    b.inputs["Metallic"].default_value, b.inputs["Roughness"].default_value = 1.0, 0.3
    nodes, engine = len(mat.node_tree.nodes), bpy.context.scene.render.engine
    g = one(BAKE, target="M", maps="color,roughness,metallic", size=64, out=OUT)
    assert g["pass"], g["failed"]
    m = g["info"]["maps"]
    want = [gauge.to_srgb(v) for v in (.5, .2, .05)]
    assert max(abs(a - b) for a, b in zip(want, m["color"]["mean"])) < 0.005, m
    assert abs(m["roughness"]["mean"][0] - .3) < .005 and m["metallic"]["mean"][0] == 1, m
    # nothing is left behind
    assert [x.name for x in bpy.data.materials] == ["Gold"] and len(mat.node_tree.nodes) == nodes
    assert ob.data.materials[0] == mat and not bpy.data.images and bpy.context.scene.render.engine == engine


@test
def ao_ignores_neighbours_and_sees_the_source():
    fresh()
    quad("Floor"), quad("Lid", z=0.2)
    g = one(BAKE, target="Floor", maps=["ao"], size=64, out=OUT)
    assert g["pass"] and g["info"]["maps"]["ao"]["mean"][0] > 0.99, g["info"]
    assert not bpy.data.objects["Lid"].hide_render
    assert not bpy.data.objects["Floor"].data.materials, "the temporary slot must go away"


@test
def bake_refuses_bad_input():
    fresh()
    quad("Lo", uv=None)
    empty = tempfile.mkdtemp(prefix="gauge_bake_none_")
    assert one(BAKE, target="Lo", out=empty)["failed"] == ["has_uv"]
    quad("A"), quad("B")
    assert "overlap" in one(BAKE, target=["A", "B"], out=empty)["failed"]
    assert one(BAKE, target="A", maps=["gloss"], out=empty)["failed"] == ["maps_known"]
    assert one(BAKE, target="A", source="Nope", out=empty)["failed"] == ["sources_found"]
    assert one(BAKE, target="A")["failed"] == ["out_folder"]
    assert one(BAKE)["failed"][0] == "targets_found"
    bpy.data.objects["A"].hide_render = True
    assert one(BAKE, target="A", out=empty)["failed"] == ["reachable"]
    bpy.data.objects["A"].hide_render = False
    mat = bpy.data.materials.new("Glow")
    t = mat.node_tree
    t.links.new(t.nodes.new("ShaderNodeEmission").outputs[0], t.get_output_node("ALL").inputs["Surface"])
    bpy.data.objects["A"].data.materials.append(mat)
    g = one(BAKE, target="A", maps=["color"], size=64, out=empty, assign=True)
    assert "color_principled" in g["failed"] and value(g, "color_principled") == ["Glow"], g
    assert bpy.data.objects["A"].data.materials[0] == mat, "assign must not run after a failed check"
    assert not os.listdir(empty)


@test
def full_path_unwrap_atlas_bake_assign():
    fresh()
    for i in (0, 1):
        cube(f"Low{i}", 1.0, (i * 3, 0, 0))
        hi = cube(f"High{i}", 1.0, (i * 3, 0, 0))
        mod = hi.modifiers.new("Bevel", "BEVEL")
        mod.width, mod.segments = 0.05, 3
    assert one(UNWRAP, collection=["Low0", "Low1"], atlas=True, texture_px=256, margin_px=4)["pass"]
    g = one(BAKE, target=["Low0", "Low1"], source=["High0", "High1"], maps=["normal", "ao", "roughness"], size=256,
            extrusion=0.05, margin_px=4, out=OUT, assign=True)
    assert g["pass"], [c for c in g["checks"] if not c["ok"]]
    assert g["info"]["maps"]["normal"]["std"][0] > 0.02, "the bevel must show in the normal map"
    mat = bpy.data.objects["Low1"].data.materials[0]
    assert mat.name == g["info"]["material"] == "Low0_baked"
    n = mat.node_tree.nodes
    assert n["normal"].image.colorspace_settings.name == "Non-Color" and n["Principled BSDF"].inputs["Normal"].is_linked
    # a second run replaces files and material instead of piling up
    one(BAKE, target=["Low0", "Low1"], source=["High0", "High1"], maps=["normal"], size=256, extrusion=0.05, out=OUT, assign=True)
    assert [m.name for m in bpy.data.materials] == ["Low0_baked"], list(bpy.data.materials)


run()
