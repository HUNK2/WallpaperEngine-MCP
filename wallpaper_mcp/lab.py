"""Test a copy of a wallpaper with a pretended clock, mouse, clicks and music, and measure delay and load.

The copy's own shaders, scripts and pages get other values for what the app tells them.
Nothing in the project itself changes. The app's particles, videos and keyframes keep the real time.
"""
import ctypes
import json
import re
import shutil
import subprocess
import time
from ctypes import wintypes

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageStat

import catalog
import preview
import project as projects

FIVE_DAYS = 432000  # the app's clocks start over then
CLICK_EVERY = 2.0
PRINTED = "LABLOG "
LOG = """let labLogged = 0;
function labLog(...a) {
	if (labLogged++ >= 100) return;
	console.error('LABLOG ' + a.map(x => x !== null && typeof x === 'object' ? ('x' in x && 'y' in x ? '(' + [x.x, x.y, x.z, x.w].filter(v => v !== undefined).join(', ') + ')' : JSON.stringify(x)) : String(x)).join(' '));
}"""
SHOW = """varying vec2 v_TexCoord;
uniform sampler2D g_Texture0; // {"hidden":true}
void main() {
	vec4 c = texSample2D(g_Texture0, v_TexCoord);
	gl_FragColor = vec4(VIEW, 1.0);
}
"""
VIEWS = {"r16f": "CAST3(0.5 + 0.5 * c.r)", "rg1616f": "vec3(0.5 + 0.5 * c.r, 0.5 + 0.5 * c.g, 0.5)", "rgba16161616f": "0.5 + 0.5 * c.rgb", "rgba32f": "0.5 + 0.5 * c.rgb"}
SOUND = """
float labSound(float f, float t) {
	float kick = exp(-6.0 * frac(t * 1.6667)), hat = exp(-10.0 * frac(t * 3.3333 + 0.5));
	return %s * (kick * exp(-f * 9.0) + 0.22 * (0.6 + 0.4 * sin(t * 2.1 + f * 9.0)) * (1.0 - f) + 0.35 * hat * f);
}
"""
SCRIPT_SOUND = """
function labAudio(n) {
	const out = new Float32Array(n);
	const fill = () => {
		const t = engine.runtime, kick = Math.exp(-6 * ((t * 1.6667) % 1)), hat = Math.exp(-10 * ((t * 3.3333 + 0.5) % 1));
		for (let i = 0; i < n; i++) { const f = i / n; out[i] = LOUD * (kick * Math.exp(-f * 9) + 0.22 * (0.6 + 0.4 * Math.sin(t * 2.1 + f * 9)) * (1 - f) + 0.35 * hat * f); }
		return out;
	};
	return {get left() { return fill(); }, get right() { return fill(); }, get average() { return fill(); }};
}
"""
SONG = """
const LAB_SONG = {title: 'A Made-Up Song', artist: 'Nobody in Particular', subTitle: '', albumTitle: 'Test Album', albumArtist: 'Nobody in Particular', genres: '', contentType: 'music'};
const LAB_COVER = {hasThumbnail: LOUD > 0, primaryColor: new Vec3(0.93, 0.45, 0.32), secondaryColor: new Vec3(0.21, 0.16, 0.42), tertiaryColor: new Vec3(0.98, 0.76, 0.42), textColor: new Vec3(1, 1, 1), highContrastColor: new Vec3(1, 1, 1)};
let labSecond = -1;
function labMedia() {
	const first = labSecond < 0, second = Math.floor(engine.runtime);
	if (second === labSecond) return;
	labSecond = second;
	CALLS
}
"""
CALLS = {
    "mediaStatusChanged": "if (first) mediaStatusChanged({enabled: true});",
    "mediaPlaybackChanged": "if (first) mediaPlaybackChanged({state: LOUD});",
    "mediaPropertiesChanged": "if (first && LOUD) mediaPropertiesChanged(LAB_SONG);",
    "mediaThumbnailChanged": "if (first) mediaThumbnailChanged(LAB_COVER);",
    "mediaTimelineChanged": "if (LOUD) mediaTimelineChanged({position: (second + 83) % 214, duration: 214});",
}


