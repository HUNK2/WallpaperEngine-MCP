"""Direct access to the files of one project, for anything the other tools do not cover.

Nothing outside the project's own folder can be read or changed here, and the
two files the app depends on (scene and project.json) are checked before saving.
"""
import hashlib
import json
import os
import pathlib
import re
import shutil

import catalog

TEXT = {".json", ".tex-json", ".frag", ".vert", ".geom", ".h", ".glsl", ".js", ".mjs", ".css", ".html", ".htm", ".svg", ".txt", ".md", ".csv", ".xml",
        ".obj", ".mtl", ".gltf", ".vtt", ".webmanifest", ".map"}
PICTURES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tga", ".avif", ".ico"}
VIDEO, SOUND, FONTS = {".mp4", ".webm"}, {".mp3", ".ogg", ".wav", ".flac"}, {".ttf", ".otf", ".woff", ".woff2"}
MEDIA = PICTURES | VIDEO | SOUND | FONTS | {".mdl", ".glb", ".bin", ".tex", ".wasm", ".hdr", ".ktx2"}
MAX_FILES, MAX_BYTES = 2000, 1_000_000_000  # the Workshop's own limit is 1024 MB
BAD_PART = re.compile(r'[<>:"|?*\x00-\x1f]|[ .]$|^(con|prn|aux|nul|com\d|lpt\d)(\.|$)', re.I)
GENRES = ("Abstract", "Animal", "Anime", "Cartoon", "CGI", "Cyberpunk", "Fantasy", "Game", "Girls", "Guys", "Landscape", "Medieval", "Memes", "MMD",
          "Music", "Nature", "Pixel art", "Relaxing", "Retro", "Sci-Fi", "Sports", "Technology", "Television", "Vehicle", "Unspecified")
RATINGS = {"contentrating": ("Everyone", "Questionable", "Mature"), "ratingsex": ("none", "mild", "full", "adult"), "ratingviolence": ("none", "included")}


def locate(project, path):
    """(file, its clean name). Refuses everything that is not a plain path inside the project."""
    parts = str(path).replace("\\", "/").strip().split("/")
    target = project.dir.joinpath(*parts) if all(p and p not in (".", "..") and not BAD_PART.search(p) for p in parts) else None
    if target is None or not target.resolve().is_relative_to(project.dir.resolve()):
        raise ValueError(f"{path!r} is not a file name inside the project. Use a relative path such as 'shaders/glow.frag'.")
    return target, "/".join(parts)


def listing(project):
    out = []
    for path in sorted(project.dir.rglob("*")):
        if path.is_file():
            out.append({"path": path.relative_to(project.dir).as_posix(), "bytes": path.stat().st_size})
    return out


def read(project, path, start, length):
    target, name = locate(project, path)
    if not target.is_file():
        raise ValueError(f"No file {name!r} in this project. Use read_file without a path to see the names.")
    return part(target, name, start, length)


def part(target, name, start, length):
    if target.suffix.lower() not in TEXT:
        raise ValueError(f"{name!r} is not a text file.")
    text = target.read_text("utf-8-sig", "replace")
    out = {"path": name, "text": text[start:start + length]}
    if start + length < len(text):
        out.update(next_start=start + length, total_length=len(text))
    return out


def parse(text, name):
    try:
        return json.loads(text)
    except ValueError as e:
        raise ValueError(f"{name} would not be valid JSON: {e}") from None


def write(project, path, text):
    target, name = locate(project, path)
    if target.suffix.lower() not in TEXT:
        raise ValueError(f"write_file makes text files ({', '.join(sorted(TEXT))}). For pictures, sounds, videos and models use import_file.")
    replaced = target.exists()
    if target.suffix.lower() in (".json", ".tex-json"):
        store(project, name, parse(text, name), text)
    else:
        if target.suffix.lower() in (".frag", ".vert", ".geom"):
            check_shader(text)
        put(target, text)
    return name, replaced


def prints(folder):
    """A fingerprint of every file in a folder, without the converted textures the app makes itself."""
    return {p.relative_to(folder).as_posix(): hashlib.sha1(p.read_bytes()).hexdigest() for p in sorted(folder.rglob("*"))
            if p.is_file() and not (p.suffix == ".tex" and p.with_suffix(".tex-json").exists())}


def put(target, text):
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, "utf-8", newline="\n")


def store(project, name, data, text=None):
    """Save JSON. The two main files go through checks and the project's own save."""
    if name.lower() == "project.json":
        check_info(project, data)
        project.info = data
        project.save()
    elif project.kind == "scene" and name.lower() == project.info["file"].lower():
        check_scene(project, data)
        project.scene = data
        project.save()
    else:
        put(locate(project, name)[0], text or json.dumps(data, indent="\t"))


