"""Read and write wallpaper projects (plain JSON plus pictures).

Positions here are pixels from the top-left corner, as in a screenshot. The app
counts y from the bottom, so y is flipped when reading and writing.
"""
import copy
import difflib
import json
import math
import os
import pathlib
import re
import shutil
import time

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

import catalog
import files
import models

ROOT = pathlib.Path(os.environ.get("WALLPAPER_PROJECTS_DIR", pathlib.Path(__file__).resolve().parent.parent / "wallpapers"))
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _-]{0,59}")
MAX_SIDE = 8192
EDITOR = pathlib.Path(os.environ.get("WALLPAPER_EDITOR_DIR", catalog.APP / "projects" / "myprojects"))
APP_ONLY = ("preview", "workshopid", "workshopurl", "version", "visibility")  # only the app may write these
EFFECT_NAME = re.compile(r"[a-z][a-z0-9_]{2,39}")
RESERVED_KEYS = re.compile(r"schemecolor|volume|rate|alignment(position|x|y|z|fliph)?|cameraparallax|audioprocessing")
# names used by the tools -> names in scene.json
SCENE_SETTINGS = {"bloom": "bloom", "bloom_strength": "bloomstrength", "bloom_threshold": "bloomthreshold", "background": "clearcolor",
                  "parallax": "cameraparallax", "parallax_amount": "cameraparallaxamount", "camera_shake": "camerashake",
                  "shake_amplitude": "camerashakeamplitude", "shake_speed": "camerashakespeed", "ambient": "ambientcolor"}
LAYER_SETTINGS = {"visible": "visible", "opacity": "alpha", "scale": "scale", "brightness": "brightness", "color": "color",
                  "text": "text", "point_size": "pointsize", "volume": "volume", "intensity": "intensity", "radius": "radius"}
PARTICLE_SETTINGS = {"visible": "visible", "scale": "scale", "rate": "rate", "count": "count", "size": "size", "speed": "speed",
                     "lifetime": "lifetime", "opacity": "alpha", "color": "colorn"}  # all but the first two are multipliers on the layer
STARTS = {"visible": True, "alpha": 1.0, "scale": "1 1 1", "brightness": 1.0, "color": "1 1 1", "bloom": False, "bloomstrength": 2.0,
          "bloomthreshold": 0.65, "cameraparallax": False, "cameraparallaxamount": 0.5, "camerashake": False,
          "camerashakeamplitude": 0.5, "camerashakespeed": 3.0}
KINDS = {"visible": "switch", "bloom": "switch", "cameraparallax": "switch", "camerashake": "switch", "text": "text",
         "color": "color", "colorn": "color", "clearcolor": "color", "ambientcolor": "color"}  # everything else is a number
VERTEX = """uniform mat4 g_ModelViewProjectionMatrix;
attribute vec3 a_Position;
attribute vec2 a_TexCoord;
varying vec2 v_TexCoord;

void main() {
	gl_Position = mul(vec4(a_Position, 1.0), g_ModelViewProjectionMatrix);
	v_TexCoord = a_TexCoord;
}
"""
BUFFER_VERTEX = VERTEX.replace("uniform mat4 g_ModelViewProjectionMatrix;\n", "").replace("mul(vec4(a_Position, 1.0), g_ModelViewProjectionMatrix)", "vec4(a_Position, 1.0)")
BUFFER_FORMATS = {"color": "rgba8888", "float": "rgba16161616f", "two floats": "rg1616f", "one float": "r16f"}
PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
	<meta charset="utf-8">
	<style>
		html, body { margin: 0; width: 100%%; height: 100%%; overflow: hidden; background: %s; }
		canvas { display: block; width: 100%%; height: 100%%; }
	</style>
</head>
<body>
	<canvas id="canvas"></canvas>
	<script src="main.js"></script>
</body>
</html>
"""
PAGE_SCRIPT = """'use strict';
const canvas = document.getElementById('canvas');
const ctx = canvas.getContext('2d');
let fps = 30;  // until the app reports the user's limit
let last = 0;

// The app calls this once after loading, and again for each setting the user changes.
window.wallpaperPropertyListener = {
	applyUserProperties(properties) {},
	applyGeneralProperties(properties) {
		if (properties.fps) fps = properties.fps;
	}
};

function resize() {
	canvas.width = Math.round(innerWidth * devicePixelRatio);  // sharp when Windows enlarges things
	canvas.height = Math.round(innerHeight * devicePixelRatio);
}
addEventListener('resize', resize);
resize();

function frame(now) {
	requestAnimationFrame(frame);
	if (now - last < 1000 / fps - 1) return;  // keep to the user's FPS limit
	last = now;
	ctx.clearRect(0, 0, canvas.width, canvas.height);
	// draw here; position things from `now` (milliseconds)
}
requestAnimationFrame(frame);
"""
SPIN = """'use strict';
export function update(value) {
	value.x += %s * engine.frametime;
	value.y += %s * engine.frametime;
	value.z += %s * engine.frametime;
	return value;
}
"""
MUSIC_MARK = "Made by set_music_response"
MUSIC = """'use strict';
// """ + MUSIC_MARK + """: multiplies this setting by a factor that follows the sound playing on the computer.
const audio = engine.registerAudioBuffers(engine.AUDIO_RESOLUTION_16);
const FROM = %d, TO = %d, QUIET = %s, LOUD = %s, SPEED = %s;
let base, level = 0;

export function init(value) {
	base = typeof value === 'number' ? value : new Vec3(value);
	return value;
}

export function update(value) {
	let sound = 0;
	for (let i = FROM; i <= TO; i++) sound += audio.average[i];
	sound = Math.min(1, sound / (TO - FROM + 1));
	level += (sound - level) * Math.min(1, engine.frametime * SPEED);
	const factor = QUIET + (LOUD - QUIET) * level;
	return typeof base === 'number' ? base * factor : base.multiply(factor);
}
"""
BANDS = {"bass": (0, 1), "mids": (3, 7), "treble": (9, 15), "everything": (0, 15)}


def slug(text):
    return re.sub(r"[^a-z0-9]+", "_", str(text).lower()).strip("_")[:40] or "item"


def vec(*numbers):
    return " ".join(f"{float(n):.5f}" for n in numbers)


def plain(value):
    """A field may be a bare value or {script/user: ..., value: ...}."""
    return value.get("value") if isinstance(value, dict) else value


def numbers(value, default):
    value = plain(value)
    if value is None:
        return list(default)
    return [float(v) for v in value.split()] if isinstance(value, str) else [float(value)]


def color(value):
    """'#rrggbb' or three numbers from 0 to 1, as the app's 'r g b' text."""
    if isinstance(value, str):
        m = re.fullmatch(r"#?([0-9a-fA-F]{6})", value.strip())
        if m:
            return vec(*(int(m[1][i:i + 2], 16) / 255 for i in (0, 2, 4)))
        value = value.replace(",", " ").split()
    try:
        rgb = [float(v) for v in value]
    except (TypeError, ValueError):
        rgb = []
    if len(rgb) != 3 or not all(0 <= v <= 1 for v in rgb):
        raise ValueError("A color must be '#rrggbb' or three numbers from 0 to 1.")
    return vec(*rgb)


def unwrap(holder, key, part):
    """Take one binding off a setting; with none left it is a plain value again."""
    holder[key].pop(part, None)
    if set(holder[key]) == {"value"}:
        holder[key] = holder[key]["value"]


def check_title(title):
    if len(title.encode("utf-8")) > 128:
        raise ValueError("A title can be at most 128 bytes; the Workshop cuts off anything longer.")
    return title


def copy_into(source, name, out):
    """Copy a declared dependency, refusing a path that leaves the project."""
    target = (out / name).resolve()
    if not target.is_relative_to(out.resolve()):
        raise ValueError(f"Unsafe file name {name!r}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)


def open_picture(path):
    path = pathlib.Path(path).expanduser()
    if not path.is_absolute():
        raise ValueError(f"Give the full path of the picture, not {str(path)!r}.")
    if not path.is_file():
        raise ValueError(f"No file at {path}")
    try:
        with Image.open(path) as im:
            im = ImageOps.exif_transpose(im)
            im = im.convert("RGBA" if im.has_transparency_data else "RGB")
    except (OSError, Image.DecompressionBombError) as e:
        raise ValueError(f"Could not read {path} as a picture: {e}") from None
    im.thumbnail((MAX_SIDE, MAX_SIDE))
    return im


def draw_mask(size, shapes, feather, invert):
    """White where the effect should show. Shape points are fractions of the picture."""
    w, h = size
    mask = Image.new("L", size, 0)
    d = ImageDraw.Draw(mask)
    for s in shapes:
        pts = [(x * w, y * h) for x, y in s["points"]]
        fill = round(255 * s["strength"])
        if s["kind"] == "polygon":
            if len(pts) < 3:
                raise ValueError("A polygon needs at least 3 points.")
            d.polygon(pts, fill=fill)
        else:
            if len(pts) != 2:
                raise ValueError(f"A {s['kind']} needs exactly 2 points: two opposite corners.")
            (x0, y0), (x1, y1) = pts
            box = [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)]
            (d.ellipse if s["kind"] == "ellipse" else d.rectangle)(box, fill=fill)
    if feather:
        mask = mask.filter(ImageFilter.GaussianBlur(feather * max(size)))
    return ImageChops.invert(mask) if invert else mask


