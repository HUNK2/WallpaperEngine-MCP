"""Build a whole landscape from matching shader layers: sky, sun, moon, stars, planet, aurora, clouds, mountains, forest, water, fog, rain, snow.

All layers know the same hour, horizon and colors, so the light always fits together.
Heights are fractions of the screen height; 'e' is the height above the horizon.
"""
import json

import files
from project import color

FOLDER = "world"
ORDER = ("sky", "planet", "aurora", "clouds", "mountains", "forest", "water", "fog", "rain", "snow")
IN_SKY = ("stars", "sun", "moon")
KINDS = IN_SKY + ORDER[1:]
USUAL = ("stars", "sun", "moon", "clouds", "mountains", "water")

# for night, dawn, day and dusk: the sky from top to horizon, lit clouds, and the darkest ground
MOODS = {
    "natural": (((.011, .018, .056), (.034, .056, .152), (.100, .148, .300), (.120, .150, .270), (.009, .014, .034)),
                ((.085, .115, .270), (.420, .320, .470), (.960, .660, .540), (1.00, .740, .660), (.120, .085, .150)),
                ((.090, .270, .560), (.320, .570, .800), (.770, .880, .930), (.980, .980, .970), (.080, .170, .170)),
                ((.045, .045, .150), (.290, .150, .330), (.940, .470, .320), (.980, .500, .420), (.060, .030, .080))),
    "soft": (((.080, .085, .200), (.170, .165, .340), (.370, .320, .520), (.330, .310, .500), (.070, .070, .150)),
             ((.440, .480, .720), (.850, .680, .790), (1.00, .840, .760), (1.00, .900, .860), (.360, .300, .430)),
             ((.450, .680, .860), (.700, .840, .920), (.960, .950, .890), (1.00, 1.00, .980), (.300, .430, .440)),
             ((.350, .320, .600), (.750, .520, .700), (1.00, .730, .620), (1.00, .800, .740), (.260, .190, .340))),
    "cold": (((.008, .020, .045), (.020, .060, .110), (.070, .160, .230), (.080, .150, .210), (.006, .016, .028)),
             ((.100, .180, .300), (.340, .460, .580), (.780, .800, .820), (.880, .880, .890), (.090, .130, .180)),
             ((.150, .320, .470), (.450, .620, .730), (.840, .900, .930), (.960, .980, .990), (.090, .170, .210)),
             ((.050, .090, .180), (.170, .240, .380), (.620, .560, .600), (.720, .660, .700), (.040, .060, .100))),
    "alien": (((.020, .008, .050), (.080, .030, .140), (.060, .220, .240), (.120, .100, .230), (.012, .006, .030)),
              ((.120, .060, .220), (.360, .140, .400), (.300, .720, .620), (.640, .820, .740), (.090, .050, .150)),
              ((.100, .240, .340), (.220, .520, .500), (.860, .800, .550), (.960, .920, .760), (.060, .150, .150)),
              ((.070, .020, .130), (.340, .080, .300), (.980, .420, .300), (1.00, .560, .440), (.060, .015, .080))),
}

COMMON = """varying vec2 v_TexCoord;
uniform sampler2D g_Texture0; // {"hidden":true}
uniform float g_Time;
uniform float u_hour; // {"material":"hour","label":"Hour","default":19,"range":[0,24]}
uniform float u_look; // {"material":"look","label":"Look","default":0,"range":[-1,1]}
uniform float u_season; // {"material":"season","label":"Season","default":1,"range":[0,4]}
"""

TOOLBOX = """
#define HORIZON %(horizon).4f
#define ASPECT %(aspect).6f
#define HIGH %(height).1f
#define SEED %(seed).2f
#define SUNX %(sun_x).4f
#define MOONX %(moon_x).4f

float hash21(vec2 p) {
	vec3 q = frac(p.xyx * vec3(0.1031, 0.1030, 0.0973));
	q += dot(q, q.yzx + 33.33);
	return frac((q.x + q.y) * q.z);
}

vec2 hash22(vec2 p) {
	vec3 q = frac(p.xyx * vec3(0.1031, 0.1030, 0.0973));
	q += dot(q, q.yzx + 33.33);
	return frac((q.xx + q.yz) * q.zy);
}

float noise(vec2 p) {
	vec2 i = floor(p);
	vec2 f = p - i;
	f = f * f * f * (f * (f * 6.0 - 15.0) + 10.0);
	return mix(mix(hash21(i), hash21(i + vec2(1.0, 0.0)), f.x), mix(hash21(i + vec2(0.0, 1.0)), hash21(i + vec2(1.0, 1.0)), f.x), f.y);
}

vec2 turn(vec2 p) {
	return vec2(0.8 * p.x - 0.6 * p.y, 0.6 * p.x + 0.8 * p.y) * 2.03;
}

float fbm(vec2 p) {
	float v = 0.5 * noise(p);
	p = turn(p);
	v += 0.25 * noise(p);
	p = turn(p);
	v += 0.125 * noise(p);
	p = turn(p);
	v += 0.0625 * noise(p);
	p = turn(p);
	return v + 0.03125 * noise(p);
}

// colors blended by the hour
vec3 byHour(vec3 night, vec3 dawn, vec3 day, vec3 dusk) {
	vec3 c = mix(night, dawn, smoothstep(4.8, 6.4, u_hour));
	c = mix(c, day, smoothstep(6.9, 9.5, u_hour));
	c = mix(c, dusk, smoothstep(16.5, 18.7, u_hour));
	return mix(c, night, smoothstep(19.2, 21.4, u_hour));
}

float nightness() {
	return 1.0 - smoothstep(4.6, 6.6, u_hour) + smoothstep(18.8, 21.0, u_hour);
}

vec3 skyTop() { return byHour(%(top)s); }
vec3 skyMid() { return byHour(%(mid)s); }
vec3 skyLow() { return byHour(%(low)s); }
vec3 cloudLight() { return byHour(%(cloud)s); }
vec3 ground() { return byHour(%(ground)s); }
vec3 air() { return mix(skyLow(), skyMid(), 0.28); }

// place on the screen and height above the horizon
vec2 sunPlace() {
	float a = 3.14159 * (u_hour - 5.9) / 13.3;
	return vec2(ASPECT * (SUNX - 0.32 * cos(a)), sin(a) * HORIZON * 0.84);
}

vec2 moonPlace() {
	float a = 3.14159 * frac((u_hour - 18.5) / 24.0 + 1.0) * 2.0;
	return vec2(ASPECT * (MOONX - 0.30 * cos(a)), sin(a) * HORIZON * 0.72);
}

vec2 lightPlace() { return mix(sunPlace(), moonPlace(), step(0.5, nightness())); }

vec3 skyColor(float x, float e) {
	float t = e / HORIZON;
	vec3 c = mix(skyLow(), skyMid(), smoothstep(0.0, 0.42, t));
	c = mix(c, skyTop(), smoothstep(0.22, 1.0, t));
	vec2 s = sunPlace();
	float d = length(vec2((x - s.x) * 0.55, e - max(s.y, 0.0) * 0.6));
	return c + skyLow() * vec3(1.0, 0.72, 0.5) * 0.42 * (1.2 - skyLow().b) * exp(-d * d * 20.0) * (1.0 - 0.8 * nightness()) * smoothstep(-0.20, 0.02, s.y);
}

// 0 spring, 1 summer (the world as made), 2 autumn, 3 winter; in between they blend, and 4 is spring again
float season(float s) { return saturate(1.0 - abs(frac((u_season - s) / 4.0 + 0.5) - 0.5) * 4.0); }
vec3 snowLight() { return mix(skyMid(), cloudLight(), 0.55) * 0.92; }
float lightness() { return dot(cloudLight(), vec3(0.3, 0.5, 0.2)); }

float grain(vec2 at) { return (hash21(at * 2560.0 + frac(g_Time) * 61.0) - 0.5) / 170.0; }  // hides color steps
"""