def made_up_cover():
    y, x = np.mgrid[0:300, 0:300] / 300
    sky = np.array([54, 40, 108]) + (np.array([250, 150, 96]) - np.array([54, 40, 108])) * np.clip(y * 1.5, 0, 1)[..., None]
    sun = np.hypot(x - 0.5, y - 0.56) < 0.2
    sky[sun] = (255, 222, 150)
    sky[y > 0.70 + 0.06 * np.sin(x * 9) + 0.03 * np.sin(x * 23)] = (38, 26, 66)
    return Image.fromarray(sky.astype(np.uint8))


def pretend_cover(x, texture):
    """Where the app would show the album cover, show a picture, or nothing when `texture` is None."""
    if isinstance(x, dict):
        used = x.get("usertextures")
        for i, u in enumerate(used if isinstance(used, list) else []):
            if isinstance(u, dict) and str(u.get("name", "")).startswith("$media"):
                used[i] = None
                if texture:
                    shown = x.setdefault("textures", [])
                    shown += [None] * (i + 1 - len(shown))
                    shown[i] = texture
        if isinstance(used, list) and not any(used):
            del x["usertextures"]
        for v in x.values():
            pretend_cover(v, texture)
    elif isinstance(x, list):
        for v in x:
            pretend_cover(v, texture)
    return x


