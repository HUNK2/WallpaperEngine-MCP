"""A display for the song that is playing: cover, title, artist, progress and bars that follow the sound.

One layer with its own effect draws everything except the words, which are normal text layers.
Lengths are fractions of the stage's height, measured from its middle.
"""
import json

import files
from project import color

RECORD = "stage/music.json"
EFFECT = "music_stage"
COVERS = ("$mediaThumbnail", "$mediaPreviousThumbnail")

# width of the stage, usual height as a share of the canvas, usual place from the top, and
# the words: name, what it shows with a song, what without, x, y, letter height, widest, side, opacity
LOOKS = {
    "ring": (1.0, 0.46, 0.5, (("Music title", "title", "date", 0, 0.335, 0.056, 0.94, "center", 1), ("Music artist", "artist", "", 0, 0.412, 0.040, 0.94, "center", 0.78),
                              ("Music clock", "", "time", 0, -0.10, 0.105, 0.5, "center", 0.95))),
    "card": (3.5, 0.17, 0.84, (("Music title", "title", "time", -0.58, -0.235, 0.150, 2.0, "left", 1), ("Music artist", "artist", "date", -0.58, -0.055, 0.105, 2.0, "left", 0.75))),
    "wave": (5.0, 0.26, 0.76, (("Music title", "title", "time", 0, 0.27, 0.105, 4.4, "center", 1), ("Music artist", "artist", "date", 0, 0.41, 0.070, 4.4, "center", 0.72))),
}

# keeps the loudness of every pitch, rising fast and falling slowly; upper half left, lower half right
SOUND = """varying vec2 v_TexCoord;
uniform sampler2D g_Texture0; // {"hidden":true}
uniform float g_Frametime;
uniform float g_AudioSpectrum64Left[64];
uniform float g_AudioSpectrum64Right[64];

void main() {
	float f = v_TexCoord.x;
	float at = pow(f, 1.3) * 48.0;  // low notes get more room; the highest are hardly ever heard
	int i = int(at);
	float k = at - floor(at);
	float left = g_AudioSpectrum64Left[i] * (1.0 - k) + g_AudioSpectrum64Left[i + 1] * k;
	float right = g_AudioSpectrum64Right[i] * (1.0 - k) + g_AudioSpectrum64Right[i + 1] * k;
	float loud = 1.0 - exp(-max(mix(left, right, step(0.5, v_TexCoord.y)), 0.0) * mix(1.2, 3.4, f));
	vec2 old = texSample2D(g_Texture0, v_TexCoord).xy;
	float dt = min(g_Frametime, 0.1);
	float now = mix(old.x, loud, 1.0 - exp(-dt * (loud > old.x ? 24.0 : 4.0)));
	gl_FragColor = vec4(now, mix(old.y, loud, 1.0 - exp(-dt * 1.6)), 0.0, 1.0);
}
"""

VERTEX = """uniform mat4 g_ModelViewProjectionMatrix;
uniform mat4 g_EffectModelViewProjectionMatrix;
attribute vec3 a_Position;
attribute vec2 a_TexCoord;
varying vec2 v_TexCoord;
varying vec3 v_Screen;
varying vec2 v_Unit;

void main() {
	gl_Position = mul(vec4(a_Position, 1.0), g_ModelViewProjectionMatrix);
	v_TexCoord = a_TexCoord;
	v_Screen = mul(vec4(a_Position, 1.0), g_EffectModelViewProjectionMatrix).xyw;
	vec3 next = mul(vec4(a_Position + vec3(HEIGHT, HEIGHT, 0.0), 1.0), g_EffectModelViewProjectionMatrix).xyw;
	v_Unit = abs(next.xy / next.z - v_Screen.xy / v_Screen.z) * 0.5;  // the stage's height on the screen
#ifdef HLSL
	v_Screen.y = -v_Screen.y;
#endif
}
"""

