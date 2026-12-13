'use strict';
// Made by add_living_picture: bends a picture with bones. Call the tool again with the same name to change it.
const RIG = /*RIG*/;
const [W, H] = RIG.size, BONES = RIG.bones, B = BONES.length, K = 4, LIT = RIG.light, STRIDE = LIT ? 12 : 8;
const materials = RIG.parts.map(p => engine.registerAsset(p.material, true));
/*SOUND*/
const PI = Math.PI, sin = Math.sin, cos = Math.cos;

const m = new Float32Array(B * 6);       // each bone's place now, as a 2x3 matrix over the picture's pixels
const turn = new Float32Array(B), moveX = new Float32Array(B), moveY = new Float32Array(B);
const along = new Float32Array(B), across = new Float32Array(B), world = new Float32Array(B);
const swing = new Float32Array(B), speed = new Float32Array(B), lastWorld = new Float32Array(B);
const lastX = new Float32Array(B), lastY = new Float32Array(B), lastVX = new Float32Array(B), lastVY = new Float32Array(B);
const restAngle = BONES.map(b => Math.atan2(b[4] - b[2], b[3] - b[1]));
const eye = {x: 0, y: 0, mx: 0, my: 0, mvx: 0, mvy: 0};
const level = [0, 0, 0];
let parts = [], time = 0, started = false, hour = -1;
const tint = [1, 1, 1], shown = [-1, -1, -1];

function far(x, y, b) {
	const dx = b[3] - b[1], dy = b[4] - b[2];
	const t = Math.max(0, Math.min(1, ((x - b[1]) * dx + (y - b[2]) * dy) / (dx * dx + dy * dy || 1)));
	return Math.hypot(x - b[1] - t * dx, y - b[2] - t * dy);
}

function build(p, material) {
	// only the squares that hold some picture, so nothing is spent on empty space
	const [nx, ny] = p.grid, point = new Int32Array((nx + 1) * (ny + 1)).fill(-1), place = [], index = [];
	const at = (i, j) => {
		const k = j * (nx + 1) + i;
		if (point[k] < 0) { point[k] = place.length; place.push([i / nx, j / ny]); }
		return point[k];
	};
	for (let j = 0; j < ny; j++) for (let i = 0; i < nx; i++) {
		const k = j * nx + i;
		if (!(parseInt(p.filled[k >> 2], 16) >> (k & 3) & 1)) continue;
		const a = at(i, j), b = at(i + 1, j), c = at(i, j + 1), d = at(i + 1, j + 1);
		index.push(a, c, b, b, c, d);
	}
	const n = place.length, s = {n, rest: new Float32Array(n * 2), weight: new Float32Array(n * K), which: new Uint8Array(n * K), vertices: new Float32Array(n * STRIDE), moving: p.bones.length > 0 || !!LIT};
	place.forEach(([u, v], i) => {
		const x = p.box[0] + u * p.box[2], y = p.box[1] + v * p.box[3];
		s.rest[i * 2] = x; s.rest[i * 2 + 1] = y;
		const near = p.bones.map(k => [Math.pow(far(x, y, BONES[k]) + 0.004 * H, -4), k]).sort((a, b) => b[0] - a[0]).slice(0, K);
		const sum = near.reduce((t, w) => t + w[0], 0);
		near.forEach((w, k) => { s.weight[i * K + k] = w[0] / sum; s.which[i * K + k] = w[1]; });
		s.vertices.set(LIT ? [x - W / 2, H / 2 - y, 0, 0, 0, 1, u, v, 1, 1, 1, 1] : [x - W / 2, H / 2 - y, 0, 0, 0, 1, u, v], i * STRIDE);
	});
	const reach = Math.max(W, H);
	s.data = thisScene.createModelData({
		shapes: [{vertexBuffer: s.vertices, indexBuffer: new Uint32Array(index), vertexFormat: LIT ? [IModelData.POSITION, IModelData.NORMAL, IModelData.UV, IModelData.COLOR] : [IModelData.POSITION, IModelData.NORMAL, IModelData.UV], material: material, isVertexBufferDynamic: s.moving}],
		boundingBoxMins: new Vec3(-reach, -reach, -10), boundingBoxMaxs: new Vec3(reach, reach, 10)
	});
	return s;
}

