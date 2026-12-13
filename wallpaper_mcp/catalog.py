"""What the installed app offers: effects, presets, fonts, script API. Only reads."""
import json
import os
import pathlib
import re
from functools import lru_cache

DEFAULT_APP = r"C:\Program Files (x86)\Steam\steamapps\common\wallpaper_engine"
APP = pathlib.Path(os.environ.get("WALLPAPER_ENGINE_DIR", DEFAULT_APP))
ASSETS = APP / "assets"

UNIFORM = re.compile(r"^\s*uniform\s+(\w+)\s+(\w+)[^\n]*?//\s*(\{.*\})", re.M)
COMBO = re.compile(r"^\s*//\s*\[COMBO\]\s*(\{.*\})", re.M)


def load_json(path):
    """Read the app's JSON, which sometimes has a trailing comma."""
    text = pathlib.Path(path).read_text("utf-8-sig")
    try:
        return json.loads(text)
    except ValueError:
        return json.loads(re.sub(r",(\s*[}\]])", r"\1", text))


@lru_cache
def strings():
    path = APP / "locale" / "ui_en-us.json"
    return load_json(path) if path.exists() else {}


def label(key):
    """English text for one of the app's `ui_...` keys; other text is unchanged."""
    if key in strings():
        return strings()[key]
    return re.sub(r"^ui_editor_(properties|effect|preset)_", "", str(key)).replace("_", " ")


def effect_names():
    return sorted(p.parent.name for p in (ASSETS / "effects").glob("*/effect.json") if not p.parent.name.startswith("_"))


def custom_effect_names(project):
    """Effects written for one wallpaper; copies of the app's own effects are left out."""
    shipped = effect_names()
    return sorted(p.parent.name for p in (project / "effects").glob("*/effect.json") if p.parent.name not in shipped)


def effect_dir(name, project=None):
    if name in effect_names():
        return ASSETS / "effects" / name
    if project and name in custom_effect_names(project):
        return project / "effects" / name
    raise ValueError(f"No effect named {name!r}. Use browse_catalog to see the names.")


def list_effects(project=None):
    out = []
    for name in effect_names() + (custom_effect_names(project) if project else []):
        e = load_json(effect_dir(name, project) / "effect.json")
        item = {"effect": name, "title": label(e.get("name", name)), "group": e.get("group"), "does": label(e.get("description", ""))}
        if e.get("performance"):
            item["performance"] = e["performance"]
        out.append(item)
    return out


def _annotations(pattern, text, group):
    for m in pattern.finditer(text):
        try:
            yield m, json.loads(m[group])
        except ValueError:
            continue  # a comment that is not a setting


def effect_spec(name, project=None):
    """The settings, options and picture slots of each pass, read from shader comments."""
    return _shipped_spec(name) if name in effect_names() else _read_spec(effect_dir(name, project), project)


@lru_cache
def _shipped_spec(name):
    folder = effect_dir(name)
    return _read_spec(folder, folder)