class Pretend:
    """What the copy should believe. Places are fractions of the canvas from its top-left corner."""

    def __init__(self, project, after=0, hour=None, path=None, seconds=6, clicks=None, sound=None, hide=(), solo=(), buffer=None):
        self.hide, self.solo, self.buffer = hide or (), solo or (), buffer
        self.size, self.flat = project.window, project.kind != "scene" or project.flat
        self.after, self.hour, self.seconds, self.sound = after % FIVE_DAYS, hour, seconds, sound
        self.path, self.clicks = path or (clicks and [clicks[0]]), clicks

    # shaders

    def shader(self, text):
        bare = re.sub(r"//.*|/\*.*?\*/", "", text)
        extra, uses_time = "", re.search(r"\bg_Time\b", bare)

        def swap(name, by):
            nonlocal text
            if not re.search(rf"\buniform\s+\w+\s+{name}\b", bare):
                return False
            text = re.sub(rf"(?m)^[ \t]*uniform\s+\w+\s+{name}(\[\d+\])?\s*;[^\n]*$", "", text)
            text = re.sub(rf"\b{name}\b", lambda m: by, text)
            return True

        if self.path:
            last = swap("g_PointerPositionLast", "labMouse(labClock - 0.03)")
            if swap("g_PointerPosition", "labMouse(labClock)") or last:
                points = [(x / self.size[0], y / self.size[1]) for x, y in self.path]
                points += points[:1] if len(points) > 1 else []
                step = self.seconds / max(1, len(points) - 1)
                lines = "".join(f"\tp = mix(p, vec2({x:.5f}, {y:.5f}), saturate((t - {i * step:.4f}) / {step:.4f}));\n" for i, (x, y) in enumerate(points[1:]))
                extra += f"\nvec2 labMouse(float t) {{\n\tt = frac(t / {self.seconds:.4f}) * {self.seconds:.4f};\n\tvec2 p = vec2({points[0][0]:.5f}, {points[0][1]:.5f});\n{lines}\treturn p;\n}}\n"
        if self.sound is not None and "g_AudioSpectrum" in bare:
            text = re.sub(r"(?m)^[ \t]*uniform\s+float\s+g_AudioSpectrum\w+\s*\[\d+\]\s*;[^\n]*$", "", text)
            text = re.sub(r"\bg_AudioSpectrum(16|32|64)(?:Left|Right)\s*\[([^\[\]]+)\]", r"labSound(float(\2) / \1.0, labClock)", text)
            extra += SOUND % ("1.0" if self.sound == "beat" else "0.0")
        if self.hour is not None:
            swap("g_Daytime", f"({self.hour / 24:.6f})")
        if uses_time:
            text = re.sub(r"(?m)^([ \t]*uniform\s+float\s+)g_Time\b", r"\1labClock", text)
            text = re.sub(r"\bg_Time\b", f"(labClock + {float(self.after):.1f})", text)
            text = text.replace("labClock;", "g_Time;", 1) if "uniform" in text else text
        if extra and not uses_time:
            extra = "uniform float g_Time;\n" + extra
        if extra:  # after the last #include and the uniforms it may need, before the first function
            at = re.search(r"(?m)^\s*(?:void|float|vec[234]|int|bool|mat[234])\s+\w+\s*\([^;]*\)\s*\{", text)
            time_line = re.search(r"(?m)^[ \t]*uniform\s+float\s+g_Time\s*;[^\n]*\n?", text)
            if time_line and at and time_line.start() > at.start():  # the clock has to come first
                text = text[:time_line.start()] + text[time_line.end():]
                extra = "uniform float g_Time;\n" + extra
            text = text[:at.start()] + extra.lstrip("\n") + "\n" + text[at.start():]
        return text.replace("labClock", "g_Time")

    # scripts

    def script(self, code):
        head = [f"const LAB_AFTER = {float(self.after)};"]
        if re.search(r"\bconsole\.log\s*\(", code):  # the app keeps only console.error in its log
            code = re.sub(r"\bconsole\.log\s*\(", "labLog(", code)
            head.append(LOG)
        if self.hour is not None:
            code = re.sub(r"\bengine\.timeOfDay\b", f"({self.hour / 24:.6f})", code)
        date = "new Date()" in code
        code = re.sub(r"\bengine\.runtime\b", "(engine.runtime + LAB_AFTER)", code)
        code = re.sub(r"\bnew Date\(\)", "labDate()", code)
        if date:
            hour = "" if self.hour is None else f" d.setHours({int(self.hour)}, {int(self.hour % 1 * 60)});"
            head.append(f"function labDate() {{ const d = new Date(Date.now() + LAB_AFTER * 1000);{hour} return d; }}")
        if self.sound is not None and "registerAudioBuffers" in code:
            code = re.sub(r"\bengine\.registerAudioBuffers\(([^()]*)\)", r"labAudio(\1 || 64)", code)
            head.append(SCRIPT_SOUND.replace("LOUD", "1" if self.sound == "beat" else "0"))
        calls, media = [], re.findall(r"export\s+function\s+(media\w+Changed)\s*\(", code)  # the user's own song never shows in a test
        if media:  # only the pretended song may reach it
            code = re.sub(r"export\s+(function\s+media\w+Changed\s*\()", r"\1", code)
            head.append(SONG.replace("CALLS", "\n\t".join(CALLS[m] for m in CALLS if m in media)).replace("LOUD", "1" if self.sound == "beat" else "0"))
            calls.append("labMedia();")
        clicked = self.clicks and re.search(r"export\s+function\s+cursor(Click|Down|Up)\b", code)
        if self.path and (clicked or "input.cursor" in code):
            w, h = self.size
            code = re.sub(r"\binput\.cursorWorldPosition\b", "labWorld(labMouse())", code)
            code = re.sub(r"\binput\.cursorScreenPosition\b", "labScreen(labMouse())", code)
            code = re.sub(r"\binput\.cursorLeftDown\b", "labDown()", code)
            path = [list(p) for p in self.path]
            head.append(f"""const LAB_PATH = {json.dumps(path + path[:1] if len(path) > 1 else path)}, LAB_CLICKS = {json.dumps([list(c) for c in self.clicks or []])};
function labMouse() {{
	if (LAB_PATH.length < 2) return LAB_PATH[0];
	const u = (engine.runtime / {self.seconds} % 1) * (LAB_PATH.length - 1), i = Math.floor(u), a = LAB_PATH[i], b = LAB_PATH[i + 1];
	return [a[0] + (b[0] - a[0]) * (u - i), a[1] + (b[1] - a[1]) * (u - i)];
}}
function labWorld(p) {{ return new Vec3(p[0], {h} - p[1], 0); }}
function labScreen(p) {{ return new Vec2(p[0], p[1]); }}
function labDown() {{ return LAB_CLICKS.length > 0 && engine.runtime % {CLICK_EVERY} < 0.12; }}""")
        if clicked:
            names = re.findall(r"export\s+function\s+(cursorDown|cursorUp|cursorClick)\b", code)
            head.append(f"""let labTurn = 0;
function labClick() {{
	const turn = Math.floor(engine.runtime / {CLICK_EVERY});
	if (turn === labTurn) return;
	const at = LAB_CLICKS[(labTurn = turn) % LAB_CLICKS.length], e = {{worldPosition: labWorld(at), screenPosition: labScreen(at), localPosition: labWorld(at), button: 0}};
	{" ".join(f"{n}(e);" for n in ("cursorDown", "cursorUp", "cursorClick") if n in names)}
}}""")
            calls.append("labClick();")
        if calls:
            own = re.search(r"export\s+function\s+update\s*\(", code)
            code = re.sub(r"export\s+function\s+update\s*\(", "function labUpdate(", code)
            head.append("export function update(value) {\n\t" + "\n\t".join(calls) + "\n\t"
                        + ("const out = labUpdate(value);\n\treturn out === undefined ? value : out;" if own else "return value;") + "\n}")
        strict = re.match(r"\s*(['\"])use strict\1;?", code)
        at = strict.end() if strict else 0
        return code[:at] + "\n" + "\n".join(head) + "\n" + code[at:]

    # web pages

    def page(self, text):
        loud = {"beat": 1, "silence": 0}.get(self.sound)
        code = f"""<script>(function(){{
var off={self.after * 1000:.0f},RealDate=Date,now=performance.now.bind(performance),raf=window.requestAnimationFrame.bind(window);
performance.now=function(){{return now()+off}};
window.requestAnimationFrame=function(f){{return raf(function(t){{f(t+off)}})}};
var shift=function(){{var d=new RealDate(RealDate.now()+off);{'' if self.hour is None else f'd.setHours({int(self.hour)},{int(self.hour % 1 * 60)});'}return d.getTime()}};
window.Date=new Proxy(RealDate,{{construct:function(T,a){{return a.length?new (Function.prototype.bind.apply(T,[null].concat(a))):new T(shift())}},get:function(T,k){{return k==='now'?shift:T[k]}}}});
var path={json.dumps([list(p) for p in self.path or []])},clicks={json.dumps([list(c) for c in self.clicks or []])},turn=0;
var send=function(kind,p){{var x=p[0]/{self.size[0]}*innerWidth,y=p[1]/{self.size[1]}*innerHeight,o={{clientX:x,clientY:y,screenX:x,screenY:y,bubbles:true,view:window}};(document.elementFromPoint(x,y)||document).dispatchEvent(new MouseEvent(kind,o));}};
if(path.length)setInterval(function(){{var q=path.length>1?path.concat([path[0]]):[path[0],path[0]],u=now()/1000/{self.seconds}%1*(q.length-1),i=Math.floor(u);send('mousemove',[q[i][0]+(q[i+1][0]-q[i][0])*(u-i),q[i][1]+(q[i+1][1]-q[i][1])*(u-i)]);
if(clicks.length&&Math.floor(now()/{CLICK_EVERY * 1000})!==turn){{turn=Math.floor(now()/{CLICK_EVERY * 1000});var c=clicks[turn%clicks.length];['mousedown','mouseup','click'].forEach(function(k){{send(k,c)}})}}}},16);
{'' if loud is None else f'''window.wallpaperRegisterAudioListener=function(f){{setInterval(function(){{var t=now()/1000,k=Math.exp(-6*(t*1.6667%1)),h=Math.exp(-10*((t*3.3333+.5)%1)),a=[];for(var i=0;i<128;i++){{var g=i%64/64;a.push({loud}*(k*Math.exp(-g*9)+.22*(.6+.4*Math.sin(t*2.1+g*9))*(1-g)+.35*h*g))}}f(a)}},33)}};'''}
}})()</script>"""
        at = re.search(r"<head[^>]*>|<html[^>]*>|<!doctype[^>]*>", text, re.I)
        at = at.end() if at else 0
        return text[:at] + code + text[at:]


