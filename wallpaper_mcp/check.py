"""Look over a whole wallpaper without opening it: what breaks, what is wasted, and what makes it heavy."""
import json
import re
import shutil
import subprocess

from PIL import Image

import catalog
import files

BYTES = {"rgba8888": 4, "rgba16161616f": 8, "rgba16f": 8, "rg1616f": 4, "r16f": 2, "rgba32f": 16, "r8": 1, "rg88": 2}
QUIET = ("text", "group")  # setting types that only show words in the app's panel
NODE_CHECK = r"""
const vm = require('vm'), items = JSON.parse(require('fs').readFileSync(0, 'utf8'));
process.stdout.write(JSON.stringify(items.map((code, i) => {
  try { new vm.Script(code, {filename: 's' + i}); return null; }
  catch (e) { const m = /s\d+:(\d+)/.exec(e.stack || ''); return [m ? +m[1] : 0, String(e.message)]; }
})));
"""


def run(project):
    found = {"problems": [], "warnings": []}
    texts = {p.relative_to(project.dir).as_posix(): p.read_text("utf-8", "replace")
             for p in project.dir.rglob("*") if p.is_file() and p.suffix.lower() in files.TEXT and p.stat().st_size < 5_000_000}
    for gone in files.missing(project):
        found["problems"].append(f"{gone}. Fix: import it with import_file, or point the layer at a file that exists")
    for rel, text in texts.items():
        if rel.endswith((".frag", ".vert")):
            for n, what in files.shader_mistakes(text):
                found["problems"].append(f"{rel} line {n}: {what}")
    if project.kind == "scene":
        scene_checks(project, found)
    elif project.kind == "web":
        codes = [(rel, text) for rel, text in texts.items() if rel.endswith((".js", ".mjs"))]
        syntax(codes, found)
    settings_checks(project, texts, found)
    unused = unused_files(project, texts)
    out = {**found, "cost": cost(project, unused) if project.kind == "scene" else {"files": len(texts)}}
    if unused:
        out["unused_files"] = unused[:40]
        out["unused_note"] = "Nothing in the wallpaper names these, so they only make the download bigger. remove with file= deletes one"
    if not (project.dir / "preview.jpg").is_file() and not (project.dir / "preview.gif").is_file():
        found["warnings"].append("No library thumbnail yet. Fix: preview_wallpaper makes one")
    return out


# scenes

def scripts(scene):
    """[(where, code)] for every script in the scene."""
    out = []

    def walk(x, where):
        if isinstance(x, dict):
            if isinstance(x.get("script"), str):
                out.append((where, x["script"]))
            for k, v in x.items():
                if k != "script":
                    walk(v, f"{where} {k}" if k not in ("value",) else where)
        elif isinstance(x, list):
            for i, v in enumerate(x):
                walk(v, f"{where} {i}")
    for o in scene.get("objects", []):
        for k, v in o.items():
            walk(v, f"layer {o.get('name')!r} {k}")
    walk(scene.get("general", {}), "scene")
    return out