export function init(value) {
	parts = RIG.parts.map((p, i) => build(p, materials[i]));
	const first = thisScene.getLayerIndex(thisLayer) + 1;
	parts.forEach((s, i) => {
		s.layer = thisScene.createLayer({model: s.data, name: thisLayer.name + ' ' + RIG.parts[i].name, origin: thisLayer.origin, scale: thisLayer.scale, angles: thisLayer.angles,
			perspective: false, parallaxDepth: thisLayer.parallaxDepth}, first + i);
	});
	return value;
}

// a smooth wandering number from -1 to 1
function drift(t, seed) { return (sin(t * 1.0 + seed) + sin(t * 0.618 + seed * 2.3) * 0.8 + sin(t * 0.371 + seed * 4.1) * 0.6) / 2.4; }
function smooth(t) { t = Math.max(0, Math.min(1, t)); return t * t * (3 - 2 * t); }

const MOTIONS = {
	// v: the motion's settings, k: bone, i: its number in a chain, n: the chain's length
	sway(v, k, i, n) { turn[k] += v.amount * (0.45 + 0.55 * (i + 1) / n) * (0.8 * sin(time * 2 * PI / v.seconds - i * v.delay + v.seed) + 0.35 * drift(time * 2.2 / v.seconds, v.seed + 3 - i * v.delay * 0.4)); },
	breathe(v, k, i) { const t = 0.5 - 0.5 * cos(time * 2 * PI / v.seconds + v.seed); along[k] *= 1 + v.amount * t; across[k] *= 1 + v.amount * 0.6 * t; },
	float(v, k, i) { if (i) return; moveY[k] += v.amount * H * sin(time * 2 * PI / v.seconds + v.seed); moveX[k] += v.amount * 0.35 * H * drift(time * 1.6 / v.seconds, v.seed); },
	wave(v, k, i, n) {
		const t = (time + v.seed * v.every / 7) % v.every, s = v.times * v.seconds;
		if (t < s) turn[k] += v.amount * sin(t * 2 * PI / v.seconds - i * v.delay) * smooth(t / 0.3) * smooth((s - t) / 0.3);
	},
	blink(v, k, i) {
		const slot = Math.floor(time / v.every), luck = Math.abs(sin(slot * 127.1 + 3)) * 0.7, t = time - slot * v.every - luck * v.every, twice = Math.abs(sin(slot * 311.7)) > 0.82;
		const shut = u => u < 0 || u > 1 ? 0 : sin(u * PI) ** 0.6;
		along[k] *= 1 - v.amount * Math.max(shut(t / v.seconds), twice ? shut((t - v.seconds * 1.6) / v.seconds) : 0);
	},
	look(v, k, i) { if (!i) { moveX[k] += eye.x * v.amount * H; moveY[k] += eye.y * v.amount * H * 0.7; } turn[k] += eye.x * v.turn; },
	music(v, k, i, n) { const s = level[v.band] * v.amount; if (v.does === 'turn') turn[k] += s * (i + 1) / n; else if (v.does === 'grow') { along[k] *= 1 + s; across[k] *= 1 + s; } else moveY[k] -= i ? 0 : s * H; },
	keys(v, k, i, n) {
		const end = v.keys[v.keys.length - 1].at, t = v.loop ? time % end : Math.min(time, end);
		let a = v.keys[0], b = a;
		for (const q of v.keys) { if (q.at <= t) a = b = q; else { b = q; break; } }
		const u = a === b ? 0 : smooth((t - a.at) / (b.at - a.at));
		turn[k] += (a.turn + (b.turn - a.turn) * u) / n;
		if (!i) { moveX[k] += (a.x + (b.x - a.x) * u) * W; moveY[k] += (a.y + (b.y - a.y) * u) * H; }
		along[k] *= a.stretch + (b.stretch - a.stretch) * u;
	},
	spring() {}  // needs the parent's place, so pose() does it
};