COMMON = """varying vec2 v_TexCoord;
varying vec3 v_Screen;
varying vec2 v_Unit;
uniform sampler2D g_Texture1; // {"hidden":true}
uniform sampler2D g_Texture2; // {"hidden":true}
uniform sampler2D g_Texture3; // {"hidden":true}
uniform sampler2D g_Texture4; // {"hidden":true,"default":"_rt_FullFrameBuffer"}
uniform float g_Time;
uniform float u_show; // {"material":"show","label":"Shown","default":1,"range":[0,1]}
uniform float u_song; // {"material":"song","label":"A song plays","default":0,"range":[0,1]}
uniform float u_cover; // {"material":"cover","label":"There is a cover","default":0,"range":[0,1]}
uniform float u_change; // {"material":"change","label":"From the last cover to this one","default":1,"range":[0,1]}
uniform float u_progress; // {"material":"progress","label":"Progress, below 0 when unknown","default":-1,"range":[-1,1]}
uniform float u_bars; // {"material":"bars","label":"Movement","default":1,"range":[0,2]}
uniform vec3 u_color; // {"material":"color","label":"Color","type":"color","default":"1 1 1"}
uniform vec3 u_color2; // {"material":"color2","label":"Second color","type":"color","default":"1 1 1"}

#define ASPECT %(aspect).6f
#define HIGH %(height).1f
#define PX %(pixel).7f

float loud(float f, float side) { return texSample2DLod(g_Texture1, vec2(clamp(f, 0.01, 0.99), side), 0.0).x * u_bars; }
float bass() { return texSample2DLod(g_Texture1, vec2(0.06, 0.25), 0.0).y * u_bars; }

float box(vec2 p, vec2 size, float r) {
	vec2 q = abs(p) - size + r;
	return length(max(q, vec2(0.0, 0.0))) + min(max(q.x, q.y), 0.0) - r;
}

float line0(vec2 p, vec2 a, vec2 b) {
	vec2 way = b - a;
	return length(p - a - way * saturate(dot(p - a, way) / max(dot(way, way), 0.0000001)));
}

float inside(float d) { return smoothstep(PX, -PX, d); }

vec4 over(vec4 c, vec3 rgb, float a) {  // c is multiplied by its own opacity
	a = saturate(a);
	return vec4(rgb * a + c.rgb * (1.0 - a), a + c.a * (1.0 - a));
}

vec3 cover(vec2 uv) {
	uv = saturate(uv);
	return mix(texSample2D(g_Texture3, uv).rgb, texSample2D(g_Texture2, uv).rgb, smoothstep(0.0, 1.0, u_change));
}

float calm(float t) { return 0.5 + 0.5 * sin(t * 9.0 - g_Time * 0.45) * sin(t * 4.0 + g_Time * 0.31); }
"""