SKY = """uniform float u_stars; // {"material":"stars","label":"Stars","default":0.5,"range":[0,1]}
uniform float u_sun; // {"material":"sun","label":"Sun","default":0.5,"range":[0,1]}
uniform float u_moon; // {"material":"moon","label":"Moon","default":0.5,"range":[0,1]}
uniform float u_sunsize; // {"material":"sunsize","label":"Sun size","default":0.5,"range":[0,1]}
uniform float u_moonsize; // {"material":"moonsize","label":"Moon size","default":0.5,"range":[0,1]}
TOOLBOX
float starLayer(vec2 p, float cells, float rare) {
	vec2 g = p * cells;
	vec2 i = floor(g);
	vec2 h = hash22(i + 7.3 + SEED);
	float d = length(g - i - 0.15 - 0.7 * h) / cells * 1440.0;
	float size = hash21(i + 41.7);
	float on = step(1.0 - rare, hash21(i + 3.1 + SEED));
	float twinkle = 0.78 + 0.22 * sin(g_Time * (0.4 + 1.3 * h.x) + 40.0 * h.y);
	return on * twinkle * exp(-d * d * mix(1.3, 0.30, size * size)) * mix(0.25, 1.0, size * size * size);
}

void main() {
	float x = v_TexCoord.x * ASPECT;
	float e = HORIZON - v_TexCoord.y;
	float n = nightness();
	vec3 c = skyColor(x, max(e, 0.0));

	if (u_stars > 0.0 && n > 0.02) {
		vec2 p = vec2(x, v_TexCoord.y);
		float along = p.x * 0.5 + p.y * 0.866 - 0.42 - 0.22 * ASPECT;
		float river = exp(-along * along * 22.0) * smoothstep(0.22, 0.78, fbm(p * 3.1 + SEED));
		float up = smoothstep(0.02, 0.34, e);
		float many = 0.4 + 1.2 * u_stars;
		float stars = 1.5 * starLayer(p, 30.0, 0.30 * many) + 0.95 * starLayer(p + 5.1, 66.0, 0.22 * many + 0.55 * river);
		c += (stars * vec3(0.85, 0.92, 1.0) + river * vec3(0.075, 0.070, 0.135) * many) * up * n;

		float turnNo = floor(g_Time / 23.0);  // now and then a shooting star
		float since = (g_Time / 23.0 - turnNo) * 23.0 / 1.1;
		vec2 luck = hash22(vec2(turnNo, 4.7));
		vec2 way = normalize(vec2(0.75 + 0.5 * luck.y, 0.34 + 0.2 * luck.x));
		vec2 rel = p - vec2(ASPECT * (0.05 + 0.6 * luck.x), 0.04 + 0.20 * luck.y);
		float run = dot(rel, way);
		float head = since * 0.46;
		float tail = saturate((run - head + 0.17) / 0.17) * step(run, head) * step(0.0, run);
		float thin = length(rel - way * run) * 1440.0;
		c += vec3(0.85, 0.92, 1.0) * tail * tail * exp(-thin * thin * 0.35) * smoothstep(1.0, 0.55, since) * step(since, 1.0) * n;
	}

	if (u_moon > 0.0) {
		vec2 at = moonPlace();
		float r = mix(0.018, 0.075, u_moonsize);
		vec2 q = vec2(x - at.x, e - at.y) / r;
		float d = length(q);
		float up = smoothstep(-0.03, 0.06, at.y) * mix(0.10, 1.0, n);
		float z = sqrt(saturate(1.0 - d * d));
		float face = 0.80 + 0.34 * (fbm(q * 1.7 + 3.0 + SEED) - 0.5) - 0.24 * smoothstep(0.50, 0.70, fbm(q * 1.1 + 11.0));
		float light = smoothstep(-0.05, 0.35, dot(vec3(q, z), vec3(0.62, 0.30, 0.72)));
		float disc = smoothstep(1.0 + 1.5 / (r * HIGH), 1.0 - 1.5 / (r * HIGH), d);
		c += vec3(0.50, 0.60, 0.85) * (0.22 * exp(-max(d - 1.0, 0.0) * 0.9) + 0.10 * exp(-max(d - 1.0, 0.0) * 0.22)) * up * u_moon * (1.0 - disc);
		c = mix(c, c * 0.6 + vec3(0.98, 0.96, 0.90) * face * light * (0.45 + 0.75 * u_moon), disc * up);
	}

	if (u_sun > 0.0) {
		vec2 at = sunPlace();
		float d = length(vec2(x - at.x, e - at.y));
		float r = mix(0.016, 0.070, u_sunsize);
		float up = smoothstep(-r * 1.5, r, at.y) * (1.0 - n);
		vec3 tint = mix(vec3(1.0, 0.66, 0.40), vec3(1.0, 0.97, 0.88), smoothstep(0.02, 0.30, at.y));
		c += tint * (0.62 * exp(-max(d - r, 0.0) * 13.0) + 0.22 * exp(-max(d - r, 0.0) * 4.0)) * up * u_sun * (1.0 - 0.45 * skyMid().g);
		c = mix(c, min(tint * 1.25 + 0.06, vec3(1.0, 1.0, 1.0)), smoothstep(r + 1.5 / HIGH, r - 1.5 / HIGH, d) * up);
	}

	gl_FragColor = vec4(saturate(c + grain(v_TexCoord)), 1.0);
}
"""