function pose(dt) {
	turn.fill(0); moveX.fill(0); moveY.fill(0); along.fill(1); across.fill(1);
	for (const v of RIG.motions) if (MOTIONS[v.kind]) v.bones.forEach((k, i) => MOTIONS[v.kind](v, k, i, v.bones.length));
	for (let k = 0; k < B; k++) {
		const b = BONES[k], q = b[0] * 6, root = b[0] < 0, spring = RIG.springs[k];
		const A = root ? 1 : m[q], C = root ? 0 : m[q + 1], D = root ? 0 : m[q + 2], E = root ? 1 : m[q + 3], F = root ? 0 : m[q + 4], G = root ? 0 : m[q + 5];
		const bx = b[1] + moveX[k], by = b[2] + moveY[k], px = A * bx + D * by + F, py = C * bx + E * by + G, above = root ? 0 : world[b[0]];
		if (spring) {
			// the bone keeps its direction while whatever it hangs on moves, then swings back
			const length = Math.hypot(b[3] - b[1], b[4] - b[2]) || 1, a = restAngle[k] + above + swing[k];
			if (started && dt > 0) {
				const vx = (px - lastX[k]) / dt, vy = (py - lastY[k]) / dt, ax = (vx - lastVX[k]) / dt, ay = (vy - lastVY[k]) / dt;
				lastVX[k] = vx; lastVY[k] = vy;
				const stiff = (2 * PI / spring.seconds) ** 2;
				let push = -stiff * swing[k] - spring.damping * 2 * Math.sqrt(stiff) * speed[k];
				push += spring.loose * Math.max(-400, Math.min(400, (ax * sin(a) - ay * cos(a)) / length));
				push += spring.wind * stiff * (0.5 + 0.5 * drift(time * 1.3, spring.seed)) * (0.6 + 0.4 * sin(time * 2.1 - px * 0.006 - spring.seed));
				if (spring.touch) {
					const near = Math.max(0, 1 - far(eye.mx, eye.my, [0, px, py, px + length * cos(a), py + length * sin(a)]) / (0.09 * H));
					push += spring.touch * near * stiff * Math.max(-1.2, Math.min(1.2, (eye.mvy * cos(a) - eye.mvx * sin(a)) / H * 1.5));
				}
				swing[k] -= (above - lastWorld[k]) * spring.loose * 0.8;
				speed[k] += push * dt; swing[k] += speed[k] * dt;
				if (Math.abs(swing[k]) > spring.limit) { swing[k] = Math.sign(swing[k]) * spring.limit; speed[k] *= -0.2; }
			}
			turn[k] += swing[k];
		}
		lastX[k] = px; lastY[k] = py; lastWorld[k] = above; world[k] = above + turn[k];
		// grow along and across the bone, then turn
		const r = restAngle[k], cr = cos(r), sr = sin(r), l = along[k], w = across[k], c = cos(turn[k]), n = sin(turn[k]);
		const e = l * cr * cr + w * sr * sr, f = (l - w) * cr * sr, g = l * sr * sr + w * cr * cr;
		const a0 = c * e - n * f, a1 = n * e + c * f, a2 = c * f - n * g, a3 = n * f + c * g, o = k * 6;
		const lx = bx - a0 * b[1] - a2 * b[2], ly = by - a1 * b[1] - a3 * b[2];
		m[o] = A * a0 + D * a1; m[o + 1] = C * a0 + E * a1; m[o + 2] = A * a2 + D * a3; m[o + 3] = C * a2 + E * a3;
		m[o + 4] = A * lx + D * ly + F; m[o + 5] = C * lx + E * ly + G;
	}
	started = true;
}