def syntax(codes, found):
    """Syntax errors in scripts, with Node.js when it is installed."""
    node = shutil.which("node")
    if not codes or not node:
        if codes:
            found["warnings"].append("Scripts were not checked for typing mistakes, as Node.js is not installed. preview_wallpaper shows the app's errors")
        return
    plain = [re.sub(r"(?m)^[ \t]*import\b[^;\n]*;?", "", code).replace("export default ", "").replace("export ", "") for _, code in codes]
    try:
        said = subprocess.run([node, "-e", NODE_CHECK], input=json.dumps(plain), capture_output=True, text=True, encoding="utf-8", timeout=60,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        results = json.loads(said)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return
    for (where, code), result in zip(codes, results):
        if result:
            line = code.splitlines()[result[0] - 1].strip()[:100] if 0 < result[0] <= len(code.splitlines()) else ""
            found["problems"].append(f"Script of {where}, line {result[0]}: {result[1]}" + (f" (in: {line})" if line else "") + ". The script does not run at all until this is fixed")


def scene_checks(project, found):
    scene = project.scene
    names = {str(o.get("name")) for o in scene["objects"]}
    found_scripts = scripts(scene)
    syntax(found_scripts, found)
    made = set()
    for _, code in found_scripts:
        made |= set(re.findall(r"\bname\s*:\s*['\"]([^'\"]+)['\"]", code))
    keys = set(project.properties())
    for where, code in found_scripts:
        for name in sorted(set(re.findall(r"\bgetLayer\(\s*['\"]([^'\"]+)['\"]\s*\)", code)) - names - made):
            near = [n for n in names if n.lower() == name.lower()]
            found["problems"].append(f"Script of {where} asks for the layer {name!r}, which does not exist, so getLayer gives null and the script stops there. "
                                     + (f"Fix: names are case sensitive; the layer is called {near[0]!r}" if near else "Fix: use a name from get_wallpaper"))
        for key in sorted(set(re.findall(r"\buserProperties\.(\w+)|\buserProperties\[\s*['\"](\w+)['\"]", code))):
            key = key[0] or key[1]
            if key not in keys:
                found["problems"].append(f"Script of {where} reads the user setting {key!r}, which does not exist, so it gets undefined. Fix: add it with add_user_setting, or use one of: {', '.join(sorted(keys - {'schemecolor'})) or 'none yet'}")
    if not project.flat:
        return
    w, h = project.size
    for o in scene["objects"]:
        if o.get("parent") is not None or not o.get("size") or "origin" not in o:
            continue
        d = project.describe_layer(o)
        sw, sh = (abs(v) for v in d.get("size_on_canvas", (0, 0)))
        reach = (sw ** 2 + sh ** 2) ** 0.5 / 2
        if d["x"] + reach < -0.1 * w or d["x"] - reach > 1.1 * w or d["y"] + reach < -0.1 * h or d["y"] - reach > 1.1 * h:
            found["warnings"].append(f"Layer {o.get('name')!r} is outside the canvas (centre at {d['x']:g}, {d['y']:g}), so it cannot be seen but is still drawn. Fix: move it with update_layer, or remove it")
        if sw == 0 or sh == 0:
            found["warnings"].append(f"Layer {o.get('name')!r} has no size on the canvas (scale 0). Fix: update_layer scale")
        alpha = o.get("alpha", 1)
        if alpha == 0 and files.value(o.get("visible", True)) is True and not any(isinstance(o.get(k), dict) for k in ("alpha", "visible")):
            found["warnings"].append(f"Layer {o.get('name')!r} has opacity 0 but is drawn in every frame. Fix: update_layer visible=false, unless something makes it appear")
        if o.get("sound") and isinstance(o.get("volume", 1), (int, float)) and o.get("volume", 1) > 0.6:
            found["warnings"].append(f"Sound layer {o.get('name')!r} plays at volume {o['volume']}, which is loud for something that plays all day. Fix: update_layer volume=0.3")


def settings_checks(project, texts, found):
    scene_text = texts.get(project.info.get("file", ""), "") if project.kind == "scene" else ""
    script_text = "\n".join(code for _, code in scripts(project.scene)) if project.kind == "scene" else ""
    code = "\n".join(t for rel, t in texts.items() if rel.endswith((".js", ".mjs", ".html", ".htm")))
    for key, prop in project.properties().items():
        if not isinstance(prop, dict) or prop.get("type") in QUIET or key == "schemecolor":
            continue
        k = re.escape(key)
        if project.kind == "scene":
            used = re.search(rf"\"user\"\s*:\s*(\{{[^{{}}]*\"name\"\s*:\s*)?\"{k}\"", scene_text) or re.search(rf"userProperties\.{k}\b|['\"]{k}['\"]", script_text)
        else:
            used = re.search(rf"['\"]{k}['\"]|\.{k}\b", code)
        if not used:
            found["warnings"].append(f"User setting {key!r} ({prop.get('text') or key}) controls nothing. Fix: give it something to control with add_user_setting, or remove it with remove user_setting=")


# what is not used, and what costs

def unused_files(project, texts):
    skip = {"project.json", project.info.get("file", "").lower(), "preview.jpg", "preview.gif", "preview.png"}
    every = "\n".join(texts.values())
    out = []
    for path in sorted(project.dir.rglob("*")):
        rel = path.relative_to(project.dir).as_posix()
        if not path.is_file() or rel.lower() in skip or path.suffix.lower() == ".tex" and path.with_suffix(".tex-json").exists():
            continue
        if rel.endswith(".tex-json"):
            continue
        bare = rel.rsplit(".", 1)[0]
        inner = bare.split("/", 1)[1] if "/" in bare else bare
        others = every.replace(texts.get(rel, "\0"), "") if rel in texts else every
        if rel in others or bare in others or inner in others or re.search(rf"(?<![\w-]){re.escape(path.stem)}(?![\w-])", others):
            continue
        out.append(rel)
    return out


def load(project, path):
    for root in (project.dir, catalog.ASSETS):
        if isinstance(path, str) and (root / path).is_file():
            try:
                return catalog.load_json(root / path)
            except ValueError:
                return {}
    return {}


def cost(project, unused):
    pictures_mb, big, videos = 0.0, [], 0
    canvas = project.size[0] * project.size[1] if project.flat else 1920 * 1080
    for path in (project.dir / "materials").rglob("*") if (project.dir / "materials").is_dir() else []:
        rel = path.relative_to(project.dir).as_posix()
        if rel in unused:
            continue
        if path.suffix.lower() in (".mp4", ".webm"):
            videos += 1
        elif path.suffix.lower() in files.PICTURES:
            try:
                with Image.open(path) as im:
                    w, h = im.size
            except OSError:
                continue
            sidecar = load(project, rel.rsplit(".", 1)[0] + ".tex-json")
            mb = w * h * 4 * (1 if sidecar.get("nomip", False) else 1.33) / 1e6
            pictures_mb += mb
            if max(w, h) > 4096 or w * h > 4 * canvas:
                big.append(f"{rel} is {w} x {h} and takes {mb:.0f} MB of graphics memory, far more than the canvas shows. Fix: shrink the picture and import it again")
    passes, buffers_mb, particles, heavy = 0, 0.0, 0, []
    for o in project.scene["objects"]:
        lw, lh = numbers(o.get("size"))
        for e in o.get("effects") or []:
            if not files.value(e.get("visible", True)):
                continue
            d = load(project, e.get("file"))
            n = len(d.get("passes") or [None])
            passes += n
            for fbo in d.get("fbos") or []:
                scale = float(fbo.get("scale", 1) or 1)
                buffers_mb += (lw / scale) * (lh / scale) * BYTES.get(str(fbo.get("format", "")).lower(), 4) / 1e6
            if n >= 8:
                heavy.append(f"Layer {o.get('name')!r}: the effect {e['file'].split('/')[-2]!r} draws {n} passes in every frame")
        if o.get("particle"):
            count = particle_count(project, files.value(o.get("particle")), set())
            over = o.get("instanceoverride") or {}
            particles += round(count * float(files.value(over.get("count", 1)) or 1))
    out = {"layers": len(project.scene["objects"]), "picture_memory_mb": round(pictures_mb), "effect_passes_per_frame": passes,
           "buffer_memory_mb": round(buffers_mb), "particles_at_most": particles, "videos": videos}
    warnings = big[:5] + heavy[:5]
    if particles > 30000:
        warnings.append(f"Up to {particles} particles at once, which is heavy. Fix: lower 'count' in update_layer's particle settings")
    if videos > 2:
        warnings.append(f"{videos} videos play at once, and each is decoded in every frame. Fix: fewer videos, or a picture with a moving effect")
    if warnings:
        out["heavy"] = warnings
    return out


def particle_count(project, path, seen):
    if not isinstance(path, str) or path in seen:
        return 0
    seen.add(path)
    d = load(project, path)
    try:
        own = float(files.value(d.get("maxcount", 0)) or 0)
    except (TypeError, ValueError):
        own = 0
    return own + sum(particle_count(project, c.get("name"), seen) for c in d.get("children") or [] if isinstance(c, dict))


def numbers(v, default=(0, 0)):
    v = files.value(v)
    try:
        return [float(x) for x in str(v).split()][:2] if v else list(default)
    except ValueError:
        return list(default)
