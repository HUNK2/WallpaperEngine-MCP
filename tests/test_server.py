"""Tests through a real MCP client. Opens no windows; needs the installed app to read.

Run: py -3.11 tests\\test_server.py
"""
import asyncio
import json
import math
import pathlib
import struct
import sys
import tempfile

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import get_default_environment, stdio_client
from PIL import Image, ImageDraw

SERVER = pathlib.Path(__file__).resolve().parent.parent / "wallpaper_mcp" / "server.py"
PASS = """varying vec2 v_TexCoord;
uniform sampler2D g_Texture0; // {"hidden":true}
uniform sampler2D g_Texture1; // {"hidden":true}
uniform float u_keep; // {"material":"keep","label":"Keep","default":0.9,"range":[0,1]}
void main() { gl_FragColor = texSample2D(g_Texture0, v_TexCoord) + texSample2D(g_Texture1, v_TexCoord) * u_keep; }
"""


def write_glb(path):
    """Two triangles, the second moved up by 1, with one red and one half-seen material."""
    blob = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0) + struct.pack("<3H", 0, 1, 2) + b"\0\0"
    part = {"attributes": {"POSITION": 0}, "indices": 1}
    text = json.dumps({
        "asset": {"version": "2.0"}, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0, "children": [1]}, {"mesh": 1, "translation": [0, 1, 0]}],
        "meshes": [{"primitives": [{**part, "material": 0}]}, {"primitives": [{**part, "material": 1}]}],
        "materials": [{"pbrMetallicRoughness": {"baseColorFactor": [1, 0, 0, 1]}}, {"alphaMode": "BLEND"}],
        "bufferViews": [{"buffer": 0, "byteLength": 36}, {"buffer": 0, "byteOffset": 36, "byteLength": 6}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"}, {"bufferView": 1, "componentType": 5123, "count": 3, "type": "SCALAR"}],
        "buffers": [{"byteLength": len(blob)}]}).encode()
    text += b" " * (-len(text) % 4)
    path.write_bytes(b"glTF" + struct.pack("<II", 2, 28 + len(text) + len(blob)) + struct.pack("<I4s", len(text), b"JSON") + text + struct.pack("<I4s", len(blob), b"BIN\0") + blob)