RING = """
#define MIDDLE vec2(0.0, -0.10)

void main() {
	vec2 at = vec2((v_TexCoord.x - 0.5) * ASPECT, v_TexCoord.y - 0.5);
	vec2 p = at - MIDDLE;
	float r = length(p);
	float beat = bass();
	vec4 c = vec4(0.0, 0.0, 0.0, 0.0);

	// a soft shade, so that everything stays readable on a bright wallpaper
	vec2 words = (at - vec2(0.0, 0.375)) * vec2(2.6, 9.5);
	c = over(c, vec3(0.0, 0.0, 0.0), 0.34 * exp(-r * r * 13.0) + 0.26 * exp(-dot(words, words)));
	c = over(c, u_color, 0.30 * exp(-max(r - 0.22, 0.0) * 16.0) * (0.25 + 0.9 * beat));

	// bars all around: low notes at the bottom, high ones at the top
	float t = abs(atan2(p.x, p.y)) / 3.14159265;
	float cell = floor(t * 52.0);
	float f = (cell + 0.5) / 52.0;
	float side = p.x < 0.0 ? 0.25 : 0.75;
	float tall = 0.17 * pow(loud(f, side), 1.35) + mix(0.010, 0.0, u_song) * calm(f * 1.5);
	float from = 0.236;
	float off = (t * 52.0 - cell - 0.5) / 52.0 * 3.14159265 * max(r, 0.1);
	float d = length(vec2(off, r - clamp(r, from, from + tall))) - 0.0034;
	c = over(c, mix(u_color, u_color2, smoothstep(0.1, 0.9, f)), inside(d) * mix(0.55, 0.95, saturate(tall * 12.0)));

	// the cover, or a quiet dark disc for the clock
	float size = 0.196 * (1.0 + 0.022 * beat);
	float disc = inside(r - size);
	c = over(c, u_color * 0.10, disc * 0.42);
	c = over(c, cover(p / size * 0.5 + 0.5), disc * u_cover);

	// progress, clockwise from the top
	float around = frac(atan2(p.x, -p.y) / 6.2831853 + 1.0);
	float known = step(0.0, u_progress) * u_song;
	float thin = inside(abs(r - 0.216) - 0.0016);
	c = over(c, vec3(1.0, 1.0, 1.0), thin * 0.2);
	c = over(c, vec3(1.0, 1.0, 1.0), thin * known * step(around, u_progress) * 0.95);
	float head = u_progress * 6.2831853;
	c = over(c, vec3(1.0, 1.0, 1.0), inside(length(p - vec2(sin(head), -cos(head)) * 0.216) - 0.0052) * known);

	gl_FragColor = vec4(c.rgb / max(c.a, 0.0001), c.a * u_show);
}
"""

CARD = """
#define PANEL vec2(1.62, 0.44)

float hash21(vec2 p) {
	vec3 q = frac(p.xyx * vec3(0.1031, 0.1030, 0.0973));
	q += dot(q, q.yzx + 33.33);
	return frac((q.x + q.y) * q.z);
}

void main() {
	vec2 p = vec2((v_TexCoord.x - 0.5) * ASPECT, v_TexCoord.y - 0.5);
	vec4 c = vec4(0.0, 0.0, 0.0, 0.0);
	float d = box(p, PANEL, 0.15);
	c = over(c, vec3(0.0, 0.0, 0.0), 0.34 * smoothstep(0.06, -0.06, box(p - vec2(0.0, 0.02), PANEL, 0.15)));

	// frosted glass: what is behind, blurred
	if (d < PX) {
		vec2 screen = v_Screen.xy / v_Screen.z * 0.5 + 0.5;
		float a = hash21(v_TexCoord * 977.0) * 6.2831853;
		vec3 glass = vec3(0.0, 0.0, 0.0);
		for (int i = 0; i < 24; i++) {
			float k = sqrt((float(i) + 0.5) / 24.0) * 0.20;
			glass += texSample2DLod(g_Texture4, clamp(screen + vec2(cos(a), sin(a)) * k * v_Unit, vec2(0.001, 0.001), vec2(0.999, 0.999)), 0.0).rgb;
			a += 2.39996;
		}
		glass = mix(glass / 24.0 * 0.62, u_color * 0.22, 0.34);
		c = over(c, glass, inside(d));
		float edge = smoothstep(0.012, 0.0, abs(d + 0.006)) * smoothstep(0.30, -0.45, p.y);
		c = over(c, vec3(1.0, 1.0, 1.0), edge * 0.28 * inside(d));
	}

	// the cover, or a small glowing moon
	vec2 q = p - vec2(-1.18, 0.0);
	float beat = bass();
	float square = box(q, vec2(0.33, 0.33), 0.075);
	c = over(c, vec3(0.0, 0.0, 0.0), 0.35 * smoothstep(0.07, -0.05, square) * u_cover);
	float orb = length(q);
	float shine = smoothstep(-0.9, 0.8, dot(q / 0.19, vec2(-0.6, -0.6)));
	c = over(c, mix(u_color, vec3(1.0, 1.0, 1.0), 0.35), (0.20 + 0.06 * calm(0.3)) * exp(-max(orb - 0.19, 0.0) * 12.0) * (1.0 - u_cover));
	c = over(c, mix(u_color, vec3(1.0, 1.0, 1.0), 0.45) * mix(0.35, 1.0, shine), inside(orb - 0.19) * (1.0 - u_cover));
	c = over(c, cover(q / 0.66 + 0.5), inside(square) * u_cover);

	// bars, low notes on the left
	float x = (p.x + 0.58) / 2.02;
	if (x > 0.0 && x < 1.0) {
		float cell = floor(x * 46.0);
		float f = (cell + 0.5) / 46.0;
		float tall = 0.17 * 0.5 * (loud(f, 0.25) + loud(f, 0.75)) + mix(0.012, 0.0, u_song) * calm(f * 1.6);
		float off = (x * 46.0 - cell - 0.5) / 46.0 * 2.02;
		float bar = length(vec2(off, p.y - clamp(p.y, 0.225 - tall, 0.225))) - 0.0105;
		c = over(c, mix(u_color, u_color2, f), inside(bar) * 0.9);
		float known = step(0.0, u_progress) * u_song;
		float thin = line0(p, vec2(-0.57, 0.305), vec2(1.43, 0.305)) - 0.0075;
		c = over(c, vec3(1.0, 1.0, 1.0), inside(thin) * 0.18);
		thin = line0(p, vec2(-0.57, 0.305), vec2(mix(-0.57, 1.43, saturate(u_progress)), 0.305)) - 0.0075;
		c = over(c, vec3(1.0, 1.0, 1.0), inside(thin) * known * 0.95);
	}
	gl_FragColor = vec4(c.rgb / max(c.a, 0.0001), c.a * u_show);
}
"""