def edit(project, path, changes):
    """Change single values inside a JSON file, each found by its keys."""
    target, name = locate(project, path)
    if not target.is_file() or target.suffix.lower() not in (".json", ".tex-json"):
        raise ValueError(f"No JSON file {name!r} in this project. Use read_file without a path to see the names.")
    data = catalog.load_json(target)
    for c in changes:
        if not c["path"]:
            raise ValueError("Each change needs a path with at least one key.")
        holder = data
        for key in c["path"][:-1]:
            holder = step(holder, key, not c["remove"])
        change(holder, c["path"][-1], c["value"], c["remove"])
    store(project, name, data)
    return data


def index(items, key):
    """Items of a list by number, by name or by id."""
    if isinstance(key, int) or str(key).isdigit() and not any(isinstance(i, dict) and i.get("name") == key for i in items):
        if not -len(items) <= int(key) < len(items):
            raise ValueError(f"There is no item {key}; the list has {len(items)}, numbered from 0.")
        return int(key)
    found = [i for i, item in enumerate(items) if isinstance(item, dict) and item.get("name") == key]
    if len(found) != 1:
        names = ", ".join(repr(i.get("name")) for i in items if isinstance(i, dict) and i.get("name"))
        raise ValueError(f"{'No' if not found else 'More than one'} item named {key!r}. Names: {names or 'none'}. A number also works.")
    return found[0]


def step(holder, key, make):
    if isinstance(holder, list):
        return holder[index(holder, key)]
    if not isinstance(holder, dict):
        raise ValueError(f"Cannot look up {key!r}: the value before it is {json.dumps(holder)[:60]}, not an object or a list.")
    if str(key) not in holder:
        if not make:
            raise ValueError(f"There is no {key!r}. Keys: {', '.join(holder)}")
        holder[str(key)] = {}
    return holder[str(key)]


def change(holder, key, value, remove):
    if isinstance(holder, list):
        if key == "-" and not remove:
            holder.append(value)
        elif remove:
            del holder[index(holder, key)]
        else:
            holder[index(holder, key)] = value
    elif not isinstance(holder, dict):
        raise ValueError(f"Cannot set {key!r} inside {json.dumps(holder)[:60]}, which is not an object or a list.")
    elif remove:
        if holder.pop(str(key), None) is None:
            raise ValueError(f"There is no {key!r} to remove. Keys: {', '.join(holder)}")
    else:
        holder[str(key)] = value


GLSL_ONLY = {  # GLSL words the app's compiler refuses, each tried in the app
    "fract": "write frac instead",
    "texture2D": "read a picture with texSample2D(sampler, uv)",
    "texture": "read a picture with texSample2D(sampler, uv)",
    "dFdx": "write ddx instead (fwidth also works)",
    "dFdy": "write ddy instead (fwidth also works)",
}
FUNCTION = re.compile(r"(?m)^[ \t]*(?:(?:inline|static|const|highp|mediump|lowp)\s+)*(\w+)\s+(\w+)\s*\(([^;{}()]*)\)\s*\{")


def code_only(text):
    """The shader without comments, with the lines where they were."""
    text = re.sub(r"/\*.*?\*/", lambda m: "\n" * m[0].count("\n"), text, flags=re.S)
    return re.sub(r"//[^\n]*", "", text)


def closing(text, start):
    """Index just past the bracket that closes the one at `start`."""
    depth = 0
    for i in range(start, len(text)):
        depth += {"(": 1, "{": 1, ")": -1, "}": -1}.get(text[i], 0)
        if depth == 0:
            return i + 1
    return len(text)


def shader_mistakes(text):
    """[(line, what is wrong and what to write)] for mistakes the app's shader compiler refuses."""
    bare = code_only(text)
    own = set(re.findall(r"#define\s+(\w+)", bare)) | {m[1] for m in FUNCTION.finditer(bare)}
    out = []
    for n, line in enumerate(bare.splitlines(), 1):
        if len(re.findall(r"\buniform\s", line)) > 1:
            out.append((n, "more than one uniform on one line; the app reads only the first, so give each its own line"))
        found = re.search(r"\bvec([234])\(\s*-?[\d.]+\s*\)", line)
        if found:
            out.append((n, f"a vector made from one number; write CAST{found[1]}(...) instead of {found[0]!r}"))
        for word, fix in GLSL_ONLY.items():
            if word not in own and re.search(rf"(?<![\w.]){word}\s*\(", line):
                out.append((n, f"{word}() does not exist in the app: {fix}"))
    for m in re.finditer(r"(?<![\w.])atan\s*\(", bare):
        inside, depth, commas = bare[m.end():closing(bare, m.end() - 1) - 1], 0, 0
        for ch in inside:
            depth += {"(": 1, "[": 1, ")": -1, "]": -1}.get(ch, 0)
            commas += ch == "," and depth == 0
        if commas:
            out.append((bare.count("\n", 0, m.start()) + 1, "atan() with two values does not exist in the app: write atan2(y, x)"))
    varyings = set(re.findall(r"\bvarying\s+(?:\w+\s+)?\w+\s+(\w+)", bare))
    for m in FUNCTION.finditer(bare):
        if m[2] == "main" or m[2] in ("if", "for", "while", "switch", "return") or m[1] in ("else", "return"):
            continue
        body = bare[m.end() - 1:closing(bare, m.end() - 1)]
        used = sorted(v for v in varyings if re.search(rf"\b{v}\b", body) and not re.search(rf"\b{v}\b", m[3]))
        if used:
            out.append((bare.count("\n", 0, m.start()) + 1, f"function {m[2]} reads {', '.join(used)}, but only main can see varyings; pass the value in as an argument"))
    return sorted(set(out))


