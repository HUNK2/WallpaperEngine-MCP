"""Living pictures: a still picture cut into parts, bent by bones that a script moves."""
import colorsys
import json
import math
import pathlib

from PIL import Image, ImageDraw

import cutout
import files
from project import numbers, open_picture, slug, vec

SCRIPT = (pathlib.Path(__file__).parent / "living.js").read_text("utf-8")
MARK = "Made by add_living_picture"
SOUND = "const audio = engine.registerAudioBuffers(engine.AUDIO_RESOLUTION_16);"
MAX_SIDE, MAX_BONES = 3840, 120
BANDS = {"bass": 0, "mids": 1, "treble": 2}
# what each motion does when the caller names only its kind; angles in degrees
DEFAULTS = {
    "sway": dict(amount=6, seconds=5, delay=0.5),
    "breathe": dict(amount=0.02, seconds=4.5),
    "float": dict(amount=0.01, seconds=6),
    "wave": dict(amount=18, seconds=0.8, delay=0.4, every=10, times=3),
    "blink": dict(amount=0.92, seconds=0.18, every=4.5),
    "look": dict(amount=0.01, turn=0),
    "music": dict(amount=None, band="bass", does="grow"),
    "spring": dict(amount=4, seconds=1.3, damping=0.16, loose=1, touch=0.6, limit=50),
    "keys": dict(loop=True),
}
DEGREES = {"sway": ("amount",), "wave": ("amount",), "look": ("turn",), "spring": ("amount", "limit")}


def record(project, name):
    """Where the parts of a split picture are remembered."""
    return project.dir / "living" / f"{slug(name)}.json"


def load(project, name):
    path = record(project, name)
    if not path.is_file():
        known = ", ".join(repr(json.loads(p.read_text("utf-8"))["name"]) for p in sorted((project.dir / "living").glob("*.json"))) or "none yet"
        raise ValueError(f"No split picture named {name!r}. Make one with split_picture. Split pictures: {known}")
    return json.loads(path.read_text("utf-8"))


def split(project, path, name, parts):
    """Cut the picture and keep the pieces in the project. Returns the record and a sheet to look at."""
    project.size  # only 2D scenes
    im = open_picture(path)
    im.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
    names = [p["name"] for p in parts]
    if len({slug(n) for n in names}) != len(names) or "background" in map(slug, names):
        raise ValueError("Every part needs a name of its own, and 'background' is taken.")
    for p in parts:
        if len(p["outline"]) < 3:
            raise ValueError(f"The outline of {p['name']!r} needs at least 3 points.")
        for x, y in [*p["outline"], *p["keep"], *p["drop"]]:
            if not (-0.05 <= x <= 1.05 and -0.05 <= y <= 1.05):
                raise ValueError(f"Points of {p['name']!r} must be fractions of the picture from 0 to 1, not pixels.")
        clash = cutout.contradiction(im, p["keep"], p["drop"])
        if clash:
            raise ValueError(f"For {p['name']!r}, the 'keep' point {list(clash[0])} and the 'drop' point {list(clash[1])} have the same color. One of them probably misses its target; "
                             "look at the picture again, or leave out 'drop'.")
    background, cuts = cutout.split(im, [p["outline"] for p in parts], [p["reach"] for p in parts], [p["keep"] for p in parts], [p["drop"] for p in parts])
    old = json.loads(record(project, name).read_text("utf-8")) if record(project, name).is_file() else None
    data = {"name": name, "size": list(im.size), "background": project.save_texture(background, "", f"{name} background") if parts else None, "parts": []}
    for p, (cut, at) in zip(parts, cuts):
        data["parts"].append({"name": p["name"], "texture": project.save_texture(cut, "", f"{name} {p['name']}"), "box": [*at, *cut.size]})
    if not parts:  # the whole picture as one part, such as a cut-out that is already transparent
        box = im.getchannel("A").getbbox() if im.mode == "RGBA" else None
        box = box or (0, 0, *im.size)
        data["parts"].append({"name": "picture", "texture": project.save_texture(im.crop(box).convert("RGBA"), "", f"{name} picture"), "box": [box[0], box[1], box[2] - box[0], box[3] - box[1]]})
    if old:
        for texture in [old["background"], *(p["texture"] for p in old["parts"])]:
            for end in (".png", ".tex-json", ".json"):
                (project.dir / "materials" / f"{texture}{end}").unlink(missing_ok=True)
    files.put(record(project, name), json.dumps(data, indent="\t"))
    return data, sheet(project, data, im)