def scripts(x, change):
    """Run `change` over every script in a piece of scene.json."""
    if isinstance(x, dict):
        if isinstance(x.get("script"), str):
            x["script"] = change(x["script"])
        for v in x.values():
            scripts(v, change)
    elif isinstance(x, list):
        for v in x:
            scripts(v, change)


def copy(project, pretend):
    """Write the test copy. It always has the same name, so its window is used again."""
    out = projects.ROOT / f"Lab {project.name}"[:60].strip()
    out.mkdir(exist_ok=True)
    cover = "lab_cover" if pretend.sound == "beat" else None
    if cover and not (out / "materials" / f"{cover}.png").exists():
        (out / "materials").mkdir(exist_ok=True)
        made_up_cover().save(out / "materials" / f"{cover}.png")
        (out / "materials" / f"{cover}.tex-json").write_text(json.dumps({"clampuvs": True, "format": "rgba8888", "nomip": True, "nonpoweroftwo": True}), "utf-8")
    for source in project.dir.rglob("*"):
        target = out / source.relative_to(project.dir)
        if source.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif source.suffix in (".frag", ".vert", ".geom") or source.name in (project.info["file"], "project.json") and project.kind != "video":
            text = source.read_text("utf-8", "replace")
            if source.name == project.info["file"] and project.kind == "scene":
                scene = json.loads(json.dumps(project.scene))
                scene["objects"] = [o for o in scene["objects"] if not o.get("sound")]  # tests are silent
                scripts(scene, pretend.script)
                shown(scene, pretend.hide, pretend.solo)
                pretend_cover(scene, cover)
                text = json.dumps(scene)
            elif source.name == project.info["file"] and project.kind == "web":
                text = pretend.page(text)
            elif source.name != "project.json":
                text = pretend.shader(text)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, "utf-8", newline="\n")
        elif source.suffix == ".json" and source.parent.name != "files" and b"$media" in source.read_bytes():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(pretend_cover(json.loads(source.read_text("utf-8")), cover)), "utf-8")
        elif not target.exists() or target.stat().st_mtime < source.stat().st_mtime or source.name == "effect.json":
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
    if pretend.buffer:
        show_buffer(project, out, pretend.buffer)
    return projects.Project(out.name)