def check_shader(text):
    found = shader_mistakes(text)
    if found:
        raise ValueError("The app's compiler would refuse this shader:\n" + "\n".join(f"- line {n}: {what}" for n, what in found[:10]))


def check_scene(project, data):
    objects = data.get("objects") if isinstance(data, dict) else None
    if not isinstance(objects, list) or not isinstance(data.get("general"), dict) or not all(isinstance(o, dict) for o in objects):
        raise ValueError("A scene needs 'general' (an object) and 'objects' (a list of layers).")
    ids = [o["id"] for o in objects if "id" in o]
    if len(set(map(str, ids))) != len(ids) or not all(isinstance(i, int) for i in ids):
        raise ValueError("Every layer needs its own whole number as 'id'. Leave 'id' out for a new layer to get one.")
    parents = {}
    for o in objects:
        if o.get("parent") is not None:
            if o["parent"] not in ids:
                raise ValueError(f"Layer {o.get('name')!r} has the parent {o['parent']!r}, but no layer has that id.")
            parents[o.get("id")] = o["parent"]
    for start in parents:
        at, seen = start, set()
        while at in parents:
            if at in seen:
                raise ValueError("Some layers are each other's parent.")
            seen.add(at)
            at = parents[at]
    for o in objects:
        if "id" not in o:
            project.scene = data
            o["id"] = project.new_id()


def check_info(project, data):
    """project.json decides what is published, so values that can get an account banned are refused."""
    old = project.info
    if not isinstance(data, dict):
        raise ValueError("project.json must be an object.")
    for key in ("type", "workshopid", "workshopurl", "version", "visibility"):
        if data.get(key) != old.get(key):
            raise ValueError(f"{key!r} in project.json belongs to the app and cannot be changed here.")
    if not isinstance(data.get("file"), str) or not locate(project, data["file"])[0].is_file():
        raise ValueError("'file' in project.json must name the wallpaper's main file.")
    if "tags" in data and not (isinstance(data["tags"], list) and len(data["tags"]) == 1 and data["tags"][0] in GENRES):
        raise ValueError(f"'tags' must hold exactly one genre: {', '.join(GENRES)}. The Workshop bans accounts for anything else.")
    for key, allowed in RATINGS.items():
        if key in data and data[key] not in allowed:
            raise ValueError(f"{key!r} must be one of {', '.join(allowed)}.")
    if data.get("ratingsex") in ("mild", "full", "adult"):
        if data.get("contentrating") not in (("Questionable", "Mature") if data["ratingsex"] == "mild" else ("Mature",)):
            raise ValueError("'contentrating' is too low for this 'ratingsex'.")
    if len(str(data.get("title", "")).encode("utf-8")) > 128:
        raise ValueError("A title can be at most 128 bytes.")
    properties = (data.get("general") or {}).get("properties", {})
    if not isinstance(properties, dict) or not all(isinstance(p, dict) and "type" in p for p in properties.values()):
        raise ValueError("'general.properties' must be an object of settings, each with a 'type'.")


def default_folder(project, suffix):
    if project.kind != "scene":
        return ""
    return ("materials/" if suffix in PICTURES | VIDEO | {".tex"} else "sounds/" if suffix in SOUND else "fonts/" if suffix in FONTS
            else "models/" if suffix in (".mdl", ".obj", ".mtl", ".glb", ".gltf", ".bin") else "shaders/" if suffix in (".frag", ".vert", ".geom", ".h") else "")