PLANET = """uniform float u_size; // {"material":"size","label":"Size","default":0.5,"range":[0,1]}
uniform float u_ring; // {"material":"ring","label":"Ring","default":0.5,"range":[0,1]}
uniform float u_x; // {"material":"x","label":"Place from the left","default":0.7,"range":[0,1]}
uniform float u_y; // {"material":"y","label":"Place from the top","default":0.3,"range":[0,1]}
uniform float u_speed; // {"material":"speed","label":"Speed","default":1,"range":[0,3]}
uniform vec3 u_color; // {"material":"color","label":"Color","type":"color","default":"0.85 0.62 0.48"}
TOOLBOX
#define SUN vec3(-0.790, 0.260, 0.555)

float noise1(float p) { return noise(vec2(p, 3.7 + SEED)); }

float ringDensity(float r) {
	float d = 0.45 * noise1(r * 13.0 + 3.0) + 0.35 * noise1(r * 31.0) + 0.20 * noise1(r * 62.0);
	d = mix(0.22, 1.0, smoothstep(0.22, 0.66, d));
	d *= 1.0 - 0.94 * (smoothstep(1.815, 1.83, r) - smoothstep(1.872, 1.887, r));
	return d * smoothstep(1.30, 1.36, r) * (1.0 - smoothstep(2.13, 2.15, r)) * u_ring;
}

void main() {
	float r = mix(0.05, 0.36, u_size);
	vec2 q = (vec2(v_TexCoord.x * ASPECT, v_TexCoord.y) - vec2(u_x * ASPECT - u_look * 0.006, u_y)) / r;
	q.y = -q.y;
	vec3 axis = normalize(vec3(0.30, 0.90, 0.31));
	vec3 side = normalize(cross(axis, vec3(0.0, 0.0, 1.0)));
	vec3 col = vec3(0.0, 0.0, 0.0);
	float alpha = 0.0;
	float far = dot(q, q);
	float edge = 2.0 / (r * HIGH);

	if (far < 1.0 + edge * 2.0) {
		vec3 p = vec3(q, sqrt(max(1.0 - far, 0.0)));
		vec3 n = normalize(p);
		float lat = asin(clamp(dot(n, axis), -1.0, 1.0));
		vec3 flat3 = n - axis * dot(n, axis);
		float lon = atan2(dot(flat3, cross(side, axis)), dot(flat3, side));
		vec2 round2 = vec2(cos(lon), sin(lon)) * cos(lat) * 1.6;
		float t = g_Time * 0.004 * u_speed;
		float wave = fbm(vec2(lat * 5.0, 0.0) + round2 + SEED + t) - 0.5;
		float bands = fbm(vec2(lat * 9.0 + wave * 2.6, SEED + wave));
		float swirl = fbm(round2 * 3.0 + vec2(wave * 4.0 - t * 3.0, lat * 14.0));
		vec3 base = mix(u_color * vec3(0.40, 0.30, 0.36), u_color, smoothstep(0.28, 0.62, bands));
		base = mix(base, min(u_color * 1.35 + 0.12, vec3(1.0, 1.0, 1.0)), smoothstep(0.50, 0.72, swirl * 0.6 + bands * 0.45));
		float light = dot(n, SUN);
		col = base * base * 1.5 * smoothstep(-0.10, 0.85, light) * mix(vec3(1.0, 0.45, 0.38), vec3(1.0, 0.98, 0.95), smoothstep(0.0, 0.42, light));
		col *= 0.5 + 0.5 * sqrt(saturate(n.z));
		float hit = -dot(p, axis) / dot(SUN, axis);
		col *= 1.0 - 0.72 * ringDensity(length(p + SUN * hit)) * step(0.0, hit);
		float rim = pow(1.0 - saturate(n.z), 3.0);
		col += rim * smoothstep(-0.25, 0.7, light) * mix(u_color, vec3(1.0, 1.0, 1.0), 0.3) * 0.5 + base * vec3(0.014, 0.016, 0.034);
		col = pow(saturate(col), vec3(0.78, 0.78, 0.78));
		alpha = smoothstep(1.0 + edge, 1.0 - edge, sqrt(far));
	}

	if (u_ring > 0.0) {
		vec3 p = vec3(q, -(q.x * axis.x + q.y * axis.y) / axis.z);  // the ring lies flat around the axis
		float d = length(p);
		float a = ringDensity(d) * 0.9 * (p.z < 0.0 ? smoothstep(0.99, 1.01, sqrt(far)) : 1.0);
		float along = dot(p, SUN);
		float shadow = along < 0.0 ? smoothstep(0.93, 1.03, sqrt(max(d * d - along * along, 0.0))) : 1.0;
		vec3 tone = mix(u_color * 0.55, min(u_color + 0.12, vec3(1.0, 1.0, 1.0)), noise1(d * 22.0 + 8.0)) * mix(0.05, 1.0, shadow);
		col = mix(col, tone, a / max(a + alpha * (1.0 - a), 0.001));
		alpha = a + alpha * (1.0 - a);
	}

	// by day the air in front of it is bright
	float e = HORIZON - v_TexCoord.y;
	float veil = byHour(vec3(0.0, 0.0, 0.0), vec3(0.25, 0.0, 0.0), vec3(0.55, 0.0, 0.0), vec3(0.12, 0.0, 0.0)).x;
	veil = saturate(veil + (0.9 - veil) * exp(-max(e, 0.0) * 10.0));
	gl_FragColor = vec4(mix(saturate(col), skyColor(v_TexCoord.x * ASPECT, max(e, 0.0)), veil), alpha * step(0.0, e));
}
"""

AURORA = """uniform float u_amount; // {"material":"amount","label":"Aurora","default":0.5,"range":[0,1]}
uniform float u_size; // {"material":"size","label":"Height","default":0.5,"range":[0,1]}
uniform float u_speed; // {"material":"speed","label":"Speed","default":1,"range":[0,3]}
uniform vec3 u_color; // {"material":"color","label":"Color","type":"color","default":"0.25 0.95 0.60"}
TOOLBOX
void main() {
	float x = v_TexCoord.x * ASPECT + u_look * 0.006;
	float e = HORIZON - v_TexCoord.y;
	float n = nightness();
	vec3 sum = vec3(0.0, 0.0, 0.0);
	float strong = 0.0;
	if (n > 0.02 && e > 0.0) {
		float t = g_Time * u_speed;
		for (int i = 0; i < 3; i++) {
			float k = float(i);
			float bend = fbm(vec2(x * 1.1 + k * 5.3 + t * 0.012, k * 3.1 + SEED + t * 0.009));
			float foot = HORIZON * (0.22 + 0.17 * k) + (bend - 0.5) * 0.42;
			float h = e - foot;
			float fold = x * 2.2 + bend * 5.0 + k * 9.0;  // the curtain's own length, so that its rays bunch up in the folds
			float rays = 0.35 + 0.65 * noise(vec2(fold * 13.0 + t * 0.10, t * 0.16 + k)) * (0.5 + noise(vec2(fold * 37.0 - t * 0.13, 2.0)));
			float parts = smoothstep(0.15, 0.80, noise(vec2(fold * 0.75 - t * 0.02, t * 0.03 + k * 7.0)));
			float tall = mix(0.07, 0.24, u_size) * (0.7 + 0.6 * rays);
			float a = smoothstep(-0.012, 0.016, h) * exp(-max(h, 0.0) / tall) * rays * parts * (1.0 - 0.22 * k);
			sum += mix(u_color, u_color.brg * vec3(0.95, 0.55, 1.0), smoothstep(0.02, 0.22, h)) * a;
			strong += a;
		}
	}
	float alpha = saturate(strong * 1.1 * u_amount * 1.6) * n * smoothstep(0.0, 0.10, e);
	gl_FragColor = vec4(saturate(sum / max(strong, 0.001) * 1.15), alpha * 0.85);
}
"""

CLOUDS = """uniform float u_amount; // {"material":"amount","label":"Clouds","default":0.5,"range":[0,1]}
uniform float u_size; // {"material":"size","label":"Size","default":0.5,"range":[0,1]}
uniform float u_speed; // {"material":"speed","label":"Speed","default":1,"range":[0,3]}
TOOLBOX
float thick(vec2 q) {
	float w = fbm(q * 0.55 + SEED);
	return fbm(vec2(q.x * 0.85, q.y) + w * 1.25 + SEED * 1.7);
}

void main() {
	float x = v_TexCoord.x * ASPECT + u_look * 0.010;
	float e = HORIZON - v_TexCoord.y;
	vec4 c = vec4(0.0, 0.0, 0.0, 0.0);
	if (e > 0.0 && u_amount > 0.0) {
		float n = nightness();
		vec2 q = vec2((x - ASPECT * 0.5) * 0.62, 1.0) / (e + 0.15) * mix(1.9, 0.75, u_size);  // they lie flat above the land
		q += vec2(g_Time * 0.0105, g_Time * 0.0022) * u_speed;
		float low = mix(0.58, 0.31, u_amount);
		float d = smoothstep(low, low + 0.24, thick(q));
		vec2 at = lightPlace();
		vec2 way = normalize(vec2(at.x - x, max(at.y, 0.05) - e) + 0.0001);
		float before = smoothstep(low, low + 0.34, thick(q + vec2(way.x, -way.y) * 0.22));  // what stands between it and the light
		float lit = exp(-before * 1.7) * (0.55 + 0.45 * (1.0 - d * 0.6));
		vec3 shade = mix(mix(skyMid(), skyLow(), 0.40), ground(), 0.22);
		vec3 col = mix(shade, cloudLight(), saturate(lit * 1.25));
		float close = exp(-length(vec2(at.x - x, at.y - e)) * 3.4);
		col += cloudLight() * close * (1.0 - d) * 0.8 * mix(1.0, 0.35, n);
		col = mix(air(), col, smoothstep(0.0, 0.22, e));
		c = vec4(saturate(col), d * smoothstep(0.01, 0.15, e) * mix(0.92, 0.80, n));
	}
	gl_FragColor = c;
}
"""