def has_look(obj):
    """Only these layers have an opacity, color and brightness of their own."""
    return any(obj.get(k) for k in ("image", "text", "shape"))


def mp4_size(path):
    """(width, height) from the track header of a video, or None."""
    with open(path, "rb") as f:
        data = f.read(4_000_000)
        size = path.stat().st_size
        if size > 8_000_000:
            f.seek(size - 4_000_000)
        data += f.read(4_000_000)
    for m in re.finditer(b"tkhd", data):
        at = m.end() + (88 if data[m.end()] == 1 else 76)
        w, h = (int.from_bytes(data[i:i + 2], "big") for i in (at, at + 4))
        if 16 <= w <= 16384 and 16 <= h <= 16384:
            return w, h
    return None


def check_particles(system):
    """Refuse parts the app does not know; return notes about fields that no shipped particle system uses."""
    if not isinstance(system, dict) or not system.get("emitter"):
        raise ValueError("A particle system needs at least one emitter.")
    known, notes = catalog.particle_parts(), []
    for kind in catalog.PARTS:
        if not isinstance(system.get(kind, []), list):
            raise ValueError(f"{kind!r} must be a list.")
        for item in system.get(kind, []):
            name = item.get("name") if isinstance(item, dict) else None
            if name not in known[kind]:
                raise ValueError(f"No {kind} named {name!r}. Names: {', '.join(sorted(known[kind]))}")
            odd = [k for k in item if k not in ("name", "id") and k not in known[kind][name]]
            if odd:
                notes.append(f"{name}: no shipped particle system uses {', '.join(odd)}; check the spelling with browse_catalog")
    if not 1 <= system.setdefault("maxcount", 100) <= 20000:
        raise ValueError("maxcount must be from 1 to 20000.")
    if not any(i["name"] == "lifetimerandom" for i in system.get("initializer", [])):
        notes.append("without a lifetimerandom initializer, particles may live very briefly")
    return notes


def guess(name, names):
    """' Did you mean ...?' for a name that is nearly right, or ''."""
    folded = {n.lower(): n for n in names}
    near = [folded[str(name).lower()]] if str(name).lower() in folded else difflib.get_close_matches(str(name), names, 1, 0.6)
    return f" Did you mean {near[0]!r}?" if near else ""


def all_names():
    return sorted(p.parent.name for p in ROOT.glob("*/project.json")) if ROOT.exists() else []