WAVE = """
void main() {
	vec2 p = vec2((v_TexCoord.x - 0.5) * ASPECT, v_TexCoord.y - 0.5);
	vec4 c = vec4(0.0, 0.0, 0.0, 0.0);
	float half0 = ASPECT * 0.48;
	float t = abs(p.x) / half0;
	float y = p.y + 0.10;
	vec2 words = (p - vec2(0.0, 0.33)) * vec2(0.85, 4.6);
	c = over(c, vec3(0.0, 0.0, 0.0), 0.26 * exp(-dot(words, words)) + 0.16 * exp(-y * y * 22.0) * smoothstep(1.04, 0.5, t));

	// low notes in the middle, high ones at both ends
	if (t < 1.0) {
		float side = p.x < 0.0 ? 0.25 : 0.75;
		float ends = smoothstep(1.0, 0.45, t);
		float smooth0 = 0.30 * loud(t, side) * ends;
		float glow = exp(-max(abs(y) - smooth0 * 0.7, 0.0) * 22.0) * ends;
		c = over(c, u_color, glow * 0.22 * (0.15 + bass()));
		float cell = floor(t * 64.0);
		float f = (cell + 0.5) / 64.0;
		float tall = (0.30 * loud(f, side) + mix(0.030, 0.0, u_song) * calm(f)) * ends;
		float off = (t * 64.0 - cell - 0.5) / 64.0 * half0;
		float bar = length(vec2(off, y - clamp(y, -tall, tall))) - 0.0072;
		c = over(c, mix(u_color, u_color2, smoothstep(0.0, 0.8, f)), inside(bar) * mix(0.25, 0.95, ends));
	}

	float known = step(0.0, u_progress) * u_song;
	vec2 a = vec2(-0.75, 0.165);
	c = over(c, vec3(1.0, 1.0, 1.0), inside(line0(p, a, vec2(0.75, 0.165)) - 0.0045) * known * 0.22);
	c = over(c, vec3(1.0, 1.0, 1.0), inside(line0(p, a, vec2(mix(-0.75, 0.75, saturate(u_progress)), 0.165)) - 0.0045) * known * 0.95);
	gl_FragColor = vec4(c.rgb / max(c.a, 0.0001), c.a * u_show);
}
"""
SHADERS = {"ring": RING, "card": CARD, "wave": WAVE}