MOUNTAINS = """uniform float u_depth; // {"material":"depth","label":"Nearness","default":0.5,"range":[0,1]}
uniform float u_amount; // {"material":"amount","label":"Height","default":0.5,"range":[0,1]}
uniform float u_size; // {"material":"size","label":"Width","default":0.5,"range":[0,1]}
uniform float u_snow; // {"material":"snow","label":"Snow","default":0.3,"range":[0,1]}
TOOLBOX
float ridge(float x, float row) {
	float range = mix(0.24, 1.0, smoothstep(0.18, 0.82, noise(vec2(x * 0.62, row + 3.3))));  // high ranges and low passes
	float v = 0.30 * noise(vec2(x * 1.35, row + 5.9));
	float a = 0.36;
	x *= 1.45;
	for (int i = 0; i < 6; i++) {
		float n = 1.0 - abs(2.0 * noise(vec2(x, row + float(i) * 7.7)) - 1.0);
		v += a * n * n;
		a *= 0.50;
		x *= 2.1;
	}
	return v * range;
}

float top(float x) {
	float wide = mix(2.7, 1.0, u_size) * mix(0.9, 1.5, u_depth);
	return mix(0.030, -0.012, u_depth) + mix(0.10, 0.62, u_amount) * mix(1.0, 0.36, u_depth) * HORIZON / 0.62 * ridge(x * wide + SEED + u_depth * 37.0, u_depth * 53.0);
}

float rough(vec2 p) {
	float v = 0.0;
	float a = 0.5;
	for (int i = 0; i < 4; i++) {
		v += a * abs(2.0 * noise(p) - 1.0);
		p = turn(p);
		a *= 0.5;
	}
	return v;
}

void main() {
	float x = v_TexCoord.x * ASPECT + u_look * mix(0.010, 0.030, u_depth);
	float e = HORIZON - v_TexCoord.y;
	float h = top(x);
	float px = 1.0 / HIGH;
	float seen = smoothstep(-px, px, h - e);
	vec3 col = vec3(0.0, 0.0, 0.0);
	if (seen > 0.0) {
		float n = nightness();
		vec3 low = air();
		vec3 dark = ground();
		float below = h - e;
		float side = clamp((lightPlace().x - x) * 2.5, -1.0, 1.0);

		// the faces of the rock: folds that run down from the ridge, bright where they turn to the light
		vec2 q = vec2(x * 9.0, below * 11.0) * mix(1.0, 1.5, u_depth);
		q.x += (noise(vec2(x * 7.0, below * 6.0 + SEED)) - 0.5) * 1.8;
		float a = rough(q);
		float face = saturate(0.45 + (rough(q + vec2(0.10 * side, -0.05)) - a) * 2.6);
		float slope = (top(x + 0.006) - top(x - 0.006)) / 0.012;
		face = mix(face, saturate(0.5 - slope * side * 0.8), 0.35 * exp(-below * 9.0));
		vec3 light = mix(cloudLight(), low, 0.35);
		col = mix(dark * mix(1.15, 0.8, u_depth), mix(dark, light, mix(0.42, 0.26, n)), face);

		float snow = saturate(u_snow + 0.15 * season(0.0) + 0.10 * season(2.0) + 0.55 * season(3.0));
		float line0 = mix(0.46, 0.05, snow) * HORIZON;
		float cover = smoothstep(line0, line0 + 0.07, e + (a - 0.35) * 0.16) * step(0.001, snow);
		col = mix(col, mix(mix(dark, skyMid(), 0.6), light * 1.04, saturate(face * 1.5)), cover * 0.92);

		// air between here and there
		float mist = exp(-max(e, 0.0) * mix(9.0, 24.0, u_depth)) * (0.75 + 0.5 * (fbm(vec2(x * 3.0 + g_Time * 0.010, e * 22.0 - g_Time * 0.004)) - 0.5));
		col = mix(col, low, mix(0.66, 0.10, u_depth));
		col = mix(col, low, saturate(mist * mix(0.95, 0.45, u_depth)));
		vec3 land = mix(dark, low, 0.30 * exp(min(e, 0.0) * 7.0)) * (0.86 + 0.28 * fbm(vec2(x * 2.0, e * 9.0)));
		land = mix(land, snowLight() * (0.80 + 0.30 * fbm(vec2(x * 3.0, e * 14.0))), season(3.0) * 0.75);
		col = mix(col, land, smoothstep(0.02, -0.10, e) * u_depth);  // the land in front, without water
	}
	gl_FragColor = vec4(saturate(col + grain(v_TexCoord)), seen);
}
"""

FOREST = """uniform float u_amount; // {"material":"amount","label":"Trees","default":0.6,"range":[0,1]}
uniform float u_size; // {"material":"size","label":"Tree height","default":0.5,"range":[0,1]}
uniform float u_foot; // {"material":"foot","label":"Foot of the trees","default":0.6,"range":[0,1.1]}
uniform float u_speed; // {"material":"speed","label":"Wind","default":1,"range":[0,3]}
TOOLBOX
void main() {
	float screen = v_TexCoord.x * ASPECT;
	float y = v_TexCoord.y;
	float px = 1.0 / HIGH;
	float tallest = mix(0.025, 0.42, u_size * u_size);
	vec3 dark = ground();
	vec3 low = air();
	vec4 c = vec4(0.0, 0.0, 0.0, 0.0);
	for (int row = 0; row < 3; row++) {
		float near = float(row) * 0.5;
		float tall = tallest * mix(0.55, 1.0, near);
		float x = screen + u_look * (0.012 + 0.10 * tall) + float(row) * 3.71 + SEED;
		float foot = u_foot - (1.0 - near) * tallest * 0.16 + (noise(vec2(x * 1.3, float(row) * 9.0)) - 0.5) * tallest * 0.35;
		float cells = 1.0 / (tall * mix(0.34, 0.20, u_amount));
		float i = floor(x * cells);
		float inside = smoothstep(-px, px, y - foot);
		float gold = 0.0;
		float white = 0.0;
		for (int k = -2; k <= 2; k++) {
			vec2 luck = hash22(vec2(i + float(k), 3.0 + float(row) * 17.0));
			float high = tall * (0.45 + 0.55 * luck.x) * step(luck.y, 0.35 + 0.65 * u_amount);
			float t = (foot + tall * 0.04 - y) / max(high, 0.0001);  // 0 at the foot, 1 at the tip
			if (t > 0.0 && t < 1.0) {
				float sway = sin(g_Time * (0.7 + luck.x) * u_speed + luck.y * 30.0 + x * 2.0) * 0.010 * t * t * high * u_speed;
				float middle = (i + float(k) + 0.5 + (luck.y - 0.5) * 0.7) / cells + sway;
				float off = abs(x - middle);
				float tier = frac(t * (6.0 + 4.0 * luck.x) + (x > middle ? 0.37 : 0.0));
				float wide = high * 0.20 * (1.0 - t) * (0.42 + 0.58 * tier) + high * 0.006;
				wide *= 0.82 + 0.36 * hash21(floor(vec2(x, y) * HIGH / 3.0));  // needles
				float tree = smoothstep(-px, px, wide - off);
				inside = max(inside, tree);
				gold = max(gold, tree * step(hash21(vec2(i + float(k), 41.0 + float(row) * 5.0)), 0.38));
				white = max(white, tree * smoothstep(0.55, 0.95, tier) * smoothstep(0.30, 0.65, hash21(floor(vec2(x, y) * HIGH / 4.0) + 7.0)));
			}
		}
		vec3 col = mix(dark * mix(1.0, 0.55, near), low, mix(0.18, 0.03, near));
		col = mix(col, low, saturate(smoothstep(-tall * 0.9, tall * 0.25, y - foot) * mix(0.18, 0.05, near)));
		float lit = lightness() * mix(0.75, 0.40, near);
		col = mix(col, vec3(0.34, 0.58, 0.18) * lit, (0.30 + 0.25 * gold) * season(0.0));
		col = mix(col, vec3(0.80, 0.47, 0.12) * lit, gold * season(2.0) * mix(0.85, 0.55, near));
		col = mix(col, snowLight() * mix(0.95, 0.70, near), white * season(3.0) * 0.85);
		c = vec4(mix(c.rgb, col, inside), max(c.a, inside));
	}
	gl_FragColor = vec4(saturate(c.rgb), c.a);
}
"""