def texture(project, name):
    with Image.open(project.dir / "materials" / f"{name}.png") as im:
        return im.convert("RGBA")


def sheet(project, data, im):
    """The original, the filled background and every part, side by side on grey."""
    tiles = [("original", im.convert("RGBA"), (0, 0))]
    if data["background"]:
        tiles.append(("background, filled", texture(project, data["background"]), (0, 0)))
    tiles += [(p["name"], texture(project, p["texture"]), p["box"][:2]) for p in data["parts"]]
    columns = min(len(tiles), 3 if data["size"][0] > data["size"][1] else 4)
    rows = math.ceil(len(tiles) / columns)
    w = min(640, 1800 // columns)
    ratio = min(w / data["size"][0], 1500 / rows / data["size"][1])
    w, h = round(data["size"][0] * ratio), round(data["size"][1] * ratio)
    out = Image.new("RGB", (columns * (w + 8), rows * (h + 24)), (40, 42, 46))
    draw = ImageDraw.Draw(out)
    for i, (label, piece, at) in enumerate(tiles):
        x, y = i % columns * (w + 8), i // columns * (h + 24)
        out.paste((128, 134, 140), (x, y + 20, x + w, y + 20 + h))
        small = piece.resize((max(1, round(piece.width * ratio)), max(1, round(piece.height * ratio))), Image.LANCZOS)
        out.paste(small, (x + round(at[0] * ratio), y + 20 + round(at[1] * ratio)), small)
        draw.text((x + 4, y + 4), label, fill=(255, 255, 255))
    return out


def chains(bones, data):
    """Bones given by name and points, as single pieces with a parent each, parents first."""
    W, H = data["size"]
    known, left = {}, list(bones)
    if len({b["name"] for b in bones}) != len(bones):
        raise ValueError("Every bone needs a name of its own.")
    part_names, pieces = [p["name"] for p in data["parts"]], []
    while left:
        ready = [b for b in left if b["parent"] is None or b["parent"] in known]
        if not ready:
            raise ValueError(f"No bone can hold {left[0]['name']!r}: its parent {left[0]['parent']!r} does not exist, or the parents go in a circle.")
        for b in ready:
            left.remove(b)
            points = [(x * W, y * H) for x, y in b["points"]]
            if len(points) < 2 or any(math.dist(p, q) < 1 for p, q in zip(points, points[1:])):
                raise ValueError(f"Bone {b['name']!r} needs at least 2 different points.")
            parts = b["parts"] if b["parts"] is not None else [b["name"]] if b["name"] in part_names else part_names if len(part_names) == 1 else None
            if parts is None or any(p not in part_names for p in parts):
                raise ValueError(f"Say in 'parts' which parts bone {b['name']!r} bends (an empty list for none). Parts: {', '.join(map(repr, part_names))}")
            holder = -1
            if b["parent"] is not None:  # the piece of the parent that is nearest to the joint
                holder = min(known[b["parent"]], key=lambda k: distance(points[0], pieces[k]["from"], pieces[k]["to"]))
            known[b["name"]] = []
            for p, q in zip(points, points[1:]):
                pieces.append({"parent": holder, "from": p, "to": q, "parts": parts, "name": b["name"]})
                holder = len(pieces) - 1
                known[b["name"]].append(holder)
    if len(pieces) > MAX_BONES:
        raise ValueError(f"That makes {len(pieces)} bone pieces; {MAX_BONES} is the most.")
    return pieces, known


def distance(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    t = max(0, min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy)))
    return math.dist(p, (a[0] + t * dx, a[1] + t * dy))