def check_lab():
    """What the Test Lab writes into a copy."""
    sys.path.insert(0, str(SERVER.parent))
    import lab

    class Canvas:
        window, kind, flat = (1000, 500), "scene", True
    p = lab.Pretend(Canvas, after=600, hour=18, path=[(100, 50), (900, 50)], seconds=4, clicks=[(500, 250)], sound="beat")
    shader = """uniform float g_Time; // clock
uniform float g_Daytime;
uniform vec2 g_PointerPosition;
uniform float g_AudioSpectrum16Left[16];
void main() { gl_FragColor = vec4(g_PointerPosition, sin(g_Time) + g_Daytime, g_AudioSpectrum16Left[3]); }
"""
    out = p.shader(shader)
    assert out.count("uniform float g_Time;") == 1 and "sin((g_Time + 600.0))" in out and "(0.750000)" in out and "labSound(float(3) / 16.0, g_Time)" in out, out
    assert "uniform vec2 g_PointerPosition" not in out and "labMouse(g_Time)" in out and out.index("uniform float g_Time") < out.index("vec2 labMouse") < out.index("void main"), out
    assert p.shader("void main() { gl_FragColor = vec4(1.0); }") == "void main() { gl_FragColor = vec4(1.0); }", "nothing to pretend, nothing changed"
    code = p.script("'use strict';\nexport function cursorClick(e) {}\nexport function update(v) { return engine.runtime + engine.timeOfDay + input.cursorWorldPosition.x; }")
    assert code.startswith("'use strict';") and code.count("export function update(") == 1 and "function labUpdate(v)" in code and "cursorClick(e);" in code, code
    assert "(engine.runtime + LAB_AFTER)" in code and "labWorld(labMouse()).x" in code and "engine.timeOfDay" not in code, code
    code = p.script("'use strict';\nlet on;\nexport function mediaPlaybackChanged(e) { on = e.state; }\nexport function update(v) { return on; }")
    assert "export function media" not in code and "labMedia();" in code and "mediaPlaybackChanged({state: 1});" in code and code.count("export function update(") == 1, code
    assert lab.pretend_cover({"usertextures": [None, {"name": "$mediaThumbnail"}], "textures": [None]}, "x") == {"textures": [None, "x"]}
    code = lab.Pretend(Canvas).script("export function mediaPropertiesChanged(e) { t = e.title; }")
    assert "export function media" not in code and "mediaPlaybackChanged" not in code and "labMedia();" in code, "without pretended sound the user's own song must not show"
    code = p.script("export function update(v) { console.log('at', v); console.error('kept'); return v; }")
    assert "labLog('at', v)" in code and "console.error('kept')" in code and "console.error('LABLOG '" in code, code
    scene = {"objects": [{"id": 1, "name": "Sky"}, {"id": 2, "name": "Group"}, {"id": 3, "name": "A", "parent": 2}, {"id": 4, "name": "B", "parent": 2}, {"id": 5, "name": "In", "parent": 3}]}
    lab.shown(scene, (), ("A",))
    assert [o["name"] for o in scene["objects"] if o.get("visible", True)] == ["Group", "A", "In"], scene
    stripes, noise = Image.linear_gradient("L").resize((1280, 720)).point(lambda v: 255 * (v // 4 % 2)), Image.effect_noise((1280, 720), 90)
    assert lab.worries([("start", noise), ("later", stripes)], [noise]) and not lab.worries([("start", noise), ("later", Image.effect_noise((1280, 720), 80))], [noise])


def check_hints(tmp):
    """The app's own error messages, as it logged them, get the place they come from and a fix."""
    sys.path.insert(0, str(SERVER.parent))
    import hints

    class Fake:
        kind, dir = "scene", tmp
        scene = {"general": {}, "objects": [
            {"name": "Sun", "alpha": {"script": "export function update(v) {\n\tconst l = thisScene.getLayer('nope');\n\treturn l.alpha;\n}", "value": 1}},
            {"name": "Moon", "alpha": {"script": "export function update(v) {\n\treturn v +;\n}", "value": 1}}]}
    (tmp / "shaders" / "effects").mkdir(parents=True)
    (tmp / "shaders" / "effects" / "glow.frag").write_text("varying vec2 v_TexCoord;\nvoid main() {\n\tgl_FragColor = vec4(fract(v_TexCoord.x));\n}\n")
    (tmp / "shaders" / "effects" / "edge.frag").write_text("varying vec2 v_TexCoord;\nfloat f() { return v_TexCoord.x; }\nvoid main() {}\n")
    said = hints.explain(["ps_5_0 shader shaders/effects/glow.frag error:\nshaders\\effects\\glow.frag(69,26-53): error X3004: undeclared identifier 'fract'",
                          "Uncaught TypeError: Cannot read properties of null (reading 'alpha') (line 3, col 10)",
                          "Uncaught SyntaxError: Unexpected token ';' (line 2, col 11)",
                          "Failed opening: models/none.json", "Something the hints do not know",
                          "ps_5_0 shader shaders/effects/edge.frag error:\nshaders\\effects\\edge.frag(66,27-36): error X3004: undeclared identifier 'v_TexCoord'",
                          "Material  error: * Line 1, Column 1\n  Syntax error: value, object or array expected."], Fake)
    assert "this is line 2: float f()" in said[5] and "Only main can see varyings" in said[5] and "Fix: A material is empty" in said[6], said[5:]
    assert "this is line 3: gl_FragColor = vec4(fract(v_TexCoord.x));" in said[0] and "Fix: Write frac instead of fract." in said[0], said[0]
    assert "From the script of layer 'Sun' alpha, line 3: return l.alpha;" in said[1] and "getLayer with a name that does not exist" in said[1], said[1]
    assert "From: Script of layer 'Moon' alpha, line 2" in said[2] and "Fix: A typing mistake" in said[2], said[2]
    assert "models/none.json is not in the project" in said[3] and said[4] == "Something the hints do not know", said


async def run(tmp):
    root = tmp / "projects"
    env = {**get_default_environment(), "WALLPAPER_PROJECTS_DIR": str(root), "WALLPAPER_EDITOR_DIR": str(tmp / "editor"), "WALLPAPER_DOCS_CACHE": str(tmp / "docs")}
    Image.new("RGB", (1600, 1200), (40, 60, 90)).save(tmp / "back.jpg")
    Image.new("RGBA", (400, 300), (200, 60, 90, 128)).save(tmp / "cut out.png")
    (tmp / "bad.png").write_text("not a picture")
    for name in ("clip.mp4", "clip.webm", "wind.ogg", "rain.mp3", "tool.exe"):
        (tmp / name).write_bytes(b"0000")
    write_glb(tmp / "two.glb")
    async with stdio_client(StdioServerParameters(command=sys.executable, args=[str(SERVER)], env=env)) as io, ClientSession(*io) as s:
        await s.initialize()

        async def ok(name, /, **args):
            r = await s.call_tool(name, args)
            assert not r.isError, (name, args, r.content[0].text)
            return json.loads(r.content[0].text)

        async def fails(words, name, /, **args):
            r = await s.call_tool(name, args)
            assert r.isError, (name, args, "should have failed")
            assert words.lower() in r.content[0].text.lower(), (words, r.content[0].text)

        def scene(name="Demo"):
            return json.loads((root / name / "scene.json").read_text("utf-8"))

        tools = (await s.list_tools()).tools
        for t in tools:
            assert t.description and t.annotations.title and t.annotations.readOnlyHint is not None, t.name
        print(len(tools), "tools,", len(json.dumps([t.model_dump(exclude_none=True) for t in tools])), "characters of schema")

        # projects
        await ok("create_wallpaper", name="Demo", background="#102030")
        await fails("already exists", "create_wallpaper", name="Demo")
        for bad in ("..", "../x", "a/b", "C:\\x", ""):
            await fails("name may use", "create_wallpaper", name=bad)
            await fails("name may use", "get_wallpaper", wallpaper=bad)
        await fails("no wallpaper named", "get_wallpaper", wallpaper="Nope")
        assert (await ok("get_wallpaper"))["wallpapers"] == ["Demo"]

        # image layers
        a = (await ok("add_image_layer", wallpaper="Demo", image=str(tmp / "back.jpg"), name="Back"))["layer"]
        assert (a["x"], a["y"], a["scale"], a["size_on_canvas"]) == (960, 540, 1.2, [1920, 1440]), a
        b = (await ok("add_image_layer", wallpaper="Demo", image=str(tmp / "cut out.png"), name="Back", fit="original", x=100, y=80))["layer"]
        assert (b["name"], b["x"], b["y"], b["scale"]) == ("Back 2", 100, 80, 1), b
        assert scene()["objects"][1]["origin"].split()[1] == "1000.00000"
        await fails("no file", "add_image_layer", wallpaper="Demo", image=str(tmp / "none.png"), name="x")
        await fails("full path", "add_image_layer", wallpaper="Demo", image="back.jpg", name="x")
        await fails("as a picture", "add_image_layer", wallpaper="Demo", image=str(tmp / "bad.png"), name="x")

        # update keeps the rest
        c = (await ok("update_layer", wallpaper="Demo", layer="Back 2", x=300, angle=90, opacity=0.5, color="#ff0000", new_name="Cut", order=0))["layer"]
        assert (c["x"], c["y"], c["angle"], c["opacity"], c["name"]) == (300, 80, 90, 0.5, "Cut"), c
        assert [o["name"] for o in scene()["objects"]] == ["Cut", "Back"]
        await fails("layers: 'cut', 'back'", "update_layer", wallpaper="Demo", layer="Nope", x=1)
        await fails("color must be", "update_layer", wallpaper="Demo", layer="Cut", color="red")
        await fails("only work on text", "update_layer", wallpaper="Demo", layer="Cut", text="hi")

        # effects
        shapes = [{"kind": "polygon", "points": [[0, 0.5], [1, 0.5], [1, 1], [0, 1]]}]
        e = (await ok("set_effect", wallpaper="Demo", layer="Back", effect="waterripple", settings={"ripplestrength": 0.1}, mask={"shapes": shapes, "feather": 0}))
        assert e["effect_index"] == "0" and e["layer"]["effects"][0]["options"]["MASK"] == 1, e
        tex = scene()["objects"][1]["effects"][0]["passes"][0]["textures"]
        mask = Image.open(root / "Demo" / "materials" / (tex[1] + ".png"))
        assert mask.getpixel((10, 10))[0] == 0 and mask.getpixel((10, mask.height - 10))[0] == 255
        before = scene()
        await fails("settings:", "set_effect", wallpaper="Demo", layer="Back", effect="waterripple", settings={"nope": 1})
        await fails("needs 1 number", "set_effect", wallpaper="Demo", layer="Back", index=0, settings={"ripplestrength": [1, 2]})
        await fails("at least 3", "set_effect", wallpaper="Demo", layer="Back", index=0, settings={"ripplestrength": 0.5}, mask={"shapes": [{"kind": "polygon", "points": [[0, 0]]}]})
        await fails("no effect named", "set_effect", wallpaper="Demo", layer="Back", effect="../blur")
        assert scene() == before, "a failed call changed the scene"
        u = await ok("set_effect", wallpaper="Demo", layer="Back", index=0, settings={"ripplestrength": 3}, visible=False)
        assert "slider range" in u["notes"][0] and u["layer"]["effects"][0]["visible"] is False, u

        # every shipped effect, with its own defaults written back, and every preset variant
        await ok("create_wallpaper", name="All")
        await ok("add_image_layer", wallpaper="All", image=str(tmp / "back.jpg"), name="Back")
        effects = (await ok("browse_catalog", kind="effects"))["effects"]
        unset = []
        for e in effects:
            d = await ok("browse_catalog", kind="effects", name=e["effect"])
            full = {k: v["default"] for k, v in d["settings"].items() if v["default"] is not None}
            opts = {k: v["default"] for k, v in d["options"].items()}
            r = await ok("set_effect", wallpaper="All", layer="Back", effect=e["effect"], settings=full, options=opts, mask={"shapes": shapes} if d["accepts_mask"] else None)
            unset += [f"{e['effect']}: {n}" for n in r.get("notes", [])]
        print(len(effects), "effects added; defaults outside their own range:", unset)
        count = 0
        for p in (await ok("browse_catalog", kind="presets"))["presets"]:
            for v in p["variants"]:
                await ok("add_preset", wallpaper="All", preset=p["preset"], variant=int(v))
                count += 1
        print(count, "preset variants added")
        ids = []

        def walk(x):
            if isinstance(x, dict):
                ids.extend([x["id"]] if isinstance(x.get("id"), int) else [])
                for y in x.values():
                    walk(y)
            elif isinstance(x, list):
                for y in x:
                    walk(y)
        walk(scene("All")["objects"])
        doubles = {i for i in ids if ids.count(i) > 1}
        assert not doubles, ("repeated ids", doubles)
        for o in scene("All")["objects"]:
            for e in o.get("effects", []):
                assert (root / "All" / e["file"]).exists(), e["file"]
            for key in ("particle", "image"):
                if isinstance(o.get(key), str) and "/util/" not in o[key]:
                    assert (root / "All" / o[key]).exists(), o[key]
        await fails("variants 0 to", "add_preset", wallpaper="All", preset="rain", variant=99)
        await fails("not on particles", "set_effect", wallpaper="All", layer=next(o["name"] for o in scene("All")["objects"] if "particle" in o), effect="blur")

        # text, adjustment, scripts, scene
        t = (await ok("add_text_layer", wallpaper="Demo", text="Hello", x=200, y=100))["layer"]
        assert (t["type"], t["text"], t["y"]) == ("text", "Hello", 100), t
        await fails("segment7standard", "add_text_layer", wallpaper="Demo", text="x", font="Nope.ttf")
        await ok("add_adjustment_layer", wallpaper="Demo")
        await ok("set_effect", wallpaper="Demo", layer="Whole screen", effect="filmgrain")
        await ok("set_layer_script", wallpaper="Demo", layer="Text", property="text", script="export function update(v){return 'x';}")
        m = (await ok("update_layer", wallpaper="Demo", layer="Text", text="New"))["layer"]
        assert m["text"] == "New" and m["scripted"] == ["text"], m
        await ok("set_layer_script", wallpaper="Demo", layer="Text", property="text", script="")
        assert next(o for o in scene()["objects"] if o["name"] == "Text")["text"] == "New"
        await fails("has no text", "set_layer_script", wallpaper="Demo", layer="Back", property="text", script="x")
        g = await ok("update_scene", wallpaper="Demo", title="New title", bloom=True, parallax=True, background="#ffffff")
        assert g["title"] == "New title" and g["scene"]["bloom"] is True and g["scene"]["cameraparallax"] is True, g
        for q in ("cursor position", "audio buffer", "frametime"):
            r = await ok("search_reference", source="script api", query=q, limit=3)
            assert r["matches"], q
            print(q, "->", r["matches"], r["shown"][0])

        # custom effects
        await ok("create_wallpaper", name="New")
        await ok("add_image_layer", wallpaper="New", image=str(tmp / "back.jpg"), name="Back")
        example = next(t for t in tools if t.name == "write_custom_effect").inputSchema["properties"]["fragment_shader"]["description"].split("Example:\n")[1]
        w = await ok("write_custom_effect", wallpaper="New", effect="soft_tint", fragment_shader=example, title="Soft tint")
        assert w["accepts_mask"] and set(w["settings"]) == {"amount", "tint"} and w["replaced"] is False, w
        e = (await ok("set_effect", wallpaper="New", layer="Back", effect="soft_tint", settings={"Amount": 0.25, "tint": "#ff0000"}, mask={"shapes": shapes}))["layer"]["effects"][0]
        assert e["settings"] == {"amount": 0.25, "tint": "1.00000 0.00000 0.00000"} and e["options"] == {"MASK": 1}, e
        assert (await ok("write_custom_effect", wallpaper="New", effect="soft_tint", fragment_shader=example))["replaced"] is True
        assert (await ok("browse_catalog", kind="effects", name="soft_tint", wallpaper="New"))["fragment_shader"] == example
        assert [e["effect"] for e in (await ok("browse_catalog", kind="effects", search="soft", wallpaper="New"))["effects"]] == ["soft_tint"]
        await fails("no effect named", "browse_catalog", kind="effects", name="soft_tint")
        await fails("no effect named", "set_effect", wallpaper="Demo", layer="Back", effect="soft_tint")
        await fails("app's own", "write_custom_effect", wallpaper="New", effect="blur", fragment_shader=example)
        await fails("gl_fragcolor", "write_custom_effect", wallpaper="New", effect="other", fragment_shader="void main() {}")
        await fails("declare 'varying", "write_custom_effect", wallpaper="New", effect="other", fragment_shader="void main() { gl_FragColor = v_TexCoord.xyxy; }")
        for bad in ("../x", "A b", "x/y"):
            await fails("an effect name needs", "write_custom_effect", wallpaper="New", effect=bad, fragment_shader=example)

        # user settings
        def info():
            return json.loads((root / "New" / "project.json").read_text("utf-8"))["general"]["properties"]

        def back():
            return scene("New")["objects"][0]

        r = await ok("add_user_setting", wallpaper="New", title="Tint amount", kind="slider", default=0.4, min=0, max=1,
                     controls=[{"layer": "Back", "effect_index": 0, "setting": "amount"}, {"layer": "Back", "setting": "scale"}])
        assert r["key"] == "tintamount" and len(r["setting"]["controls"]) == 2, r
        assert info()["tintamount"] == {"order": 100, "text": "Tint amount", "type": "slider", "value": 0.4, "min": 0, "max": 1, "fraction": True, "precision": 3, "step": 0.01}
        assert back()["effects"][0]["passes"][0]["constantshadervalues"]["amount"] == {"user": "tintamount", "value": 0.4}
        assert back()["scale"] == {"user": "tintamount", "value": "0.40000 0.40000 1.00000"}
        # the app uses the user setting's own value, so a later change must reach it and everything else it controls
        await ok("set_effect", wallpaper="New", layer="Back", index=0, settings={"amount": 0.7})
        assert info()["tintamount"]["value"] == 0.7 and back()["scale"] == {"user": "tintamount", "value": "0.70000 0.70000 1.00000"}
        assert back()["effects"][0]["passes"][0]["constantshadervalues"]["amount"] == {"user": "tintamount", "value": 0.7}
        await fails("allows 0 to 1", "update_layer", wallpaper="New", layer="Back", scale=3)
        assert (await ok("add_user_setting", wallpaper="New", title="Show it", kind="checkbox", default=True, controls=[{"layer": "Back", "setting": "visible"}]))["key"] == "showit"
        assert info()["showit"]["value"] is True and back()["visible"] == {"user": "showit", "value": True}
        assert (await ok("add_user_setting", wallpaper="New", title="Volume", kind="slider", default=1, min=0, max=5, decimals=0))["key"] == "volume2"
        assert info()["volume2"]["fraction"] is False and "step" not in info()["volume2"] and info()["volume2"]["value"] == 1 and info()["volume2"]["value"] is not True
        await ok("add_user_setting", wallpaper="New", title="Look", kind="choice", choices=["Calm", "Bold"], show_if="showit.value == true",
                 controls=[{"layer": "Back", "effect_index": 0, "setting": "visible", "when": "Bold"}])
        assert back()["effects"][0]["visible"] == {"user": {"name": "look", "condition": "Bold"}, "value": False}
        await ok("add_user_setting", wallpaper="New", title="Back color", kind="color", default="#00ff00", controls=[{"setting": "background"}])
        assert scene("New")["general"]["clearcolor"] == {"user": "backcolor", "value": "0.00000 1.00000 0.00000"}
        before, props = scene("New"), info()
        await fails("cannot control", "add_user_setting", wallpaper="New", title="x", kind="checkbox", default=True, controls=[{"layer": "Back", "setting": "opacity"}])
        await fails("give 'when'", "add_user_setting", wallpaper="New", existing="look", controls=[{"setting": "bloom"}])
        await fails("between them", "add_user_setting", wallpaper="New", title="x", kind="slider", default=9, min=0, max=1)
        await fails("no user setting", "add_user_setting", wallpaper="New", existing="schemecolor", controls=[{"setting": "background"}])
        await fails("no setting", "add_user_setting", wallpaper="New", existing="showit", controls=[{"setting": "origin"}])
        assert (scene("New"), info()) == (before, props), "a failed call changed the project"
        await ok("add_user_setting", wallpaper="New", existing="look", controls=[{"setting": "bloom", "when": "Bold"}])

        # music, together with a user setting on the same value
        await ok("set_music_response", wallpaper="New", target={"layer": "Back", "setting": "scale"}, sound="bass", loud=1.1)
        assert set(back()["scale"]) == {"user", "value", "script"} and "FROM = 0, TO = 1, QUIET = 1.0, LOUD = 1.1" in back()["scale"]["script"], back()["scale"]
        await ok("set_music_response", wallpaper="New", target={"layer": "Back", "effect_index": 0, "setting": "amount"}, sound="treble")
        sound = "supportsaudioprocessing"
        assert json.loads((root / "New" / "project.json").read_text("utf-8"))["general"][sound] is True
        assert sound not in json.loads((root / "Demo" / "project.json").read_text("utf-8"))["general"]
        await ok("set_music_response", wallpaper="New", target={"layer": "Back", "setting": "scale"}, sound="off")
        assert set(back()["scale"]) == {"user", "value"}
        await fails("number settings", "set_music_response", wallpaper="New", target={"layer": "Back", "setting": "visible"})
        await ok("set_layer_script", wallpaper="New", layer="Back", property="scale", script="export function update(v){return v;}")
        assert set(back()["scale"]) == {"user", "value", "script"}, "a script must keep the user setting"
        await fails("another script", "set_music_response", wallpaper="New", target={"layer": "Back", "setting": "scale"})
        await ok("set_layer_script", wallpaper="New", layer="Back", property="scale", script="")
        assert len((await ok("remove", wallpaper="New", user_setting="tintamount"))["no_longer_controls"]) == 2
        assert back()["scale"] == "0.70000 0.70000 1.00000" and "tintamount" not in info()
        assert set(back()["effects"][0]["passes"][0]["constantshadervalues"]["amount"]) == {"script", "value"}
        assert set((await ok("get_wallpaper", wallpaper="New"))["user_settings"]) == {"showit", "volume2", "look", "backcolor"}

        # previews: only what needs no window
        await fails("overlap the 1920 x 1080", "preview_wallpaper", wallpaper="New", area=[5000, 0, 6000, 10])
        await fails("overlap the 1920 x 1080", "test_wallpaper", wallpaper="New", area=[0, 0, 10, -5])
        await fails("Did you mean 'Back'?", "test_wallpaper", wallpaper="New", hide=["back"])
        await fails("keeps no buffers", "test_wallpaper", wallpaper="New", show_buffer={"layer": "Back", "effect_index": 0})
        assert "errors_since_preview" not in await ok("get_wallpaper", wallpaper="New"), "errors are collected from the first preview on"
        await fails("either effect", "set_effect", wallpaper="New", layer="Back")
        await fails("exactly one", "remove", wallpaper="New", layer="Back", file="a.txt")
        await fails("exactly one", "remove", wallpaper="New", effect_index=0)
        await fails("either fragment_shader", "write_custom_effect", wallpaper="New", effect="nothing")
        await fails("needs title and kind", "add_user_setting", wallpaper="New", title="Half")

        # send to editor: never into an existing folder, without app-only keys
        await fails("was not found", "send_to_editor", wallpaper="Demo")
        (tmp / "editor" / "Demo").mkdir(parents=True)
        (tmp / "editor" / "Demo" / "mine.txt").write_text("keep")
        for expected in ("Demo 2", "Demo 3"):
            r = await ok("send_to_editor", wallpaper="Demo")
            assert pathlib.Path(r["copied_to"]) == tmp / "editor" / expected, r
        assert [f.name for f in (tmp / "editor" / "Demo").iterdir()] == ["mine.txt"]
        sent = tmp / "editor" / "Demo 2"
        info = json.loads((sent / "project.json").read_text("utf-8"))
        assert set(info) == {"file", "title", "type", "general"} and not (sent / "preview.jpg").exists(), info
        assert json.loads((sent / "scene.json").read_text("utf-8")) == scene()
        files = {f.relative_to(root / "Demo") for f in (root / "Demo").rglob("*") if f.is_file()} - {pathlib.Path("preview.jpg")}
        assert files == {f.relative_to(sent) for f in sent.rglob("*") if f.is_file()}
        r = await ok("send_to_editor", wallpaper="New")
        assert "sound" in r and json.loads((tmp / "editor" / "New" / "project.json").read_text("utf-8"))["general"][sound] is True, "the copy hears sound before it is saved in the editor"
        await fails("128 bytes", "update_scene", wallpaper="Demo", title="\u3042" * 43)

        # docs (reads the real site)
        for q, page in (("puppet warp", "puppet-warp"), ("water ripple", "waterripple"), ("texture compression", "texture")):
            r = await ok("search_reference", source="docs", query=q)
            assert "warning" not in r and any(page in h["page"] for h in r["shown"][:3]), (q, r)
            print(q, "->", [h["page"] for h in r["shown"][:4]])
        d = await ok("read_reference", source="docs", name="scene/ai-reference", length=500)
        assert len(d["text"]) == 500 and d["next_start"] == 500
        d = await ok("read_reference", source="docs", name="https://docs.wallpaperengine.io/en/scene/assets/image.html")
        assert "Image Layers" in d["text"] and "next_start" not in d
        for bad in ("../../x", "https://example.com/en/scene/assets/image.html", "nope"):
            await fails("no docs page", "read_reference", source="docs", name=bad)
        assert (await ok("search_reference", source="docs", query="zzqqxx"))["matches"] == 0

        # kinds of wallpaper
        def info_of(name):
            return json.loads((root / name / "project.json").read_text("utf-8"))

        w = await ok("create_wallpaper", name="Page", kind="web", background="#ff0000")
        assert w["kind"] == "web" and w["files"] == ["index.html", "main.js", "project.json"] and info_of("Page")["file"] == "index.html", w
        assert "background: #ff0000" in (await ok("read_file", wallpaper="Page", path="index.html"))["text"]
        await fails("no layers", "add_color_layer", wallpaper="Page", name="x")
        await fails("no layers", "write_custom_effect", wallpaper="Page", effect="other", fragment_shader=example)
        assert (await ok("write_file", wallpaper="Page", path="main.js", text="wallpaperRegisterAudioListener(a => 0);"))["replaced"] is True
        assert info_of("Page")["general"][sound] is True, "a page that listens to sound needs the flag"
        assert (await ok("add_user_setting", wallpaper="Page", title="Speed", kind="slider", default=1, min=0, max=2))["setting"]["controls"] == []
        await fails("0 to 2", "preview_wallpaper", wallpaper="Page", settings={"speed": 5})
        await fails("no user setting", "preview_wallpaper", wallpaper="Page", settings={"nope": 5})
        await fails("needs the full path", "create_wallpaper", name="Film", kind="video")
        await fails("must be an .mp4", "create_wallpaper", name="Film", kind="video", video=str(tmp / "wind.ogg"))
        assert not (root / "Film").exists(), "a failed create left a folder"
        assert info_of((await ok("create_wallpaper", name="Film", kind="video", video=str(tmp / "clip.webm")))["name"])["file"] == "clip.webm"
        assert "files" in (await ok("get_wallpaper", wallpaper="Film"))
        assert set(json.loads((pathlib.Path((await ok("send_to_editor", wallpaper="Page"))["copied_to"]) / "project.json").read_text("utf-8"))["general"]) == {"properties", sound}, "a page that listens keeps the flag in the copy"

        # files
        for bad in ("../x.txt", "C:\\x.txt", "a//b.txt", "con.txt", "x.txt ."):
            await fails("not a file name inside", "write_file", wallpaper="Page", path=bad, text="x")
            await fails("not a file name inside", "read_file", wallpaper="Page", path=bad)
        await fails("makes text files", "write_file", wallpaper="Page", path="run.exe", text="x")
        await fails("programs and unknown", "import_file", wallpaper="Page", source=str(tmp / "tool.exe"))
        site = tmp / "site"
        (site / "css").mkdir(parents=True)
        (site / ".git").mkdir()
        for name in ("index.html", "css/a.css", "run.exe", ".env", ".git/config.txt"):
            (site / name).write_text("<p>new</p>")
        r = await ok("import_file", wallpaper="Page", source=str(site))
        assert sorted(r["added"]) == ["css/a.css", "index.html"] and r["skipped"] == ["run.exe"], r
        await fails("own folder", "import_file", wallpaper="Page", source=str(tmp))
        assert (await ok("remove", wallpaper="Page", file="css/a.css"))["removed"] == "css/a.css"
        await fails("cannot work without", "remove", wallpaper="Page", file="index.html")
        for key, value, words in (("tags", ["A", "B"], "one genre"), ("workshopid", "1", "belongs to the app"), ("contentrating", "Fine", "must be one of"), ("file", "no.html", "main file")):
            await fails(words, "edit_json", wallpaper="Page", path="project.json", changes=[{"path": [key], "value": value}])
        await ok("edit_json", wallpaper="Page", path="project.json", changes=[{"path": ["tags"], "value": ["Abstract"]}])

        # raw data of a scene
        await ok("create_wallpaper", name="Raw", width=1000, height=600)
        c = (await ok("add_color_layer", wallpaper="Raw", name="Box", color="#ff0000", width=100, height=50, x=200, y=100))["layer"]
        assert (c["type"], c["x"], c["y"], c["size_on_canvas"]) == ("color", 200, 100, [100, 50]), c
        await ok("edit_json", wallpaper="Raw", path="scene.json", changes=[{"path": ["objects", "Box", "alpha"], "value": 0.5}, {"path": ["objects", "-"], "value": {"name": "Extra"}},
                                                                             {"path": ["general", "bloomtint"], "value": "1 1 1"}])
        assert scene("Raw")["objects"][0]["alpha"] == 0.5 and scene("Raw")["objects"][1]["id"] > 1 and scene("Raw")["general"]["bloomtint"] == "1 1 1"
        before = scene("Raw")
        await fails("no item named", "edit_json", wallpaper="Raw", path="scene.json", changes=[{"path": ["objects", "Box", "alpha"], "value": 0}, {"path": ["objects", "Nope", "alpha"], "value": 1}])
        await fails("no layer has that id", "edit_json", wallpaper="Raw", path="scene.json", changes=[{"path": ["objects", "Box", "parent"], "value": 99}])
        await fails("not be valid json", "write_file", wallpaper="Raw", path="scene.json", text="{")
        await fails("needs 'general'", "write_file", wallpaper="Raw", path="scene.json", text="{}")
        await fails("one kind", "add_layer", wallpaper="Raw", data={"name": "x", "image": "a", "text": "b"})
        assert scene("Raw") == before, "a failed call changed the scene"
        r = await ok("add_layer", wallpaper="Raw", data={"name": "Gone", "image": "models/none.json"})
        assert r["missing_files"] == ["Layer 'Gone' uses models/none.json, which does not exist"], r
        await ok("remove", wallpaper="Raw", layer="Gone")
        await ok("remove", wallpaper="Raw", layer="Extra")

        # history: every change can be seen and undone; failed calls that changed nothing leave no step
        steps = (await ok("change_history", wallpaper="Raw"))["steps"]
        assert [s["tool"] for s in steps] == ["add_color_layer", "edit_json", "add_layer", "remove", "remove"], steps
        assert steps[0]["files"] == {"scene.json": "changed"} and steps[0]["arguments"]["name"] == "Box", steps[0]
        shown = (await ok("change_history", wallpaper="Raw", step=steps[1]["step"]))["changes"]["scene.json"]
        assert "layer added: 'Extra'" in shown and any("alpha: 1.0 -> 0.5" in c or "alpha: 1 -> 0.5" in c for c in shown) and any("bloomtint" in c for c in shown), shown
        await ok("write_file", wallpaper="Raw", path="shaders/note.frag", text="void main() {}\n")
        await ok("write_file", wallpaper="Raw", path="shaders/note.frag", text="void main() { gl_FragColor = vec4(1.0, 1.0, 1.0, 1.0); }\n")
        last = (await ok("change_history", wallpaper="Raw"))["steps"][-1]
        assert last["files"] == {"shaders/note.frag": "changed"}, last
        assert any(line.startswith("+void main() { gl_FragColor") for line in (await ok("change_history", wallpaper="Raw", step=last["step"]))["changes"]["shaders/note.frag"])
        await ok("change_history", wallpaper="Raw", step=last["step"], go_back=True)
        assert (root / "Raw" / "shaders" / "note.frag").read_text() == "void main() {}\n"
        r = await ok("change_history", wallpaper="Raw", step=steps[2]["step"], go_back=True)  # before 'Gone' was added: 'Extra' is back
        assert [o["name"] for o in scene("Raw")["objects"]] == ["Box", "Extra"] and "shaders/note.frag" in r["added_since_and_kept"], (scene("Raw")["objects"], r)
        undo = (await ok("change_history", wallpaper="Raw"))["steps"][-1]
        assert undo["tool"] == "change_history"
        await ok("change_history", wallpaper="Raw", step=undo["step"], go_back=True)  # going back is undone too
        assert [o["name"] for o in scene("Raw")["objects"]] == ["Box"]
        await ok("remove", wallpaper="Raw", file="shaders/note.frag")
        await fails("no step 999", "change_history", wallpaper="Raw", step=999)

        # groups and copies: places stay the same on the canvas
        await ok("add_color_layer", wallpaper="Raw", name="Dot", width=10, height=10, x=400, y=300)
        r = await ok("group_layers", wallpaper="Raw", name="Pair", layers=["Box", "Dot"])
        assert r["layers"] == ["Box", "Dot"] and (r["layer"]["type"], r["layer"]["x"], r["layer"]["y"]) == ("group", 300, 200), r
        inside = {o["name"]: o for o in (await ok("get_wallpaper", wallpaper="Raw"))["layers_back_to_front"]}
        assert (inside["Box"]["x"], inside["Box"]["y"], inside["Box"]["in_group"]) == (-100, -100, "Pair"), inside["Box"]
        await fails("groups, sounds and lights", "update_layer", wallpaper="Raw", layer="Pair", opacity=0.5)
        await fails("has no opacity", "animate_setting", wallpaper="Raw", target={"layer": "Pair", "setting": "opacity"}, keyframes=[{"at": 0, "value": 0}, {"at": 1, "value": 1}])
        await fails("already in a group", "group_layers", wallpaper="Raw", name="Again", layers=["Box"])
        r = await ok("duplicate_layer", wallpaper="Raw", layer="Pair", new_name="Two", x=700, y=200, scale=2, angle=90)
        assert r["layers"] == ["Box 2", "Dot 2"], r
        assert [o["name"] for o in scene("Raw")["objects"]] == ["Pair", "Box", "Dot", "Two", "Box 2", "Dot 2"]
        ids.clear()
        walk(scene("Raw")["objects"])
        assert len(ids) == len(set(ids)), ids
        await ok("remove", wallpaper="Raw", layer="Two")  # a quarter turn left and twice the size: (-100, up 100) lands at (-200, down 200)
        free = {o["name"]: o for o in (await ok("get_wallpaper", wallpaper="Raw"))["layers_back_to_front"]}
        assert (free["Box 2"]["x"], free["Box 2"]["y"], free["Box 2"]["scale"], free["Box 2"]["angle"]) == (500, 400, 2, 90) and "in_group" not in free["Box 2"], free["Box 2"]

        # keyframes
        await ok("animate_setting", wallpaper="Raw", target={"layer": "Dot 2", "setting": "position"}, keyframes=[{"at": 0, "value": [10, 20]}, {"at": 2, "value": [30, 40]}], smooth=False)
        o = next(o for o in scene("Raw")["objects"] if o["name"] == "Dot 2")["origin"]
        assert [k["value"] for k in o["animation"]["c1"]] == [580, 560] and o["animation"]["options"] == {"fps": 30, "length": 60, "mode": "loop"}, o
        assert [k["frame"] for k in o["animation"]["c0"]] == [0, 60] and o["animation"]["c0"][0]["front"]["enabled"] is False
        await fails("timeline animation controls", "update_layer", wallpaper="Raw", layer="Dot 2", x=1)
        for keys, words in (([{"at": 0, "value": [1, 1]}], "at least two"), ([{"at": 1, "value": [1, 1]}, {"at": 1, "value": [2, 2]}], "later than"), ([{"at": 0, "value": 1}, {"at": 1, "value": 2}], "a position is")):
            await fails(words, "animate_setting", wallpaper="Raw", target={"layer": "Dot", "setting": "position"}, keyframes=keys)
        await ok("animate_setting", wallpaper="Raw", target={"layer": "Dot 2", "setting": "position"}, keyframes=[])
        assert isinstance(next(o for o in scene("Raw")["objects"] if o["name"] == "Dot 2")["origin"], str)
        await ok("animate_setting", wallpaper="Raw", target={"setting": "background"}, keyframes=[{"at": 0, "value": "#000000"}, {"at": 24, "value": "#ffffff"}], mode="time of day")
        assert scene("Raw")["general"]["clearcolor"]["animation"]["options"] == {"fps": 30, "length": 288, "mode": "timeofday"}

        # effects in several passes
        two = [{"fragment_shader": PASS, "writes": "trail", "reads": {"0": "previous", "1": "trail"}}, {"fragment_shader": PASS, "reads": {"0": "previous", "1": "trail"}}]
        r = await ok("write_custom_effect", wallpaper="Raw", effect="my_trail", passes=two, buffers=[{"name": "trail", "holds": "float", "keep": True, "shrink": 2}])
        assert set(r["settings"]) == {"keep"} and len(r["shader_files"]) == 4, r
        e = json.loads((root / "Raw" / "effects" / "my_trail" / "effect.json").read_text("utf-8"))
        first, last, swap = e["passes"]
        assert first["target"] == first["bind"][1]["name"] + "_b" and last["bind"][1]["name"] == first["target"], e["passes"]  # writes one copy, reads the other
        assert swap["command"] == "swap" and {swap["source"], swap["target"]} == {f["name"] for f in e["fbos"]} and {f["format"] for f in e["fbos"]} == {"rgba16161616f"}, e
        assert "vec4(a_Position, 1.0);" in (root / "Raw" / "shaders" / "effects" / "my_trail_pass0.vert").read_text("utf-8")
        r = await ok("set_effect", wallpaper="Raw", layer="Box", effect="my_trail", settings={"keep": 0.5})
        assert r["layer"]["effects"][0]["settings"] == {"keep": 0.5}, r
        assert len(next(o for o in scene("Raw")["objects"] if o["name"] == "Box")["effects"][0]["passes"]) == 2
        for change, words in (({"writes": "nope"}, "not in 'buffers'"), ({"fragment_shader": PASS.replace("u_keep;", "a; uniform float u_keep;")}, "more than one uniform"), ({"fragment_shader": PASS + "// \nvec3 f() { return vec3(0.5); }"}, "cast3"),
                              ({"vertex_shader": "void main() { gl_Position = mul(vec4(a_Position, 1.0), g_ModelViewProjectionMatrix); }"}, "must fill it")):
            await fails(words, "write_custom_effect", wallpaper="Raw", effect="other_one", passes=[{**two[0], **change}, two[1]], buffers=[{"name": "trail"}])
        await fails("last pass must draw", "write_custom_effect", wallpaper="Raw", effect="other_one", passes=[two[0], two[0]], buffers=[{"name": "trail"}])

        # particles
        known = await ok("browse_catalog", kind="particle parts")
        assert len(known["operator"]) > 20 and "particle/halo" in known["pictures"], known
        assert "fadeintime" in (await ok("browse_catalog", kind="particle parts", name="alphafade"))["fields_with_examples"]["operator"]
        example = json.JSONDecoder().raw_decode((lambda d: d[d.index('{"maxcount"'):])(next(t for t in tools if t.name == "write_particle_system").inputSchema["properties"]["system"]["description"]))[0]
        r = await ok("write_particle_system", wallpaper="Raw", name="Embers", system=example, x=100, y=50)
        assert "notes" not in r and (r["layer"]["type"], r["layer"]["x"], r["layer"]["y"]) == ("particle", 100, 50), r
        r = await ok("write_particle_system", wallpaper="Raw", name="Embers", system=example, picture=str(tmp / "cut out.png"), sprite_sheet={"width": 100, "height": 100, "frames": 12})
        assert (r["layer"]["x"], len([o for o in scene("Raw")["objects"] if "particle" in o])) == (100, 1), "a second write replaces the first and keeps its place"
        await fails("no operator named 'fly'", "write_particle_system", wallpaper="Raw", name="Bad", system={**example, "operator": [{"name": "fly"}]})
        await fails("at least one emitter", "write_particle_system", wallpaper="Raw", name="Bad", system={})
        await fails("no particle picture", "write_particle_system", wallpaper="Raw", name="Bad", system=example, picture="nope")
        await ok("add_user_setting", wallpaper="Raw", title="Sparks", kind="slider", default=1, min=0, max=3, controls=[{"layer": "Embers", "setting": "rate"}])
        assert next(o for o in scene("Raw")["objects"] if o["name"] == "Embers")["instanceoverride"]["rate"] == {"user": "sparks", "value": 1}

        # sound and video
        s1 = (await ok("add_sound_layer", wallpaper="Raw", sounds=[str(tmp / "wind.ogg"), str(tmp / "rain.mp3")], name="Wind", plays="random pauses", volume=0.2))["layer"]
        assert s1["files"] == ["sounds/wind.ogg", "sounds/rain.mp3"] and s1["volume"] == 0.2, s1
        await fails("a sound must be", "add_sound_layer", wallpaper="Raw", sounds=[str(tmp / "clip.mp4")], name="x")
        assert (await ok("add_image_layer", wallpaper="Raw", image=str(tmp / "clip.mp4"), name="Film"))["layer"]["type"] == "image"
        await fails("do not play inside", "add_image_layer", wallpaper="Raw", image=str(tmp / "clip.webm"), name="x")

        # 3D
        def mesh(path):
            data = path.read_bytes()
            assert data[:9] == b"MDLV0004\0"
            at, out = 21, []
            for _ in range(struct.unpack_from("<I", data, 17)[0]):
                end = data.index(b"\0", at)
                size, = struct.unpack_from("<I", data, end + 5)
                corners = [struct.unpack_from("<12f", data, end + 9 + k) for k in range(0, size, 48)]
                at = end + 9 + size
                count, = struct.unpack_from("<I", data, at)
                out.append((data[data.rindex(b"materials", 0, end):end].decode(), corners, struct.unpack_from(f"<{count // 2}H", data, at + 4)))
                at += 4 + count
            assert at == len(data)
            return out

        for kind in ("box", "sphere", "plane", "cylinder", "cone", "torus"):
            r = await ok("add_model_layer", wallpaper="Raw", name=kind, model=kind, size=100)
            (material, corners, order), = mesh(root / "Raw" / r["layer"]["file"])
            assert material == r["materials"][0] and max(order) < len(corners), kind
            for i in range(0, len(order), 3):  # every triangle faces the way its corners' normals do
                a, b, c = (corners[k] for k in order[i:i + 3])
                u, v = [b[k] - a[k] for k in range(3)], [c[k] - a[k] for k in range(3)]
                n = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
                assert math.hypot(*n) < 1e-9 or sum(n[k] * (a[3 + k] + b[3 + k] + c[3 + k]) for k in range(3)) > 0, (kind, i)
        r = await ok("add_model_layer", wallpaper="Raw", name="Two", model=str(tmp / "two.glb"), size=100)
        low, high = mesh(root / "Raw" / r["layer"]["file"])
        assert len(r["materials"]) == 2 and abs(max(v[1] for v in low[1])) < 1e-6 and abs(max(v[1] for v in high[1]) - 0.5) < 1e-6, (low, high)
        looks = [json.loads((root / "Raw" / m).read_text("utf-8"))["passes"][0] for m in r["materials"]]
        assert looks[0]["constantshadervalues"]["color"] == "1.00000 0.00000 0.00000" and [l["blending"] for l in looks] == ["normal", "translucent"], looks
        await ok("write_file", wallpaper="Raw", path="models/star.obj", text="v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n")
        r = await ok("add_model_layer", wallpaper="Raw", name="star", model="models/star.obj", size=100, texture=str(tmp / "back.jpg"), normal_map=str(tmp / "back.jpg"))
        assert r["layer"]["file"] == "models/star_2.mdl", "the app would rebuild star.mdl from star.obj"
        bumps = json.loads((root / "Raw" / r["materials"][0]).read_text("utf-8"))["passes"][0]["textures"][1]
        assert abs(Image.open(root / "Raw" / "materials" / f"{bumps}.png").getpixel((5, 5))[1] - (255 - 60)) < 4, "green is flipped for the app"
        paint = json.loads((root / "Raw" / r["materials"][0]).read_text("utf-8"))["passes"][0]["textures"][0]
        assert "clampuvs" not in json.loads((root / "Raw" / "materials" / f"{paint}.tex-json").read_text("utf-8")), "a model's picture repeats past its edge, as on a turning planet"
        await fails("no triangles", "add_model_layer", wallpaper="Raw", name="x", model=str((tmp / "none.obj", (tmp / "none.obj").write_text("v 0 0 0"))[0]), size=1)
        await fails("is damaged", "add_model_layer", wallpaper="Raw", name="x", model=str((tmp / "bad.glb", (tmp / "bad.glb").write_bytes(b"glTF" + bytes(16) + b"{}"))[0]), size=1)
        # living pictures: a red ball in front of green, with a blue arm across it
        art = Image.new("RGB", (400, 300), (40, 150, 60))
        draw = ImageDraw.Draw(art)
        draw.ellipse([100, 80, 220, 200], fill=(210, 40, 40))
        draw.rectangle([150, 130, 330, 150], fill=(40, 60, 210))
        art.save(tmp / "art.png")
        await ok("create_wallpaper", name="Alive", width=800, height=600)
        ball = {"name": "ball", "outline": [[0.22, 0.22], [0.58, 0.22], [0.58, 0.7], [0.22, 0.7]], "reach": 0.06}
        arm = {"name": "arm", "outline": [[0.36, 0.41], [0.84, 0.41], [0.84, 0.52], [0.36, 0.52]], "reach": 0.02}
        r = await ok("split_picture", wallpaper="Alive", picture=str(tmp / "art.png"), name="art", parts=[ball, arm])
        assert r["parts_back_to_front"] == ["ball", "arm"], r
        kept = json.loads((root / "Alive" / "living" / "art.json").read_text("utf-8"))

        def piece(texture, spot, box=(0, 0)):
            return Image.open(root / "Alive" / "materials" / f"{texture}.png").getpixel((spot[0] - box[0], spot[1] - box[1]))
        assert all(abs(a - b) < 12 for a, b in zip(piece(kept["background"], (160, 140))[:3], (40, 150, 60))), "the hole is filled from around it"
        one, two = kept["parts"]
        assert piece(one["texture"], (185, 140), one["box"])[0] > 180 and piece(one["texture"], (185, 140), one["box"])[3] > 250, "the ball is whole behind the arm"
        assert piece(one["texture"], (106, 86), one["box"])[3] < 20 if one["box"][0] <= 106 and one["box"][1] <= 86 else True, "the corner of the rough outline is gone"
        assert piece(two["texture"], (300, 140), two["box"])[2] > 180 and abs(two["box"][2] - 180) < 12, two
        bones = [{"name": "ball", "points": [[0.4, 0.66], [0.4, 0.3]]}, {"name": "reach", "points": [[0.4, 0.47], [0.6, 0.47], [0.8, 0.47]], "parent": "ball", "parts": ["arm"]}]
        r = await ok("add_living_picture", wallpaper="Alive", name="Toy", picture="art", bones=bones, motions=[{"kind": "breathe", "bones": ["ball"]}, {"kind": "spring", "bones": ["reach"]}], fit="contain")
        assert r["background_layer"] == "Toy background" and r["layer"]["scale"] == 2 and "parts_that_stay_still" not in r, r
        rig = json.loads((root / "Alive" / "scene.json").read_text("utf-8"))["objects"][1]["visible"]["script"].split("const RIG = ")[1].split(";\n")[0]
        rig = json.loads(rig)
        assert rig["light"] is None and "VERTEXCOLOR" not in json.loads((root / "Alive" / rig["parts"][0]["material"]).read_text("utf-8"))["passes"][0]["combos"]
        assert [b[0] for b in rig["bones"]] == [-1, 0, 1] and rig["parts"][1]["bones"] == [1, 2] and rig["springs"][0] is None and rig["springs"][2], rig
        assert not json.loads((root / "Alive" / "project.json").read_text("utf-8"))["general"].get("supportsaudioprocessing")
        await ok("add_living_picture", wallpaper="Alive", name="Toy", picture="art", bones=bones, motions=[{"kind": "music", "bones": ["ball"]}], fit="contain")
        assert len(json.loads((root / "Alive" / "scene.json").read_text("utf-8"))["objects"]) == 2, "the same name replaces it"
        assert json.loads((root / "Alive" / "project.json").read_text("utf-8"))["general"]["supportsaudioprocessing"] is True
        await fails("in a circle", "add_living_picture", wallpaper="Alive", name="X", picture="art", bones=[{**bones[0], "parent": "reach"}, bones[1]], motions=[])
        await fails("which parts bone", "add_living_picture", wallpaper="Alive", name="X", picture="art", bones=[{"name": "odd", "points": [[0, 0], [1, 1]]}], motions=[])
        await fails("names the bone 'tail'", "add_living_picture", wallpaper="Alive", name="X", picture="art", bones=bones, motions=[{"kind": "sway", "bones": ["tail"]}])
        await fails("No split picture", "add_living_picture", wallpaper="Alive", name="X", picture="nope", bones=bones, motions=[])
        await fails("same color", "split_picture", wallpaper="Alive", picture=str(tmp / "art.png"), name="bad", parts=[{**ball, "keep": [[0.3, 0.35]], "drop": [[0.5, 0.35]]}])
        await fails("not pixels", "split_picture", wallpaper="Alive", picture=str(tmp / "art.png"), name="bad", parts=[{**ball, "outline": [[100, 80], [220, 80], [220, 200]]}])
        cut = Image.new("RGBA", (400, 300), (0, 0, 0, 0))  # a cut-out: the ball on nothing, beside a green block
        ImageDraw.Draw(cut).ellipse([100, 80, 220, 200], fill=(210, 40, 40, 255))
        ImageDraw.Draw(cut).rectangle([300, 0, 399, 299], fill=(40, 150, 60, 255))
        cut.save(tmp / "cut.png")
        await ok("split_picture", wallpaper="Alive", picture=str(tmp / "cut.png"), name="cut", parts=[ball])
        kept = json.loads((root / "Alive" / "living" / "cut.json").read_text("utf-8"))
        assert piece(kept["background"], (160, 140))[3] < 10, "behind a part of a cut-out is nothing, not a dark copy of it"
        assert piece(kept["background"], (350, 140))[3] > 250, "the rest of a cut-out stays"

        # a whole world
        await ok("create_wallpaper", name="World", width=1600, height=900)
        await ok("add_color_layer", wallpaper="World", name="Mine", color="#ff0000")
        r = await ok("build_world", wallpaper="World")
        names = [o["name"] for o in r["layers_back_to_front"]]
        assert names == ["Sky", "Clouds", "Far mountains", "Mountains", "Near hills", "Water"] and "timeofday" in r["user_settings"], r
        await fails("only once", "build_world", wallpaper="World", parts=[{"kind": "rain"}, {"kind": "rain"}])
        r = await ok("build_world", wallpaper="World", hour=21, mood="alien", parts=[{"kind": k} for k in ("stars", "sun", "moon", "planet", "aurora", "clouds", "mountains", "forest", "water", "fog", "rain", "snow")])
        made = json.loads((root / "World" / "scene.json").read_text("utf-8"))["objects"]
        assert [o["name"] for o in made] == ["Sky", "Planet", "Aurora", "Clouds", "Far mountains", "Mountains", "Near hills", "Forest", "Water", "Fog", "Rain", "Snow", "Mine"], "the new world replaces the old one, behind the other layers"
        hours = [o["effects"][0]["passes"][0]["constantshadervalues"]["hour"]["script"] for o in made[:-1]]
        assert len(set(hours)) == 1 and '"Chosen time": 21' in hours[0] and "engine.userProperties.timeofday" in hours[0]
        info = json.loads((root / "World" / "project.json").read_text("utf-8"))["general"]["properties"]
        assert {k for k in info if k != "schemecolor"} == set(r["user_settings"]) and info["timeofday"]["value"] == "Chosen time", info
        # a living picture lit like the world: the same setting and times
        await ok("split_picture", wallpaper="World", picture=str(tmp / "cut.png"), name="cut", parts=[ball])
        await ok("add_living_picture", wallpaper="World", name="Lit", picture="cut", bones=[bones[0]], motions=[], light="world")
        lit = next(o for o in json.loads((root / "World" / "scene.json").read_text("utf-8"))["objects"] if o["name"] == "Lit")
        lit = json.loads(lit["visible"]["script"].split("const RIG = ")[1].split(";\n")[0])["light"]
        assert lit["setting"] == "timeofday" and lit["fixed"]["Chosen time"] == 21 and len(lit["colors"]) == 4, lit
        assert json.loads((root / "World" / "materials" / next((root / "World" / "materials").glob("living_*.json")).name).read_text("utf-8"))["passes"][0]["combos"]["VERTEXCOLOR"] == 1
        await ok("remove", wallpaper="World", layer="Lit")
        await ok("remove", wallpaper="World", layer="Lit background")
        r = await ok("build_world", wallpaper="World", hour=12, parts=[{"kind": "sun"}], user_settings=False)
        assert r["user_settings"] == [] and len(r["layers_back_to_front"]) == 1
        assert json.loads((root / "World" / "world" / "world.json").read_text("utf-8"))["clock"] == {"setting": None, "fixed": {"": 12}}, "a fixed hour for those that follow it"
        assert "season" not in str(json.loads((root / "World" / "scene.json").read_text("utf-8"))["objects"][0]["effects"][0]), "summer is the world as made, with nothing added"
        # seasons: from the date with a choice for the user, or one season for good
        r = await ok("build_world", wallpaper="World", parts=[{"kind": "forest"}, {"kind": "mountains"}], season="follow the date")
        made = json.loads((root / "World" / "scene.json").read_text("utf-8"))["objects"]
        assert [o["name"] for o in r["layers_back_to_front"]][-1] == "Snow" and r["user_settings"][:2] == ["timeofday", "season"] and "snow" not in r["user_settings"], r
        snow = next(o for o in made if o["name"] == "Snow")["effects"][0]["passes"][0]["constantshadervalues"]
        assert snow["seasonal"] == 1, "snow added for the seasons falls only in winter"
        seasons = [o["effects"][0]["passes"][0]["constantshadervalues"]["season"]["script"] for o in made if o["name"] in ("Sky", "Forest", "Snow")]
        assert len(set(seasons)) == 1 and "engine.userProperties.season" in seasons[0] and "new Date()" in seasons[0], seasons
        info = json.loads((root / "World" / "project.json").read_text("utf-8"))["general"]["properties"]["season"]
        assert info["value"] == "Follow the date" and [o["label"] for o in info["options"]] == ["Follow the date", "Follow the date (south)", "Spring", "Summer", "Autumn", "Winter"], info
        r = await ok("build_world", wallpaper="World", hour=9, parts=[{"kind": "forest"}, {"kind": "snow"}], season="winter", user_settings=False)
        made = json.loads((root / "World" / "scene.json").read_text("utf-8"))["objects"]
        values = {o["name"]: o["effects"][0]["passes"][0]["constantshadervalues"] for o in made if o.get("effects") and "world_" in o["effects"][0]["file"]}
        assert {v["season"] for v in values.values()} == {3} and "seasonal" not in values["Snow"], "asked-for snow always falls"
        await ok("build_world", wallpaper="World", hour=12, parts=[{"kind": "sun"}], user_settings=False)

        # the song that is playing
        stage_of = lambda: json.loads((root / "World" / "scene.json").read_text("utf-8"))["objects"]
        r = await ok("add_music_stage", wallpaper="World")
        assert [o["name"] for o in r["layers_back_to_front"]] == ["Music display", "Music title", "Music artist", "Music clock"] and len(r["user_settings"]) == 2, r
        await ok("add_color_layer", wallpaper="World", name="Later", color="#00ff00")
        r = await ok("add_music_stage", wallpaper="World", look="card", color="#ff8800", without_music="hide", user_settings=False)
        made = stage_of()
        assert [o["name"] for o in made][-4:] == ["Music display", "Music title", "Music artist", "Later"] and r["user_settings"] == [], "the new stage takes the old one's place"
        last = next(o for o in made if o["name"] == "Music display")["effects"][0]["passes"][-1]
        assert [u and u["name"] for u in last["usertextures"]] == [None, None, "$mediaThumbnail", "$mediaPreviousThumbnail"]
        assert "script" in last["constantshadervalues"]["show"] and isinstance(last["constantshadervalues"]["color"], str), "its own color stays"
        assert all("time" not in o["text"]["script"].split("WITHOUT = ")[1][:8] for o in made if "Music " in o["name"] and "text" in o)

        # a flat picture with depth
        hill = Image.effect_noise((320, 200), 40).convert("RGB")
        hill.paste((200, 60, 40), (120, 60, 200, 200))
        hill.save(tmp / "hill.png")
        box = [[0.375, 0.3], [0.625, 0.3], [0.625, 1], [0.375, 1]]
        await ok("create_wallpaper", name="Deep", width=320, height=200)
        await fails("Give either", "add_depth_picture", wallpaper="Deep", name="Hill", picture=str(tmp / "hill.png"))
        await fails("same distance", "add_depth_picture", wallpaper="Deep", name="Hill", picture=str(tmp / "hill.png"), areas=[{"near": 0.5}])
        await fails("no part named", "add_depth_picture", wallpaper="Deep", name="Hill", picture=str(tmp / "hill.png"), areas=[{"near": 0}, {"part": "arm", "near": 1}])
        await ok("add_depth_picture", wallpaper="Deep", name="Hill", picture=str(tmp / "hill.png"), strength=0.05, areas=[{"near": 0}, {"outline": box, "near": 0.9, "reach": 0}])
        await ok("add_depth_picture", wallpaper="Deep", name="Hill", picture=str(tmp / "hill.png"), strength=0.05, fog=0.4, areas=[{"near": 0}, {"outline": box, "near": 0.9, "reach": 0}])
        deep = json.loads((root / "Deep" / "scene.json").read_text("utf-8"))
        assert [o["name"] for o in deep["objects"]] == ["Hill"] and len(deep["objects"][0]["effects"]) == 1, "the same name replaces"
        step = deep["objects"][0]["effects"][0]["passes"][0]
        distance, covered = (Image.open(root / "Deep" / "materials" / f"{name}.png").convert("RGB") for name in step["textures"][1:3])
        assert distance.getpixel((160, 120))[0] > 220 and distance.getpixel((20, 120))[0] < 10, "near is bright"
        assert distance.getpixel((122, 120))[1] < 10 < 220 < distance.getpixel((160, 120))[1], "its rim knows what is behind"
        red = covered.getpixel((122, 120))
        assert abs(red[0] - red[2]) < 60 and covered.getpixel((160, 120))[0] > 190, f"the background goes on under the rim, {red}"
        assert "engine.frametime" in step["constantshadervalues"]["look"]["script"]
        Image.linear_gradient("L").resize((320, 200)).save(tmp / "distance.png")
        await ok("add_depth_picture", wallpaper="Deep", name="Slope", picture=str(tmp / "hill.png"), depth_picture=str(tmp / "distance.png"))
        await ok("add_depth_picture", wallpaper="Alive", name="Relief", picture="art", areas=[{"near": 0}, {"part": json.loads((root / "Alive" / "living" / "art.json").read_text("utf-8"))["parts"][0]["name"], "near": 1}])

        # updating the copy in the app's own projects
        (tmp / "editor").mkdir(exist_ok=True)
        await fails("Use send_to_editor first", "send_to_editor", update=True, wallpaper="Alive")
        await ok("add_user_setting", wallpaper="Alive", title="Size", controls=[{"layer": "Toy background", "setting": "opacity"}], kind="slider", default=0.5, min=0, max=1)
        await ok("send_to_editor", wallpaper="Alive")
        there, here = tmp / "editor" / "Alive", root / "Alive"
        info = json.loads((there / "project.json").read_text("utf-8"))
        key = next(k for k in info["general"]["properties"] if k != "schemecolor")
        info["general"]["properties"][key]["value"], info["workshopid"] = 0.9, "123"
        info["general"].pop("supportsaudioprocessing", None)  # a copy made before copies kept it
        (there / "project.json").write_text(json.dumps(info), "utf-8")  # the user moved the slider and published
        (there / "living" / "art.json").write_text("{}", "utf-8")  # and changed a file
        (here / "living" / "art.json").write_text('{"new": 1}', "utf-8")
        before = (there / "scene.json").read_bytes()
        await ok("update_layer", wallpaper="Alive", layer="Toy", x=100)
        r = await ok("send_to_editor", update=True, wallpaper="Alive")
        assert "scene.json" in r["updated"] and r["left_alone_because_changed_in_the_app"] == ["living/art.json"], r
        assert (pathlib.Path(r["backup"]) / "scene.json").read_bytes() == before and (there / "scene.json").read_bytes() == (here / "scene.json").read_bytes()
        info = json.loads((there / "project.json").read_text("utf-8"))
        assert info["general"]["properties"][key]["value"] == 0.9 and info["workshopid"] == "123" and info["preview"] == "preview.jpg", info
        assert info["general"]["supportsaudioprocessing"] is True, "an update lets an older copy hear sound"
        r = await ok("send_to_editor", update=True, wallpaper="Alive", replace_changed=["living/art.json"])
        assert r["updated"] == ["living/art.json"] and "left_alone_because_changed_in_the_app" not in r, r
        await fails("There is no copy", "send_to_editor", update=True, wallpaper="Alive", folder="..")

        await ok("add_light", wallpaper="Raw", name="Spot", kind="spot", x=500, y=100, z=0, shines_at=[500, 300, 0])  # straight down
        assert next(o for o in scene("Raw")["objects"] if o["name"] == "Spot")["angles"].split()[2] == f"{-math.pi / 2:.5f}"
        assert "lightconfig" not in scene("Raw")["general"]
        await ok("add_light", wallpaper="Raw", name="Sun", kind="directional", x=0, y=0, z=500)
        assert scene("Raw")["general"]["lightconfig"] == {"directional": 1, "directionalshadow": 0}
        await fails("at the point it shines at", "add_light", wallpaper="Raw", name="x", kind="spot")
        w = await ok("create_wallpaper", name="Room", kind="scene_3d")
        assert w["kind"] == "scene_3d" and "width" not in w, w
        r = (await ok("add_model_layer", wallpaper="Room", name="Ball", model="sphere", size=2, y=1.5, z=-1))["layer"]
        assert (r["y"], r["z"], r["scale"]) == (1.5, -1, 2) and scene("Room")["objects"][0]["origin"] == "0.00000 1.50000 -1.00000", r
        await fails("3d scene, which has no canvas", "add_text_layer", wallpaper="Room", text="x")
        assert (await ok("read_file", wallpaper="Raw"))["missing_files"] == []

        # the app's own files as examples
        r = await ok("search_reference", source="app examples", query="g_AudioSpectrum vert", limit=3)
        assert len(r["shown"]) == 3, r
        assert "g_AudioSpectrum" in (await ok("read_reference", source="app examples", name=r["shown"][0]["path"], length=60000))["text"]
        for bad in ("../config.json", "C:\\Windows\\win.ini", "nope.json"):
            await fails("no example", "read_reference", source="app examples", name=bad)

        # removing
        await ok("remove", wallpaper="Demo", layer="Back", effect_index=0)
        await fails("has 0 effects", "remove", wallpaper="Demo", layer="Back", effect_index=0)
        assert "Cut" not in (await ok("remove", wallpaper="Demo", layer="Cut"))["layers_left"]
        assert (await ok("preview_wallpaper", wallpaper="Demo", close=True)) == {"closed": False}

        # the whole-wallpaper check, and shaders the app's compiler would refuse
        await ok("create_wallpaper", name="Checked", width=800, height=400)
        await ok("add_color_layer", wallpaper="Checked", name="Sky", color="#203040")
        await ok("add_color_layer", wallpaper="Checked", name="Lost", width=50, height=50, x=3000, y=200)
        await ok("add_color_layer", wallpaper="Checked", name="Ghost", width=50, height=50, x=100, y=100)
        await ok("update_layer", wallpaper="Checked", layer="Ghost", opacity=0)
        await ok("add_user_setting", wallpaper="Checked", title="Glow", kind="slider", default=0.5, min=0, max=1)
        await ok("set_layer_script", wallpaper="Checked", layer="Sky", property="alpha",
                 script="export function update(v) {\n\tconst l = thisScene.getLayer('lost');\n\treturn engine.userProperties.speed + l.alpha;\n}")
        await ok("set_layer_script", wallpaper="Checked", layer="Lost", property="alpha", script="export function update(v) {\n\treturn v +;\n}")
        Image.new("RGB", (64, 64)).save(tmp / "spare.png")
        await ok("import_file", wallpaper="Checked", source=str(tmp / "spare.png"))
        (tmp / "bad.frag").write_text("varying vec2 v_TexCoord;\nvoid main() {\n\tgl_FragColor = vec4(fract(v_TexCoord.x), 0.0, 0.0, 1.0);\n}\n")
        await ok("import_file", wallpaper="Checked", source=str(tmp / "bad.frag"), path="shaders/bad.frag")
        r = await ok("check_wallpaper", wallpaper="Checked")
        said = "\n".join(r["problems"] + r["warnings"])
        for words in ("shaders/bad.frag line 3: fract()", "asks for the layer 'lost'", "called 'Lost'", "user setting 'speed', which does not exist",
                      "line 2: Unexpected token", "'glow' (Glow) controls nothing", "'Lost' is outside the canvas", "'Ghost' has opacity 0"):
            assert words in said, (words, said)
        assert r["unused_files"] == ["materials/spare.png", "shaders/bad.frag"] and r["cost"]["layers"] == 3, r
        await fails("function tint reads v_TexCoord", "write_file", wallpaper="Checked", path="shaders/two.frag",
                    text="varying vec2 v_TexCoord;\nfloat tint() { return v_TexCoord.x; }\nvoid main() { gl_FragColor = vec4(atan(1.0, 2.0)); }\n")
        await fails("atan2(y, x)", "write_file", wallpaper="Checked", path="shaders/two.frag", text="void main() { gl_FragColor = CAST4(atan(1.0, 2.0)); }\n")
        await ok("write_file", wallpaper="Checked", path="shaders/two.frag", text="float tint(vec2 uv) { return uv.x; }\nvoid main() { gl_FragColor = CAST4(atan2(1.0, ddx(2.0))); }\n")
    print("ALL PASSED")


if __name__ == "__main__":
    check_lab()
    with tempfile.TemporaryDirectory() as folder:
        check_hints(pathlib.Path(folder))
    with tempfile.TemporaryDirectory() as folder:
        asyncio.run(run(pathlib.Path(folder)))