HEAD = """'use strict';
// Made by add_music_stage: %s.
let state = 0, rest = 0;

export function mediaPlaybackChanged(event) {
	state = event.state;
	rest = 0;
}

// a song that was paused a while ago counts as over
function playing() {
	rest += engine.frametime;
	return state === MediaPlaybackEvent.PLAYBACK_PLAYING || (state === MediaPlaybackEvent.PLAYBACK_PAUSED && rest < 45);
}
"""

SONG = HEAD % "1 while a song plays, otherwise 0, with a soft change" + """
let now = 0;

export function update(value) {
	now += ((playing() ? 1 : 0) - now) * Math.min(1, engine.frametime * 3);
	return now;
}
"""

COVER = HEAD % "1 while there is a cover to show" + """
let now = 0, there = false;

export function mediaThumbnailChanged(event) {
	there = event.hasThumbnail;
}

export function update(value) {
	now += ((playing() && there ? 1 : 0) - now) * Math.min(1, engine.frametime * 3);
	return now;
}
"""

CHANGE = """'use strict';
// Made by add_music_stage: fades from the last cover to the new one.
let now = 1;

export function mediaThumbnailChanged(event) {
	now = 0;
}

export function update(value) {
	now = Math.min(1, now + engine.frametime / 1.4);
	return now;
}
"""

PROGRESS = HEAD % "how far the song is, from 0 to 1, or -1 when the player does not say" + """
let at = 0, length = 0;

export function mediaTimelineChanged(event) {
	if (Math.abs(event.position - at) > 1.5 || event.duration !== length) at = event.position;  // players send whole seconds
	length = event.duration;
}

export function update(value) {
	if (state === MediaPlaybackEvent.PLAYBACK_PLAYING) at += engine.frametime;
	return playing() && length > 0 ? Math.min(1, at / length) : -1;
}
"""

COLOR = HEAD % "a color of the cover, made light enough to see" + """
const CALM = new Vec3(%s), WHICH = %d;
let found = CALM, now = null;

const colorful = c => Math.max(c.x, c.y, c.z) - Math.min(c.x, c.y, c.z);

function light(c) {
	const top = Math.max(c.x, c.y, c.z);
	if (top < 0.06) return CALM;
	c = new Vec3(c.x / top, c.y / top, c.z / top);
	const bright = 0.3 * c.x + 0.59 * c.y + 0.11 * c.z, k = bright < 0.62 ? (0.62 - bright) / (1 - bright) : 0;
	return new Vec3(c.x + (1 - c.x) * k, c.y + (1 - c.y) * k, c.z + (1 - c.z) * k);
}

export function mediaThumbnailChanged(event) {
	const all = [event.primaryColor, event.secondaryColor, event.tertiaryColor].sort((a, b) => colorful(b) - colorful(a));
	found = event.hasThumbnail ? light(all[WHICH]) : CALM;
}

export function update(value) {
	const to = playing() ? found : CALM, k = Math.min(1, engine.frametime * 2);
	now = now ? new Vec3(now.x + (to.x - now.x) * k, now.y + (to.y - now.y) * k, now.z + (to.z - now.z) * k) : to;
	return now;
}
"""

WORDS = HEAD % "the %s of the song, or the %s" + """
const DAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
const WITHOUT = '%s', OPACITY = %s;
let song = '', shown = null, wasSong = false, alpha = 0;

export function mediaPropertiesChanged(event) {
	song = %s;
}

function without() {
	const d = new Date();
	if (WITHOUT === 'time') return d.getHours() + ':' + (d.getMinutes() < 10 ? '0' : '') + d.getMinutes();
	return WITHOUT === 'date' ? DAYS[d.getDay()] + ', ' + d.getDate() + ' ' + MONTHS[d.getMonth()] : '';
}

export function update(value) {
	const isSong = playing(), next = isSong ? song : without();
	if (shown === null || (!isSong && !wasSong)) shown = next;  // the clock ticks without a fade
	const step = engine.frametime / 0.5;
	alpha = next === shown ? Math.min(1, alpha + step) : Math.max(0, alpha - step);
	if (alpha === 0) {
		shown = next;
		wasSong = isSong;
	}
	thisLayer.alpha = alpha * OPACITY;
	return shown;
}
"""