def movements(motions, known):
    """The motions with their defaults filled in, and the springs by bone piece."""
    out, springs = [], {}
    for n, given in enumerate(motions):
        kind = given["kind"]
        v = {**DEFAULTS[kind], **{k: x for k, x in given.items() if x is not None and k not in ("kind", "bones", "keys")}}
        if not given["bones"]:
            raise ValueError(f"Motion {n} ({kind}) names no bones.")
        if kind == "music":
            if v["amount"] is None:
                v["amount"] = {"turn": 15, "grow": 0.08, "jump": 0.03}[v["does"]]
            v["band"] = BANDS[v["band"]]
            if v["does"] == "turn":
                v["amount"] = math.radians(v["amount"])
        if kind == "blink" and not 0 < v["amount"] <= 1:
            raise ValueError("For blink, 'amount' is how far the eye closes, from 0 to 1.")
        if kind == "wave":
            v["every"] = max(v["every"], v["times"] * v["seconds"])
        for key in DEGREES.get(kind, ()):
            v[key] = math.radians(v[key])
        if kind == "keys":
            rows = given["keys"] or []
            if len(rows) < 2 or rows[0]["at"] != 0 or any(b["at"] <= a["at"] for a, b in zip(rows, rows[1:])):
                raise ValueError("'keys' needs at least two entries, the first at 0 seconds and each later than the one before.")
            v["keys"] = [{"at": r["at"], "turn": math.radians(r["turn"]), "x": r["move"][0], "y": r["move"][1], "stretch": r["stretch"]} for r in rows]
        for b in given["bones"]:
            if b not in known:
                raise ValueError(f"Motion {n} ({kind}) names the bone {b!r}. Bones: {', '.join(map(repr, known))}")
            seed = round((n * 2.399 + len(out) * 1.7) % 6.283, 3)
            if kind == "spring":
                for i, k in enumerate(known[b]):  # the tip is softer than the root
                    springs[k] = {"seconds": v["seconds"] * (0.8 + 0.25 * i), "damping": v["damping"], "loose": v["loose"], "wind": v["amount"], "touch": v["touch"], "limit": v["limit"], "seed": seed + i * 0.5}
            else:
                out.append({**v, "kind": kind, "bones": known[b], "seed": seed})
    return out, springs


def squares(project, part, bones, size):
    """How finely to bend a part, and which squares of the grid hold any of its picture (as hexadecimal bits)."""
    x, y, w, h = part["box"]
    cell = max(size) / (90 if bones else 24)
    nx, ny = max(1, min(120, round(w / cell))), max(1, min(120, round(h / cell)))
    alpha = texture(project, part["texture"]).getchannel("A").point(lambda a: 255 if a > 2 else 0)
    if nx * 4 < w and ny * 4 < h:
        alpha = alpha.resize((nx * 4, ny * 4), Image.BOX).point(lambda a: 255 if a else 0)
    small = alpha.resize((nx, ny), Image.BOX).tobytes()
    bits = "".join(f"{sum(bool(v) << i for i, v in enumerate(small[k:k + 4])):x}" for k in range(0, len(small), 4))
    return [nx, ny], bits


# how much light reaches a living picture at night, dawn, day and dusk, as in a world
LIGHT = [[0.26, 0.29, 0.38], [0.80, 0.70, 0.74], [1, 1, 1], [0.82, 0.62, 0.58]]