class Project:
    def __init__(self, name):
        if not NAME.fullmatch(name):
            raise ValueError("A wallpaper name may use letters, digits, spaces, '-' and '_', up to 60 characters.")
        self.name, self.dir = name, ROOT / name
        if not (self.dir / "project.json").exists():
            raise ValueError(f"No wallpaper named {name!r}.{guess(name, all_names())} Use get_wallpaper without a name for the list, or create_wallpaper.")
        self.info = catalog.load_json(self.dir / "project.json")
        self.layers = catalog.load_json(self.dir / self.info["file"]) if self.kind == "scene" else None

    @property
    def kind(self):
        return str(self.info.get("type", "scene")).lower()

    @property
    def scene(self):
        if self.layers is None:
            raise ValueError(f"This is a {self.kind} wallpaper, which has no layers, effects or scene settings. "
                             + ("Change its page with read_file, write_file and import_file." if self.kind == "web" else "Import another video to change it."))
        return self.layers

    @scene.setter
    def scene(self, data):
        self.layers = data

    @classmethod
    def create(cls, name, title, width, height, background, kind="scene", video=None):
        if not NAME.fullmatch(name):
            raise ValueError("A wallpaper name may use letters, digits, spaces, '-' and '_', up to 60 characters.")
        folder = ROOT / name
        if folder.exists():
            raise ValueError(f"{name!r} already exists. Choose another name or edit that one.")
        background = color(background)
        if (kind == "video") != bool(video):
            raise ValueError("A video wallpaper needs the full path of an .mp4 or .webm file in 'video'; the other kinds take none.")
        if video and pathlib.Path(video).suffix.lower() not in files.VIDEO:
            raise ValueError("The video must be an .mp4 or .webm file.")
        self = cls.__new__(cls)
        self.name, self.dir, self.layers = name, folder, None
        self.info = {"file": "scene.json", "title": check_title(title or name), "type": "scene", "preview": "preview.jpg",
                     "general": {"properties": {"schemecolor": {
                         "order": 0, "text": "ui_browse_properties_scheme_color", "type": "color", "value": background}}}}
        if kind in ("web", "video"):
            self.info.update(type=kind, file="index.html" if kind == "web" else pathlib.Path(video).name)
            folder.mkdir(parents=True)
            try:
                if video:
                    files.import_files(self, video, self.info["file"])
                else:
                    files.put(folder / "index.html", PAGE % ("#" + "".join(f"{round(255 * float(v)):02x}" for v in background.split())))
                    files.put(folder / "main.js", PAGE_SCRIPT)
            except (ValueError, OSError):
                shutil.rmtree(folder)
                raise
            self.save()
            return self
        self.scene = {
            "camera": {"center": "0 0 -1", "eye": "0 0 0", "up": "0 1 0"},
            "general": {"ambientcolor": "0.3 0.3 0.3", "skylightcolor": "0.3 0.3 0.3", "bloom": False,
                        "clearcolor": background, "clearenabled": True,
                        "orthogonalprojection": {"width": width, "height": height}},
            "objects": []}
        if kind == "scene_3d":
            self.scene["camera"] = {"center": "0 0 0", "eye": "0 1.5 5", "up": "0 1 0"}
            self.scene["general"].update(orthogonalprojection=None, fov=50.0, nearz=0.1, farz=1000.0, transparentsorting=True)
            self.scene["version"] = 3
        folder.mkdir(parents=True)
        Image.new("RGB", (256, 256), tuple(round(255 * float(v)) for v in background.split())).save(folder / "preview.jpg")
        self.save()
        return self

    def uses_sound(self):
        """Whether a script, effect, particle system or web page reads the sound levels."""
        if self.kind == "web":
            return any("wallpaperRegisterAudioListener" in p.read_text("utf-8", "replace") for p in self.dir.rglob("*") if p.suffix.lower() in (".html", ".js", ".mjs"))
        if self.kind != "scene":
            return False
        if any("g_AudioSpectrum" in p.read_text("utf-8", "replace") for p in (self.dir / "shaders").glob("*.*")):  # shaders of own materials
            return True
        if "registerAudioBuffers" in json.dumps(self.scene["objects"]) + json.dumps(self.scene["general"]):
            return True
        for o in self.scene["objects"]:
            for e in o.get("effects", []):
                if any(plain(p.get("combos", {}).get("AUDIOPROCESSING")) for p in e.get("passes", [])):
                    return True
                name = e["file"].split("/")[-2]
                if name not in catalog.effect_names():
                    for path in (self.dir / "shaders" / "effects").glob(f"{name}*.*"):
                        if re.fullmatch(rf"{name}(_pass\d+)?", path.stem) and "g_AudioSpectrum" in path.read_text("utf-8", "replace"):
                            return True
            particle = self.dir / str(plain(o.get("particle")) or "")
            if o.get("particle") and particle.is_file() and re.search(r'"audioprocessingmode"\s*:\s*[1-9]', particle.read_text("utf-8", "replace")):
                return True
        return False

    def save(self):
        if self.uses_sound():  # without this the app gives scripts and shaders one frozen level
            self.info.setdefault("general", {})["supportsaudioprocessing"] = True
        suns = [o for o in (self.layers or {}).get("objects", []) if o.get("light") == "ldirectional"]
        if suns:  # the app shows no more directional lights than the scene announces
            counts = self.scene["general"].setdefault("lightconfig", {})
            counts["directional"] = max(len(suns), counts.get("directional", 0))
            counts["directionalshadow"] = max(sum(bool(plain(o.get("castshadow"))) for o in suns), counts.get("directionalshadow", 0))
        parts = [("project.json", self.info)] + ([(self.info["file"], self.layers)] if self.layers is not None else [])
        for name, data in parts:
            part = self.dir / (name + ".part")
            part.write_text(json.dumps(data, indent="\t"), "utf-8")
            os.replace(part, self.dir / name)

    def send_to_editor(self):
        """Copy to the one folder the editor opens from. Always a new folder; never replaces one."""
        if not EDITOR.is_dir():
            raise ValueError(f"The editor's project folder was not found: {EDITOR}")
        target, n = EDITOR / self.name, 2
        while target.exists():
            target, n = EDITOR / f"{self.name} {n}", n + 1
        shutil.copytree(self.dir, target, ignore=shutil.ignore_patterns("*.part", "preview.jpg"))
        info = {k: v for k, v in self.info.items() if k not in APP_ONLY}  # keeps supportsaudioprocessing: without it the copy hears no sound until saved in the editor
        (target / "project.json").write_text(json.dumps(info, indent="\t"), "utf-8")
        self.note_copy(target, files.prints(target))
        return target

    # the copy in the app's own projects

    @property
    def copy_note(self):
        """What was last sent to the app, so a later update can tell the user's own changes apart."""
        return ROOT / "_copies" / f"{self.name}.json"

    def note_copy(self, target, prints):
        files.put(self.copy_note, json.dumps({"folder": str(target), "files": prints}, indent="\t"))

    def update_app_copy(self, folder, thumbnail, replace_changed):
        """Bring a copy made by send_to_editor up to date. Files the user changed since are left alone unless named."""
        note = json.loads(self.copy_note.read_text("utf-8")) if self.copy_note.is_file() else {"folder": None, "files": {}}
        target = EDITOR / folder if folder else pathlib.Path(note["folder"] or EDITOR / self.name)
        if target.resolve().parent != EDITOR.resolve() or not (target / "project.json").is_file():
            raise ValueError(f"There is no copy at {target}. Use send_to_editor first, or give the folder's name in 'folder'.")
        known = note["files"] if note["folder"] and pathlib.Path(note["folder"]).resolve() == target.resolve() else {}
        theirs, ours = files.prints(target), files.prints(self.dir)
        backup = ROOT / "_copies" / f"{self.name} backup {time.strftime('%Y-%m-%d %H%M%S')}"
        out = {"updated": [], "added": [], "left_alone_because_changed_in_the_app": []}

        def keep(name):
            copy_into(target / name, name, backup)
        for name, mark in ours.items():
            if name in ("project.json", "preview.jpg") or name.endswith(".part") or theirs.get(name) == mark:
                continue
            if name not in theirs:
                copy_into(self.dir / name, name, target)
                out["added"].append(name)
            elif known.get(name) == theirs[name] or name in replace_changed:
                keep(name)
                copy_into(self.dir / name, name, target)
                out["updated"].append(name)
            else:
                out["left_alone_because_changed_in_the_app"].append(name)
        info = catalog.load_json(target / "project.json")
        new = json.loads(json.dumps(info))
        old = new.setdefault("general", {}).setdefault("properties", {})
        wanted = self.info.get("general", {}).get("properties", {})
        new["general"]["properties"] = {k: {**v, "value": old[k]["value"]} if k in old and "value" in old[k] and old[k].get("type") == v.get("type") and k not in replace_changed else v
                                        for k, v in {**old, **wanted}.items()}  # the user's own slider positions stay
        if self.uses_sound():
            new["general"]["supportsaudioprocessing"] = True
        if thumbnail and (self.dir / "preview.jpg").is_file() and theirs.get("preview.jpg") != ours.get("preview.jpg"):
            if "preview.jpg" in theirs:
                keep("preview.jpg")
            copy_into(self.dir / "preview.jpg", "preview.jpg", target)
            new["preview"] = "preview.jpg"
            out["updated"].append("preview.jpg")
        if new != info:
            keep("project.json")
            (target / "project.json").write_text(json.dumps(new, indent="\t"), "utf-8")
            out["updated"].append("project.json")
        done = files.prints(target)
        self.note_copy(target, {n: m for n, m in done.items() if n not in out["left_alone_because_changed_in_the_app"]})
        if backup.exists():
            out["backup"] = str(backup)
        return {"folder": str(target), **{k: v for k, v in out.items() if v}}

    # canvas and layers

    @property
    def size(self):
        p = self.scene["general"].get("orthogonalprojection")
        if not p or "width" not in p:
            raise ValueError("This is a 3D scene, which has no canvas in pixels. Use add_model_layer, add_light, write_particle_system and add_layer here; "
                             "pictures, text, presets and adjustment layers need a 2D scene.")
        return p["width"], p["height"]

    @property
    def flat(self):
        return bool(self.scene["general"].get("orthogonalprojection"))

    @property
    def window(self):
        """Size of the picture when previewed: the canvas, or a normal screen for kinds without one."""
        return self.size if self.kind == "scene" and self.flat else (1920, 1080)

    def flip(self, obj, y):
        """Between a tool's y and the file's y; works both ways. Inside a group y counts down from the group; a 3D scene keeps y up."""
        return y if not self.flat else -y if obj.get("parent") is not None else self.size[1] - y

    def middle(self, obj=None):
        return (self.size[0] / 2, self.size[1] / 2, 0) if self.flat and (obj or {}).get("parent") is None else (0, 0, 0)

    def new_id(self):
        def ids(x):
            if isinstance(x, dict):
                if isinstance(x.get("id"), int):
                    yield x["id"]
                for v in x.values():
                    yield from ids(v)
            elif isinstance(x, list):
                for v in x:
                    yield from ids(v)
        return max(ids(self.scene["objects"]), default=0) + 1

    def unique(self, name):
        taken, base, n = {o.get("name") for o in self.scene["objects"]}, name, 2
        while name in taken:
            name, n = f"{base} {n}", n + 1
        return name

    def layer(self, ref):
        found = [o for o in self.scene["objects"] if o.get("name") == ref or str(o.get("id")) == str(ref)]
        if len(found) != 1:
            names = ", ".join(repr(o.get("name")) for o in self.scene["objects"]) or "none yet"
            near = "" if found else guess(ref, [str(o.get("name")) for o in self.scene["objects"]])
            raise ValueError(f"{'No' if not found else 'More than one'} layer matches {ref!r}.{near} Layers: {names}. You can also use the id."[:3000])
        return found[0]

    def add(self, obj):
        obj = {"id": self.new_id(), **obj, "name": self.unique(obj["name"])}
        obj.setdefault("visible", True)
        obj.setdefault("parallaxDepth", "1 1")
        self.scene["objects"].append(obj)
        return obj

    def place(self, obj, x=None, y=None, scale=None, angle=None, z=None):
        if (x, y, z) != (None, None, None):
            o = numbers(obj.get("origin"), self.middle(obj))
            self.put(obj, "origin", vec(o[0] if x is None else x, o[1] if y is None else self.flip(obj, y), o[2] if z is None else z))
        if scale is not None:
            self.put(obj, "scale", vec(scale, scale, scale if "model" in obj or not self.flat else 1))
        if angle is not None:
            a = numbers(obj.get("angles"), (0, 0, 0))
            self.put(obj, "angles", vec(a[0], a[1], angle * 3.14159265 / 180))

    def put(self, obj, key, value):
        """Change a value but keep a script or user setting attached to it."""
        if not isinstance(obj.get(key), dict):
            obj[key] = value
            return
        if "animation" in obj[key]:
            raise ValueError(f"A timeline animation controls {key!r}. Change or remove that with animate_setting.")
        user = obj[key].get("user")
        if user:
            value = self.set_default(user, key, value)
        obj[key]["value"] = value

    def set_default(self, user, key, value):
        """The app uses the user setting's own value, so a change has to go there, and to everything else it controls."""
        if isinstance(user, dict):
            raise ValueError(f"{key!r} is switched by the choice setting {user.get('name')!r}. Remove that with remove first.")
        prop = self.properties().get(user)
        if not prop:
            return value
        if prop["type"] == "slider":
            number = numbers(value, (0,))[0]
            if not prop["min"] <= number <= prop["max"]:
                raise ValueError(f"The user setting {user!r} controls {key!r} and allows {prop['min']:g} to {prop['max']:g}.")
            prop["value"] = number
        else:
            prop["value"] = value
        for _, holder, name, other in self.bindings():
            if other == user:
                size = len(str(holder[name]["value"]).split()) if prop["type"] == "slider" else 1
                holder[name]["value"] = self.spread(prop["value"], name, size)
        return value

    @staticmethod
    def spread(value, name, size):
        """One slider number as a value with several parts."""
        return value if size == 1 else vec(value, value, 1) if name == "scale" else vec(*[value] * size)

    # pictures

    def save_texture(self, image, folder, name):
        """Always a new file, so the app never shows an old converted copy."""
        target, stem, n = self.dir / "materials" / folder, slug(name), 2
        target.mkdir(parents=True, exist_ok=True)
        while any((target / f"{stem}{e}").exists() for e in (".png", ".json", ".mp4")):
            stem, n = f"{slug(name)}_{n}", n + 1
        image.save(target / f"{stem}.png")
        (target / f"{stem}.tex-json").write_text(json.dumps(
            {"clampuvs": True, "format": "rgba8888", "nomip": True, "nonpoweroftwo": True}), "utf-8")
        return f"{folder}/{stem}" if folder else stem

    def picture_files(self, texture):
        """The two small files between a layer and its picture."""
        files.put(self.dir / "models" / f"{texture}.json", json.dumps({"autosize": True, "material": f"materials/{texture}.json"}, indent="\t"))
        files.put(self.dir / "materials" / f"{texture}.json", json.dumps({"passes": [{
            "blending": "translucent", "cullmode": "nocull", "depthtest": "disabled", "depthwrite": "disabled",
            "shader": "genericimage4", "textures": [texture]}]}, indent="\t"))

    def add_image(self, path, name, fit, scale, x, y):
        im = open_picture(path)
        w, h = self.size
        texture = self.save_texture(im, "", name)
        self.picture_files(texture)
        ratio = {"cover": max(w / im.width, h / im.height), "contain": min(w / im.width, h / im.height), "original": 1}[fit]
        first = not self.scene["objects"]
        obj = self.add({"name": name, "image": f"models/{texture}.json", "size": f"{im.width} {im.height}",
                        "angles": "0 0 0", "alpha": 1.0, "color": "1 1 1"})
        self.place(obj, w / 2 if x is None else x, h / 2 if y is None else y, ratio * scale)
        if first:
            thumb = ImageOps.fit(im.convert("RGB"), (512, 512))
            thumb.save(self.dir / "preview.jpg")
        return obj

    def add_text(self, text, name, font, size, text_color, align, x, y):
        w, h = self.size
        if font in catalog.fonts():
            path = catalog.ASSETS / "fonts" / font
        else:
            path = pathlib.Path(font).expanduser()
            if not path.is_absolute() or path.suffix.lower() not in (".ttf", ".otf") or not path.is_file():
                raise ValueError(f"Font must be one of {', '.join(catalog.fonts())}, or the full path of a .ttf or .otf file.")
            copy_into(path, f"fonts/{path.name}", self.dir)
            font = path.name
        obj = self.add({
            "name": name, "text": text, "font": f"fonts/{font}", "pointsize": float(size), "color": color(text_color), "alpha": 1.0,
            "horizontalalign": align, "verticalalign": "center", "anchor": "none", "backgroundcolor": "0 0 0",
            "opaquebackground": False, "copybackground": True, "solid": True, "perspective": False,
            "size": f"{round(max(1, len(text)) * size * 2.6 + 64)} {round(size * 5 + 64)}", "scale": "1 1 1", "angles": "0 0 0"})
        self.place(obj, w / 2 if x is None else x, h / 2 if y is None else y)
        return obj

    def add_adjustment(self, name):
        w, h = self.size
        return self.add({"name": name, "image": "models/util/fullscreenlayer.json", "copybackground": True,
                         "size": f"{w} {h}", "origin": vec(w / 2, h / 2, 0), "scale": "1 1 1", "angles": "0 0 0"})

    def add_preset(self, preset, variant, name, x, y, scale):
        folder, v = catalog.preset_variant(preset, variant)
        w, h = self.size
        for dep in v.get("dependencies", []):
            if isinstance(dep, dict):
                self.copy_effect(dep["file"].split("/")[1])
            else:
                copy_into(folder / dep, dep, self.dir)
        added = []
        for source in v["objects"]:
            obj = self.add({**source, "name": name or source.get("name") or preset})
            s = numbers(obj.get("scale"), (1, 1, 1))
            fit = max(w / 1920, h / 1080)  # presets are made for 1920x1080; their stored position is 0,0 or the centre
            self.put(obj, "origin", vec(w / 2 if x is None else x, h / 2 if y is None else h - y, 0))
            self.put(obj, "scale", vec(s[0] * fit * scale, s[1] * fit * scale, s[2]))
            added.append(obj)
        return added

    def add_color(self, name, fill, width, height, x, y):
        w, h = self.size
        obj = self.add({"name": name, "image": "models/util/solidlayer.json", "size": f"{width or w} {height or h}", "scale": "1 1 1",
                        "angles": "0 0 0", "color": color(fill), "alpha": 1.0})
        self.place(obj, w / 2 if x is None else x, h / 2 if y is None else y)
        return obj

    def add_video(self, path, name, fit, scale, x, y):
        source = pathlib.Path(path).expanduser()
        if not source.is_absolute() or not source.is_file() or source.suffix.lower() != ".mp4":
            raise ValueError("Give the full path of an .mp4 file. Other video formats do not play inside a scene.")
        w, h = self.size
        texture = self.free_name(name, "materials/{}.json", "materials/{}.png")
        files.import_files(self, str(source), f"materials/{texture}.mp4")
        self.picture_files(texture)
        vw, vh = mp4_size(source) or (w, h)
        obj = self.add({"name": name, "image": f"models/{texture}.json", "size": f"{vw} {vh}", "angles": "0 0 0", "alpha": 1.0, "color": "1 1 1"})
        ratio = {"cover": max(w / vw, h / vh), "contain": min(w / vw, h / vh), "original": 1}[fit]
        self.place(obj, w / 2 if x is None else x, h / 2 if y is None else y, ratio * scale)
        return obj

    def free_name(self, name, *paths):
        stem, n = slug(name), 2
        while any((self.dir / p.format(stem)).exists() for p in paths):
            stem, n = f"{slug(name)}_{n}", n + 1
        return stem

    def add_sound(self, sources, name, plays, volume, starts, pause, x, y):
        names = []
        for source in sources:
            if pathlib.Path(source).suffix.lower() not in files.SOUND:
                raise ValueError(f"A sound must be one of {', '.join(sorted(files.SOUND))}.")
            names += files.import_files(self, source, None)[0]
        obj = self.add({"name": name, "sound": names, "playbackmode": {"loop": "loop", "once": "single", "random pauses": "random"}[plays], "volume": float(volume),
                        "mintime": float(pause[0]), "maxtime": float(pause[1]), "startsilent": not starts, "muteineditor": False, "angles": "0 0 0", "scale": "1 1 1"})
        self.place(obj, *(m if v is None else v for v, m in zip((x, y), self.middle())))
        return obj

    def add_light(self, name, kind, tint, intensity, radius, x, y, z, at, cones, shadow):
        here = [m if v is None else v for v, m in zip((x, y, z), self.middle())]
        aim = [m if v is None else v for v, m in zip(at or (None, None, None), self.middle())]
        way = [aim[0] - here[0], self.flip({}, aim[1]) - self.flip({}, here[1]), aim[2] - here[2]]
        far = math.hypot(*way)
        if kind != "point" and not far:
            raise ValueError("The light is at the point it shines at. Give it another x, y or z, or another 'shines_at'.")
        angles = (0, math.asin(-way[2] / far), math.atan2(way[1], way[0])) if kind != "point" else (0, 0, 0)  # unturned, a light faces right
        obj = self.add({"name": name, "light": {"point": "lpoint", "spot": "lspot", "directional": "ldirectional"}[kind], "color": color(tint),
                        "intensity": float(intensity), "radius": float(radius), "exponent": 2.0, "castshadow": shadow, "scale": "1 1 1",
                        "angles": vec(*angles)})
        if kind == "spot":
            obj.update(innercone=float(cones[0]), outercone=float(cones[1]))
        self.place(obj, here[0], here[1], z=here[2])
        return obj

    def add_model(self, name, meshes, size, x, y, z, look, angles, spin, perspective):
        # The app would rebuild x.mdl from an x.obj beside it, so a model never shares its name with such a file.
        stem = self.free_name(name, "materials/{}.json", "materials/{}_0.json", *(f"models/{{}}.{end}" for end in ("mdl", "obj", "fbx", "gltf", "glb", "dae", "3ds")))
        wanted, known = [], {}
        for mesh in meshes:
            own = {**mesh["look"], **look}
            key = tuple(sorted((k, id(v) if isinstance(v, Image.Image) else v) for k, v in own.items()))
            if key not in known:
                known[key] = f"materials/{stem}{f'_{len(known)}' if len(meshes) > 1 else ''}.json"
                files.put(self.dir / known[key], json.dumps(self.surface(own, stem), indent="\t"))
            wanted.append((mesh, known[key]))
        models.write(self.dir / "models" / f"{stem}.mdl", wanted)
        obj = self.add({"name": name, "model": f"models/{stem}.mdl", "scale": vec(size, size, size), "angles": vec(*(math.radians(a) for a in angles))})
        if any(spin):
            obj["angles"] = {"value": obj["angles"], "script": SPIN % tuple(f"{float(s):g}" for s in spin)}
        if self.flat:
            obj["perspective"] = perspective
            self.scene["general"].setdefault("perspectiveoverridefov", 40.0)
        self.place(obj, *(m if v is None else v for v, m in zip((x, y), self.middle())), z=z)
        return obj, list(known.values())

    def surface(self, look, name):
        """A material for the app's standard 3D shader."""
        clear = look.get("see_through", False) or look.get("opacity", 1) < 1
        textures, combos = ["util/white"], {"LIGHTING": int(look.get("lit", True)), "FOG": 1}
        if look.get("texture") is not None:
            textures[0] = self.save_texture(look["texture"], "", f"{name} color")
            # unlike a flat picture it must repeat: models may run past its edge, and shaders scroll it
            files.put(self.dir / "materials" / f"{textures[0]}.tex-json", json.dumps({"format": "rgba8888", "nonpoweroftwo": True}))
        if look.get("normal_map") is not None:
            r, g, b = look["normal_map"].convert("RGB").split()  # usual maps have green pointing up, the app's models want it down
            file = self.save_texture(Image.merge("RGB", (r, ImageChops.invert(g), b)).convert("RGBA"), "", f"{name} bumps")
            files.put(self.dir / "materials" / f"{file}.tex-json", json.dumps({"format": "normalmap", "nonpoweroftwo": True}))
            textures.append(file)
            combos["NORMALMAP"] = 1
        return {"passes": [{
            "shader": "generic4", "blending": "translucent" if clear else "normal", "cullmode": "nocull" if look.get("two_sided") else "normal",
            "depthtest": "enabled", "depthwrite": "enabled", "textures": textures, "combos": combos,
            "constantshadervalues": {"color": vec(*look.get("color", (1, 1, 1))), "alpha": float(look.get("opacity", 1)), "brightness": float(look.get("brightness", 1)),
                                     "metallic": float(look.get("metallic", 0)), "roughness": float(look.get("roughness", 0.5))}}]}

    def write_particles(self, name, system, picture, blending, sheet, x, y, z, scale):
        """Create a particle system and its layer, or replace the files of an existing one."""
        self.scene
        notes = check_particles(system)
        stem = slug(name)
        path, material = f"particles/{stem}.json", f"materials/particle_{stem}.json"
        texture = picture
        if picture not in catalog.particle_pictures():
            if not pathlib.Path(picture).is_absolute():
                raise ValueError(f"No particle picture {picture!r}. Use the full path of an image, or one of the app's, such as 'particle/halo' "
                                 "(browse_catalog shows them all).")
            texture = self.save_texture(open_picture(picture).convert("RGBA"), "", f"{name} picture")
            if sheet:
                files.put(self.dir / "materials" / f"{texture}.tex-json", json.dumps({
                    "clampuvs": True, "format": "rgba8888", "nonpoweroftwo": True, "spritesheetsequences": [sheet]}))
        elif sheet:
            raise ValueError("A sprite sheet needs a picture of your own. The app's sheets are already set up.")
        files.put(self.dir / material, json.dumps({"passes": [{
            "shader": "genericparticle", "blending": blending, "depthtest": "disabled" if self.flat else "enabled", "depthwrite": "disabled", "cullmode": "nocull",
            "textures": [texture]}]}, indent="\t"))
        files.put(self.dir / path, json.dumps({**system, "material": material}, indent="\t"))
        obj = next((o for o in self.scene["objects"] if plain(o.get("particle")) == path), None)
        if obj is None:
            obj = self.add({"name": name, "particle": path, "scale": "1 1 1", "angles": "0 0 0"})
            x, y = (m if v is None else v for v, m in zip((x, y), self.middle()))
        self.place(obj, x, y, scale, z=z)
        return obj, notes

    def add_raw(self, data):
        if "name" not in data or "id" in data:
            raise ValueError("The layer needs a 'name', and no 'id': it gets a new one.")
        if sum(bool(data.get(k)) for k in ("image", "text", "particle", "sound", "light", "model", "shape")) > 1:
            raise ValueError("A layer has one kind: image, text, particle, sound, light, model or shape. With none of them it is a group.")
        obj = self.add(copy.deepcopy(data))
        files.check_scene(self, self.scene)
        return obj

    # groups and copies

    def children(self, obj):
        return [o for o in self.scene["objects"] if o.get("parent") == obj["id"]]

    def group(self, name, members, x, y):
        members = [self.layer(m) for m in members]
        if len({o["id"] for o in members}) != len(members):
            raise ValueError("A layer is listed twice.")
        for o in members:
            if o.get("parent") is not None:
                raise ValueError(f"Layer {o.get('name')!r} is already in a group.")
            if isinstance(o.get("origin"), dict) and len(o["origin"]) > 1:
                raise ValueError(f"The position of {o.get('name')!r} has a script or an animation, which would not fit inside a group.")
        places = [numbers(o.get("origin"), self.middle()) for o in members]
        middle = [sum(p[i] for p in places) / len(places) if places else self.middle()[i] for i in range(2)]
        at = (middle[0] if x is None else x, middle[1] if y is None else self.flip({}, y))
        obj = self.add({"name": name, "origin": vec(*at, 0), "scale": "1 1 1", "angles": "0 0 0"})
        self.scene["objects"].remove(obj)
        first = min((self.scene["objects"].index(o) for o in members), default=len(self.scene["objects"]))
        self.scene["objects"].insert(first, obj)
        for o, p in zip(members, places):
            o["parent"] = obj["id"]
            o["origin"] = vec(p[0] - at[0], p[1] - at[1], p[2])
        return obj

    def ungroup(self, obj):
        """Let the layers of a group stand on their own, where they are now."""
        o, s, turn = numbers(obj.get("origin"), (0, 0, 0)), numbers(obj.get("scale"), (1, 1, 1)), numbers(obj.get("angles"), (0, 0, 0))[2]
        for child in self.children(obj):
            c = numbers(child.get("origin"), (0, 0, 0))
            px, py = c[0] * s[0], c[1] * s[1]
            self.put(child, "origin", vec(o[0] + px * math.cos(turn) - py * math.sin(turn), o[1] + px * math.sin(turn) + py * math.cos(turn), o[2] + c[2]))
            self.put(child, "scale", vec(*(a * b for a, b in zip(numbers(child.get("scale"), (1, 1, 1)), s))))
            a = numbers(child.get("angles"), (0, 0, 0))
            self.put(child, "angles", vec(a[0], a[1], a[2] + turn))
            if obj.get("parent") is None:
                del child["parent"]
            else:
                child["parent"] = obj["parent"]

    def duplicate(self, obj, name):
        """A copy in front of the original, with everything on it and, for a group, in it."""
        family, ids = [obj], {obj["id"]}
        for o in family:  # grows while it runs, to reach groups in groups
            inside = self.children(o)
            family += inside
            ids |= {c["id"] for c in inside}
        order = [o for o in self.scene["objects"] if o["id"] in ids]
        at, renamed, copies = self.new_id(), {}, copy.deepcopy(order)

        def number(x):
            nonlocal at
            if isinstance(x, dict):
                if isinstance(x.get("id"), int):
                    renamed[x["id"]] = at
                    x["id"], at = at, at + 1
                for v in x.values():
                    number(v)
            elif isinstance(x, list):
                for v in x:
                    number(v)
        number(copies)
        end = self.scene["objects"].index(order[-1]) + 1
        for old, new in zip(order, copies):
            new["name"] = self.unique((name if old is obj else None) or str(old.get("name")))
            if old is not obj:
                new["parent"] = renamed[old["parent"]]
            self.scene["objects"].insert(end, new)
            end += 1
        return next(new for old, new in zip(order, copies) if old is obj)

    # timeline animations

    def animate(self, t, keys, mode, smooth):
        """Attach keyframes to a setting; no keys takes the animation off."""
        setting = t["setting"]
        if setting in ("position", "angle", "rotation"):
            if not t.get("layer") or t.get("effect_index") is not None:
                raise ValueError(f"{setting!r} belongs to a layer.")
            obj = self.layer(t["layer"])
            key = "origin" if setting == "position" else "angles"
            obj.setdefault(key, vec(*self.middle(obj)) if key == "origin" else "0 0 0")
            places = [(obj, key, setting, 3)]
        else:
            places = self.targets(t)
        for holder, key, kind, size in places:
            old = holder[key] if isinstance(holder[key], dict) else {"value": holder[key]}
            if not keys:
                holder[key] = {k: v for k, v in old.items() if k != "animation"}
                unwrap(holder, key, "animation")
                continue
            if "user" in old or "script" in old:
                raise ValueError(f"{setting!r} already has a user setting or a script. Remove that first.")
            if kind in ("switch", "text"):
                raise ValueError("Keyframes work on numbers, colors, position and angle. For on/off or text, use a script.")
            start = numbers(old["value"], [0] * size)
            rows = [(k["at"], self.channels(holder, kind, size, key, k["value"], start)) for k in keys]
            if [r[0] for r in rows] != sorted({r[0] for r in rows}) or len(rows) < 2:
                raise ValueError("Give at least two keyframes, each later than the one before.")
            if mode == "time of day":
                if rows[-1][0] > 24:
                    raise ValueError("For 'time of day', 'at' is an hour from 0 to 24.")
                rate, length, options = 12, 288, {"mode": "timeofday"}
            else:
                rate, length = 30, max(1, round(rows[-1][0] * 30))
                options = {"mode": {"loop": "loop", "back and forth": "mirror", "once": "single"}[mode]}
            animation = {}
            for c in range(len(rows[0][1])):
                animation[f"c{c}"] = [{"frame": round(at * rate), "value": v[c], "lockangle": True, "locklength": True,
                                       "front": {"enabled": smooth, "magic": True, "x": 1, "y": 0}, "back": {"enabled": smooth, "magic": True, "x": -1, "y": 0}}
                                      for at, v in rows]
            first = rows[0][1]
            holder[key] = {"value": first[0] if len(first) == 1 else vec(*first), "animation": {**animation, "options": {"fps": 30, "length": length, **options}}}

    def channels(self, holder, kind, size, key, value, start):
        """One keyframe's value as the numbers the file holds."""
        if kind == "color":
            return [float(v) for v in color(value).split()]
        values = [float(v) for v in value] if isinstance(value, (list, tuple)) else [float(value)]
        if kind == "position":
            if len(values) not in (2, 3):
                raise ValueError("A position is [x, y], or [x, y, z].")
            return [values[0], self.flip(holder, values[1]), values[2] if len(values) > 2 else start[2]]
        if kind == "angle":
            if len(values) != 1:
                raise ValueError("An angle is one number, in degrees. For all three axes use 'rotation'.")
            return [start[0], start[1], math.radians(values[0])]
        if kind == "rotation":
            if len(values) != 3:
                raise ValueError("A rotation is [x, y, z] in degrees.")
            return [math.radians(v) for v in values]
        if len(values) == 1 and size > 1:
            return [values[0], values[0], values[0] if "model" in holder else 1.0] if key == "scale" else values * size
        if len(values) != size:
            raise ValueError(f"This setting needs {size} number(s).")
        return values

    # effects

    def copy_effect(self, effect):
        folder = catalog.effect_dir(effect)
        for dep in ["effect.json"] + catalog.load_json(folder / "effect.json").get("dependencies", []):
            copy_into(folder / dep, f"effects/{effect}/effect.json" if dep == "effect.json" else dep, self.dir)

    def layer_size(self, obj):
        w, h = numbers(obj.get("size"), self.size)[:2]
        ratio = min(1, 2048 / max(w, h))
        return max(1, round(w * ratio)), max(1, round(h * ratio))

    def write_effect(self, name, title, does, fragment, vertex):
        """Create or replace an effect of this wallpaper's own."""
        if not EFFECT_NAME.fullmatch(name):
            raise ValueError("An effect name needs 3 to 40 lowercase letters, digits and '_', and starts with a letter.")
        return self.write_passes(name, title, does, [{"fragment_shader": fragment, "vertex_shader": vertex, "writes": None, "reads": {}, "repeat": 1}], [])

    def write_passes(self, name, title, does, steps, buffers):
        """An effect of one or more passes. Between passes, pictures are kept in buffers.

        A pass cannot read the buffer it draws into, so a buffer that needs it exists
        twice and the two take turns; the last step swaps them when the count is odd.
        """
        self.scene  # only scenes have effects
        if not EFFECT_NAME.fullmatch(name) or re.search(r"_pass\d+$", name):
            raise ValueError("An effect name needs 3 to 40 lowercase letters, digits and '_', starts with a letter and does not end in '_pass' and a number.")
        if name in catalog.effect_names():
            raise ValueError(f"{name!r} is one of the app's own effects. Choose another name.")
        known = {b["name"]: b for b in buffers}
        if len(known) != len(buffers) or not all(EFFECT_NAME.fullmatch(b) and b != "previous" for b in known):
            raise ValueError("Buffer names must differ and have 3 to 40 lowercase letters, digits and '_'; 'previous' is taken.")
        if steps[-1]["writes"]:
            raise ValueError("The last pass must draw the layer itself, so leave out its 'writes'.")
        if sum(s["repeat"] for s in steps) > 64:
            raise ValueError("That is more than 64 passes for every frame.")
        for i, s in enumerate(steps):
            for b in [s["writes"], *s["reads"].values()]:
                if b and b != "previous" and b not in known:
                    raise ValueError(f"Pass {i} uses the buffer {b!r}, which is not in 'buffers'.")
            if any(not re.fullmatch(r"[0-7]", str(k)) for k in s["reads"]):
                raise ValueError("The keys of 'reads' are texture numbers from 0 to 7.")
        twice = {b for b in known if known[b]["keep"] or any(s["writes"] == b and b in s["reads"].values() for s in steps)}
        side = dict.fromkeys(twice, 0)

        def real(buffer, other=False):
            return f"_rt_{name}_{buffer}" + ("_b" if side.get(buffer, 0) != other else "")

        passes, written = [], {}
        for i, s in enumerate(steps):
            stem = name if len(steps) == 1 else f"{name}_pass{i}"
            material, shader = f"materials/effects/{stem}.json", f"shaders/effects/{stem}"
            vertex = s["vertex_shader"] or (BUFFER_VERTEX if s["writes"] else VERTEX)
            self.check_pass(s["fragment_shader"], vertex, bool(s["vertex_shader"]), s["writes"])
            written.update({f"{shader}.frag": s["fragment_shader"], f"{shader}.vert": vertex, material: json.dumps({"passes": [{
                "shader": f"effects/{stem}", "blending": "normal", "depthtest": "disabled", "depthwrite": "disabled", "cullmode": "nocull"}]}, indent="\t")})
            for _ in range(s["repeat"]):
                entry = {"material": material}
                reads = s["reads"] or ({0: "previous"} if len(steps) > 1 else {})
                if reads:
                    entry["bind"] = [{"name": b if b == "previous" else real(b), "index": int(k)} for k, b in sorted(reads.items(), key=lambda r: int(r[0]))]
                if s["writes"]:
                    entry["target"] = real(s["writes"], other=s["writes"] in twice)
                    if s["writes"] in twice:
                        side[s["writes"]] ^= 1
                passes.append(entry)
        passes += [{"command": "swap", "source": f"_rt_{name}_{b}", "target": f"_rt_{name}_{b}_b"} for b in sorted(twice) if side[b]]
        fbos = [{"name": f"_rt_{name}_{b['name']}{end}", "scale": b["shrink"], "format": BUFFER_FORMATS[b["holds"]], "clear": "0 0 0 0", "unique": True}
                for b in buffers for end in (("", "_b") if b["name"] in twice else ("",))]
        effect = {"version": 1, "replacementkey": name, "name": title or name, "description": does or "", "group": "My Effects", "passes": passes}
        if fbos:
            effect["fbos"] = fbos
        effect["dependencies"] = list(written)
        replaced = (self.dir / "effects" / name / "effect.json").exists()
        for path, text in written.items():
            files.put(self.dir / path, text)
        files.put(self.dir / "effects" / name / "effect.json", json.dumps(effect, indent="\t"))
        for o in self.scene["objects"]:  # layers already using it need one entry for each pass
            for e in o.get("effects", []):
                if e["file"] == f"effects/{name}/effect.json":
                    count = sum("material" in p for p in passes)
                    e["passes"] = (e.get("passes", []) + [{} for _ in range(count)])[:count]
        return replaced

    @staticmethod
    def check_pass(fragment, vertex, own_vertex, writes):
        for text, words in ((fragment, ("void main", "gl_FragColor")), (vertex, ("void main", "gl_Position"))):
            for word in words:
                if word not in text:
                    raise ValueError(f"The shader has no {word!r}.")
            files.check_shader(text)
        if not own_vertex and "v_TexCoord" in fragment and not re.search(r"varying\s+vec2\s+v_TexCoord\s*;", fragment):
            raise ValueError("Declare 'varying vec2 v_TexCoord;' in the fragment shader, or give your own vertex shader.")
        if own_vertex and writes and re.search(r"gl_Position\s*=.*g_ModelViewProjectionMatrix", vertex):
            raise ValueError("A pass that writes a buffer must fill it: use 'gl_Position = vec4(a_Position, 1.0);' in its vertex shader.")

    def add_effect(self, obj, effect, settings, options, mask, pictures):
        if not any(k in obj for k in ("image", "text", "shape")):
            raise ValueError("Effects work on picture, text and adjustment layers, not on particles.")
        spec = catalog.effect_spec(effect, self.dir)
        base = self.new_id()
        entry = {"file": f"effects/{effect}/effect.json", "id": base, "name": "", "visible": True,
                 "passes": [{"id": base + 1 + i} for i in range(len(spec))]}
        notes = self.set_effect(obj, entry, effect, settings, options, mask, pictures)
        if effect in catalog.effect_names():
            self.copy_effect(effect)
        obj.setdefault("effects", []).append(entry)
        return len(obj["effects"]) - 1, notes

    def effect_entry(self, obj, index):
        effects = obj.get("effects", [])
        if not 0 <= index < len(effects):
            raise ValueError(f"Layer {obj.get('name')!r} has {len(effects)} effects, numbered from 0.")
        return effects[index], effects[index]["file"].split("/")[-2]

    def set_effect(self, obj, entry, effect, settings, options, mask, pictures):
        spec, notes = catalog.effect_spec(effect, self.dir), []
        changes = []
        for key, value in (settings or {}).items():
            names = {n for s in spec for n, d in s["settings"].items() if key == n or key.lower() in (n.lower(), d["label"].lower())}
            names = {key} if key in names else names
            if len(names) != 1:
                known = ", ".join(sorted({n for s in spec for n in s["settings"]}))
                raise ValueError(f"{'Unknown' if not names else 'Ambiguous'} setting {key!r} for {effect}. Settings: {known}")
            name = names.pop()
            for i, s in enumerate(spec):
                if name in s["settings"]:
                    stored, note = self.check_setting(name, value, s["settings"][name])
                    changes.append((i, "constantshadervalues", name, stored))
                    if note and note not in notes:
                        notes.append(note)
        for key, value in (options or {}).items():
            names = {n for s in spec for n, d in s["options"].items() if key.lower() in (n.lower(), d["label"].lower())}
            if len(names) != 1:
                known = ", ".join(sorted({n for s in spec for n in s["options"]})) or "none"
                raise ValueError(f"{'Unknown' if not names else 'Ambiguous'} option {key!r} for {effect}. Options: {known}")
            name = names.pop()
            for i, s in enumerate(spec):
                if name in s["options"]:
                    choices = s["options"][name]["choices"]
                    if isinstance(value, str) and isinstance(choices, dict):
                        low = {k.lower(): v for k, v in choices.items()}
                        if value.lower() not in low:
                            raise ValueError(f"Option {name} must be one of {choices}")
                        value = low[value.lower()]
                    if not isinstance(value, (int, bool)):
                        raise ValueError(f"Option {name} needs a whole number or one of {choices}")
                    changes.append((i, "combos", name, int(value)))
        slots = []
        if mask:
            slot = catalog.mask_slot(effect, self.dir)
            if slot is None:
                raise ValueError(f"The {effect} effect has no mask. Put it on a cut-out layer instead.")
            slots.append((*slot, f"{obj.get('name')} {effect} mask", lambda: self.mask_image(obj, mask)))
        for key, path in (pictures or {}).items():
            found = [(i, n) for i, s in enumerate(spec) for n, t in s["textures"].items() if t["label"].lower() == key.lower()]
            if not found:
                known = ", ".join(sorted({t["label"] for s in spec for t in s["textures"].values()})) or "none"
                raise ValueError(f"No picture slot {key!r} in {effect}. Slots: {known}")
            slots += [(i, n, key, lambda p=path: open_picture(p)) for i, n in found]
        images = [(i, n, name, make()) for i, n, name, make in slots]  # may fail, so before any change

        passes = entry.setdefault("passes", [])
        while len(passes) < len(spec):
            passes.append({})
        for i, kind, name, value in changes:
            self.put(passes[i].setdefault(kind, {}), name, value)
        for i, n, name, image in images:
            textures = passes[i].setdefault("textures", [])
            textures += [None] * (n + 1 - len(textures))
            textures[n] = self.save_texture(image.convert("RGBA"), "masks", name)
            slot = spec[i]["textures"][n]
            if slot["combo"]:
                passes[i].setdefault("combos", {})[slot["combo"]] = 1
            for combo, value in (slot["require"] or {}).items():
                passes[i].setdefault("combos", {})[combo] = value
        return notes

    @staticmethod
    def check_setting(name, value, s):
        if s["color"]:
            return color(value), None
        values = value.replace(",", " ").split() if isinstance(value, str) else value if isinstance(value, (list, tuple)) else [value]
        try:
            values = [float(v) for v in values]
        except (TypeError, ValueError):
            raise ValueError(f"Setting {name!r} needs {s['size']} number(s).") from None
        if len(values) == 1 and s["size"] > 1:
            values *= s["size"]
        if len(values) != s["size"]:
            raise ValueError(f"Setting {name!r} needs {s['size']} number(s), got {len(values)}.")
        note = None
        if s["range"] and not all(s["range"][0] <= v <= s["range"][1] for v in values):
            note = f"{name} is outside the editor's slider range {s['range']}"
        return (values[0] if s["size"] == 1 else vec(*values)), note

    def mask_image(self, obj, mask):
        size = self.layer_size(obj)
        if mask.get("image"):
            im = open_picture(mask["image"]).convert("L").resize(size)
            return ImageChops.invert(im) if mask["invert"] else im
        if not mask.get("shapes"):
            raise ValueError("A mask needs shapes or an image.")
        return draw_mask(size, mask["shapes"], mask["feather"], mask["invert"])

    # user settings and music

    def targets(self, t):
        """Every place in the scene that one target names: [(holder, key, kind, size)]."""
        setting = t["setting"]
        if t.get("effect_index") is not None:
            if not t.get("layer"):
                raise ValueError("effect_index needs a layer.")
            entry, effect = self.effect_entry(self.layer(t["layer"]), t["effect_index"])
            if setting == "visible":
                return [(entry, "visible", "switch", 1)]
            spec = catalog.effect_spec(effect, self.dir)
            if not any(setting in s["settings"] for s in spec):
                known = ", ".join(["visible"] + sorted({n for s in spec for n in s["settings"]}))
                raise ValueError(f"The {effect} effect has no setting {setting!r}. Settings: {known}")
            passes, out = entry.setdefault("passes", []), []
            while len(passes) < len(spec):
                passes.append({})
            for p, s in zip(passes, spec):
                if setting in s["settings"]:
                    d = s["settings"][setting]
                    values = p.setdefault("constantshadervalues", {})
                    values.setdefault(setting, d["default"])
                    out.append((values, setting, "color" if d["color"] else "number", d["size"]))
            return out
        names, holder = (LAYER_SETTINGS, self.layer(t["layer"])) if t.get("layer") else (SCENE_SETTINGS, self.scene["general"])
        if holder.get("particle"):
            names = PARTICLE_SETTINGS
            if setting in names and setting not in ("visible", "scale"):
                holder = holder.setdefault("instanceoverride", {"id": self.new_id()})
                holder.setdefault(names[setting], "1 1 1" if setting == "color" else 1.0)
        key = names.get(setting)
        if key is None:
            raise ValueError(f"No setting {setting!r} for {'a layer' if t.get('layer') else 'the whole scene'}. Settings: {', '.join(names)}")
        if key not in holder:
            if key not in STARTS or key in ("alpha", "color", "brightness") and not has_look(holder):
                raise ValueError(f"Layer {holder.get('name')!r} has no {setting}.")
            holder[key] = STARTS[key]
        return [(holder, key, KINDS.get(key, "number"), 3 if key == "scale" else 1)]

    def bind(self, key, target):
        prop = self.properties().get(key)
        if not prop or key == "schemecolor":
            known = ", ".join(k for k in self.properties() if k != "schemecolor") or "none yet"
            raise ValueError(f"No user setting with the key {key!r}. Keys: {known}")
        when, needs = target.get("when"), {"bool": "switch", "combo": "switch", "color": "color", "textinput": "text", "slider": "number"}.get(prop["type"])
        places = self.targets(target)
        if any(kind != needs for _, _, kind, _ in places):
            raise ValueError(f"This user setting cannot control {target['setting']!r}. A checkbox or choice controls on/off settings, "
                             "a color controls colors, a slider controls numbers and a text controls a layer's text.")
        user, value = key, prop["value"]
        if prop["type"] == "combo":
            choices = [o["value"] for o in prop["options"]]
            if when not in choices:
                raise ValueError(f"Give 'when': the choice that turns this on, one of {choices}.")
            user, value = {"name": key, "condition": when}, value == when
        elif when:
            raise ValueError("'when' is only for choice settings.")
        for holder, name, kind, size in places:
            start = self.spread(value, name, size if kind == "number" else 1)
            holder[name] = {**(holder[name] if isinstance(holder[name], dict) else {}), "user": user, "value": start}

    def properties(self):
        return self.info.setdefault("general", {}).setdefault("properties", {})

    def add_setting(self, title, kind, default, low, high, decimals, choices, condition):
        key = re.sub(r"[^a-z0-9]", "", title.lower()) or "newproperty"
        key = "_" + key if key[0].isdigit() else key
        base, n = key, 2
        while key in self.properties() or RESERVED_KEYS.fullmatch(key):
            key, n = f"{base}{n}", n + 1
        prop = {"order": max([99] + [p.get("order", 0) for p in self.properties().values()]) + 1, "text": title,
                "type": {"checkbox": "bool", "slider": "slider", "color": "color", "choice": "combo", "text": "textinput"}[kind]}
        if kind == "checkbox":
            if not isinstance(default, bool):
                raise ValueError("A checkbox needs a default of true or false.")
            prop["value"] = default
        elif kind == "slider":
            number = isinstance(default, (int, float)) and not isinstance(default, bool)
            if not number or low is None or high is None or not low <= default <= high or low == high:
                raise ValueError("A slider needs min, max and a default number between them.")
            prop.update(value=default, min=low, max=high, fraction=decimals > 0)
            if decimals:
                prop.update(precision=decimals + 1, step=round(0.1 ** decimals, decimals))
        elif kind == "color":
            prop["value"] = color(default if isinstance(default, str) else "")
        elif kind == "choice":
            if not choices or len(choices) < 2 or len(set(choices)) != len(choices):
                raise ValueError("A choice needs at least 2 different choices.")
            if default is not None and default not in choices:
                raise ValueError(f"The default must be one of {choices}.")
            prop.update(options=[{"label": c, "value": c} for c in choices], value=default or choices[0])
        else:
            prop["value"] = "" if default is None else str(default)
        if condition:
            prop["condition"] = condition
        self.properties()[key] = prop
        return key

    def live(self, values):
        """User setting values in the app's own form, for trying them in a preview."""
        out = {}
        for key, v in values.items():
            prop = self.properties().get(key)
            if not prop:
                raise ValueError(f"No user setting with the key {key!r}. Keys: {', '.join(self.properties())}")
            kind = prop["type"]
            number = isinstance(v, (int, float)) and not isinstance(v, bool)
            if kind == "color":
                v = color(v)
            elif kind == "slider" and not (number and prop["min"] <= v <= prop["max"]):
                raise ValueError(f"{key!r} needs a number from {prop['min']:g} to {prop['max']:g}.")
            elif kind == "bool" and not isinstance(v, bool):
                raise ValueError(f"{key!r} needs true or false.")
            elif kind == "combo" and v not in [o["value"] for o in prop["options"]]:
                raise ValueError(f"{key!r} needs one of {[o['value'] for o in prop['options']]}.")
            out[key] = v
        return out

    def bindings(self):
        """[(where, holder, setting, user key)] for everything a user setting controls."""
        out = []
        if self.kind != "scene":
            return out

        def look(where, holder):
            for k, v in (holder if isinstance(holder, dict) else {}).items():
                if isinstance(v, dict) and "user" in v:
                    user = v["user"]
                    out.append((f"{where}: {k}", holder, k, user.get("name") if isinstance(user, dict) else user))
        look("scene", self.scene["general"])
        for o in self.scene["objects"]:
            look(o.get("name"), o)
            look(o.get("name"), o.get("instanceoverride"))
            for i, e in enumerate(o.get("effects", [])):
                look(f"{o.get('name')}, effect {i}", e)
                for p in e.get("passes", []):
                    look(f"{o.get('name')}, effect {i}", p.get("constantshadervalues"))
        return out

    def user_settings(self):
        found = self.bindings()
        return {k: {**{n: v for n, v in p.items() if n != "order"}, "controls": sorted({w for w, _, _, key in found if key == k})}
                for k, p in self.properties().items() if k != "schemecolor"}

    def remove_setting(self, key):
        if key == "schemecolor" or key not in self.properties():
            raise ValueError(f"No user setting with the key {key!r}.")
        freed = []
        for where, holder, name, used in self.bindings():
            if used == key:
                unwrap(holder, name, "user")
                freed.append(where)
        del self.properties()[key]
        return freed

    def script(self, target, code):
        """Attach a script to a setting, or take it off when `code` is empty."""
        setting = target["setting"]
        if target.get("effect_index") is None:
            obj = self.layer(target["layer"])
            if setting in ("origin", "angles"):
                obj.setdefault(setting, vec(*self.middle(obj)) if setting == "origin" else "0 0 0")
                places = [(obj, setting)]
            else:
                names = {v: k for k, v in LAYER_SETTINGS.items()}  # accept both the tools' and the app's names
                places = [(h, k) for h, k, _, _ in self.targets({**target, "setting": names.get(setting, setting)})]
        else:
            places = [(h, k) for h, k, _, _ in self.targets(target)]
        for holder, key in places:
            old = holder[key] if isinstance(holder[key], dict) else {"value": holder[key]}
            holder[key] = {k: v for k, v in old.items() if k not in ("script", "scriptproperties")}
            if code.strip():
                holder[key]["script"] = code
            else:
                unwrap(holder, key, "script")

    def music(self, target, sound, quiet, loud, smoothness):
        """Attach or (sound=None) take off the script that follows the sound."""
        places = self.targets(target)
        if any(kind != "number" or size not in (1, 3) for _, _, kind, size in places):
            raise ValueError("Music can drive number settings: opacity, scale, brightness, point_size, or a number setting of an effect.")
        for holder, name, _, _ in places:
            old = holder[name] if isinstance(holder[name], dict) else {"value": holder[name]}
            if "script" in old and MUSIC_MARK not in old["script"]:
                raise ValueError(f"{target['setting']} already has another script. Remove that first with set_layer_script.")
            if sound is None:
                if "script" in old:
                    unwrap(holder, name, "script")
                continue
            speed = round(30 * (1 - smoothness) ** 2 + 1.5, 2)
            holder[name] = {**old, "script": MUSIC % (*BANDS[sound], float(quiet), float(loud), speed)}

    # reading back

    def describe_layer(self, obj):
        kind = next((k for k in ("image", "text", "particle", "sound", "light", "model", "shape", "camera") if obj.get(k)), "group")
        if "models/util/" in str(obj.get("image")):
            kind = "color" if "solidlayer" in obj["image"] else "adjustment"
        o, s = numbers(obj.get("origin"), (0, 0, 0)), numbers(obj.get("scale"), (1, 1, 1))
        digits = 1 if self.flat else 3
        out = {"id": obj.get("id"), "name": obj.get("name"), "type": kind, "x": round(o[0], digits), "y": round(self.flip(obj, o[1]), digits),
               "scale": round(s[0], 4) if s[0] == s[1] else [round(v, 4) for v in s[:2]], "visible": plain(obj.get("visible", True))}
        if len(o) > 2 and o[2]:
            out["z"] = round(o[2], digits)
        if obj.get("parent") is not None:
            out["in_group"] = next((p.get("name") for p in self.scene["objects"] if p.get("id") == obj["parent"]), obj["parent"])
        if obj.get("size"):
            out["size_on_canvas"] = [round(a * b) for a, b in zip(numbers(obj["size"], (0, 0)), s)]
        angle = numbers(obj.get("angles"), (0, 0, 0))[2]
        if angle:
            out["angle"] = round(angle * 180 / 3.14159265, 2)
        for key, name in (("alpha", "opacity"), ("color", "color"), ("text", "text"), ("font", "font"), ("pointsize", "point_size"), ("parallaxDepth", "parallax_depth"),
                          ("particle", "file"), ("model", "file"), ("sound", "files"), ("volume", "volume"), ("playbackmode", "plays"), ("light", "light"),
                          ("intensity", "intensity"), ("radius", "radius"), ("instanceoverride", "particle_settings")):
            if key in obj:
                out[name] = plain(obj[key])
        for part, name in (("script", "scripted"), ("animation", "animated")):
            found = [k for k, v in obj.items() if isinstance(v, dict) and part in v]
            if found:
                out[name] = found
        effects = []
        for i, e in enumerate(obj.get("effects", [])):
            item = {"index": i, "effect": e["file"].split("/")[-2], "settings": {}, "options": {}}
            for p in e.get("passes", []):
                item["settings"].update({k: plain(v) for k, v in p.get("constantshadervalues", {}).items()})
                item["options"].update(p.get("combos", {}))
                if any(p.get("textures") or []):
                    item["pictures"] = item.get("pictures", []) + [t for t in p["textures"] if t]
            if not plain(e.get("visible", True)):
                item["visible"] = False
            effects.append({k: v for k, v in item.items() if v != {}})
        if effects:
            out["effects"] = effects
        return out

    def describe(self):
        out = {"name": self.name, "title": self.info.get("title"), "kind": self.kind, "folder": str(self.dir)}
        if self.kind != "scene":
            return {**out, "main_file": self.info["file"], "user_settings": self.user_settings(),
                    "files": [f["path"] for f in files.listing(self)][:200]}
        g = self.scene["general"]
        if self.flat:
            out.update(width=self.size[0], height=self.size[1])
        else:
            out.update(kind="scene_3d", camera=self.scene.get("camera"), fov=plain(g.get("fov")))
        return {**out, "user_settings": self.user_settings(),
                "scene": {k: plain(g[k]) for k in ("clearcolor", "bloom", "bloomstrength", "bloomthreshold", "cameraparallax",
                                                   "cameraparallaxamount", "camerashake", "camerashakeamplitude", "camerashakespeed", "ambientcolor") if k in g},
                "layers_back_to_front": [self.describe_layer(o) for o in self.scene["objects"]]}