def shown(scene, hide, solo):
    """Hide layers in the copy: the ones in `hide`, and with `solo` all but those, the groups they are in and what they hold."""
    objects = scene["objects"]
    ids = {o.get("name"): o.get("id") for o in objects}
    off = {ids[n] for n in hide}
    if solo:
        parent = {o.get("id"): o.get("parent") for o in objects}
        held = {ids[n] for n in solo}
        while more := {o.get("id") for o in objects if o.get("parent") in held} - held:  # what the chosen groups hold
            held |= more
        above = set()
        for start in held:
            at = parent.get(start)
            while at is not None and at not in above:
                above.add(at)
                at = parent.get(at)
        off |= {o.get("id") for o in objects} - held - above
    for o in objects:
        if o.get("id") in off:
            o["visible"] = False


def buffers(project, layer, index):
    """(effect file, its data, {buffer name: (real name, format)}) for an effect of a layer."""
    obj = project.layer(layer)
    effects = obj.get("effects") or []
    if not 0 <= index < len(effects):
        raise ValueError(f"Layer {obj.get('name')!r} has {len(effects)} effects, numbered from 0.")
    path = effects[index]["file"]
    effect = path.split("/")[-2]
    source = next((r / path for r in (project.dir, catalog.ASSETS) if (r / path).is_file()), None)
    data = catalog.load_json(source) if source else {}
    found = {}
    for fbo in data.get("fbos") or []:
        real = fbo["name"]
        name = re.sub(rf"^_rt_({re.escape(effect)}_)?", "", real)
        if not name.endswith("_b") or name[:-2] not in found:
            found[name] = (real, str(fbo.get("format", "rgba8888")).lower())
    return path, data, found