def build(project, name, picture, bones, motions, fit, scale, x, y, focus, light="none"):
    """Write the rig as a layer with a script, or replace the one of the same name."""
    W, H = project.size
    data = load(project, picture)
    pieces, known = chains(bones, data)
    moves, springs = movements(motions, known)
    parts = []
    for p in data["parts"]:
        own = [k for k, b in enumerate(pieces) if p["name"] in b["parts"]]
        grid, filled = squares(project, p, own, data["size"])
        material = f"materials/living_{p['texture']}.json"
        files.put(project.dir / material, json.dumps({"passes": [{
            "shader": "generic4", "blending": "translucent", "cullmode": "nocull", "depthtest": "disabled", "depthwrite": "disabled",
            "textures": [p["texture"]], "combos": {"LIGHTING": 0, "FOG": 0, **({"VERTEXCOLOR": 1} if light == "world" else {})}, "constantshadervalues": {"color": "1 1 1", "alpha": 1.0, "brightness": 1.0}}]}, indent="\t"))
        parts.append({"name": p["name"], "material": material, "box": p["box"], "grid": grid, "filled": filled, "bones": own})
    if focus is None:  # the mouse is judged from the bones that look at it
        looking = [k for m in moves if m["kind"] == "look" for k in m["bones"]]
        middle = [((pieces[k]["from"][i] + pieces[k]["to"][i]) / 2 for k in looking) for i in (0, 1)]
        focus = [sum(v) / len(looking) for v in middle] if looking else [data["size"][0] / 2, data["size"][1] / 2]
    else:
        focus = [focus[0] * data["size"][0], focus[1] * data["size"][1]]
    rig = {"size": data["size"], "parts": parts, "bones": [[b["parent"], *(round(v, 1) for v in (*b["from"], *b["to"]))] for b in pieces],
           "motions": moves, "springs": [springs.get(k) for k in range(len(pieces))], "focus": [round(f, 1) for f in focus], "light": None}
    if light == "world":  # the same hour as the world: the setting that picks it, or the user's clock
        clock = {"setting": None, "fixed": {}}
        world_record = project.dir / "world" / "world.json"
        if world_record.is_file():
            clock = json.loads(world_record.read_text("utf-8")).get("clock", clock)
        rig["light"] = {**clock, "colors": LIGHT}
    sound = any(m["kind"] == "music" for m in moves)
    code = SCRIPT.replace("/*RIG*/", json.dumps(rig)).replace("/*SOUND*/", SOUND if sound else "")
    ratio = {"cover": max(W / data["size"][0], H / data["size"][1]), "contain": min(W / data["size"][0], H / data["size"][1]), "original": 1}[fit] * scale
    obj = next((o for o in project.scene["objects"] if o.get("name") == name), None)
    if obj is not None and MARK not in json.dumps(obj.get("visible")):
        raise ValueError(f"There is already another layer named {name!r}. Choose another name.")
    back = None
    if obj is None:
        if data["background"]:
            project.picture_files(data["background"])
            back = project.add({"name": f"{name} background", "image": f"models/{data['background']}.json", "size": f"{data['size'][0]} {data['size'][1]}",
                                "angles": "0 0 0", "alpha": 1.0, "color": "1 1 1"})
        obj = project.add({"name": name, "scale": "1 1 1", "angles": "0 0 0"})
    else:
        back = next((o for o in project.scene["objects"] if o.get("name") == f"{name} background"), None)
        if back is not None and data["background"]:
            project.picture_files(data["background"])
            back["image"], back["size"] = f"models/{data['background']}.json", f"{data['size'][0]} {data['size'][1]}"
    obj["visible"] = {"value": True, "script": code}
    for o in filter(None, (back, obj)):
        project.place(o, W / 2 if x is None else x, H / 2 if y is None else y)
        o["scale"] = vec(ratio, ratio, 1)
    points = sum((p["grid"][0] + 1) * (p["grid"][1] + 1) for p in parts if p["bones"])
    still = [p["name"] for p in parts if not p["bones"]]
    return obj, back, drawing(project, data, pieces), points, still


def drawing(project, data, pieces):
    """The picture with its bones on it, to check that they sit right."""
    ratio = min(1, 1100 / max(data["size"]))
    w, h = (round(v * ratio) for v in data["size"])
    out = Image.new("RGBA", (w, h), (128, 134, 140, 255))
    for name, box in [(data["background"], [0, 0, *data["size"]]), *((p["texture"], p["box"]) for p in data["parts"])]:
        if name:
            small = texture(project, name).resize((max(1, round(box[2] * ratio)), max(1, round(box[3] * ratio))), Image.LANCZOS)
            out.alpha_composite(small, (max(0, round(box[0] * ratio)), max(0, round(box[1] * ratio))))
    out = Image.blend(out.convert("RGB"), Image.new("RGB", (w, h), (20, 20, 24)), 0.35)
    draw, names = ImageDraw.Draw(out), list(dict.fromkeys(b["name"] for b in pieces))
    for b in pieces:
        tint = tuple(round(255 * v) for v in colorsys.hsv_to_rgb(names.index(b["name"]) / max(1, len(names)), 0.75, 1))
        a, e = [tuple(v * ratio for v in b[k]) for k in ("from", "to")]
        turn = math.atan2(e[1] - a[1], e[0] - a[0])
        side = (math.sin(turn) * 5, -math.cos(turn) * 5)
        draw.polygon([(a[0] + side[0], a[1] + side[1]), e, (a[0] - side[0], a[1] - side[1])], fill=tint, outline=(0, 0, 0))
        draw.ellipse([a[0] - 5, a[1] - 5, a[0] + 5, a[1] + 5], fill=tint, outline=(0, 0, 0))
    for n in names:
        b = next(b for b in pieces if b["name"] == n)
        draw.text((b["from"][0] * ratio + 9, b["from"][1] * ratio - 6), n, fill=(255, 255, 255), stroke_width=2, stroke_fill=(0, 0, 0))
    return out