RIPPLE_VERTEX = """uniform mat4 g_EffectTextureProjectionMatrixInverse;
uniform vec2 g_PointerPosition;
uniform vec2 g_PointerPositionLast;
attribute vec3 a_Position;
attribute vec2 a_TexCoord;
varying vec2 v_TexCoord;
varying vec4 v_Pointer;

void main() {
	gl_Position = vec4(a_Position, 1.0);
	v_TexCoord = a_TexCoord;
	vec4 now = mul(vec4(g_PointerPosition.x * 2.0 - 1.0, 1.0 - g_PointerPosition.y * 2.0, 0.0, 1.0), g_EffectTextureProjectionMatrixInverse);
	vec4 last = mul(vec4(g_PointerPositionLast.x * 2.0 - 1.0, 1.0 - g_PointerPositionLast.y * 2.0, 0.0, 1.0), g_EffectTextureProjectionMatrixInverse);
	v_Pointer = vec4(now.xy / now.w, last.xy / last.w) * vec4(0.5, -0.5, 0.5, -0.5) + 0.5;
}
"""

# the simulated patch of water: x from -4.8 to 4.8, distance from 1 (bottom of the screen) to 6.4
RIPPLES = """varying vec2 v_TexCoord;
varying vec4 v_Pointer;
uniform sampler2D g_Texture0; // {"hidden":true}
uniform float g_Time;
uniform float g_Frametime;
uniform vec4 g_PointerState;
uniform float u_hour; // {"material":"hour","label":"Hour","default":19,"range":[0,24]}
uniform float u_mouse; // {"material":"mouse","label":"Mouse ripples","default":0.5,"range":[0,1]}
uniform float u_drops; // {"material":"drops","label":"Drops","default":0.2,"range":[0,1]}
uniform float u_season; // {"material":"season","label":"Season","default":1,"range":[0,4]}
TOOLBOX
#define TEXEL vec2(1.0 / 1280.0, 1.0 / 720.0)

vec2 wave(vec2 uv) { return texSample2D(g_Texture0, uv).xy; }

vec2 onWater(vec2 uv) {
	float z = (1.0 - HORIZON) / max(uv.y - HORIZON, 0.02);
	return vec2((uv.x - 0.5) * ASPECT * z, z);
}

void main() {
	vec2 uv = v_TexCoord;
	vec2 at = vec2((uv.x - 0.5) * 9.6, 1.0 + uv.y * 5.4);
	float dt = min(g_Frametime, 0.04) / 3.0;  // this pass runs three times a frame
	vec2 s = wave(uv);  // height, and how fast it changes
	float sides = wave(uv + vec2(TEXEL.x, 0.0)).x + wave(uv - vec2(TEXEL.x, 0.0)).x + wave(uv + vec2(0.0, TEXEL.y)).x + wave(uv - vec2(0.0, TEXEL.y)).x;
	float corners = wave(uv + TEXEL).x + wave(uv - TEXEL).x + wave(uv + vec2(TEXEL.x, -TEXEL.y)).x + wave(uv + vec2(-TEXEL.x, TEXEL.y)).x;
	float bend = (4.0 * sides + corners - 20.0 * s.x) / 6.0;
	s.y += (bend * 1600.0 - 0.35 * s.x) * dt;

	if (v_Pointer.y > HORIZON + 0.02 && v_Pointer.w > HORIZON + 0.02 && v_Pointer.y < 1.0) {
		vec2 a = onWater(v_Pointer.zw);
		vec2 b = onWater(v_Pointer.xy);
		vec2 way = b - a;
		float far = length(way);
		float k = saturate(dot(at - a, way) / max(far * far, 0.000001));
		float r = 0.030 + 0.014 * b.y;
		float d = length(at - a - way * k) / r;
		s.x -= exp(-d * d) * min(far, 0.12) * 0.20 * u_mouse;  // the surface itself, not its speed, so that it answers at once
		float tap = length(at - b) / (r * 1.1);
		s.x = mix(s.x, min(s.x, -0.09 * u_mouse), exp(-tap * tap) * saturate(g_PointerState.z));
	}

	for (int i = 0; i < 12; i++) {
		float n = float(i);
		float period = mix(4.3 + n * 1.37, 0.5 + n * 0.11, u_drops * u_drops);
		float turnNo = floor(g_Time / period + n * 0.37);
		float since = (g_Time / period + n * 0.37 - turnNo) * period;
		vec2 h = hash22(vec2(turnNo - floor(turnNo / 4096.0) * 4096.0, n * 17.3));
		float z = 1.15 + 3.6 * h.y * h.y;
		float d = length(at - vec2((h.x - 0.5) * 1.8 * z, z)) / (0.030 + 0.008 * z);
		s.y -= exp(-d * d) * step(since, 0.10) * step((n + 0.5) / 12.0, u_drops * 1.4) * 9.0 * dt;
	}

	vec2 edge = min(uv, 1.0 - uv);
	s.y *= exp(-dt * mix(9.0, 0.55, smoothstep(0.0, 0.05, min(edge.x, edge.y))));
	s.x += s.y * dt;
	gl_FragColor = vec4(clamp(s.x, -0.2, 0.2), clamp(s.y, -3.0, 3.0), 0.0, 1.0);
}
"""

WATER_VERTEX = """uniform mat4 g_ModelViewProjectionMatrix;
uniform mat4 g_EffectModelViewProjectionMatrix;
attribute vec3 a_Position;
attribute vec2 a_TexCoord;
varying vec2 v_TexCoord;
varying vec3 v_Screen;

void main() {
	gl_Position = mul(vec4(a_Position, 1.0), g_ModelViewProjectionMatrix);
	v_TexCoord = a_TexCoord;
	v_Screen = mul(vec4(a_Position, 1.0), g_EffectModelViewProjectionMatrix).xyw;
#ifdef HLSL
	v_Screen.y = -v_Screen.y;
#endif
}
"""

