"""Every change a tool makes to a wallpaper, so it can be looked at and undone.

Before a tool that writes runs, the text files of the project are remembered (scene.json,
project.json, shaders, scripts, materials, pages). Afterwards, the ones that changed are kept
as they were, in wallpapers/_history/<wallpaper>/<step>/. Pictures, sounds and other media are
not kept; a step only says that one was added, changed or removed.
"""
import difflib
import json
import pathlib
import shutil
import time

import project as projects

TEXT = {".json", ".frag", ".vert", ".geom", ".h", ".js", ".mjs", ".html", ".htm", ".css", ".txt", ".obj", ".mtl", ".svg", ".tex-json"}
SKIP = {"preview.jpg"}
BIGGEST = 5_000_000
KEEP = 40  # steps per wallpaper


def folder(name):
    return projects.ROOT / "_history" / name


def is_text(path):
    return path.suffix.lower() in TEXT or path.name.endswith(".tex-json")


def look(name):
    """The project's files now: path to (size, time changed), and the text of the text files."""
    root = projects.ROOT / name
    prints, texts, total = {}, {}, 0
    if not (root / "project.json").is_file():
        return None
    for path in root.rglob("*"):
        if not path.is_file() or path.name in SKIP or path.name.endswith(".part"):
            continue
        rel = path.relative_to(root).as_posix()
        stat = path.stat()
        prints[rel] = (stat.st_size, stat.st_mtime_ns)
        if is_text(path) and stat.st_size <= BIGGEST and total < 4 * BIGGEST:
            texts[rel] = path.read_bytes()
            total += stat.st_size
    return prints, texts


def steps(name):
    root = folder(name)
    return sorted((int(p.name) for p in root.iterdir() if p.is_dir() and p.name.isdigit()), key=int) if root.is_dir() else []


def record(name, before, tool, args, failed=None):
    """Keep what changed since `before` as a new step. Nothing is kept when nothing changed."""
    now = look(name)
    if before is None or now is None:
        return None
    (old, old_text), (new, _) = before, now
    changes = {}
    for rel in sorted(set(old) | set(new)):
        if rel not in new:
            changes[rel] = "removed"
        elif rel not in old:
            changes[rel] = "added"
        elif old[rel] != new[rel] and (rel not in old_text or old_text[rel] != (projects.ROOT / name / rel).read_bytes()):
            changes[rel] = "changed"
    if not changes:
        return None
    done = steps(name)
    number = (done[-1] + 1) if done else 1
    out = folder(name) / f"{number:04d}"
    for rel, what in changes.items():
        if what != "added" and rel in old_text:
            target = out / "before" / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(old_text[rel])
    out.mkdir(parents=True, exist_ok=True)
    said = {}
    for k, v in args.items():
        v = plain(v)
        if k != "wallpaper" and v not in (None, [], {}, False):
            text = json.dumps(v, default=str, ensure_ascii=False)
            said[k] = v if len(text) < 200 else text[:150] + "..."
    info = {"tool": tool, "time": time.strftime("%Y-%m-%d %H:%M:%S"), "arguments": said, "files": changes,
            "media_not_kept": sorted(r for r, w in changes.items() if w != "added" and r not in old_text)}
    if failed:
        info["failed"] = failed
    (out / "step.json").write_text(json.dumps(info, indent="\t", default=str), "utf-8")
    for old_step in done[:-KEEP + 1] if len(done) >= KEEP else []:
        shutil.rmtree(folder(name) / f"{old_step:04d}", ignore_errors=True)
    return number


def plain(v):
    if hasattr(v, "model_dump"):
        return v.model_dump(exclude_defaults=True)
    if isinstance(v, (list, tuple)):
        return [plain(x) for x in v]
    if isinstance(v, dict):
        return {k: plain(x) for k, x in v.items()}
    return v


def info(name, number):
    path = folder(name) / f"{number:04d}" / "step.json"
    if not path.is_file():
        known = steps(name)
        raise ValueError(f"There is no step {number}. Steps kept: {known[0]} to {known[-1]}." if known else "Nothing has been changed with the tools yet.")
    return json.loads(path.read_text("utf-8"))


def listing(name):
    out = []
    for n in steps(name)[-30:]:
        i = info(name, n)
        out.append({"step": n, "time": i["time"], "tool": i["tool"], **({"arguments": i["arguments"]} if i["arguments"] else {}),
                    "files": i["files"], **({"failed": i["failed"]} if i.get("failed") else {})})
    return out