function senses(dt) {
	const scale = thisLayer.scale, at = thisLayer.origin, p = input.cursorWorldPosition;
	const x = (p.x - at.x) / scale.x + W / 2, y = H / 2 - (p.y - at.y) / scale.y;
	if (dt > 0) { const u = Math.min(1, dt * 20); eye.mvx += ((x - eye.mx) / dt - eye.mvx) * u; eye.mvy += ((y - eye.my) / dt - eye.mvy) * u; }
	eye.mx = x; eye.my = y;
	const dx = (x - RIG.focus[0]) / H, dy = (y - RIG.focus[1]) / H, r = Math.hypot(dx, dy) || 1, pull = Math.tanh(r * 1.6) / r, u = Math.min(1, dt * 5);
	eye.x += (dx * pull - eye.x) * u; eye.y += (dy * pull - eye.y) * u;
	if (typeof audio !== 'undefined') [[0, 1], [3, 7], [9, 15]].forEach(([from, to], i) => {
		let s = 0;
		for (let j = from; j <= to; j++) s += audio.average[j];
		level[i] += (Math.min(1, s / (to - from + 1)) - level[i]) * Math.min(1, dt * 12);
	});
}

// the light of the world's hour: the setting that picks a time, or the user's clock; changes glide
function lighting(dt) {
	const pick = LIT.setting ? engine.userProperties[LIT.setting] : '';
	const target = pick in LIT.fixed ? LIT.fixed[pick] : engine.timeOfDay * 24;
	if (hour < 0) hour = target;
	const way = ((target - hour + 36) % 24) - 12;
	hour = (hour + way * Math.min(1, dt * 2) + 24) % 24;
	const [night, dawn, day, dusk] = LIT.colors, at = (a, b) => smooth((hour - a) / (b - a));
	for (let c = 0; c < 3; c++) {
		let v = night[c] + (dawn[c] - night[c]) * at(4.8, 6.4);
		v += (day[c] - v) * at(6.9, 9.5);
		v += (dusk[c] - v) * at(16.5, 18.7);
		tint[c] = v + (night[c] - v) * at(19.2, 21.4);
	}
}

function bend(s, recolor) {
	const {rest, weight, which, vertices, n} = s;
	for (let v = 0; v < n; v++) {
		const x = rest[v * 2], y = rest[v * 2 + 1];
		let X = 0, Y = 0;
		for (let k = v * K, end = k + K; k < end; k++) {
			const w = weight[k];
			if (!w) break;
			const o = which[k] * 6;
			X += w * (m[o] * x + m[o + 2] * y + m[o + 4]); Y += w * (m[o + 1] * x + m[o + 3] * y + m[o + 5]);
		}
		vertices[v * STRIDE] = X - W / 2; vertices[v * STRIDE + 1] = H / 2 - Y;
		if (recolor) { vertices[v * STRIDE + 8] = tint[0]; vertices[v * STRIDE + 9] = tint[1]; vertices[v * STRIDE + 10] = tint[2]; }
	}
	s.data.applyData({vertexBuffer: vertices});
}

export function update(value) {
	const dt = Math.min(engine.frametime, 0.1), steps = dt > 0.02 ? Math.ceil(dt / 0.02) : 1;
	senses(dt);
	for (let i = 0; i < steps; i++) { time += dt / steps; pose(dt / steps); }
	let recolor = false;
	if (LIT) {
		lighting(dt);
		recolor = Math.abs(tint[0] - shown[0]) + Math.abs(tint[1] - shown[1]) + Math.abs(tint[2] - shown[2]) > 0.003;
		if (recolor) shown.splice(0, 3, ...tint);
	}
	for (const s of parts) {
		if (s.moving) bend(s, recolor);
		s.layer.origin = thisLayer.origin; s.layer.scale = thisLayer.scale; s.layer.angles = thisLayer.angles; s.layer.visible = value;
	}
	return value;
}
