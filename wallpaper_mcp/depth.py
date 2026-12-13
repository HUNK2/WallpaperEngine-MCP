"""Show a flat picture as a relief: near things move more than far ones, and what was hidden appears behind their edges."""
import pathlib

import numpy as np
from PIL import Image
from scipy import ndimage

import cutout
import living
from project import color, open_picture

EFFECT = "depth_view"
SIDE = 2560  # longest side of the depth picture
JUMP = 0.06  # a smaller difference of distance is a slope, not an edge
SHADER = """varying vec2 v_TexCoord;
uniform sampler2D g_Texture0; // {"hidden":true}
uniform sampler2D g_Texture1; // {"label":"Depth"}
uniform sampler2D g_Texture2; // {"label":"Behind"}
uniform vec4 g_Texture1Resolution;
uniform float g_Time;
uniform vec2 u_look; // {"material":"look","label":"Look","default":"0 0"}
uniform float u_strength; // {"material":"strength","label":"Strength","default":0.03,"range":[0,0.15]}
uniform float u_focus; // {"material":"focus","label":"Still distance","default":0.4,"range":[0,1]}
uniform float u_fog; // {"material":"fog","label":"Fog","default":0,"range":[0,1]}
uniform vec3 u_fogcolor; // {"material":"fogcolor","label":"Fog color","type":"color","default":"0.7 0.8 0.9"}

#define STEPS 40

float hash(vec2 p) {
	p = frac(p * vec2(0.1031, 0.1030));
	p += dot(p, p.yx + 33.33);
	return frac((p.x + p.y) * p.x);
}

float noise(vec2 p) {
	vec2 i = floor(p), f = frac(p);
	f = f * f * (3.0 - 2.0 * f);
	return mix(mix(hash(i), hash(i + vec2(1.0, 0.0)), f.x), mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), f.x), f.y);
}

void main() {
	vec2 shift = u_look * u_strength;
	float spare = u_strength * max(u_focus, 1.0 - u_focus) * 1.15; // a little larger, so the border never shows
	vec2 uv = (v_TexCoord - 0.5) * (1.0 - 2.0 * spare) + 0.5;

	// Follow the line of sight from the nearest distance to the farthest. The depth picture holds the distance of what is
	// there (red) and of what that covers (green). Under an edge the line goes on until it meets the covered thing.
	vec2 hit = uv;
	float done = 0.0, covered = 0.0, height = 0.0, above = 1.0 + 1.0 / STEPS, gap = 1.0 / STEPS;
	for (int i = 0; i <= STEPS; i++) {
		if (done < 0.5) {
			float h = 1.0 - float(i) / STEPS;
			vec2 at = (floor((uv + shift * (h - u_focus)) * g_Texture1Resolution.xy) + 0.5) / g_Texture1Resolution.xy; // no in-between distances at edges
			vec4 d = texSample2DLod(g_Texture1, at, 0.0);
			float under = d.r - h;
			if (under >= -0.001) {
				if (under < 0.07) {
					done = 1.0;
					height = mix(above, h, saturate(gap / (gap + max(under, 0.0) + 0.0001)));
				} else if (d.g >= h - 0.001) {
					done = 1.0;
					covered = 1.0;
					hit = at;
					height = h + min(d.g - h, 1.0 / STEPS);
				}
			}
			above = h;
			gap = max(h - d.r, 0.0);
		}
	}
	vec2 spot = uv + shift * (height - u_focus);
	vec4 c = mix(texSample2D(g_Texture0, spot), texSample2D(g_Texture2, hit), covered);

	if (u_fog > 0.0) {
		vec2 p = spot * vec2(3.0, 5.0) * (1.6 - height);
		float t = g_Time * 0.03;
		float f = noise(p + vec2(t, 0.0)) * 0.55 + noise(p * 2.1 - vec2(t * 1.4, 3.0)) * 0.3 + noise(p * 4.3 + vec2(t * 2.0, 7.0)) * 0.15;
		c.rgb = mix(c.rgb, u_fogcolor, saturate(u_fog * (1.0 - height) * smoothstep(0.15, 0.85, f) * 1.3));
	}
	gl_FragColor = c;
}
"""
LOOK = """'use strict';
// Made by add_depth_picture: follows the mouse softly, and drifts by itself.
const MOUSE = %s, DRIFT = %s, SECONDS = %s, W = %d, H = %d;
let x = 0, y = 0;

export function update(value) {
	const p = input.cursorWorldPosition, u = Math.min(1, engine.frametime * 3.5), t = engine.runtime * 2 * Math.PI / SECONDS;
	x += (Math.max(-1, Math.min(1, p.x / W * 2 - 1)) - x) * u;
	y += (Math.max(-1, Math.min(1, 1 - p.y / H * 2)) - y) * u;
	value.x = x * MOUSE + DRIFT * Math.sin(t);
	value.y = (y * MOUSE + DRIFT * 0.6 * Math.sin(t * 0.73 + 1)) * 0.6;
	return value;
}
"""