def import_files(project, source, path):
    """Copy a file, or everything in a folder, into the project. Programs and hidden files are left out."""
    source = pathlib.Path(source).expanduser()
    if not source.is_absolute() or not source.exists():
        raise ValueError(f"Give the full path of an existing file or folder, not {str(source)!r}.")
    if project.dir.resolve().is_relative_to(source.resolve()) or source.resolve().is_relative_to(project.dir.resolve()):
        raise ValueError("That is the project's own folder or a folder around it.")
    if source.is_file():
        found = [(source, path or default_folder(project, source.suffix.lower()) + source.name)]
    else:
        found = []
        for folder, folders, names in os.walk(source):
            folders[:] = [f for f in folders if not f.startswith(".") and f != "node_modules"]
            for n in names:
                if not n.startswith(".") and n.lower() not in ("thumbs.db", "project.json"):
                    file = pathlib.Path(folder) / n
                    found.append((file, "/".join(filter(None, [(path or "").strip("/"), file.relative_to(source).as_posix()]))))
            if len(found) > MAX_FILES:
                raise ValueError(f"{source} holds more than {MAX_FILES} files. Import only the wallpaper's own files.")
    skipped = [f.name for f, _ in found if f.suffix.lower() not in TEXT | MEDIA or f.is_symlink()]
    found = [(f, n) for f, n in found if f.name not in skipped]
    if not found:
        raise ValueError(f"Nothing to import: {', '.join(skipped) or 'the folder is empty'}. Programs and unknown file types are not copied.")
    if sum(f.stat().st_size for f, _ in found) > MAX_BYTES:
        raise ValueError("That is more than 1 GB, the most a wallpaper may hold.")
    targets = [(f, *locate(project, n)) for f, n in found]
    main = project.info["file"].lower()
    if any(n.lower() == "project.json" or n.lower() == main and project.kind == "scene" for _, _, n in targets):
        raise ValueError("The scene and project.json cannot be imported over. Change them with edit_json or write_file.")
    for file, target, name in targets:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(file, target)
        target.with_suffix(".tex").unlink(missing_ok=True) if target.suffix.lower() in PICTURES | VIDEO else None  # the app's converted copy of the old one
        if project.kind == "scene" and name.startswith("materials/") and target.suffix.lower() in PICTURES and not target.with_suffix(".tex-json").exists():
            put(target.with_suffix(".tex-json"), json.dumps({"clampuvs": True, "format": "rgba8888", "nomip": True, "nonpoweroftwo": True}))
    return [n for _, _, n in targets], skipped


def delete(project, path):
    target, name = locate(project, path)
    if not target.is_file():
        raise ValueError(f"No file {name!r} in this project.")
    if name.lower() in ("project.json", project.info["file"].lower()):
        raise ValueError(f"The wallpaper cannot work without {name}.")
    target.unlink()
    return name


def missing(project):
    """Files the wallpaper uses that are neither in the project nor in the app, as short sentences."""
    if project.kind != "scene":
        return [] if (project.dir / project.info["file"]).is_file() else [f"The main file {project.info['file']} does not exist"]
    seen, out = set(), []
    roots = (project.dir, catalog.ASSETS)

    def need(path, why, load=True):
        """The parsed file, or None when it is missing, broken or was already looked at."""
        if not isinstance(path, str) or not path or path in seen:
            return None
        seen.add(path)
        file = next((r / path for r in roots if (r / path).is_file()), None)
        if file is None:
            out.append(f"{why} uses {path}, which does not exist")
        elif load and file.suffix == ".json":
            try:
                return catalog.load_json(file)
            except ValueError as e:
                out.append(f"{path} is not valid JSON: {e}")
        return None

    def material(path, why):
        for p in (need(path, why) or {}).get("passes", []):
            for t in p.get("textures") or []:
                if isinstance(t, str) and t and not t.startswith("_") and t not in seen:
                    seen.add(t)
                    if not any((r / "materials" / f"{t}{x}").is_file() for r in roots for x in (".tex", *PICTURES, ".mp4")):
                        out.append(f"{path} uses the picture materials/{t}, which does not exist")
            if p.get("shader"):
                need(f"shaders/{p['shader']}.frag", path)

    def particle(path, why):
        d = need(path, why) or {}
        material(d.get("material"), path)
        for c in d.get("children") or []:
            particle(c.get("name"), path)

    for o in project.scene["objects"]:
        why = f"Layer {o.get('name')!r}"
        d = need(value(o.get("image")), why)
        material((d or {}).get("material"), why)
        particle(value(o.get("particle")), why)
        need(value(o.get("model")), why)
        for s in o.get("sound") or []:
            need(s, why)
        if "text" in o and not str(value(o.get("font"))).startswith("systemfont"):
            need(value(o.get("font")), why)
        for e in o.get("effects") or []:
            d = need(e.get("file"), why) or {}
            if e["file"].split("/")[-2] not in catalog.effect_names():
                for p in d.get("passes", []):
                    material(p.get("material"), e["file"])
    for file in (project.dir / "models").glob("**/*.mdl"):
        for name in set(re.findall(rb"materials/[\w./ -]+?\.json(?=\0)", file.read_bytes()[:4096])):
            material(name.decode(), f"models/{file.name}")
    return out[:30]


def value(v):
    return v.get("value") if isinstance(v, dict) else v