WATER = """varying vec3 v_Screen;
uniform sampler2D g_Texture1; // {"hidden":true}
uniform sampler2D g_Texture2; // {"hidden":true,"default":"_rt_FullFrameBuffer"}
uniform float u_amount; // {"material":"amount","label":"Wind","default":0.4,"range":[0,1]}
uniform float u_speed; // {"material":"speed","label":"Speed","default":1,"range":[0,3]}
uniform vec3 u_color; // {"material":"color","label":"Color","type":"color","default":"0.5 0.5 0.5"}
TOOLBOX
vec2 slope(vec2 p) {
	vec2 i = floor(p);
	vec2 f = p - i;
	vec2 u = f * f * f * (f * (f * 6.0 - 15.0) + 10.0);
	vec2 d = 30.0 * f * f * (f * (f - 2.0) + 1.0);
	float a = hash21(i);
	float b = hash21(i + vec2(1.0, 0.0));
	float c = hash21(i + vec2(0.0, 1.0));
	float e = hash21(i + vec2(1.0, 1.0));
	return d * vec2(mix(b - a, e - c, u.y), mix(c - a, e - b, u.x));
}

// small waves; those too fine to see at this distance fade away
vec2 waves(vec2 p, float footprint) {
	vec2 sum = vec2(0.0, 0.0);
	float f = 2.6;
	float a = 0.030;
	float t = g_Time * u_speed;
	for (int i = 0; i < 5; i++) {
		float n = float(i);
		vec2 stretch = vec2(f, f * 2.3);
		float seen = 1.0 / (1.0 + pow(stretch.y * footprint * 2.6, 2.0));
		sum += slope(p * stretch + vec2(t * (0.22 + 0.05 * n) + n * 13.1, t * (0.30 + 0.09 * n))) * vec2(1.0, 1.6) * a * seen;
		sum += slope(p * stretch * 1.17 + vec2(n * 5.7 - t * (0.26 + 0.04 * n), t * (0.20 + 0.07 * n))) * vec2(1.0, 1.6) * a * seen;
		f *= 2.05;
		a *= 0.62;
	}
	return sum;
}

void main() {
	float y = v_TexCoord.y;
	vec4 c = vec4(0.0, 0.0, 0.0, 0.0);
	if (y > HORIZON - 0.002) {
		float below = max(y - HORIZON, 0.0005);
		float z = (1.0 - HORIZON) / below;
		vec2 at = vec2((v_TexCoord.x - 0.5) * ASPECT * z, z);
		float n0 = nightness();

		float gust = smoothstep(0.30, 0.75, fbm(vec2(at.x * 0.35 + g_Time * 0.03 * u_speed, at.y * 0.55 + g_Time * 0.05 * u_speed)));
		vec2 small = waves(at, z * z / ((1.0 - HORIZON) * HIGH)) * (0.25 + 1.5 * gust) * (0.12 + 1.9 * u_amount);
		vec2 uv = vec2(at.x / 9.6 + 0.5, (z - 1.0) / 5.4);
		vec2 t = vec2(1.0 / 1280.0, 1.0 / 720.0);
		vec2 edge = min(uv, 1.0 - uv);
		float inside = smoothstep(0.0, 0.08, min(edge.x, min(1.0 - uv.y, 1.0)));
		vec2 big = vec2(texSample2D(g_Texture1, uv + vec2(t.x, 0.0)).x - texSample2D(g_Texture1, uv - vec2(t.x, 0.0)).x,
		                texSample2D(g_Texture1, uv + vec2(0.0, t.y)).x - texSample2D(g_Texture1, uv - vec2(0.0, t.y)).x) / 0.015 * inside;
		vec2 n = small + clamp(big, vec2(-0.6, -0.6), vec2(0.6, 0.6)) * 0.62;

		// what the water mirrors: the picture above the horizon, smeared downwards like on a real lake
		vec2 screen = v_Screen.xy / v_Screen.z * 0.5 + 0.5;
		float line0 = screen.y - (y - HORIZON);
		float smear = 0.006 + 0.045 * smoothstep(0.0, 0.30, below) * (0.2 + 1.3 * u_amount) + 0.012 * gust;
		float jitter = hash21(v_TexCoord * 1871.0 + frac(g_Time * 7.0));
		vec3 mirror = vec3(0.0, 0.0, 0.0);
		for (int i = 0; i < 12; i++) {
			float k = (float(i) + jitter) / 12.0 - 0.5;
			float up = below + n.y * 0.55 + k * smear;
			float aside = frac(jitter * 5.31 + float(i) * 0.618) - 0.5;  // soft sideways, so that stars do not draw scratches
			vec2 from = vec2(screen.x + n.x * 0.16 + k * n.x * 0.05 + aside * 0.0055 * smoothstep(0.02, 0.25, below), line0 - max(abs(up), 0.0015));
			mirror += texSample2D(g_Texture2, clamp(from, vec2(0.001, 0.001), vec2(0.999, 0.999))).rgb;
		}
		mirror /= 12.0;
		mirror += mirror * mirror * mix(0.06, 0.60, n0);  // lights shine further than a screen can show

		vec3 deep = mix(ground(), skyTop(), 0.35) * u_color * 1.6;
		float shine = saturate(mix(0.93, 0.56, pow(saturate(below / 0.38), 0.75)) - n.y * 1.5);
		vec3 col = mix(deep, mirror, shine) * mix(vec3(1.0, 1.0, 1.0), u_color * 2.0, 0.35);

		// ripple edges catch the low light, and the sun draws a glittering road
		float glint = saturate(-n.y * 2.0 - n.x * 1.2 - 0.05);
		col += skyLow() * glint * glint * 0.55 * (1.0 - 0.55 * n0);
		vec2 lamp = lightPlace();
		float road = exp(-pow((v_TexCoord.x * ASPECT - lamp.x) / (0.035 + below * 0.40), 2.0)) * smoothstep(-0.02, 0.05, lamp.y);
		float spark = smoothstep(0.10, 0.34, abs(n.x) + abs(n.y) * 0.6) * smoothstep(0.35, 0.95, hash21(floor(at * vec2(60.0, 26.0)) + floor(g_Time * 6.0)));
		col += mix(cloudLight(), vec3(1.0, 1.0, 1.0), 0.3) * road * spark * mix(0.85, 0.30, n0);

		col = mix(col, air(), exp(-below * 75.0) * 0.45);
		c = vec4(saturate(col + (jitter - 0.5) / 200.0), smoothstep(-0.0007, 0.0007, y - HORIZON));
	}
	gl_FragColor = c;
}
"""

FOG = """uniform float u_amount; // {"material":"amount","label":"Fog","default":0.5,"range":[0,1]}
uniform float u_size; // {"material":"size","label":"Height","default":0.5,"range":[0,1]}
uniform float u_speed; // {"material":"speed","label":"Speed","default":1,"range":[0,3]}
uniform float u_y; // {"material":"y","label":"Place from the top","default":0.62,"range":[0,1]}
TOOLBOX
void main() {
	float x = v_TexCoord.x * ASPECT + u_look * 0.035;
	float e = u_y - v_TexCoord.y;
	float t = g_Time * u_speed;
	float tall = mix(0.05, 0.40, u_size);
	float a = fbm(vec2(x * 1.5 - t * 0.020, e * 5.0 + t * 0.005) + SEED);
	float b = fbm(vec2(x * 2.7 + t * 0.013, e * 8.0 - t * 0.004) + a * 0.9 + 4.0);
	float band = exp(-e * e / (tall * tall) * (e > 0.0 ? 1.6 : 0.8));
	float alpha = band * (0.25 + 1.15 * smoothstep(0.30, 0.72, b)) * u_amount * (1.0 + 0.5 * season(2.0) + 0.2 * season(3.0));
	vec3 col = mix(air(), cloudLight(), 0.22 * smoothstep(0.45, 0.75, a));
	gl_FragColor = vec4(saturate(col + grain(v_TexCoord)), saturate(alpha) * 0.94);
}
"""