def ramp(size, near, near_to, towards):
    h, w = size
    if near_to is None:
        return np.full(size, near, np.float32)
    along = {"down": np.linspace(0, 1, h)[:, None], "up": np.linspace(1, 0, h)[:, None], "right": np.linspace(0, 1, w)[None], "left": np.linspace(1, 0, w)[None]}[towards]
    return np.broadcast_to(near + (near_to - near) * along, size).astype(np.float32)


def measure(rgb, areas, parts):
    """The distance of every pixel, 0 far to 1 near, from areas listed far to near;
    the number of the area on top; and the mask of every area."""
    H, W = rgb.shape[:2]
    out, top, layers = np.zeros((H, W), np.float32), np.full((H, W), -1), []
    for i, a in enumerate(areas):
        if a["part"] is not None:
            if a["part"] not in parts:
                raise ValueError(f"Area {i}: no part named {a['part']!r}. Parts: {', '.join(map(repr, parts)) or 'none; give the name of a split picture as picture'}")
            mask = parts[a["part"]]
        elif a["outline"]:
            if len(a["outline"]) < 3 or any(not (-0.05 <= v <= 1.05) for p in a["outline"] for v in p):
                raise ValueError(f"Area {i}: an outline needs at least 3 points, as fractions of the picture from 0 to 1.")
            mask = cutout.snap(rgb, a["outline"], a["reach"])
        else:
            mask = np.ones((H, W), np.float32)
        solid = mask > (0.04 if a["part"] is not None else 0.15)  # a little outside, so soft edges travel with the thing itself
        if not solid.any():
            layers.append(solid)
            continue
        if a["outline"] or a["part"] is not None:
            solid = ndimage.binary_dilation(solid, iterations=max(1, round(max(H, W) / 900)))
        ys, xs = np.nonzero(solid)
        box = np.s_[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
        inside = solid[box]
        level = ramp(inside.shape, a["near"], a["near_to"], a["towards"])
        if a["round"]:
            around = np.pad(inside, 1)
            for side, at_border in (((0, slice(None)), ys.min() == 0), ((-1, slice(None)), ys.max() == H - 1), ((slice(None), 0), xs.min() == 0), ((slice(None), -1), xs.max() == W - 1)):
                around[side] |= at_border  # what the picture cuts off goes on out there
            deep = ndimage.distance_transform_edt(around)[1:-1, 1:-1]
            u = deep / deep.max()
            level = level + a["round"] * 0.3 * (np.sqrt(np.clip(1 - (1 - u) ** 2, 0, 1)) - 0.6)
        level = np.clip(level, 0, 1)
        layers.append(solid)
        top[box], out[box] = np.where(inside, i, top[box]), np.where(inside, level, out[box])
    return out, top, layers


def past_edge(near, top, reach):
    """For pixels close to the edge of their area: the number and the distance of the area on the other side of that edge.
    That is what appears there when the view moves. Other pixels keep their own."""
    seen, far, more = top.copy(), near.copy(), round(reach) + 7
    for i, box in enumerate(ndimage.find_objects(top + 1)):  # area 0 covers nothing
        if i == 0 or box is None:
            continue
        box = tuple(slice(max(0, s.start - more), s.stop + more) for s in box)
        t, n = top[box], near[box]
        if (t < i).any():
            solid = ndimage.binary_dilation(t >= i, iterations=3)  # not the soft fringe of a thing in between
            if solid.all():
                continue
            away, (ys, xs) = ndimage.distance_transform_edt(solid, return_indices=True)
            drop = n - n[ys, xs]
            here = (t == i) & (drop > JUMP) & (away <= reach * drop + 6)  # no more than the view can uncover
            seen[box][here], far[box][here] = t[ys, xs][here], n[ys, xs][here]
    return seen, far, seen < top


def peel(rgb, areas, without, layers, seen, rim):
    """The picture, with the thing on the other side of the edge continued under every rim. Takes the areas off one by one, the nearest first."""
    if not rim.any():
        return rgb
    away, (ys, xs) = ndimage.distance_transform_edt(~rim, return_indices=True)
    seen = np.where(away <= 3, seen[ys, xs], len(areas))  # with the soft pixels just outside
    out, gone, names = rgb.copy(), np.zeros(rim.shape, bool), set()
    for i in range(len(areas) - 1, 0, -1):
        if areas[i]["part"] is None:
            gone |= layers[i]
        else:
            names.add(areas[i]["part"])
        here = seen == i - 1
        if here.any():
            plate = without(names) if names else rgb
            out[here] = (cutout.fill(plate, here.astype(np.float32), gone) if (here & gone).any() else plate)[here]
    return out


def peel_levels(rgb, near, far, rim):
    """The same for a depth picture, which has no areas: takes off everything nearer than 3/4, 1/2, 1/4 and 1/10."""
    out, between, above = rgb.copy(), (near + far) / 2, 2
    rim = ndimage.binary_dilation(rim, iterations=3)
    for level in (0.75, 0.5, 0.25, 0.1, -1):
        here = rim & (between > level) & (between <= above)
        if here.any():
            out[here] = cutout.fill(rgb, here.astype(np.float32), near > max(level, 0.05))[here]
        above = level
    return out


def beside(near, reach):
    """The farthest distance within `reach` pixels, and which pixels are the rim of something nearer than that."""
    H, W = near.shape
    ratio = min(1, 900 / max(H, W))
    small, r = cutout.resize(near, (max(8, round(W * ratio)), max(8, round(H * ratio)))), max(2, round(reach * ratio))
    far = np.minimum(cutout.resize(ndimage.minimum_filter(small, 2 * r + 1), (W, H)), near)
    return far, near - far > JUMP


def build(project, name, source, depth_picture, areas, strength, focus, mouse, drift, seconds, fog, fog_color, fit, scale, x, y):
    project.size
    parts, without = {}, None
    if pathlib.Path(source).is_absolute():
        im = open_picture(source)
        im.thumbnail((living.MAX_SIDE, living.MAX_SIDE), Image.LANCZOS)
        im = im.convert("RGBA")
    else:
        data = living.load(project, source)
        if not data["background"]:
            raise ValueError(f"{source!r} is one whole part without a background. Give the picture's full path instead.")
        back, pieces = living.texture(project, data["background"]), {p["name"]: (living.texture(project, p["texture"]), tuple(p["box"][:2])) for p in data["parts"]}

        def without(names=()):
            out = back.copy()
            for n, (piece, at) in pieces.items():
                if n not in names:
                    out.alpha_composite(piece, at)
            return cutout.array(out)[..., :3] if names else out
        im = without()
        for p in data["parts"]:
            piece, mask = pieces[p["name"]][0], np.zeros((im.height, im.width), np.float32)
            mask[p["box"][1]:p["box"][1] + p["box"][3], p["box"][0]:p["box"][0] + p["box"][2]] = cutout.array(piece)[..., 3]
            parts[p["name"]] = mask
    rgb = cutout.array(im)[..., :3]
    H, W = rgb.shape[:2]
    if bool(depth_picture) == bool(areas):
        raise ValueError("Give either 'depth_picture' or 'areas'.")
    reach = strength * W * (mouse + drift)  # how far the nearest thing can move over the farthest
    if depth_picture:
        near = cutout.resize(cutout.array(open_picture(depth_picture).convert("L")), (W, H))
        near = ndimage.gaussian_filter((near - near.min()) / max(0.01, float(np.ptp(near))), 0.7)
        far, rim = beside(near, reach)
        under, covered = ndimage.gaussian_filter(far, reach / 4), peel_levels(rgb, near, far, rim)
    else:
        near, top, layers = measure(rgb, areas, parts)
        seen, under, rim = past_edge(near, top, reach)
        covered = peel(rgb, areas, without, layers, seen, rim)
    if np.ptp(near) < 0.05:
        raise ValueError("Everything is at the same distance, so nothing would move. Give areas different values of 'near'.")
    far, filled = np.where(rim, under, near), np.where(ndimage.binary_dilation(rim, iterations=3)[..., None], covered, rgb)
    alpha = cutout.array(im)[..., 3]
    if alpha.min() < 0.98:  # a cut-out thing: beside its rim there is nothing
        alpha = np.where(rim, ndimage.minimum_filter(alpha, 2 * round(reach) + 1), alpha)
    filled = np.dstack([filled, alpha])
    ratio = min(1, SIDE / max(W, H))
    small = round(W * ratio), round(H * ratio)
    flat = cutout.picture(np.dstack([cutout.resize(near, small), cutout.resize(far, small), np.zeros(small[::-1], np.float32)]))

    old = next((o for o in project.scene["objects"] if o.get("name") == name), None)
    if old is not None and not any(e["file"] == f"effects/{EFFECT}/effect.json" for e in old.get("effects", [])):
        raise ValueError(f"There is already another layer named {name!r}. Choose another name.")
    project.write_effect(EFFECT, "Depth view", "Shows a flat picture as a relief that shifts with the view.", SHADER, None)
    texture = project.save_texture(im, "", name)
    project.picture_files(texture)
    canvas = project.size
    size = {"cover": max(canvas[0] / W, canvas[1] / H), "contain": min(canvas[0] / W, canvas[1] / H), "original": 1}[fit] * scale
    obj = old or project.add({"name": name, "image": "", "angles": "0 0 0", "alpha": 1.0, "color": "1 1 1"})
    obj.update(image=f"models/{texture}.json", size=f"{W} {H}")
    obj["effects"] = [e for e in obj.get("effects", []) if e["file"] != f"effects/{EFFECT}/effect.json"]
    project.place(obj, canvas[0] / 2 if x is None else x, canvas[1] / 2 if y is None else y, size)
    project.add_effect(obj, EFFECT, {"strength": strength, "focus": focus, "fog": fog, "fogcolor": fog_color}, None, None, None)
    entry = obj["effects"].pop()
    obj["effects"].insert(0, entry)
    entry["passes"][0]["textures"] = [None, project.save_texture(flat.convert("RGBA"), "masks", f"{name} depth"),
                                      project.save_texture(cutout.picture(filled), "masks", f"{name} behind")]
    project.script({"layer": obj["id"], "effect_index": 0, "setting": "look"}, LOOK % (float(mouse), float(drift), float(seconds), *canvas))
    return obj, show(rgb, near, filled[..., :3])


def show(rgb, near, filled):
    """Picture, distances and filled background side by side."""
    h, w = near.shape
    tiles = [cutout.picture(rgb), cutout.picture(np.dstack([near] * 3)), cutout.picture(filled)]
    size = (640, round(640 * h / w))
    out = Image.new("RGB", (size[0] * 3 + 16, size[1]), (24, 25, 28))
    for i, t in enumerate(tiles):
        out.paste(t.resize(size, Image.LANCZOS), (i * (size[0] + 8), 0))
    return out