def clear(project):
    """Take off the stage made before. Returns its place among the layers, or None."""
    path, objects = project.dir / RECORD, project.scene["objects"]
    if not path.is_file():
        return None
    old = json.loads(path.read_text("utf-8"))
    ours = [o for o in objects if o["id"] in old["layers"] and str(o.get("name", "")).startswith("Music")]
    place = objects.index(ours[0]) if ours else None
    for o in ours:
        objects.remove(o)
    for key in old["settings"]:
        if key in project.properties():
            project.remove_setting(key)
    return place


def build(project, look, x, y, size, fixed, quiet, font, settings):
    width, height = project.size
    aspect, usual, from_top, words = LOOKS[look]
    high = (size or usual) * height
    wide = aspect * high
    x, y = width / 2 if x is None else x, height * from_top if y is None else y
    place, objects = clear(project), project.scene["objects"]

    values = {"aspect": aspect, "height": high, "pixel": 0.75 / high}
    project.write_passes(EFFECT, "Music stage", "The song that is playing, from add_music_stage", [
        {"fragment_shader": SOUND, "vertex_shader": None, "writes": "sound", "reads": {"0": "sound"}, "repeat": 1},
        {"fragment_shader": COMMON % values + SHADERS[look], "vertex_shader": VERTEX.replace("HEIGHT", f"{high:.1f}"), "writes": None, "reads": {"0": "previous", "1": "sound"}, "repeat": 1}],
        [{"name": "sound", "shrink": 8, "holds": "two floats", "keep": True}])
    show = project.add_color("Music display", "#000000", round(wide), round(high), x, y)
    tint = color(fixed or "#dfe8ff")
    project.add_effect(show, EFFECT, {"color": fixed or "#dfe8ff", "color2": fixed or "#dfe8ff"}, None, None, None)
    show["effects"][0]["passes"][-1].update(
        textures=[None, None, "util/white", "util/white"],
        usertextures=[None, None, *({"name": name, "type": "system"} for name in COVERS)])
    at = {"layer": show["id"], "effect_index": 0}
    codes = {"song": SONG, "cover": COVER, "change": CHANGE, "progress": PROGRESS}
    if quiet == "hide":
        codes["show"] = SONG
    if not fixed:
        codes.update(color=COLOR % (tint.replace(" ", ", "), 0), color2=COLOR % (tint.replace(" ", ", "), 1))
    for setting, code in codes.items():
        project.script({**at, "setting": setting}, code)

    layers = [show]
    for name, part, without, dx, dy, letters, widest, side, opacity in words:
        if quiet == "hide":
            without = ""
        if not part and not without:
            continue
        text = project.add_text({"time": "12:34", "date": "Monday, 1 January"}.get(without, "Title"), name, font, round(letters * high / 4.17, 2), "#ffffff", side, x + dx * high, y + dy * high)
        text.update(limitwidth=True, maxwidth=round(widest * high, 1), limitrows=True, maxrows=1, limituseellipsis=True)
        project.script({"layer": text["id"], "setting": "text"}, WORDS % (part or "nothing", without or "nothing", without, opacity, f"(event.{part} || '').trim()" if part else "''"))
        layers.append(text)
    for o in layers:
        o["parallaxDepth"] = "0 0"
    if place is not None:  # where the old one was, not in front of what came later
        del objects[-len(layers):]
        objects[place:place] = layers

    keys = []
    if settings:
        keys.append(project.add_setting("Music display", "checkbox", True, None, None, 0, None, None))
        for o in layers:
            project.bind(keys[0], {"layer": o["id"], "setting": "visible"})
        keys.append(project.add_setting("Movement with the music", "slider", 1, 0, 2, 2, None, f"{keys[0]}.value"))
        project.bind(keys[1], {**at, "setting": "bars"})
    files.put(project.dir / RECORD, json.dumps({"layers": [o["id"] for o in layers], "settings": keys}, indent="\t"))
    return layers, keys