def _read_spec(folder, files):
    """`files` is the folder that the paths of materials and shaders start from."""
    effect = load_json(folder / "effect.json")
    passes = []
    for p in effect["passes"]:
        if "material" not in p:
            continue  # a copy or swap of buffers; scenes do not count these
        spec = {"settings": {}, "options": {}, "textures": {}}
        passes.append(spec)
        path = next((f for f in (files / p["material"], ASSETS / p["material"]) if f.exists()), None)
        if path is None:
            continue
        material = load_json(path)["passes"][0]
        for ext in (".vert", ".frag"):
            shader = "shaders/" + material["shader"] + ext
            path = next((f for f in (files / shader, ASSETS / shader) if f.exists()), None)
            if path is None:
                continue
            text = path.read_text("utf-8", "replace")
            for m, a in _annotations(UNIFORM, text, 3):
                if a.get("hidden"):
                    continue
                if m[1].startswith("sampler"):
                    slot = re.fullmatch(r"g_Texture(\d+)", m[2])
                    if not slot or slot[1] == "0":
                        continue
                    spec["textures"][int(slot[1])] = {
                        "label": label(a.get("label") or a.get("material") or m[2]), "mode": a.get("mode"),
                        "combo": a.get("combo"), "require": a.get("require", {})}
                elif "material" in a:
                    size = {"float": 1, "int": 1, "vec2": 2, "vec3": 3, "vec4": 4}.get(m[1])
                    if size is None:
                        continue
                    default = material.get("constantshadervalues", {}).get(a["material"], a.get("default"))
                    spec["settings"][a["material"]] = {
                        "label": label(a.get("label") or a["material"]), "default": default, "size": size,
                        "color": a.get("type") == "color", "range": a.get("range") or a.get("range:")}
            for _, a in _annotations(COMBO, text, 1):
                if "combo" not in a:
                    continue
                choices = a.get("options")
                if isinstance(choices, dict):
                    choices = {label(k): v for k, v in choices.items()}
                elif a.get("type") == "imageblending":
                    choices = "blend mode number"
                else:
                    choices = {"off": 0, "on": 1}
                spec["options"][a["combo"]] = {
                    "label": label(a.get("material", a["combo"])), "choices": choices,
                    "default": material.get("combos", {}).get(a["combo"], a.get("default", 0)), "only_when": a.get("require")}
    return passes


def describe_effect(name, project=None):
    """One merged description for an agent; a setting in two passes is shown once."""
    settings, options, textures = {}, {}, {}
    for spec in effect_spec(name, project):
        for key, s in spec["settings"].items():
            item = {"label": s["label"], "default": s["default"]}
            if s["range"]:
                item["range"] = s["range"]
            if s["color"]:
                item["type"] = "color"
            elif s["size"] > 1:
                item["type"] = f"{s['size']} numbers"
            settings.setdefault(key, item)
        for key, o in spec["options"].items():
            options.setdefault(key, {k: v for k, v in o.items() if v is not None})
        for t in spec["textures"].values():
            textures.setdefault(t["label"], t["mode"] or "picture")
    e = load_json(effect_dir(name, project) / "effect.json")
    out = {"effect": name, "title": label(e.get("name", name)), "does": label(e.get("description", "")),
           "accepts_mask": mask_slot(name, project) is not None, "settings": settings, "options": options, "pictures": textures}
    if name not in effect_names():
        for key, ext in (("fragment_shader", "frag"), ("vertex_shader", "vert")):
            path = project / "shaders" / "effects" / f"{name}.{ext}"
            if path.exists():
                out[key] = path.read_text("utf-8")
        more = [d for d in e.get("dependencies", []) if "_pass" in d and d.endswith((".frag", ".vert"))]
        if more:
            out["shader_files"] = more  # an effect of several passes; read_file shows them
    return out


def mask_slot(name, project=None):
    """(pass number, texture slot) of the mask that limits where the effect shows."""
    passes = effect_spec(name, project)
    found = [(i, n) for i, spec in enumerate(passes) for n, t in sorted(spec["textures"].items()) if t["mode"] == "opacitymask"]
    named = [(i, n) for i, n in found if "opacity" in passes[i]["textures"][n]["label"].lower()]
    return (named or found or [None])[0]


def list_presets():
    out = []
    for path in sorted((ASSETS / "presets").glob("*/preset.json")):
        p = load_json(path)
        if "name" not in p:
            continue  # switched off by the app's authors
        variants = p.get("variants", [p])
        names = {o["value"]: label(o["label"]) for o in (p.get("options") or {}).get("droplistOptions", [])}
        out.append({"preset": path.parent.name, "title": label(p["name"]), "does": label(p.get("description", "")),
                    "variants": {i: names.get(i) or variants[i]["objects"][0].get("name", "") for i in range(len(variants))}})
    return out


def preset_variant(name, variant):
    if name not in [p["preset"] for p in list_presets()]:
        raise ValueError(f"No preset named {name!r}. Use browse_catalog to see the names.")
    folder = ASSETS / "presets" / name
    p = load_json(folder / "preset.json")
    variants = p.get("variants", [p])
    if not 0 <= variant < len(variants):
        raise ValueError(f"Preset {name!r} has variants 0 to {len(variants) - 1}.")
    return folder, variants[variant]