def show(name, number, most=150):
    """What one step changed: layers and values of scene.json, and the lines of other text files."""
    i = info(name, number)
    later = [n for n in steps(name) if n > number]
    out = {"step": number, "tool": i["tool"], "arguments": i["arguments"], "files": i["files"], "changes": {}}
    for rel, what in i["files"].items():
        old_path = folder(name) / f"{number:04d}" / "before" / rel
        if not old_path.is_file() and what != "added":
            continue
        old = old_path.read_text("utf-8", "replace") if old_path.is_file() else ""
        new = after_step(name, number, later, rel)
        if new is None:
            continue
        if rel == "scene.json" or rel.endswith("/scene.json"):
            out["changes"][rel] = scene_changes(old, new)
        else:
            lines = list(difflib.unified_diff(old.splitlines(), new.splitlines(), "before", "after", lineterm="", n=1))[2:]
            out["changes"][rel] = lines[:most] + ([f"... {len(lines) - most} more lines"] if len(lines) > most else [])
    return out


def after_step(name, number, later, rel):
    """The text of a file right after a step: what the next step that changed it kept, or the file now."""
    for n in later:
        kept = folder(name) / f"{n:04d}" / "before" / rel
        if kept.is_file():
            return kept.read_text("utf-8", "replace")
        if rel in info(name, n)["files"] and info(name, n)["files"][rel] == "added":
            return None
    path = projects.ROOT / name / rel
    return path.read_text("utf-8", "replace") if path.is_file() else ""


def scene_changes(old, new):
    """Layers added, removed and changed, with the values that changed."""
    try:
        a, b = json.loads(old or "{}"), json.loads(new or "{}")
    except ValueError:
        return ["(not valid JSON)"]
    out = []
    first = {o.get("id"): o for o in a.get("objects", [])}
    second = {o.get("id"): o for o in b.get("objects", [])}
    for key in first.keys() - second.keys():
        out.append(f"layer removed: {first[key].get('name')!r}")
    for key in second.keys() - first.keys():
        out.append(f"layer added: {second[key].get('name')!r}")
    for key in first.keys() & second.keys():
        for path, x, y in differences(first[key], second[key]):
            out.append(f"layer {second[key].get('name')!r}: {path}: {short(x)} -> {short(y)}")
    order = [o.get("id") for o in a.get("objects", []) if o.get("id") in second]
    if order != [o.get("id") for o in b.get("objects", []) if o.get("id") in first]:
        out.append("the order of the layers changed")
    for path, x, y in differences({k: v for k, v in a.items() if k != "objects"}, {k: v for k, v in b.items() if k != "objects"}):
        out.append(f"scene: {path}: {short(x)} -> {short(y)}")
    return out[:150]


def differences(x, y, path=""):
    if isinstance(x, dict) and isinstance(y, dict):
        for k in sorted(set(x) | set(y), key=str):
            yield from differences(x.get(k), y.get(k), f"{path}.{k}" if path else str(k))
    elif isinstance(x, list) and isinstance(y, list) and len(x) == len(y):
        for i, (u, v) in enumerate(zip(x, y)):
            yield from differences(u, v, f"{path}[{i}]")
    elif x != y:
        yield path, x, y


def short(v):
    text = json.dumps(v, ensure_ascii=False) if v is not None else "nothing"
    return text if len(text) <= 90 else text[:87] + "..."


def restore(name, number):
    """Put the text files back as they were before step `number`. Returns what was put back and what could not be."""
    info(name, number)
    root = projects.ROOT / name
    back, media, left = {}, set(), set()
    for n in reversed([n for n in steps(name) if n >= number]):
        i = info(name, n)
        for rel, what in i["files"].items():
            kept = folder(name) / f"{n:04d}" / "before" / rel
            if kept.is_file():
                back[rel] = kept.read_bytes()
                left.discard(rel)
            elif what == "added":  # it did not exist yet
                back.pop(rel, None)
                left.add(rel)
            else:
                media.add(rel)
    for rel, data in back.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return {"restored": sorted(back), **({"media_not_restored": sorted(media - set(back))} if media - set(back) else {}),
            **({"added_since_and_kept": sorted(left)} if left else {})}