def show_buffer(project, out, buffer):
    """In the copy, the effect's last pass shows one of its buffers instead of the layer."""
    path, data, found = buffers(project, buffer["layer"], buffer["effect_index"])
    real, form = found[buffer["buffer"]]
    latest = real
    for p in data.get("passes", []):
        if p.get("target") in (real, real + "_b"):
            latest = p["target"]
    last = max(i for i, p in enumerate(data["passes"]) if "material" in p and not p.get("target"))
    data["passes"][last] = {"material": "materials/lab_show.json", "bind": [{"name": latest, "index": 0}]}
    for name, text in ((path, json.dumps(data)), ("materials/lab_show.json", json.dumps({"passes": [{"shader": "lab_show", "blending": "normal", "depthtest": "disabled", "depthwrite": "disabled", "cullmode": "nocull"}]})),
                       ("shaders/lab_show.frag", SHOW.replace("VIEW", VIEWS.get(form, "c.rgb"))), ("shaders/lab_show.vert", projects.VERTEX)):
        (out / name).parent.mkdir(parents=True, exist_ok=True)
        (out / name).write_text(text, "utf-8", newline="\n")


def shows_media(project):
    """Whether the scene shows what the user is playing: song names or the album cover."""
    if project.kind != "scene":
        return False
    text = json.dumps(project.scene)
    return bool(re.search(r"export\s+function\s+media\w+Changed", text)) or "$media" in text or any(
        b"$media" in p.read_bytes() for p in project.dir.rglob("*.json") if p.stat().st_size < 2_000_000)


def thumbnail(project, settings):
    """A picture for the library from a silent copy with nothing playing, so that the user's own music is never in it."""
    try:
        return moments(project, [0], 1, settings, None, 4, sound="silence")[0][0][1]
    finally:
        remove(project)


def remove(project):
    name = f"Lab {project.name}"[:60].strip()
    if (projects.ROOT / name / "project.json").is_file():
        lab = projects.Project(name)
        preview.close(name)
        preview.forget(lab)
        shutil.rmtree(lab.dir, ignore_errors=True)


def moments(project, after, pictures, settings, area, wait, **pretend):
    """Pictures of the wallpaper at each point in its life, with labels; a few more from the start, to know what is usual; and the app's errors."""
    out, errors, values, usual, printed = [], [], project.live(settings or {}), [], {}
    w, h = project.window
    for seconds in after:
        lab = copy(project, Pretend(project, after=seconds, **pretend))
        shown = preview.show(lab, wait, 0.1, full=bool(area))[1]
        if values:
            preview.apply_settings(lab.name, values)
            time.sleep(1)
        shots = [shown] if pictures == 1 and not values else preview.frames(lab.name, pictures, pretend.get("seconds", 6) / max(1, pictures))[0]
        for i, im in enumerate(shots):
            if area:
                ratio = im.width / w
                im = im.crop([round(v * ratio) for v in area])
            out.append((f"after {spoken(seconds)}" + (f", {i * pretend.get('seconds', 6) / pictures:.1f} s later" if i else ""), im))
        errors += [e for e in preview.errors(lab.name) if e not in errors]
        lines = preview.printed(lab.name)
        if lines:
            printed[f"after {spoken(seconds)}"] = lines
        if len(after) > 1 and not usual:
            usual = [out[0][1], *preview.frames(lab.name, 3, 0.9)[0][1:]]
    return out, usual, errors, printed


def spoken(seconds):
    for size, word in ((86400, "days"), (3600, "hours"), (60, "minutes")):
        if seconds >= size:
            return f"{round(seconds / size, 1):g} {word}" if seconds != size else f"1 {word[:-1]}"
    return f"{seconds:g} seconds"