def fonts():
    return sorted(p.name for p in (ASSETS / "fonts").iterdir() if p.suffix.lower() in (".ttf", ".otf"))


def search_script_api(query, limit):
    """Declarations in the app's own script reference that mention every word."""
    path = APP / "ui" / "dist" / "monaco" / "autocomplete" / "lib.sceneScript.d.ts"
    words = query.lower().split()
    hits, comment, scope = [], [], ""
    for line in path.read_text("utf-8-sig").splitlines():
        s = line.strip()
        if s.startswith(("/**", "*", "//")):
            if s.startswith("/**"):
                comment = []
            text = s.strip("/* ")
            if text:
                comment.append(text)
            continue
        m = re.match(r"(?:export |declare )*(?:class|interface|namespace|module|enum) +['\"]?([\w.]+)", s)
        if m:
            scope = m[1]
        if s and s not in "{}" and all(w in f"{scope} {s} {' '.join(comment)}".lower() for w in words):
            hits.append({"in": scope, "declaration": s, "notes": " ".join(comment)[:400]})
        if s:
            comment = []
    hits.sort(key=lambda h: -sum(w in f"{h['in']} {h['declaration']}".lower() for w in words))  # names before notes
    return {"matches": len(hits), "shown": hits[:limit]}


# examples and particle parts

EXAMPLES = ("assets", "projects/defaultprojects", "projects/templates")
EXAMPLE_TYPES = (".json", ".frag", ".vert", ".geom", ".h", ".js", ".html", ".css")


@lru_cache
def example_texts():
    """{path inside the app's folder: text} of everything readable that ships with the app."""
    out = {}
    for root in EXAMPLES:
        for path in sorted((APP / root).rglob("*")):
            if path.suffix.lower() in EXAMPLE_TYPES and path.is_file() and path.stat().st_size < 500_000:
                out[path.relative_to(APP).as_posix()] = path.read_text("utf-8-sig", "replace")
    return out


def search_examples(query, limit):
    words = query.lower().split()
    hits = []
    for path, text in example_texts().items():
        low = text.lower()
        if not all(w in path.lower() or w in low for w in words):
            continue
        at = next((i for i in (low.find(w) for w in words) if i >= 0), 0)
        named = sum(w in path.lower() for w in words)
        hits.append((-named, len(text), {"path": path, "length": len(text), "text": " ".join(text[max(0, at - 60):at + 160].split())}))
    hits.sort(key=lambda h: h[:2])  # named after the words first, then the shortest, which is the easiest to learn from
    return {"matches": len(hits), "shown": [h for _, _, h in hits[:limit]]}


def read_example(path, start, length):
    path = path.replace("\\", "/").strip("/")
    if path not in example_texts():
        raise ValueError(f"No example {path!r}. Use search_reference to find paths.")
    text = example_texts()[path]
    out = {"path": path, "text": text[start:start + length]}
    if start + length < len(text):
        out.update(next_start=start + length, total_length=len(text))
    return out


PARTS = ("emitter", "initializer", "operator", "renderer")


@lru_cache
def particle_parts():
    """{kind: {name: {field: example value}}}, learned from every particle system that ships with the app."""
    out = {kind: {} for kind in (*PARTS, "controlpoint")}
    for path, text in example_texts().items():
        if '"emitter"' not in text or not path.endswith(".json"):
            continue
        try:
            system = load_json(APP / path)
        except ValueError:
            continue
        if not isinstance(system, dict):
            continue
        for kind in out:
            for item in system.get(kind) or []:
                if isinstance(item, dict) and (item.get("name") or kind == "controlpoint"):
                    fields = out[kind].setdefault(item.get("name") or "controlpoint", {})
                    for k, v in item.items():
                        if k not in ("name", "id") and fields.get(k) is None:
                            fields[k] = v
    return out


def particle_pictures():
    return sorted(p.relative_to(ASSETS / "materials").with_suffix("").as_posix() for p in (ASSETS / "materials" / "particle").rglob("*.tex"))