RAIN = """uniform float u_amount; // {"material":"amount","label":"Rain","default":0.5,"range":[0,1]}
uniform float u_size; // {"material":"size","label":"Length","default":0.5,"range":[0,1]}
uniform float u_speed; // {"material":"speed","label":"Speed","default":1,"range":[0,3]}
uniform float u_wind; // {"material":"wind","label":"Wind","default":0.2,"range":[-1,1]}
TOOLBOX
void main() {
	float y = v_TexCoord.y;
	float t = (g_Time - floor(g_Time / 1000.0) * 1000.0) * u_speed;
	float sum = 0.0;
	for (int i = 0; i < 4; i++) {
		float near = float(i) / 3.0;
		float x = v_TexCoord.x * ASPECT + u_look * 0.04 * near - y * u_wind * 0.35 + float(i) * 3.17;
		float columns = mix(150.0, 34.0, near);
		float column = floor(x * columns);
		float luck = hash21(vec2(column, float(i) * 7.0 + 1.0));
		float fall = y * mix(5.0, 1.6, near) / mix(0.6, 1.6, u_size) - t * mix(3.4, 2.5, near) * (0.85 + 0.3 * luck) + luck * 19.0;
		float f = frac(fall);
		float on = step(1.0 - 0.55 * u_amount, hash21(vec2(column, floor(fall) + float(i) * 31.0)));
		float across = (frac(x * columns) - 0.5) / columns * HIGH;  // in pixels
		float thin = exp(-across * across / mix(0.30, 1.6, near));
		sum += on * smoothstep(0.35, 0.98, f) * smoothstep(1.0, 0.985, f) * thin * mix(0.30, 0.46, near);
	}
	vec3 col = mix(air(), vec3(0.86, 0.92, 1.0), mix(0.55, 0.30, nightness()));
	gl_FragColor = vec4(col, saturate(sum) + 0.10 * u_amount * smoothstep(0.0, 1.0, fbm(vec2(v_TexCoord.x * 2.0 - t * 0.05, y * 1.2))));
}
"""

SNOW = """uniform float u_amount; // {"material":"amount","label":"Snowfall","default":0.5,"range":[0,1]}
uniform float u_size; // {"material":"size","label":"Flake size","default":0.5,"range":[0,1]}
uniform float u_speed; // {"material":"speed","label":"Speed","default":1,"range":[0,3]}
uniform float u_wind; // {"material":"wind","label":"Wind","default":0.2,"range":[-1,1]}
uniform float u_seasonal; // {"material":"seasonal","label":"Only in winter","default":0,"range":[0,1]}
TOOLBOX
void main() {
	float t = (g_Time - floor(g_Time / 1000.0) * 1000.0) * u_speed;
	float sum = 0.0;
	float amount = u_amount * mix(1.0, smoothstep(0.45, 0.85, season(3.0)), u_seasonal);
	for (int i = 0; i < 6; i++) {
		float near = float(i) / 5.0;
		float cells = mix(34.0, 5.0, sqrt(near));
		float drift = sin(t * 0.35 + float(i) * 1.9) * 0.02 - t * u_wind * mix(0.02, 0.09, near);
		vec2 p = vec2(v_TexCoord.x * ASPECT + u_look * 0.06 * near + drift, v_TexCoord.y - t * mix(0.028, 0.115, near)) * cells + float(i) * 11.3;
		vec2 id = floor(p);
		vec2 luck = hash22(id + float(i) * 5.0);
		vec2 at = 0.22 + 0.56 * luck;
		at.x += sin(t * (0.5 + luck.y) + luck.x * 40.0) * 0.13;
		float r = mix(0.0013, 0.0085, near * near) * mix(0.6, 1.7, u_size) * (0.6 + 0.7 * luck.y);
		float d = length(p - id - at) / cells;
		float soft = mix(0.35, 0.85, near);  // the nearest are out of focus
		sum += smoothstep(r * (1.0 + soft), r * (1.0 - soft), d) * step(hash21(id + 9.0), amount * 0.9) * mix(0.75, 0.42, near);
	}
	vec3 col = mix(mix(skyLow(), cloudLight(), 0.5), vec3(1.0, 1.0, 1.0), mix(0.65, 0.35, nightness()));
	gl_FragColor = vec4(col, saturate(sum));
}
"""

SHADERS = {"sky": SKY, "planet": PLANET, "aurora": AURORA, "clouds": CLOUDS, "mountains": MOUNTAINS, "forest": FOREST, "fog": FOG, "rain": RAIN, "snow": SNOW}

CLOCK = """'use strict';
// Made by build_world. The hour of the scene: the user's clock, or a chosen time. Changes glide.
const FIXED = %s;
let now = -1;

export function update(value) {
	const pick = %s;
	const target = pick in FIXED ? FIXED[pick] : engine.timeOfDay * 24;
	if (now < 0) now = target;
	const way = ((target - now + 36) %% 24) - 12;
	now = (now + way * Math.min(1, engine.frametime * 2) + 24) %% 24;
	return now;
}
"""
LOOK = """'use strict';
// Made by build_world: the view follows the mouse softly.
let x = 0;

export function update(value) {
	x += (Math.max(-1, Math.min(1, input.cursorWorldPosition.x / %d * 2 - 1)) - x) * Math.min(1, engine.frametime * 3);
	return x * %s;
}
"""
TIMES = {"Dawn": 6.6, "Day": 12.5, "Dusk": 18.7, "Night": 23}
SEASONS = {"Spring": 0, "Summer": 1, "Autumn": 2, "Winter": 3}
SOUTH = "Follow the date (south)"
SEASON = """'use strict';
// Made by build_world. The season: 0 spring, 1 summer, 2 autumn, 3 winter, from the date or a chosen one. Changes glide.
const FIXED = %s;
let now = -1, target = 1, last = -99, picked = null;

export function update(value) {
	const pick = %s;
	if (pick in FIXED) target = FIXED[pick];
	else if (pick !== picked || engine.runtime - last > 30) {  // the calendar is looked at twice a minute
		last = engine.runtime;
		const d = new Date(), day = (d - new Date(d.getFullYear(), 0, 1)) / 86400000;
		target = ((day - 20) / 91.31 + 3 + (pick === '%s' ? 2 : 0)) %% 4;  // the middle of winter is 20 January in the north
	}
	picked = pick;
	if (now < 0) now = target;
	const way = ((target - now + 6) %% 4) - 2;
	now = (now + way * Math.min(1, engine.frametime * 3) + 4) %% 4;
	return now;
}
"""


def record(project):
    path = project.dir / FOLDER / "world.json"
    return json.loads(path.read_text("utf-8")) if path.is_file() else {"layers": [], "settings": []}