def detail(im, n=8, block=12):
    """The share of each square of the picture that has structure in every direction. Flat areas have none, and stripes have it in one only."""
    grey = np.asarray(im.convert("L").resize((1152, 648)), np.float32)
    dy, dx = np.gradient(grey)

    def mean(a):
        return a.reshape(648 // block, block, 1152 // block, block).mean((1, 3))
    xx, yy, xy = mean(dx * dx), mean(dy * dy), mean(dx * dy)
    middle, spread = (xx + yy) / 2, np.sqrt(((xx - yy) / 2) ** 2 + xy ** 2)
    rough = ((middle - spread > 1) & (middle - spread > 0.25 * (middle + spread))).astype(np.float32)
    rows, cols = rough.shape
    return np.array([[rough[rows * r // n:rows * (r + 1) // n, cols * c // n:cols * (c + 1) // n].mean() for c in range(n)] for r in range(n)])


def worries(shots, usual):
    """Areas that lost most of their detail, or pictures that went flat, compared with the `usual` pictures from the start."""
    out, first = [], np.min([detail(im) for im in usual], axis=0)
    n = len(first)
    for label, im in shots[1:]:
        if preview.blank(im):
            out.append(f"{label}: the whole picture is one flat color")
            continue
        rows, cols = np.nonzero((first > 0.3) & (detail(im) < first * 0.5))
        if len(rows):
            out.append(f"{label}: an area lost its fine detail or turned into plain stripes, {100 * cols.min() // n}-{100 * (cols.max() + 1) // n}% from the left and {100 * rows.min() // n}-{100 * (rows.max() + 1) // n}% from the top")
    return out


def sheet(shots):
    columns = 1 if len(shots) == 1 else 2 if len(shots) <= 4 else 3
    w = 1600 // columns
    h = round(w * shots[0][1].height / shots[0][1].width)
    rows = -(-len(shots) // columns)
    out = Image.new("RGB", (columns * w, rows * (h + 20)), (24, 25, 28))
    draw = ImageDraw.Draw(out)
    for i, (label, im) in enumerate(shots):
        x, y = i % columns * w, i // columns * (h + 20)
        out.paste(im.resize((w, h), Image.LANCZOS), (x, y + 20))
        draw.text((x + 6, y + 4), label, fill=(255, 255, 255))
    return out


# measuring, with the real mouse standing still and the window moving under it

def reaction(project, spot, trials=9):
    """Milliseconds from the end of a quick mouse movement until the picture reacts at `spot`, at first and almost fully. None when nothing reacts.

    Every trial is done twice, with and without the movement, so that what moves by itself cancels out.
    """
    preview.show(project, 3, 0.1)
    hwnd = preview.find(project.name)
    size, box = wintypes.RECT(), wintypes.RECT()
    preview.user.GetClientRect(hwnd, ctypes.byref(size))
    preview.user.GetWindowRect(hwnd, ctypes.byref(box))
    to = round(spot[0] / project.window[0] * size.right), round(spot[1] / project.window[1] * size.bottom)
    away = to[0] + (-1 if to[0] > size.right / 2 else 1) * size.right // 4, to[1]
    reach, swipe, times = size.right // 22, 0.1, np.arange(0, 0.8, 0.02)

    def put(x, y):
        point, b = wintypes.POINT(), wintypes.RECT()
        preview.user.GetCursorPos(ctypes.byref(point))
        preview.user.ScreenToClient(hwnd, ctypes.byref(point))
        preview.user.GetWindowRect(hwnd, ctypes.byref(b))
        preview.user.SetWindowPos(hwnd, None, round(b.left + point.x - x), round(b.top + point.y - y), 0, 0, 0x1 | 0x4 | 0x10)

    def here():
        im = preview.capture(hwnd).crop((max(0, to[0] - reach), max(0, to[1] - reach), to[0] + reach, to[1] + reach))
        return np.asarray(im, np.float32).mean(2)

    def curve(moves, wait):
        end = time.monotonic() + wait
        while time.monotonic() < end:
            put(*away)
            time.sleep(0.01)
        before, rows, start = here(), [], time.monotonic()
        while (t := time.monotonic() - start) < times[-1] + swipe:
            u = min(1, t / swipe) if moves else 0
            put(away[0] + (to[0] - away[0]) * u, to[1])
            im = here()
            rows.append((time.monotonic() - start - swipe, np.percentile(np.abs(im - before), 90)))
        return np.interp(times, *np.array(rows).T)

    try:
        curves = [[curve(moves, 1.2 + i * 0.013) for i in range(trials)] for moves in (True, False)]
    finally:
        preview.user.SetWindowPos(hwnd, None, box.left, box.top, 0, 0, 0x1 | 0x4 | 0x10)
    with_mouse, without = (np.median(c, axis=0) for c in curves)
    more, noise = with_mouse - without, np.std(curves[1], axis=0).mean()
    if more.max() < max(1.5, noise):
        return None
    more = np.convolve(np.pad(more, 1, "edge"), [0.25, 0.5, 0.25], "valid")  # the app draws a new picture only every 20 to 40 ms
    return {"first_seen": round(1000 * float(times[np.argmax(more >= more.max() * 0.3)])), "nearly_full": round(1000 * float(times[np.argmax(more >= more.max() * 0.9)]))}


def load(seconds=4):
    """(percent of the graphics card used by Wallpaper Engine, watts of the whole card or None)"""
    code = ("$p=(Get-Process wallpaper64,wallpaper32 -ErrorAction SilentlyContinue).Id; $s=Get-Counter '\\GPU Engine(*engtype_3D)\\Utilization Percentage' -SampleInterval 1 -MaxSamples "
            f"{seconds} -ErrorAction SilentlyContinue; ($s | ForEach-Object {{ ($_.CounterSamples | Where-Object {{ $i=$_.InstanceName; $p | Where-Object {{ $i -like \"pid_$($_)_*\" }} }} | Measure-Object CookedValue -Sum).Sum }} | Measure-Object -Average).Average")
    quiet = dict(capture_output=True, text=True, stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    said = subprocess.run(["powershell", "-NoProfile", "-Command", code], timeout=60, **quiet).stdout.strip().replace(",", ".")
    try:
        watts = float(subprocess.run(["nvidia-smi", "--query-gpu=power.draw", "--format=csv,noheader,nounits"], timeout=10, **quiet).stdout.splitlines()[0])
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        watts = None
    return round(float(said), 1) if re.fullmatch(r"[\d.]+(E-?\d+)?", said) else None, watts


def layer_costs(project, names):
    """Load of the graphics card with every layer, and with each of `names` hidden in turn, in a silent copy at full size."""
    def measure(hide=()):
        lab = copy(project, Pretend(project, hide=hide))
        preview.show(lab, 4, 0.1, full=True)
        return load()
    try:
        first = measure()
        rows = [(name, measure((name,))) for name in names]
        again = measure()
    finally:
        remove(project)
    out = {"size": "{} x {}".format(*project.window)}
    if first[0] is None:
        return {**out, "note": "Windows did not report the graphics card's load."}
    base = (first[0] + again[0]) / 2
    out["graphics_card_percent_with_all"] = round(base, 1)
    out["noise"] = round(abs(first[0] - again[0]), 1)
    out["without_each"] = [{"layer": name, "graphics_card_percent": said[0], "saves": round(base - said[0], 1),
                            **({"watts_saved": round((first[1] + again[1]) / 2 - said[1], 1)} if None not in (first[1], again[1], said[1]) else {})} for name, said in rows]
    out["note"] = "A layer saves more than the noise only if hiding it really lowers the load. The window is shown at the canvas's full size"
    return out


def cost(project):
    """Load with and without the wallpaper's window at full size."""
    preview.close(project.name)
    time.sleep(2)
    before = load()
    preview.show(project, 4, 0.1, full=True)
    after = load()
    preview.close(project.name)
    out = {"size": "{} x {}".format(*project.window)}
    for key, a, b in (("graphics_card_percent", before[0], after[0]), ("graphics_card_watts", before[1], after[1])):
        if a is not None and b is not None:
            out[key] = {"without": a, "with": b, "more": round(b - a, 1)}
    out["note"] = "'without' includes the wallpaper on the desktop, which the app may pause while the test window is open"
    return out