def clear(project):
    """Take off the world made before. Returns the place of its first layer."""
    old, objects = record(project), project.scene["objects"]
    ours = [o for o in objects if o["id"] in old["layers"] and any(e["file"].startswith("effects/world_") for e in o.get("effects", []))]
    place = objects.index(ours[0]) if ours else 0
    for o in ours:
        objects.remove(o)
    for key in old["settings"]:
        if key in project.properties():
            project.remove_setting(key)
    return place


def build(project, parts, hour, mood, horizon, seed, follow_mouse, settings, season="summer"):
    width, height = project.size
    if any(p["kind"] == k for k in KINDS for p in parts) and len({p["kind"] for p in parts}) != len(parts):
        raise ValueError("Every kind can be there only once.")
    parts = {p["kind"]: {k: v for k, v in p.items() if v is not None} for p in parts or [{"kind": k} for k in USUAL]}

    def get(kind, key, default=0.5):
        return parts[kind].get(key, default) if kind in parts else 0

    def colors(i):
        return ", ".join("vec3({:.3f}, {:.3f}, {:.3f})".format(*time[i]) for time in MOODS[mood])
    toolbox = TOOLBOX % {"horizon": horizon, "aspect": width / height, "height": height, "seed": seed * 13.37 % 97,
                         "sun_x": get("sun", "x") or 0.5, "moon_x": get("moon", "x") or 0.5,
                         **{name: colors(i) for i, name in enumerate(("top", "mid", "low", "cloud", "ground"))}}
    place, layers, wind = clear(project), [], 0.2

    def effect(kind):
        name = f"world_{kind}"
        if kind == "water":
            project.write_passes(name, "World: water", "Water that mirrors the scene and ripples where the mouse goes", [
                {"fragment_shader": RIPPLES.replace("TOOLBOX", toolbox), "vertex_shader": RIPPLE_VERTEX, "writes": "waves", "reads": {"0": "waves"}, "repeat": 3},
                {"fragment_shader": (COMMON + WATER).replace("TOOLBOX", toolbox), "vertex_shader": WATER_VERTEX, "writes": None, "reads": {"0": "previous", "1": "waves"}, "repeat": 1}],
                [{"name": "waves", "shrink": max(1, round(width / 1280)), "holds": "two floats", "keep": True}])
        else:
            project.write_effect(name, f"World: {kind}", f"The {kind} of a world from build_world", (COMMON + SHADERS[kind]).replace("TOOLBOX", toolbox), None)
        return name

    def layer(title, kind, values, name):
        obj = project.add_color(title, "#000000", None, None, None, None)
        obj["parallaxDepth"] = "0 0"
        project.add_effect(obj, name, values, None, None, None)
        project.scene["objects"].remove(obj)
        project.scene["objects"].insert(place + len(layers), obj)
        layers.append(obj)
        made.setdefault(kind, []).append(obj)

    made, seasonal = {}, season != "summer" and "snow" not in parts
    if seasonal:  # snowfall that comes with winter
        parts["snow"] = {"kind": "snow", "amount": 0.35, "size": 0.45}
    for kind in ORDER:
        if kind != "sky" and kind not in parts:
            continue
        name, title = effect(kind), kind.capitalize()
        common = {"amount": get(kind, "amount"), "size": get(kind, "size"), "speed": get(kind, "speed", 1)}
        tint = {"color": parts[kind]["color"]} if kind in parts and "color" in parts[kind] else {}
        if kind == "sky":
            layer("Sky", kind, {"stars": get("stars", "amount"), "sun": get("sun", "amount"), "moon": get("moon", "amount"),
                                "sunsize": get("sun", "size"), "moonsize": get("moon", "size")}, name)
        elif kind == "planet":
            layer(title, kind, {"size": common["size"], "ring": common["amount"], "speed": common["speed"], "x": get(kind, "x", 0.7), "y": get(kind, "y", horizon * 0.45), **tint}, name)
        elif kind == "mountains":
            snow = 0.75 if "snow" in parts else 0.3
            for nearness, label in ((0.0, "Far mountains"), (0.5, "Mountains"), (1.0, "Near hills")):
                layer(label, kind, {"depth": nearness, "amount": common["amount"], "size": common["size"], "snow": snow * (1 - nearness)}, name)
        elif kind == "forest":
            foot = get(kind, "y", horizon + 0.004 if "water" in parts else 0.94)
            layer(title, kind, {**common, "foot": foot, "size": get(kind, "size", 0.3 if "water" in parts else 0.8)}, name)
        elif kind == "water":
            layer(title, kind, {"amount": common["amount"], "speed": common["speed"], "mouse": common["size"], "drops": 0.15 + 0.85 * get("rain", "amount"), **tint}, name)
        elif kind == "fog":
            layer(title, kind, {**common, "y": get(kind, "y", horizon)}, name)
        elif kind in ("rain", "snow"):
            layer(title, kind, {**common, "wind": wind, **({"seasonal": 1} if kind == "snow" and seasonal else {})}, name)
        else:
            layer(title, kind, {**common, **tint}, name)

    keys = []
    if settings:
        choices = ["Follow my clock", *TIMES] if hour is None else ["Chosen time", "Follow my clock", *TIMES]
        keys.append(project.add_setting("Time of day", "choice", None, None, None, 2, choices, None))
        if season != "summer":
            choices = ["Follow the date", SOUTH, *SEASONS]
            keys.append(project.add_setting("Season", "choice", "Follow the date" if season == "follow the date" else season.capitalize(), None, None, 2, choices, None))
        for kind in (*IN_SKY, *ORDER):
            if kind in parts and kind not in ("planet", "mountains", "sun", "moon") and not (kind == "snow" and seasonal):
                title = {"water": "Wind on the water", "forest": "Trees"}.get(kind, kind.capitalize())
                key = project.add_setting(title, "slider", get(kind, "amount"), 0, 1, 2, None, None)
                for o in made["sky" if kind in IN_SKY else kind]:
                    project.bind(key, {"layer": o["id"], "effect_index": 0, "setting": kind if kind in IN_SKY else "amount"})
                keys.append(key)
    fixed = {**TIMES, **({} if hour is None else {"Chosen time": hour})}
    for o in layers:
        at = {"layer": o["id"], "effect_index": 0}
        if settings or hour is None:
            project.script({**at, "setting": "hour"}, CLOCK % (json.dumps(fixed), f"engine.userProperties.{keys[0]}" if settings else "''"))
        else:
            project.set_effect(o, o["effects"][0], o["effects"][0]["file"].split("/")[1], {"hour": hour}, None, None, None)
        if season != "summer":
            if settings or season == "follow the date":
                pick = f"engine.userProperties.{keys[1]}" if settings else "''"
                project.script({**at, "setting": "season"}, SEASON % (json.dumps(SEASONS), pick, SOUTH))
            else:
                project.set_effect(o, o["effects"][0], o["effects"][0]["file"].split("/")[1], {"season": SEASONS[season.capitalize()]}, None, None, None)
        if follow_mouse and o not in made["sky"] + made.get("water", []):
            project.script({**at, "setting": "look"}, LOOK % (width, float(follow_mouse)))
    # the hour, for others that should follow it (living pictures with light 'world'): the setting that picks it, and its fixed times
    clock = {"setting": keys[0] if settings else None, "fixed": fixed if settings or hour is None else {"": hour}}
    files.put(project.dir / FOLDER / "world.json", json.dumps({"layers": [o["id"] for o in layers], "settings": keys, "clock": clock, "season": season}, indent="\t"))
    project.scene["general"]["clearcolor"] = color("#101830") if not isinstance(project.scene["general"].get("clearcolor"), dict) else project.scene["general"]["clearcolor"]
    return layers, keys
