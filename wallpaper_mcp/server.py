"""MCP server that lets an agent make Wallpaper Engine scene wallpapers.

Run: py -3.11 wallpaper_mcp\\server.py   (talks MCP over stdin/stdout)
"""
import functools
import io
import pathlib
import sys
import time
from typing import Annotated, Any, Literal

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from mcp.server.fastmcp import FastMCP, Image as McpImage
from mcp.types import ToolAnnotations
from PIL import ImageOps
from pydantic import BaseModel, Field

import catalog
import check
import depth
import docs
import files
import hints
import history
import lab
import living
import models
import preview
import stage
import world
import project as projects
from project import Project

mcp = FastMCP("wallpaper-engine", log_level="WARNING", instructions="""Makes wallpapers for Wallpaper Engine as editable project folders: 2D and 3D scenes, web pages and videos.
Usual order: create_wallpaper, add layers, set_effect, then preview_wallpaper to see the real result with the app's errors, adjust, and preview again.
Pick the tool by what you want to make:
- a whole landscape with sky, weather and day and night: build_world. A picture behind your own layers: add_image_layer
- a person or animal in a picture that moves (hair, breathing, blinking): split_picture, then add_living_picture. Real depth in a flat picture: add_depth_picture
- the song that is playing: add_music_stage. One value that follows the sound: set_music_response
- a look: set_effect, or write_custom_effect from shader code, in several passes when it must remember earlier frames or blur well
- rain, sparks, magic: add_preset for ready-made ones, write_particle_system for your own. browse_catalog lists effects, presets and particle parts
- motion: animate_setting for keyframes, set_layer_script for logic
- 3D: add_model_layer (built-in shapes, .obj, .glb) and add_light, in a 2D scene or with create_wallpaper kind 'scene_3d'
- a page in HTML, CSS and JavaScript: create_wallpaper kind 'web', then write_file and import_file
- controls for the user: add_user_setting
- anything else the app supports: add_layer, edit_json, write_file and import_file change the project directly; search_reference shows how the app's own projects do it
Before calling a wallpaper finished, look at it with preview_wallpaper's 'area', as small flaws do not show in the small picture, and run test_wallpaper, which shows it hours and days later, with a moving mouse and with music.
Positions in 2D scenes are pixels from the canvas's top-left corner and name the layer's centre; later layers are drawn in front. 3D scenes use world units with y up.
Mask points are fractions (0 to 1) of the layer's own picture, from its top-left corner.
Publishing and setting the desktop wallpaper are left to the user. send_to_editor hands them a copy for the app.""")

READ = dict(readOnlyHint=True, destructiveHint=False, openWorldHint=False)
WRITE = dict(readOnlyHint=False, destructiveHint=False, openWorldHint=False)
WEB = dict(readOnlyHint=True, destructiveHint=False, openWorldHint=True)
REMOVE = dict(readOnlyHint=False, destructiveHint=True, openWorldHint=False)


def tool(title, hints):
    """Register a tool. A tool that may change a wallpaper also keeps what it changed, for change_history."""
    register = mcp.tool(annotations=ToolAnnotations(title=title, **hints), structured_output=False)
    if hints["readOnlyHint"]:
        return register

    def wrap(fn):
        @functools.wraps(fn)
        def run(**args):
            name = args.get("wallpaper")
            before = history.look(name) if isinstance(name, str) and projects.NAME.fullmatch(name) else None
            try:
                out = fn(**args)
            except Exception as e:
                if before:
                    history.record(name, before, fn.__name__, args, failed=str(e)[:300])
                raise
            if before:
                history.record(name, before, fn.__name__, args)
            return out
        return register(run)
    return wrap


Wallpaper = Annotated[str, Field(description="Wallpaper name from create_wallpaper or get_wallpaper")]
Layer = Annotated[str, Field(description="Layer name or id, from get_wallpaper")]
X = Annotated[float | None, Field(description="Pixels from the left edge to the layer's centre. Default: the middle")]
Y = Annotated[float | None, Field(description="Pixels from the top edge to the layer's centre. Default: the middle")]
X3 = Annotated[float | None, Field(description="2D scene: pixels from the left edge. 3D scene: world units. Default: the middle")]
Y3 = Annotated[float | None, Field(description="2D scene: pixels from the top edge. 3D scene: world units, up is positive. Default: the middle")]
Z3 = Annotated[float | None, Field(description="Depth; larger is nearer to the viewer. 2D scene: pixels")]
Name = Annotated[str, Field(min_length=1, max_length=60, description="Layer name")]
File = Annotated[str, Field(min_length=1, max_length=200, description="Path inside the project, e.g. 'shaders/glow.frag'")]
Settings = Annotated[dict[str, Any] | None, Field(description="Setting name to value: a number, a list of numbers, or '#rrggbb' for colors. Names come from browse_catalog")]
Options = Annotated[dict[str, int | str] | None, Field(description="Option name to choice, from browse_catalog")]
Pictures = Annotated[dict[str, str] | None, Field(description="Picture slot name (from browse_catalog) to the full path of an image, e.g. a depth map")]


class Target(BaseModel):
    layer: str | None = Field(None, description="Layer name or id. Leave out for a setting of the whole scene")
    effect_index: int | None = Field(None, ge=0, description="For an effect's setting: its index on the layer")
    setting: str = Field(description="Layer: visible, opacity, scale, brightness, color, text, point_size. Effect: visible or a setting name from browse_catalog. "
                                     "Particle layer: visible, scale, and rate, count, size, speed, lifetime, opacity (multipliers), color. Sound: volume. Light: intensity, radius, color. "
                                     "Scene: bloom, bloom_strength, bloom_threshold, background, ambient, parallax, parallax_amount, camera_shake, shake_amplitude, shake_speed")


class BoundTarget(Target):
    when: str | None = Field(None, description="Only for a choice setting: the choice that switches this on")


class Shape(BaseModel):
    kind: Literal["rectangle", "ellipse", "polygon"]
    points: list[tuple[float, float]] = Field(description="[x, y] fractions of the layer's picture. Two opposite corners for a rectangle or ellipse; 3 or more points for a polygon")
    strength: float = Field(1, ge=0, le=1, description="1 is full effect, 0 cuts a hole in earlier shapes")


class Mask(BaseModel):
    shapes: list[Shape] = Field(default_factory=list, description="Areas where the effect shows, drawn in order")
    image: str | None = Field(None, description="Instead of shapes: full path of a black-and-white image, white where the effect shows")
    feather: float = Field(0.01, ge=0, le=0.2, description="Edge softness as a fraction of the picture's longer side")
    invert: bool = False


class Change(BaseModel):
    path: list[str | int] = Field(description="Keys from the top of the file to the value. In a list, use a number from 0, an item's name, or '-' to append. E.g. ['objects', 'Moon', 'alpha']")
    value: Any = Field(None, description="The new value, any JSON")
    remove: bool = Field(False, description="Remove the key or list item instead")


class Keyframe(BaseModel):
    at: float = Field(ge=0, description="Seconds from the start; for mode 'time of day', the hour (0 to 24)")
    value: float | str | list[float] = Field(description="A number, '#rrggbb', [x, y] for position, [x, y, z] degrees for rotation, or the numbers the setting takes")


class Buffer(BaseModel):
    name: str = Field(description="Lowercase letters, digits and '_'")
    shrink: Literal[1, 2, 4, 8] = Field(1, description="2 is half the layer's width and height, which is four times cheaper")
    holds: Literal["color", "float", "two floats", "one float"] = Field("color", description="color keeps 0 to 1 in 256 steps. The floats keep any number, also negative, for simulations and slow fades")
    keep: bool = Field(False, description="Keep the contents for the next frame. It starts as zeros")


class EffectPass(BaseModel):
    fragment_shader: str = Field(max_length=100_000)
    vertex_shader: str | None = Field(None, max_length=100_000, description="Only when needed. The default passes v_TexCoord (0 to 1)")
    writes: str | None = Field(None, description="Buffer to draw into. Leave out in the last pass, which draws the layer")
    reads: dict[str, str] = Field(default_factory=dict, description="Texture number to what g_Texture<number> shows: a buffer's name, or 'previous' for the layer's picture. Default {'0': 'previous'}")
    repeat: int = Field(1, ge=1, le=40, description="Run this pass several times in a row, e.g. to solve a simulation step")


class Clip(BaseModel):
    seconds: float = Field(6, ge=1, le=20)
    frames_per_second: int = Field(12, ge=2, le=20)
    width: int = Field(800, ge=160, le=1280, description="Width of the clip in pixels")
    format: Literal["webp", "gif"] = Field("webp", description="webp: small, true colors, opens in browsers. gif: opens everywhere, but dark gradients look striped")


class BufferView(BaseModel):
    layer: str
    effect_index: int = Field(0, ge=0)
    buffer: str | None = Field(None, description="Its name, e.g. 'waves' of your own effect. A wrong or missing name returns the list")


class SpriteSheet(BaseModel):
    """Frames of one size in rows, from the top left."""
    width: int = Field(ge=1, description="Width of one frame in pixels")
    height: int = Field(ge=1, description="Height of one frame in pixels")
    frames: int = Field(ge=1)
    duration: float = Field(1, gt=0, description="Seconds for all frames")


Point = tuple[float, float]


class CutPart(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    outline: list[Point] = Field(description="Rough outline as [x, y] fractions (0 to 1) of the picture. Include what is hidden behind parts in front, e.g. the whole head under the fringe: hidden areas are filled in")
    reach: float = Field(0.02, ge=0, le=0.15, description="How far off the outline may be, as a fraction of the longer side. The edge snaps to the real one within it. 0 cuts exactly along the outline")
    keep: list[Point] = Field(default_factory=list, description="For hair, leaves or lace: points on the part, one on each of its colors. Then color decides inside the outline, which clears the gaps between strands")
    drop: list[Point] = Field(default_factory=list, description="Points on background inside the outline that must not come along")


class Area(BaseModel):
    part: str | None = Field(None, description="A part of the split picture")
    outline: list[Point] | None = Field(None, description="Or a rough outline as [x, y] fractions (0 to 1) of the picture. With neither, the whole picture")
    near: float = Field(ge=0, le=1, description="Distance: 0 is farthest, 1 is nearest")
    near_to: float | None = Field(None, ge=0, le=1, description="For slopes such as ground, water or a wall: the distance at the other end")
    towards: Literal["down", "up", "left", "right"] = Field("down", description="Where the other end is. Ground usually gets nearer towards 'down'")
    round: float = Field(0, ge=0, le=1, description="Bulge: 0 flat like cardboard, 1 round like a ball. 0.3 to 0.6 suits faces, people and rocks")
    reach: float = Field(0.02, ge=0, le=0.15, description="How far off the outline may be, as in split_picture")


class WorldPart(BaseModel):
    kind: Literal[world.KINDS]
    amount: float | None = Field(None, ge=0, le=1, description="How much: brightness of sun and moon, number of stars, trees, drops and flakes, ring of the planet, height of the mountains, wind on the water. Default 0.5")
    size: float | None = Field(None, ge=0, le=1, description="Size; for water, how strongly the mouse makes ripples. Default 0.5")
    speed: float | None = Field(None, ge=0, le=3, description="Default 1")
    x: float | None = Field(None, ge=0, le=1, description="From the left: the planet, or the middle of the sun's or moon's path")
    y: float | None = Field(None, ge=0, le=1, description="From the top: the planet, the foot of the forest, or the middle of the fog")
    color: str | None = Field(None, description="'#rrggbb' for planet, aurora or water (grey is neutral)")


class Bone(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    points: list[Point] = Field(min_length=2, max_length=20, description="[x, y] fractions of the picture, from the joint it turns around to its tip. More than 2 points make a chain that bends softly: 4 to 6 for hair, a tail or cloth")
    parent: str | None = Field(None, description="The bone it hangs on and follows, e.g. 'head' for hair")
    parts: list[str] | None = Field(None, description="The parts it bends or carries. Default: the part with the same name. Give 'head' also the face parts that should go with it")


class Key(BaseModel):
    at: float = Field(ge=0, description="Seconds; the first must be 0")
    turn: float = Field(0, description="Degrees, clockwise")
    move: Point = Field((0, 0), description="[x, y] as fractions of the picture")
    stretch: float = Field(1, gt=0, le=4, description="Length of the bone; 1 is normal")


class Motion(BaseModel):
    kind: Literal["sway", "breathe", "float", "wave", "spring", "blink", "look", "music", "keys"] = Field(description="sway: slow swinging. breathe: chest grows and sinks. float: drifts up and down. wave: waves a few times, then rests. "
        "spring: hair and cloth that lag behind, swing back, move in wind and when the mouse brushes them. blink: closes an eye (its bone goes from the lower lid up). look: follows the mouse. music: moves with the sound. keys: your own keyframes")
    bones: list[str] = Field(min_length=1)
    amount: float | None = Field(None, description="Strength. sway, wave: degrees. spring: degrees of wind, 0 for none. breathe: share of growth (0.02). float, look: share of the picture's height (0.01). blink: how far it closes (0.92). music: degrees, growth or height, by 'does'")
    seconds: float | None = Field(None, gt=0.05, le=120, description="One full swing, breath, wave or blink")
    delay: float | None = Field(None, ge=0, le=3, description="sway, wave: how much each piece of a chain lags behind the one before")
    every: float | None = Field(None, gt=0.2, le=600, description="wave, blink: seconds between them")
    times: int | None = Field(None, ge=1, le=20, description="wave: how often in a row")
    turn: float | None = Field(None, ge=-45, le=45, description="look: degrees to turn as well, e.g. 4 for a head")
    damping: float | None = Field(None, ge=0.02, le=2, description="spring: how soon it calms down. 0.16 swings a while, 1 does not swing back")
    touch: float | None = Field(None, ge=0, le=3, description="spring: how much the mouse pushes it; 0 for not at all")
    band: Literal["bass", "mids", "treble"] | None = None
    does: Literal["turn", "grow", "jump"] | None = Field(None, description="music: what it does")
    keys: list[Key] | None = None
    loop: bool | None = Field(None, description="keys: start over at the end")


MaskArg = Annotated[Mask | None, Field(description="Limits where the effect shows. Without one it covers the whole layer")]


def inside(area, p):
    """The area cut to the canvas, and a note when it had to be cut."""
    if not area:
        return None, None
    w, h = p.window
    cut = (max(0, area[0]), max(0, area[1]), min(w, area[2]), min(h, area[3]))
    if cut[0] >= cut[2] or cut[1] >= cut[3]:
        raise ValueError(f"The area must be [left, top, right, bottom] and overlap the {w} x {h} canvas.")
    return cut, (f"The area was cut to the canvas: {list(cut)}" if cut != tuple(area) else None)


def saved(p, obj, **extra):
    p.save()
    return {"layer": p.describe_layer(obj), **{k: v for k, v in extra.items() if v}}


@tool("Get wallpaper", READ)
def get_wallpaper(wallpaper: Annotated[str | None, Field(description="Leave out to list all wallpapers made with this server")] = None) -> dict:
    """Read one wallpaper: canvas size, scene settings, every layer with its position, effects and settings, the user settings, and errors logged since its preview was opened (for example by a script that runs after a while). For web and video wallpapers, the files. The raw data is in read_file 'scene.json'. Without a name: the list of wallpapers; Steam Workshop items are not in it."""
    if wallpaper is None:
        return {"folder": str(projects.ROOT), "wallpapers": projects.all_names()}
    p = Project(wallpaper)
    return {**p.describe(), **({"errors_since_preview": hints.explain(preview.errors(wallpaper), p)} if wallpaper in preview.opened else {})}


@tool("Check wallpaper", READ)
def check_wallpaper(wallpaper: Wallpaper) -> dict:
    """Look over a whole wallpaper in a second, without opening it. Problems: missing files, shader code the app refuses, typing mistakes in scripts, scripts that ask for layers or user settings that do not exist. Warnings: user settings that control nothing, layers outside the canvas or invisible but drawn, loud sounds. Also files nothing uses, and what makes it heavy: picture and buffer memory, effect passes, particles, videos. Each finding says how to fix it. Use it after big changes and before preview_wallpaper; it cannot see how the wallpaper looks."""
    return check.run(Project(wallpaper))


@tool("Create wallpaper", WRITE)
def create_wallpaper(
    name: Annotated[str, Field(description="Folder name: letters, digits, spaces, '-' and '_'")],
    title: Annotated[str | None, Field(description="Title shown in the app. Default: the name")] = None,
    width: Annotated[int, Field(ge=64, le=7680, description="Canvas width in pixels")] = 1920,
    height: Annotated[int, Field(ge=64, le=7680, description="Canvas height in pixels")] = 1080,
    background: Annotated[str, Field(description="Background color as '#rrggbb'")] = "#000000",
    kind: Annotated[Literal["scene", "scene_3d", "web", "video"], Field(description="scene: 2D layers with effects, the usual choice. scene_3d: models seen through a camera, which edit_json moves under 'camera' in scene.json. "
                    "web: an HTML page, for interfaces, canvas or WebGL code and live data from the internet. video: one finished video")] = "scene",
    video: Annotated[str | None, Field(description="Only for kind 'video': full path of an .mp4 or .webm file, which is copied")] = None,
) -> dict:
    """Create a wallpaper project: an empty scene, a blank web page with a canvas, or a video. Fails if the name is taken. Width and height only matter for kind 'scene'."""
    return Project.create(name, title, width, height, background, kind, video).describe()


@tool("Add image layer", WRITE)
def add_image_layer(
    wallpaper: Wallpaper,
    image: Annotated[str, Field(description="Full path of a PNG, JPEG, WebP or similar picture, or of an .mp4 video (H.264), which loops without sound. It is copied into the project. PNG transparency is kept")],
    name: Annotated[str, Field(min_length=1, max_length=60, description="Layer name")],
    fit: Annotated[Literal["cover", "contain", "original"], Field(description="cover fills the canvas and may crop; contain shows the whole picture; original keeps its pixel size")] = "cover",
    scale: Annotated[float, Field(gt=0, le=100, description="Extra scaling on top of fit")] = 1,
    x: X = None, y: Y = None,
) -> dict:
    """Add a picture or a looping video in front of the existing layers. For depth, add the background first, then transparent PNG cut-outs. Effects and scripts work on a video as on a picture. For a wallpaper that is only a video, use create_wallpaper kind 'video'."""
    p = Project(wallpaper)
    if pathlib.Path(image).suffix.lower() in (".mp4", ".webm", ".avi", ".mov", ".mkv", ".wmv"):
        return saved(p, p.add_video(image, name, fit, scale, x, y))
    return saved(p, p.add_image(image, name, fit, scale, x, y))


@tool("Add text layer", WRITE)
def add_text_layer(
    wallpaper: Wallpaper,
    text: Annotated[str, Field(min_length=1, max_length=2000)],
    name: Annotated[str, Field(min_length=1, max_length=60, description="Layer name")] = "Text",
    font: Annotated[str, Field(description="A shipped font, e.g. NotoSans-Regular.ttf, RobotoMono-Regular.ttf, Lazer84.ttf, Segment7Standard.otf (an unknown name returns the full list), or the full path of a .ttf/.otf file")] = "NotoSans-Regular.ttf",
    point_size: Annotated[float, Field(gt=0, le=512, description="Text size in points; preview_wallpaper shows how large it comes out")] = 32,
    color: Annotated[str, Field(description="'#rrggbb'")] = "#ffffff",
    align: Literal["left", "center", "right"] = "center",
    x: X = None, y: Y = None,
) -> dict:
    """Add fixed text. For a live clock use add_preset with 'clock'; for other changing text, add text here and then use set_layer_script on 'text'."""
    p = Project(wallpaper)
    return saved(p, p.add_text(text, name, font, point_size, color, align, x, y))


@tool("Add color layer", WRITE)
def add_color_layer(
    wallpaper: Wallpaper, name: Name,
    color: Annotated[str, Field(description="'#rrggbb'")] = "#000000",
    width: Annotated[int | None, Field(ge=1, le=7680, description="Pixels. Default: the whole canvas")] = None,
    height: Annotated[int | None, Field(ge=1, le=7680)] = None,
    x: X = None, y: Y = None,
) -> dict:
    """Add a rectangle of one color. Also the best base for a custom effect that draws everything itself, with no picture needed."""
    p = Project(wallpaper)
    return saved(p, p.add_color(name, color, width, height, x, y))


@tool("Add sound layer", WRITE)
def add_sound_layer(
    wallpaper: Wallpaper,
    sounds: Annotated[list[str], Field(min_length=1, max_length=50, description="Full paths of .mp3, .ogg, .wav or .flac files. With several, each play picks one at random")],
    name: Name,
    plays: Annotated[Literal["loop", "once", "random pauses"], Field(description="random pauses suits birds or thunder")] = "loop",
    volume: Annotated[float, Field(ge=0, le=1, description="Keep it quiet; a wallpaper plays all day. add_user_setting can control 'volume'")] = 0.3,
    starts: Annotated[bool, Field(description="False: silent until a script calls thisScene.getLayer(name).play()")] = True,
    pause_seconds: Annotated[tuple[float, float], Field(description="Shortest and longest pause for 'random pauses'")] = (5, 20),
) -> dict:
    """Add music, ambience or a sound effect. preview_wallpaper plays it on the user's speakers."""
    p = Project(wallpaper)
    if not 0 <= pause_seconds[0] <= pause_seconds[1]:
        raise ValueError("pause_seconds needs the shortest pause first.")
    return saved(p, p.add_sound(sounds, name, plays, volume, starts, pause_seconds, None, None))


@tool("Add model layer", WRITE)
def add_model_layer(
    wallpaper: Wallpaper, name: Name,
    model: Annotated[str, Field(description="A built-in shape (box, sphere, plane, cylinder, cone, torus), or the full path of an .obj, .glb or .gltf file. For a shape of your own, write an .obj file first. Animations in the file are not read")],
    size: Annotated[float, Field(gt=0, le=100_000, description="Length of the longest side: pixels in a 2D scene, world units in a 3D scene")],
    x: X3 = None, y: Y3 = None, z: Z3 = None,
    color: Annotated[str | None, Field(description="'#rrggbb'. Default: the model's own colors, or white")] = None,
    texture: Annotated[str | None, Field(description="Full path of an image to wrap around it")] = None,
    normal_map: Annotated[str | None, Field(description="Full path of a normal map image, for bumps; the usual kind, with green pointing up (OpenGL style)")] = None,
    metallic: Annotated[float | None, Field(ge=0, le=1)] = None,
    roughness: Annotated[float | None, Field(ge=0, le=1, description="0 is shiny, 1 is matt")] = None,
    opacity: Annotated[float | None, Field(ge=0, le=1)] = None,
    brightness: Annotated[float | None, Field(ge=0, le=10)] = None,
    lit: Annotated[bool, Field(description="True: shaded by add_light and the scene's ambient color, and dark without them. False: plain colors")] = True,
    rotation: Annotated[tuple[float, float, float] | None, Field(description="Degrees around x, y and z. Default: slightly turned, so a shape looks 3D")] = None,
    spin: Annotated[tuple[float, float, float], Field(description="Degrees per second around x, y and z")] = (0, 0, 0),
    perspective: Annotated[bool, Field(description="Only in 2D scenes: nearer parts look larger")] = True,
) -> dict:
    """Add a real 3D object. Returns its material files; edit_json changes them, and a material's 'shader' can name a shader of your own."""
    p = Project(wallpaper)
    builtin = model in models.SHAPES
    path = None if builtin else pathlib.Path(model) if pathlib.Path(model).is_absolute() else files.locate(p, model)[0]
    look = {"color": color and tuple(float(v) for v in projects.color(color).split()), "texture": texture and projects.open_picture(texture),
            "normal_map": normal_map and projects.open_picture(normal_map), "metallic": metallic, "roughness": roughness, "opacity": opacity,
            "brightness": brightness, "lit": lit}
    obj, materials = p.add_model(name, models.shape(model) if builtin else models.load(path), size, x, y, z, {k: v for k, v in look.items() if v is not None},
                                 rotation or ((20, -30, 0) if builtin and model != "plane" else (0, 0, 0)), spin, perspective)
    return saved(p, obj, materials=materials)


@tool("Split picture", WRITE)
def split_picture(
    wallpaper: Wallpaper,
    picture: Annotated[str, Field(description="Full path of the picture")],
    name: Annotated[str, Field(min_length=1, max_length=40, description="Name for the set of parts, for add_living_picture. The same name again replaces it")],
    parts: Annotated[list[CutPart], Field(max_length=40, description="Parts from back to front, e.g. back hair, body, head, eyes, front hair, arm. Empty: use the whole picture as one part named 'picture', e.g. a cut-out with a transparent background")],
) -> list:
    """First step of a living picture: cut a still picture into parts and fill the holes behind them. Returns the parts side by side; look closely and call again with better outlines where edges are wrong. Cut only what should move on its own. Takes some seconds. Background that is far behind a large part is invented and looks vague, so plan small movements."""
    p = Project(wallpaper)
    data, sheet = living.split(p, picture, name, [c.model_dump() for c in parts])
    return [{"name": name, "size": data["size"], "parts_back_to_front": [c["name"] for c in data["parts"]], "next": "add_living_picture"}, jpeg(sheet)]


@tool("Add living picture", WRITE)
def add_living_picture(
    wallpaper: Wallpaper,
    name: Name,
    picture: Annotated[str, Field(description="Name of the set from split_picture")],
    bones: Annotated[list[Bone], Field(min_length=1, max_length=60)],
    motions: Annotated[list[Motion], Field(max_length=60, description="Several can work on one bone; they add up. Calm wallpapers: breathe and a small sway on the body, look on the head and eyes, blink, spring on hair and cloth")],
    fit: Annotated[Literal["cover", "contain", "original"], Field(description="As in add_image_layer")] = "cover",
    scale: Annotated[float, Field(gt=0, le=100)] = 1,
    x: X = None, y: Y = None,
    focus: Annotated[Point | None, Field(description="The spot that 'look' measures the mouse from, as fractions of the picture. Default: the middle of the looking bones")] = None,
    light: Annotated[Literal["none", "world"], Field(description="world: lit like the landscape of build_world at its hour, dark at night and warm at dawn and dusk")] = "none",
) -> list:
    """Bring a split picture to life with bones: breathing, swaying hair, blinking, eyes that follow the mouse. Adds the filled background as a normal picture layer and the moving parts in front of it. Call it again with the same name to change bones or motions. Returns the picture with the bones on it; then check with preview_wallpaper (several pictures, 'mouse', 'area' or 'clip'). Parts without a bone stay still."""
    p = Project(wallpaper)
    obj, back, drawing, points, still = living.build(p, name, picture, [b.model_dump() for b in bones], [m.model_dump() for m in motions], fit, scale, x, y, focus, light)
    return [saved(p, obj, background_layer=back and back["name"], points_bent_per_frame=points, parts_that_stay_still=still), jpeg(drawing)]


@tool("Add depth picture", WRITE)
def add_depth_picture(
    wallpaper: Wallpaper,
    name: Name,
    picture: Annotated[str, Field(description="Full path of a picture, or the name of a set from split_picture, which gives the cleanest edges")],
    areas: Annotated[list[Area] | None, Field(max_length=40, description="The distance of everything, listed from far to near; later areas cover earlier ones. Start with the whole picture (sky or back wall), then ground, then things")] = None,
    depth_picture: Annotated[str | None, Field(description="Instead of areas: full path of a grey picture of the same shape, white for near")] = None,
    strength: Annotated[float, Field(ge=0.002, le=0.15, description="How far things shift, as a fraction of the width. 0.02 to 0.04 looks natural")] = 0.03,
    focus: Annotated[float, Field(ge=0, le=1, description="The distance that stays still; nearer things move one way, farther things the other")] = 0.4,
    mouse: Annotated[float, Field(ge=0, le=1, description="How much it follows the mouse; 0 for not at all")] = 1,
    drift: Annotated[float, Field(ge=0, le=1, description="Slow movement by itself")] = 0.25,
    seconds: Annotated[float, Field(ge=3, le=120, description="One round of the drift")] = 16,
    fog: Annotated[float, Field(ge=0, le=1, description="Drifting fog that gets denser with distance")] = 0,
    fog_color: Annotated[str, Field(description="'#rrggbb'")] = "#b4ccdf",
    fit: Annotated[Literal["cover", "contain", "original"], Field(description="As in add_image_layer")] = "cover",
    scale: Annotated[float, Field(gt=0, le=100)] = 1,
    x: X = None, y: Y = None,
) -> list:
    """Show a flat picture as if it had real depth: it shifts with the mouse, near things more than far ones, and what was hidden appears behind their edges. Call it again with the same name to change it. Returns the picture, the distances (white is near) and the filled background; check the edges with preview_wallpaper at two 'mouse' positions and 'area'."""
    p = Project(wallpaper)
    obj, sheet = depth.build(p, name, picture, depth_picture, [a.model_dump() for a in areas or []], strength, focus, mouse, drift, seconds, fog, fog_color, fit, scale, x, y)
    return [saved(p, obj), jpeg(sheet)]


@tool("Build world", WRITE)
def build_world(
    wallpaper: Wallpaper,
    parts: Annotated[list[WorldPart] | None, Field(max_length=12, description="What is in it, each kind once. Default: stars, sun, moon, clouds, mountains, water")] = None,
    hour: Annotated[float | None, Field(ge=0, lt=24, description="Time of day, e.g. 18.7 for a sunset. Default: the user's clock, all day long")] = None,
    mood: Annotated[Literal["natural", "soft", "cold", "alien"], Field(description="Colors of all parts together")] = "natural",
    horizon: Annotated[float, Field(ge=0.2, le=0.95, description="Height of the horizon from the top, as a fraction")] = 0.62,
    seed: Annotated[int, Field(ge=0, le=9999, description="Another number gives other mountains, clouds and stars")] = 1,
    follow_mouse: Annotated[float, Field(ge=0, le=1, description="How much the view shifts with the mouse, near things more")] = 0.5,
    user_settings: Annotated[bool, Field(description="Give the user a time of day choice and sliders for the parts in the app")] = True,
    season: Annotated[Literal["summer", "spring", "autumn", "winter", "follow the date"], Field(description="summer is the world as it is. Spring brings fresh green, autumn golden larches and more fog, winter snow on trees, land and mountains and falling snow. 'follow the date' changes with the calendar and gives the user a season choice")] = "summer",
) -> dict:
    """Build a whole moving landscape whose parts share one light: dawn, day, sunset and night change sky, clouds, mountains and reflections together. Every part becomes a normal layer behind the other layers, which set_effect and the rest can change. Call it again to replace the world. For a person or object in it, add layers on top."""
    p = Project(wallpaper)
    if p.kind == "scene" and not p.flat:
        raise ValueError("build_world needs a 2D scene.")
    layers, keys = world.build(p, [x.model_dump() for x in parts or []], hour, mood, horizon, seed, follow_mouse, user_settings, season)
    p.save()
    return {"layers_back_to_front": [{"id": o["id"], "name": o["name"], "effect": o["effects"][0]["file"].split("/")[1]} for o in layers], "user_settings": keys}


@tool("Add music stage", WRITE)
def add_music_stage(
    wallpaper: Wallpaper,
    look: Annotated[Literal["ring", "card", "wave"], Field(description="ring: round cover with bars around it, title below. card: a wide frosted glass card with cover, title, bars and progress. wave: a wide band of bars with the title below, no cover")] = "ring",
    x: X = None,
    y: Annotated[float | None, Field(description="Pixels from the top edge to its middle. Default: the middle for ring, lower down for card and wave")] = None,
    size: Annotated[float | None, Field(ge=0.05, le=1, description="Height as a fraction of the canvas. Default: 0.46 ring, 0.17 card, 0.26 wave. A card is 3.5 and a wave 5 times as wide as high")] = None,
    color: Annotated[str | None, Field(description="'#rrggbb' for bars and glow. Default: taken from each song's cover")] = None,
    without_music: Annotated[Literal["clock", "hide"], Field(description="clock: show the time and date in its place, with barely moving bars. hide: fade it out")] = "clock",
    font: Annotated[str, Field(description="As in add_text_layer")] = "NotoSans-Regular.ttf",
    user_settings: Annotated[bool, Field(description="Give the user a switch for it and a slider for its movement in the app")] = True,
) -> dict:
    """Show the song that is playing on the user's computer, from any player that Windows knows (Spotify, browsers and so on): cover, title, artist, progress, and bars that follow the sound. Songs change with a soft fade. Makes normal layers in front of the others; call it again to replace them. Try it without music using test_wallpaper with sound 'beat' and 'silence'."""
    p = Project(wallpaper)
    if p.kind == "scene" and not p.flat:
        raise ValueError("add_music_stage needs a 2D scene.")
    layers, keys = stage.build(p, look, x, y, size, color, without_music, font, user_settings)
    p.save()
    return {"layers_back_to_front": [{"id": o["id"], "name": o["name"]} for o in layers], "user_settings": keys}


@tool("Add light", WRITE)
def add_light(
    wallpaper: Wallpaper, name: Name,
    kind: Annotated[Literal["point", "spot", "directional"], Field(description="point shines everywhere around it, spot in a cone, directional like the sun from one direction")] = "point",
    color: Annotated[str, Field(description="'#rrggbb'")] = "#ffffff",
    intensity: Annotated[float, Field(ge=0, le=1000, description="3 to 10 is normal")] = 6,
    radius: Annotated[float, Field(gt=0, le=100_000, description="How far it reaches: pixels in a 2D scene (1000 to 2000 covers much of the canvas), units in a 3D scene")] = 1500,
    x: X3 = None, y: Y3 = None, z: Z3 = None,
    shines_at: Annotated[tuple[float, float, float] | None, Field(description="For spot and directional: the point [x, y, z] it faces, in the same units as x, y and z. Default: the middle, at z 0")] = None,
    cone: Annotated[tuple[float, float], Field(description="Inner and outer cone of a spot, in degrees")] = (20, 35),
    shadows: Annotated[bool, Field(description="Cast shadows; only in 3D scenes, and expensive")] = False,
) -> dict:
    """Add a light for 3D models. Give it a z in front of the models, e.g. 300 to 600 pixels in a 2D scene; at z 0 it is level with them. A directional light only uses the direction from its place to shines_at. Pictures and text are not affected."""
    p = Project(wallpaper)
    return saved(p, p.add_light(name, kind, color, intensity, radius, x, y, z, shines_at, cone, shadows))


@tool("Browse catalog", READ)
def browse_catalog(
    kind: Annotated[Literal["effects", "presets", "particle parts"], Field(description="effects: change a picture, text or adjustment layer (water, sway, blur, glow, color). presets: ready-made layers (rain, snow, fire, fog, leaves, stars, clock). particle parts: emitters, initializers, operators, renderers and pictures for write_particle_system")],
    name: Annotated[str | None, Field(description="One effect or particle part, for everything about it: an effect's settings with defaults and ranges, options, picture slots and whether it takes a mask; a part's fields with example values")] = None,
    search: Annotated[str | None, Field(description="Only entries that contain this text")] = None,
    wallpaper: Annotated[str | None, Field(description="Also include this wallpaper's own custom effects, with their shader code")] = None,
) -> dict:
    """See what Wallpaper Engine offers ready-made. List a kind first, then ask for one by name before using it in set_effect or write_particle_system."""
    own = Project(wallpaper).dir if wallpaper else None
    if kind == "effects" and name:
        return catalog.describe_effect(name, own)

    def wanted(entry):
        return not search or search.lower() in (entry if isinstance(entry, str) else " ".join(map(str, entry.values()))).lower()
    if kind == "effects":
        return {"effects": [e for e in catalog.list_effects(own) if wanted(e)]}
    if kind == "presets":
        found = [e for e in catalog.list_presets() if wanted(e) and name in (None, e["preset"])]
        if name and not found:
            raise ValueError(f"No preset named {name!r}. Call this without 'name' for the list.")
        return {"presets": found}
    known = catalog.particle_parts()
    if name:
        found = {k: names[name] for k, names in known.items() if name in names}
        if not found:
            raise ValueError(f"No particle part named {name!r}. Call this without 'name' for the list.")
        return {"part": name, "fields_with_examples": found, "more": "read_reference docs 'scene/particles/component/<emitter, initializer, operator, renderer or control_point>'; search_reference in 'app examples' finds whole systems"}
    return {**{k: sorted(filter(wanted, names)) for k, names in known.items() if k != "controlpoint"}, "pictures": list(filter(wanted, catalog.particle_pictures()))}


@tool("Write particle system", REMOVE)
def write_particle_system(
    wallpaper: Wallpaper,
    name: Annotated[str, Field(min_length=1, max_length=40, description="Layer name. An existing system written under this name is replaced and keeps its place")],
    system: Annotated[dict[str, Any], Field(description="""The particle system. Lengths are pixels from the layer's centre with y up, colors 0 to 255, times seconds. Example, rising embers:
{"maxcount": 300, "starttime": 5,
 "emitter": [{"name": "boxrandom", "rate": 30, "distancemax": "900 20 0", "origin": "0 -500 0"}],
 "initializer": [{"name": "lifetimerandom", "min": 6, "max": 10}, {"name": "sizerandom", "min": 4, "max": 12},
  {"name": "velocityrandom", "min": "-20 40 0", "max": "20 110 0"}, {"name": "colorrandom", "min": "255 120 30", "max": "255 200 90"}],
 "operator": [{"name": "movement", "gravity": "0 5 0", "drag": 0.1}, {"name": "alphafade", "fadeintime": 0.1, "fadeouttime": 0.7},
  {"name": "turbulence", "scale": 0.005, "speedmin": 20, "speedmax": 60}],
 "renderer": [{"name": "sprite"}]}
starttime runs the system that long before it is first shown. Control point 0 is the layer; {"id": 1, "flags": 1} in a "controlpoint" list follows the mouse""")],
    picture: Annotated[str, Field(description="What one particle looks like: one of the app's pictures from browse_catalog, or the full path of an image")] = "particle/halo",
    blending: Annotated[Literal["additive", "translucent", "normal"], Field(description="additive glows (fire, stars, magic); translucent covers (leaves, smoke, snow)")] = "additive",
    sprite_sheet: Annotated[SpriteSheet | None, Field(description="When your own picture holds several frames. With \"animationmode\": \"randomframe\" in the system, each particle shows one of them")] = None,
    x: X3 = None, y: Y3 = None, z: Z3 = None,
    scale: Annotated[float | None, Field(gt=0, le=100)] = None,
) -> dict:
    """Make your own particles: sparks, petals, fireflies, trails, swarms, mouse followers. Get the parts and their fields from browse_catalog first."""
    p = Project(wallpaper)
    obj, notes = p.write_particles(name, system, picture, blending, sprite_sheet and sprite_sheet.model_dump(), x, y, z, scale)
    return saved(p, obj, notes=notes)


@tool("Add adjustment layer", WRITE)
def add_adjustment_layer(wallpaper: Wallpaper, name: Annotated[str, Field(min_length=1, max_length=60)] = "Whole screen") -> dict:
    """Add an invisible full-screen layer. Effects added to it change everything behind it, e.g. film grain or color grading for the whole wallpaper."""
    p = Project(wallpaper)
    return saved(p, p.add_adjustment(name))


@tool("Add preset", WRITE)
def add_preset(
    wallpaper: Wallpaper,
    preset: Annotated[str, Field(description="Preset name from browse_catalog, e.g. 'rain'")],
    variant: Annotated[int, Field(ge=0, description="Variant number from browse_catalog")] = 0,
    name: Annotated[str | None, Field(description="Layer name. Default: the preset's own name")] = None,
    x: X = None, y: Y = None,
    scale: Annotated[float, Field(gt=0, le=100, description="1 is the preset's own size, fitted to the canvas")] = 1,
) -> dict:
    """Add a ready-made layer such as rain, snow or a clock in front of the existing layers."""
    p = Project(wallpaper)
    added = p.add_preset(preset, variant, name, x, y, scale)
    p.save()
    return {"layers": [p.describe_layer(o) for o in added]}


@tool("Write custom effect", REMOVE)
def write_custom_effect(
    wallpaper: Wallpaper,
    effect: Annotated[str, Field(description="Name: lowercase letters, digits and '_'. An existing custom effect with this name is replaced, and layers using it change")],
    fragment_shader: Annotated[str | None, Field(max_length=100_000, description="""GLSL-like fragment shader, for an effect in one step. Example:
varying vec2 v_TexCoord;
uniform sampler2D g_Texture0; // {"hidden":true}
uniform sampler2D g_Texture1; // {"label":"Opacity mask","mode":"opacitymask","combo":"MASK","paintdefaultcolor":"0 0 0 1"}
uniform float g_Time;
uniform float u_amount; // {"material":"amount","label":"Amount","default":0.5,"range":[0,1]}
uniform vec3 u_tint; // {"material":"tint","label":"Tint","type":"color","default":"1 0.5 0"}
void main() {
	vec4 c = texSample2D(g_Texture0, v_TexCoord);
	float m = u_amount * (0.5 + 0.5 * sin(g_Time));
#if MASK
	m *= texSample2D(g_Texture1, v_TexCoord).r;
#endif
	c.rgb = mix(c.rgb, u_tint, m);
	gl_FragColor = c;
}""")] = None,
    title: Annotated[str | None, Field(max_length=60, description="Name shown in the editor")] = None,
    does: Annotated[str | None, Field(max_length=300, description="One sentence shown in the editor")] = None,
    vertex_shader: Annotated[str | None, Field(max_length=100_000, description="Only when needed. The default passes v_TexCoord (0 to 1, from the top-left)")] = None,
    passes: Annotated[list[EffectPass] | None, Field(min_length=2, max_length=20, description="Instead of fragment_shader: several steps, run in this order in every frame, that hand pictures to each other. A pass that reads the buffer it writes gets its contents from before")] = None,
    buffers: Annotated[list[Buffer] | None, Field(max_length=12, description="The pictures that passes hand to each other")] = None,
) -> dict:
    """Write an effect of your own as shader code, for looks the app's effects cannot do. Then put it on a layer with set_effect and check it with preview_wallpaper, which returns compile errors.
    g_Texture0 is the layer's picture; keep its alpha. Write each uniform on its own line. A uniform whose JSON comment has "material" becomes a setting, and a sampler2D g_Texture1 to g_Texture7 with a comment becomes a picture slot. Use texSample2D, frac, mix, saturate, atan2 and CAST3(x) instead of texture2D, fract and vec3(x) from one number: the code is also translated to HLSL. To bend or blur what is behind the layer, as glass does, read uniform sampler2D g_Texture2; // {"hidden":true,"default":"_rt_FullFrameBuffer"} at the screen position, which your own vertex_shader gets from g_EffectModelViewProjectionMatrix. More: read_reference docs 'scene/shader/syntax' and 'scene/shader/variables'.
    With passes and a buffer that keeps its contents, an effect can remember earlier frames: light trails, fluids, reaction-diffusion, rain running down glass, slow fades, wide blurs. Trail example: buffer {"name": "trail", "holds": "float", "keep": true}; pass 0 writes 'trail', reads {"0": "previous", "1": "trail"} and draws max(new light, old * 0.97); pass 1 reads {"0": "previous", "1": "trail"} and adds them."""
    if bool(fragment_shader) == bool(passes):
        raise ValueError("Give either fragment_shader, or passes with buffers.")
    if passes and not buffers or passes and vertex_shader:
        raise ValueError("passes need buffers, and each pass has its own vertex_shader.")
    p = Project(wallpaper)
    if passes:
        replaced = p.write_passes(effect, title, does, [s.model_dump() for s in passes], [b.model_dump() for b in buffers])
    else:
        replaced = p.write_effect(effect, title, does, fragment_shader, vertex_shader)
    p.save()
    d = catalog.describe_effect(effect, p.dir)
    return {"effect": effect, "replaced": replaced, **{k: d[k] for k in ("accepts_mask", "settings", "options", "pictures", "shader_files") if k in d}}


@tool("Set effect", WRITE)
def set_effect(
    wallpaper: Wallpaper, layer: Layer,
    effect: Annotated[str | None, Field(description="To add one: its name from browse_catalog or write_custom_effect")] = None,
    index: Annotated[int | None, Field(ge=0, description="To change one that is already on the layer: its index from get_wallpaper")] = None,
    settings: Settings = None, options: Options = None, mask: MaskArg = None, pictures: Pictures = None,
    visible: Annotated[bool | None, Field(description="False switches it off without removing it")] = None,
) -> dict:
    """Add an effect to a picture, text or adjustment layer (give effect), or change one that is on it (give index). When adding, anything not given keeps the app's default. When changing, only what is given changes; a new mask replaces the old one. Particle layers cannot have effects."""
    if (effect is None) == (index is None):
        raise ValueError("Give either effect, to add one, or index, to change one that is there.")
    p = Project(wallpaper)
    obj = p.layer(layer)
    if effect is not None:
        index, notes = p.add_effect(obj, effect, settings, options, mask and mask.model_dump(), pictures)
        entry = obj["effects"][index]
    else:
        entry, name = p.effect_entry(obj, index)
        notes = p.set_effect(obj, entry, name, settings, options, mask and mask.model_dump(), pictures)
    if visible is not None:
        p.put(entry, "visible", visible)
    return saved(p, obj, effect_index=f"{index}", notes=notes)


@tool("Update layer", WRITE)
def update_layer(
    wallpaper: Wallpaper, layer: Layer,
    x: Annotated[float | None, Field(description="New centre, pixels from the left edge")] = None,
    y: Annotated[float | None, Field(description="New centre, pixels from the top edge. For a layer in a group, x and y count from the group's centre; in a 3D scene they are world units with y up")] = None,
    z: Annotated[float | None, Field(description="New depth, for models, lights and 3D scenes")] = None,
    scale: Annotated[float | None, Field(gt=0, le=100, description="New absolute scale; 1 is the picture's own pixel size")] = None,
    angle: Annotated[float | None, Field(description="Rotation in degrees, counter-clockwise")] = None,
    opacity: Annotated[float | None, Field(ge=0, le=1)] = None,
    color: Annotated[str | None, Field(description="Tint or text color, '#rrggbb'. White leaves a picture unchanged")] = None,
    visible: bool | None = None,
    text: Annotated[str | None, Field(max_length=2000, description="New text, for text layers")] = None,
    point_size: Annotated[float | None, Field(gt=0, le=512, description="New text size, for text layers")] = None,
    parallax_depth: Annotated[float | None, Field(ge=-10, le=10, description="How far the layer moves with the mouse when update_scene turned parallax on; 0 stays still")] = None,
    new_name: Annotated[str | None, Field(min_length=1, max_length=60)] = None,
    order: Annotated[int | None, Field(ge=0, description="New place in the stack; 0 is the very back, a large number is the front")] = None,
) -> dict:
    """Move, resize, restyle, rename or reorder one layer. Only what is given changes."""
    p = Project(wallpaper)
    obj = p.layer(layer)
    if (text is not None or point_size is not None) and "text" not in obj:
        raise ValueError("text and point_size only work on text layers.")
    if (opacity is not None or color is not None) and "particle" in obj:
        raise ValueError("For the opacity or color of particles use add_user_setting, animate_setting or edit_json on the layer's 'instanceoverride'.")
    if (opacity is not None or color is not None) and "model" in obj:
        raise ValueError("The look of a model is in its material file. Change that with edit_json.")
    if (opacity is not None or color is not None and "light" not in obj) and not projects.has_look(obj):
        raise ValueError("Groups, sounds and lights have no opacity, and groups and sounds no color. Change the layers inside a group, or 'volume' or 'intensity' with edit_json.")
    p.place(obj, x, y, scale, angle, z)
    for key, value in (("alpha", opacity), ("color", projects.color(color) if color else None), ("visible", visible), ("text", text),
                       ("pointsize", point_size), ("parallaxDepth", None if parallax_depth is None else f"{parallax_depth} {parallax_depth}")):
        if value is not None:
            p.put(obj, key, value)
    if new_name and new_name != obj.get("name"):
        obj["name"] = p.unique(new_name)
    if order is not None:
        p.scene["objects"].remove(obj)
        p.scene["objects"].insert(order, obj)
    return saved(p, obj)


@tool("Group layers", WRITE)
def group_layers(
    wallpaper: Wallpaper, name: Name,
    layers: Annotated[list[str], Field(min_length=1, max_length=200, description="Names or ids of the layers to put in the group")],
    x: Annotated[float | None, Field(description="Centre of the group, which it turns and grows around. Default: the middle of its layers")] = None,
    y: Annotated[float | None, Field(description="As x, from the top edge")] = None,
) -> dict:
    """Join layers so that moving, turning, scaling, hiding, scripting or animating the group does it to all of them. They keep their places; afterwards their x and y count from the group's centre. remove on the group frees them again."""
    p = Project(wallpaper)
    obj = p.group(name, layers, x, y)
    return saved(p, obj, layers=[o.get("name") for o in p.children(obj)])


@tool("Duplicate layer", WRITE)
def duplicate_layer(
    wallpaper: Wallpaper, layer: Layer,
    new_name: Annotated[str | None, Field(min_length=1, max_length=60)] = None,
    x: Annotated[float | None, Field(description="Centre of the copy. Default: same as the original")] = None,
    y: float | None = None,
    scale: Annotated[float | None, Field(gt=0, le=100_000)] = None,
    angle: Annotated[float | None, Field(description="Degrees, counter-clockwise")] = None,
) -> dict:
    """Copy a layer with its effects, scripts and settings, directly in front of the original. Copying a group copies the layers in it. Both use the same picture files."""
    p = Project(wallpaper)
    obj = p.duplicate(p.layer(layer), new_name)
    p.place(obj, x, y, scale, angle)
    return saved(p, obj, layers=[o.get("name") for o in p.children(obj)])


@tool("Add layer from data", WRITE)
def add_layer(
    wallpaper: Wallpaper,
    data: Annotated[dict[str, Any], Field(description="""The layer as in scene.json, without 'id'. Example: {"name": "Rays", "shape": "quad", "origin": "960 540 0", "scale": "1 1 1", "effects": [...]}""")],
) -> dict:
    """Add any kind of layer the app knows from its raw data, for what no other tool offers. Here the file's own rules apply: 'origin' has y counted from the bottom, 'angles' are radians, colors are '1 0.5 0'. See search_reference, and read_reference docs 'scene/ai-reference'."""
    p = Project(wallpaper)
    obj = p.add_raw(data)
    return saved(p, obj, missing_files=files.missing(p))


@tool("Remove", REMOVE)
def remove(
    wallpaper: Wallpaper,
    layer: Annotated[str | None, Field(description="Layer name or id. Removing a group keeps its layers where they are")] = None,
    effect_index: Annotated[int | None, Field(ge=0, description="With layer: remove only this effect of it. Later effects move down by one")] = None,
    user_setting: Annotated[str | None, Field(description="Key of a user setting. What it controlled keeps its current start value")] = None,
    file: Annotated[str | None, Field(min_length=1, max_length=200, description="Path inside the project. A text file can be brought back with change_history; a picture or sound is gone for good")] = None,
) -> dict:
    """Remove one thing from a wallpaper: a layer, one effect of a layer, a user setting, or a file. The files of a removed layer stay in the project. To hide a layer or switch off an effect instead, use update_layer or set_effect with visible=false."""
    if sum(v is not None for v in (layer, user_setting, file)) != 1 or (effect_index is not None and layer is None):
        raise ValueError("Give exactly one of layer (with effect_index for one of its effects), user_setting or file.")
    p = Project(wallpaper)
    if file is not None:
        return {"removed": files.delete(p, file), "missing_files": files.missing(p)}
    if user_setting is not None:
        freed = p.remove_setting(user_setting)
        p.save()
        return {"removed": user_setting, "no_longer_controls": freed}
    obj = p.layer(layer)
    if effect_index is not None:
        p.effect_entry(obj, effect_index)
        del obj["effects"][effect_index]
        return saved(p, obj)
    p.ungroup(obj)
    p.scene["objects"].remove(obj)
    p.save()
    return {"removed": obj.get("name"), "layers_left": [o.get("name") for o in p.scene["objects"]]}


@tool("Update scene", WRITE)
def update_scene(
    wallpaper: Wallpaper,
    title: Annotated[str | None, Field(min_length=1, max_length=120)] = None,
    background: Annotated[str | None, Field(description="Background color, '#rrggbb'")] = None,
    bloom: Annotated[bool | None, Field(description="Glow around bright areas")] = None,
    bloom_strength: Annotated[float | None, Field(ge=0, le=10, description="App default 2")] = None,
    bloom_threshold: Annotated[float | None, Field(ge=0, le=1, description="Only areas brighter than this glow; app default 0.65")] = None,
    ambient: Annotated[str | None, Field(description="Light that reaches 3D models from everywhere, '#rrggbb'; app default is a dark grey")] = None,
    parallax: Annotated[bool | None, Field(description="Layers move with the mouse, by each layer's parallax_depth")] = None,
    parallax_amount: Annotated[float | None, Field(ge=0, le=2, description="App default 0.5")] = None,
    camera_shake: bool | None = None,
    shake_amplitude: Annotated[float | None, Field(ge=0, le=1, description="App default 0.5")] = None,
    shake_speed: Annotated[float | None, Field(ge=0, le=5, description="App default 3")] = None,
) -> dict:
    """Change settings of the whole wallpaper: title, background color, glow, mouse parallax and camera shake. Only what is given changes."""
    p = Project(wallpaper)
    if title:
        p.info["title"] = projects.check_title(title)
    if parallax:
        p.scene["general"].setdefault("cameraparallaxmouseinfluence", 0.5)
        p.scene["general"].setdefault("cameraparallaxdelay", 0.1)
    for key, value in (("clearcolor", projects.color(background) if background else None), ("ambientcolor", projects.color(ambient) if ambient else None), ("bloom", bloom), ("bloomstrength", bloom_strength),
                       ("bloomthreshold", bloom_threshold), ("cameraparallax", parallax), ("cameraparallaxamount", parallax_amount),
                       ("camerashake", camera_shake), ("camerashakeamplitude", shake_amplitude), ("camerashakespeed", shake_speed)):
        if value is not None:
            p.put(p.scene["general"], key, value)
    p.save()
    return {k: v for k, v in p.describe().items() if k != "layers_back_to_front"}


@tool("Set layer script", WRITE)
def set_layer_script(
    wallpaper: Wallpaper, layer: Layer,
    property: Annotated[str, Field(description="What the script controls: origin (the position, a Vec3 with y counted from the bottom), scale, angles, opacity, color, visible, text, brightness, point_size, volume, intensity. With effect_index: a setting name from browse_catalog, or visible")],
    script: Annotated[str, Field(max_length=200_000, description="SceneScript (JavaScript) such as: 'use strict'; export function update(value) { value.x += engine.frametime * 10; return value; }  An empty string removes the script")],
    effect_index: Annotated[int | None, Field(ge=0, description="Only for an effect's setting: its index on the layer")] = None,
) -> dict:
    """Control a value with a script, for motion, text or logic that effects and keyframes cannot do: clocks, reacting to the mouse or clicks, physics, creating layers. Look names up with search_reference in 'script api'. Check it with preview_wallpaper, which returns script errors."""
    p = Project(wallpaper)
    p.script({"layer": layer, "effect_index": effect_index, "setting": property}, script)
    return saved(p, p.layer(layer))


@tool("Add user setting", WRITE)
def add_user_setting(
    wallpaper: Wallpaper,
    title: Annotated[str | None, Field(min_length=1, max_length=80, description="Label the user sees, e.g. 'Streak speed'")] = None,
    kind: Literal["checkbox", "slider", "color", "choice", "text"] | None = None,
    default: Annotated[bool | float | str | None, Field(description="Start value: true/false, a number, '#rrggbb', one of the choices, or text")] = None,
    min: Annotated[float | None, Field(description="Slider only")] = None,
    max: Annotated[float | None, Field(description="Slider only")] = None,
    decimals: Annotated[int, Field(ge=0, le=3, description="Slider only: digits after the point")] = 2,
    choices: Annotated[list[str] | None, Field(description="Choice only: the options, in order")] = None,
    show_if: Annotated[str | None, Field(description="Show it only under a condition on another setting's key, e.g. 'showclock.value == true'")] = None,
    controls: Annotated[list[BoundTarget] | None, Field(description="What it changes. Those settings take on the default. Leave out if a script reads it from engine.userProperties")] = None,
    existing: Annotated[str | None, Field(description="Instead of a new setting: the key of one that should also control what 'controls' names")] = None,
) -> dict:
    """Give the user a control for this wallpaper in Wallpaper Engine's own sidebar, so they can change it without the editor. One setting can control several things."""
    if existing and not controls or not existing and not (title and kind):
        raise ValueError("A new setting needs title and kind; an existing one needs controls.")
    p = Project(wallpaper)
    key = existing or p.add_setting(title, kind, default, min, max, decimals, choices, show_if)
    for target in controls or []:
        p.bind(key, target.model_dump())
    p.save()
    return {"key": key, "setting": p.user_settings()[key]}


@tool("Set music response", WRITE)
def set_music_response(
    wallpaper: Wallpaper,
    target: Annotated[Target, Field(description="A number setting: a layer's opacity, scale, brightness or point_size, a number setting of an effect, or of the scene")],
    sound: Annotated[Literal["bass", "mids", "treble", "everything", "off"], Field(description="Which part of the sound to follow; 'off' removes the response")] = "bass",
    quiet: Annotated[float, Field(ge=-10, le=10, description="The setting is multiplied by this in silence")] = 1,
    loud: Annotated[float, Field(ge=-10, le=10, description="and by this at full volume. 1.05 to 1.3 is subtle")] = 1.2,
    smoothness: Annotated[float, Field(ge=0, le=1, description="0 jumps with every beat, 1 drifts slowly")] = 0.5,
) -> dict:
    """Make one number setting follow the sound playing on the user's computer. The pulse and shake effects also have their own audio options. In silence the preview shows the 'quiet' look."""
    p = Project(wallpaper)
    p.music(target.model_dump(), None if sound == "off" else sound, quiet, loud, smoothness)
    p.save()
    return {"setting": target.setting, "follows": sound, **({"layer": p.layer(target.layer).get("name")} if target.layer else {})}


@tool("Animate setting", WRITE)
def animate_setting(
    wallpaper: Wallpaper,
    target: Annotated[Target, Field(description="What to animate. Besides the usual settings, a layer also has position, angle (degrees) and rotation")],
    keyframes: Annotated[list[Keyframe], Field(max_length=500, description="At least two, in order of time. An empty list removes the animation")],
    mode: Annotated[Literal["loop", "back and forth", "once", "time of day"], Field(description="loop jumps back to the start, so make the last value equal the first. time of day follows the user's clock")] = "loop",
    smooth: Annotated[bool, Field(description="True eases in and out of every keyframe; False moves evenly")] = True,
) -> dict:
    """Animate a number, color, position or angle of a layer, effect or the scene along keyframes, as the editor's timeline does. The user can adjust it there. Replaces an earlier animation of the same setting."""
    p = Project(wallpaper)
    p.animate(target.model_dump(), [k.model_dump() for k in keyframes], mode, smooth)
    p.save()
    return {"animated": target.setting, "keyframes": len(keyframes), **({"layer": p.layer(target.layer).get("name")} if target.layer else {})}


@tool("Read file", READ)
def read_file(
    wallpaper: Wallpaper,
    path: Annotated[str | None, Field(max_length=200, description="Path inside the project, e.g. 'shaders/glow.frag'. Leave out to list every file with its size, and the files it uses that do not exist")] = None,
    start: Annotated[int, Field(ge=0, description="Character to start from, for a long file")] = 0,
    length: Annotated[int, Field(ge=100, le=60000, description="Most characters to return")] = 20000,
) -> dict:
    """Read a text file of a project: scene.json, project.json, shaders, materials, particles, or the code of a web wallpaper. Without a path: the list of files."""
    p = Project(wallpaper)
    if path is None:
        found = files.listing(p)
        return {"folder": str(p.dir), "files": found[:1000], **({"more": len(found) - 1000} if len(found) > 1000 else {}), "missing_files": files.missing(p)}
    return files.read(p, path, start, length)


@tool("Write file", REMOVE)
def write_file(wallpaper: Wallpaper, path: File, text: Annotated[str, Field(max_length=2_000_000)]) -> dict:
    """Create or replace a text file in a project: the HTML, CSS and JavaScript of a web wallpaper, a shader, a material, an .obj model. Replacing is final. JSON is checked before saving, and scene.json and project.json must stay valid. To change single values use edit_json; for pictures, sounds and other media use import_file."""
    p = Project(wallpaper)
    name, replaced = files.write(p, path, text)
    if p.kind == "web":
        p.save()
    return {"path": name, "replaced": replaced, "missing_files": files.missing(p)}


@tool("Edit JSON", REMOVE)
def edit_json(wallpaper: Wallpaper, path: File, changes: Annotated[list[Change], Field(min_length=1, max_length=200)]) -> dict:
    """Change single values in any JSON file of a project: scene.json, project.json, a material, a particle system. Reaches every option of the app, also those without a tool. Nothing is saved if one change fails. scene.json holds the file's own units: 'origin' has y counted from the bottom and 'angles' are radians."""
    p = Project(wallpaper)
    files.edit(p, path, [c.model_dump() for c in changes])
    return {"path": path, "changed": len(changes), "missing_files": files.missing(p)}


@tool("Import file", WRITE)
def import_file(
    wallpaper: Wallpaper,
    source: Annotated[str, Field(description="Full path of a file, or of a folder whose contents are all copied, e.g. the finished build of a web page. Only name a folder that holds nothing but the wallpaper's files")],
    path: Annotated[str | None, Field(description="Where it goes inside the project. Default: the usual folder for its type (materials, sounds, fonts, models), or the top for a web wallpaper")] = None,
) -> dict:
    """Copy pictures, sounds, videos, fonts, models or code into a project, replacing files of the same name. In a scene this does not add a layer by itself; the add_... tools do both. Programs and hidden files are skipped."""
    p = Project(wallpaper)
    added, skipped = files.import_files(p, source, path)
    p.save()
    return {"added": added[:200], "count": len(added), **({"skipped": skipped[:50]} if skipped else {})}


@tool("Search reference", WEB)
def search_reference(
    source: Annotated[Literal["docs", "app examples", "script api"], Field(description="docs: the official guide to the editor, effects, particles, scripting, performance, web wallpapers and publishing rules. app examples: scenes, presets, effects, shaders, particle systems and web pages that ship with the app, best for the exact format of something. script api: classes, functions and events for set_layer_script")],
    query: Annotated[str, Field(min_length=1, description="Words that must all appear, e.g. 'puppet warp', 'ropetrail vortex', 'g_AudioSpectrum' or 'cursor position'")],
    limit: Annotated[int, Field(ge=1, le=50)] = 10,
) -> dict:
    """Look up how something in Wallpaper Engine works or is written. Returns page names and paths for read_reference; the script api comes complete. The first docs search downloads the docs' text and takes longer."""
    return {"docs": docs.search, "app examples": catalog.search_examples, "script api": catalog.search_script_api}[source](query, limit)


@tool("Read reference", WEB)
def read_reference(
    source: Literal["docs", "app examples"],
    name: Annotated[str, Field(description="Page name or path from search_reference, or a docs address. 'scene/ai-reference' is the docs' one-file summary for AI assistants")],
    start: Annotated[int, Field(ge=0, description="Character to start from, for a long one")] = 0,
    length: Annotated[int, Field(ge=100, le=60000, description="Most characters to return")] = 15000,
) -> dict:
    """Read one page of the official designer docs, or one file that ships with the app. Learn the format from the app's files; they belong to its makers, so do not copy whole works into a wallpaper that gets published."""
    return (docs.read if source == "docs" else catalog.read_example)(name, start, length)


def jpeg(im):
    out = io.BytesIO()
    im.save(out, "JPEG", quality=88)
    return McpImage(data=out.getvalue(), format="jpeg")


@tool("Preview wallpaper", WRITE)
def preview_wallpaper(
    wallpaper: Wallpaper,
    wait_seconds: Annotated[float, Field(ge=1, le=20, description="Time to load before the first picture. Raise it if the picture looks unfinished or old")] = 4,
    seconds_between: Annotated[float, Field(ge=0.1, le=10, description="Time between pictures; also used to measure motion")] = 1,
    pictures: Annotated[int, Field(ge=1, le=6, description="How many moments to return, to judge slow animation")] = 1,
    settings: Annotated[dict[str, bool | float | str] | None, Field(description="Try other values of the user settings, key to value. Only for these pictures; nothing is saved")] = None,
    mouse: Annotated[tuple[float, float] | None, Field(description="Show it with the mouse at [x, y] in canvas pixels, for parallax and mouse effects. The user's cursor is not moved: the window moves under it for a moment and then goes back. Clicks cannot be simulated; ask the user to click")] = None,
    area: Annotated[tuple[int, int, int, int] | None, Field(description="Close-up of [left, top, right, bottom] in canvas pixels, at full sharpness. Opens the window at the canvas's full size, which can cover the user's screen; close it afterwards")] = None,
    clip: Annotated[Clip | None, Field(description="Instead of pictures, record a short silent clip to show the user, saved in the folder _clips beside the projects. A slow computer may give fewer frames per second; the playing speed stays right")] = None,
    close: Annotated[bool, Field(description="Only close the window. The project is kept")] = False,
) -> list:
    """Open (or reload) the wallpaper in its own window of the running app, and return real pictures of it, how much each ninth of the picture moved, and any errors: shaders, scripts, missing files, and for web pages their JavaScript errors, each with a hint where one is known. 3D, web and video wallpapers are shown as a 1920 x 1080 canvas. Does not change the desktop wallpaper. Also updates the project's library thumbnail. The window stays open for the user until close is called."""
    p = Project(wallpaper)
    if close:
        closed = preview.close(wallpaper)
        preview.forget(p)
        return [{"closed": closed}]
    if clip:
        preview.show(p, wait_seconds, 0.1)
        shots, took = preview.frames(wallpaper, round(clip.seconds * clip.frames_per_second), 1 / clip.frames_per_second)
        path = projects.ROOT / "_clips" / f"{wallpaper} {time.strftime('%Y-%m-%d %H%M%S')}.{clip.format}"
        preview.save_clip(shots, took, path, clip.width)
        return [{"clip": str(path), "megabytes": round(path.stat().st_size / 1e6, 1), "seconds": round(took, 1), "frames": len(shots), "errors": hints.explain(preview.errors(wallpaper), p)}]
    w, h = p.window
    area, area_note = inside(area, p)
    if mouse and not (0 <= mouse[0] <= w and 0 <= mouse[1] <= h):
        raise ValueError(f"The mouse must be inside the {w} x {h} canvas.")
    values = p.live(settings or {})
    first, second = preview.show(p, wait_seconds, seconds_between, full=bool(area))
    thumb = second
    text = {"window": preview.title(wallpaper), **({"area_note": area_note} if area_note else {})}
    shots = [second] if pictures == 1 else [first, second]
    if values:
        preview.apply_settings(wallpaper, values)
        time.sleep(1)
    if mouse:
        shots, steady = preview.hovered(wallpaper, (mouse[0] / w, mouse[1] / h), max(2, pictures), seconds_between)
        if not steady:
            text["mouse_note"] = "The user was moving the mouse, so it is not exactly where you asked."
    elif values:
        shots = preview.frames(wallpaper, max(2, pictures), seconds_between)[0]
    elif pictures > 2:
        time.sleep(seconds_between)
        shots += preview.frames(wallpaper, pictures - 2, seconds_between)[0]
    if values or mouse:
        first, second = shots[:2]
        shots = shots[-pictures:]
        if values:
            thumb = shots[-1]  # the thumbnail shows the settings that were asked for
            preview.apply_settings(wallpaper, {k: v["value"] for k, v in p.properties().items() if k in values})
    if lab.shows_media(p):  # the window shows the user's own song; the library picture must not
        thumb = lab.thumbnail(p, settings)
    ImageOps.fit(thumb, (512, 512)).save(p.dir / "preview.jpg")
    text["motion_3x3_top_to_bottom"] = preview.motion_grid(first, second)
    if area:
        ratio = second.width / w
        shots = [s.crop([round(v * ratio) for v in area]) for s in shots]
        for s in shots:
            s.thumbnail((1600, 1600))
    if preview.blank(second):
        text["warning"] = "The picture is one flat color. The wallpaper may be empty, hidden or still loading."
    text["errors"] = hints.explain(preview.errors(wallpaper), p)
    gone = files.missing(p)
    if gone:
        text["missing_files"] = gone
    if text["errors"] and p.kind == "scene":
        text["errors_note"] = "From the app's log since this preview opened. Line numbers in the app's shader messages count the translated code; the line in your own file follows where it was found. An error that names nothing of yours may come from another wallpaper."
    return [text] + [jpeg(s) for s in shots]


@tool("Test wallpaper", WRITE)
def test_wallpaper(
    wallpaper: Wallpaper,
    after: Annotated[list[float], Field(min_length=1, max_length=8, description="Show it as if it had been running for so many seconds. The default finds what breaks after minutes or days. Give one value, e.g. [0], to get several pictures of the same stretch instead")] = [0, 600, 3600, 86400, 400000],
    hour: Annotated[float | None, Field(ge=0, lt=24, description="Pretend this time of day, e.g. 21.5")] = None,
    mouse_path: Annotated[list[Point] | None, Field(max_length=20, description="Pretend the mouse travels through these [x, y] canvas pixels, round and round")] = None,
    seconds: Annotated[float, Field(ge=1, le=30, description="Time for one round of mouse_path, and the stretch that several pictures cover")] = 6,
    clicks: Annotated[list[Point] | None, Field(max_length=10, description="Pretend a click at each of these in turn, one every 2 seconds. Every script that listens for clicks gets it, wherever its layer is")] = None,
    sound: Annotated[Literal["beat", "silence"] | None, Field(description="Pretend this is playing: a steady beat with bass, mids and treble and a made-up song with title, artist, cover and progress, or nothing")] = None,
    settings: Annotated[dict[str, bool | float | str] | None, Field(description="Other values of the user settings, for this test only")] = None,
    area: Annotated[tuple[int, int, int, int] | None, Field(description="Close-up of [left, top, right, bottom] in canvas pixels")] = None,
    hide: Annotated[list[str] | None, Field(max_length=50, description="Layers to hide in the test, to find which one causes a fault")] = None,
    solo: Annotated[list[str] | None, Field(max_length=50, description="Show only these layers, with the groups they are in and what they hold")] = None,
    show_buffer: Annotated[BufferView | None, Field(description="Show what an effect keeps in one of its buffers, e.g. the wave heights of a water effect, instead of the layer. Floats are shown around grey: 0 is grey, negative darker")] = None,
    measure: Annotated[bool, Field(description="Also measure the load on the graphics card at full size. Opens a large window for about 15 seconds")] = False,
    measure_layers: Annotated[list[str] | None, Field(max_length=6, description="Also measure how much the load drops with each of these layers hidden, to find the heavy one. About 10 seconds each in a large window")] = None,
    measure_mouse_at: Annotated[Point | None, Field(description="Also measure how many milliseconds after the real mouse arrives there the picture reacts, at first and almost fully. Up to 60 feels immediate; over 120 feels late. The window moves under the user's cursor for about 45 seconds")] = None,
) -> list:
    """Try a silent copy of the wallpaper under conditions that a short preview never reaches: hours or days later, at another time of day, with a moving mouse, clicks and music. Returns labelled pictures, warns about areas that lost their detail over time, and returns what its scripts print with console.log. To find a fault, hide or solo layers, or look into an effect's buffer. Use it before calling a wallpaper finished. Only the wallpaper's own shaders, scripts and web pages feel the pretended values; particles, videos and keyframes run in real time. The project itself is not changed."""
    p = Project(wallpaper)
    if p.kind == "video":
        raise ValueError("A video has nothing to test here. Use preview_wallpaper.")
    w, h = p.window
    for x, y in [*(mouse_path or []), *(clicks or []), *([measure_mouse_at] if measure_mouse_at else [])]:
        if not (0 <= x <= w and 0 <= y <= h):
            raise ValueError(f"The mouse must be inside the {w} x {h} canvas.")
    area, area_note = inside(area, p)
    if (hide or solo or show_buffer or measure_layers) and p.kind != "scene":
        raise ValueError("hide, solo, show_buffer and measure_layers are for scenes.")
    hide, solo, measure_layers = ([p.layer(n)["name"] for n in names or []] for names in (hide, solo, measure_layers))
    buffer = None
    if show_buffer:
        found = lab.buffers(p, show_buffer.layer, show_buffer.effect_index)[2]
        if not found:
            raise ValueError("That effect keeps no buffers. Effects with several passes in write_custom_effect, and some of the app's effects, have them.")
        if show_buffer.buffer not in found:
            raise ValueError(f"The buffers of that effect: {', '.join(found)}.")
        buffer = {"layer": p.layer(show_buffer.layer)["name"], "effect_index": show_buffer.effect_index, "buffer": show_buffer.buffer}
    try:
        shots, usual, errors, printed = lab.moments(p, after, 6 if len(after) == 1 else 1, settings, area, 4, hour=hour, path=mouse_path, seconds=seconds, clicks=clicks, sound=sound,
                                                    hide=hide, solo=solo, buffer=buffer)
    finally:
        lab.remove(p)
    text = {"errors": hints.explain(errors, p), **({"printed": printed} if printed else {}), **({"area_note": area_note} if area_note else {})}
    if len(after) > 1:
        text["worries"] = lab.worries(shots, usual) or "none found; look at the pictures too"
    if measure_mouse_at:
        delay = lab.reaction(p, measure_mouse_at)
        text["reacts_to_mouse_after_ms"] = delay if delay is not None else "No reaction there that stands out from the wallpaper's own motion"
        preview.close(wallpaper)
    if measure:
        text["load"] = lab.cost(p)
    if measure_layers:
        text["load_by_layer"] = lab.layer_costs(p, measure_layers)
    return [text, jpeg(lab.sheet(shots))]


@tool("Change history", REMOVE)
def change_history(
    wallpaper: Wallpaper,
    step: Annotated[int | None, Field(ge=1, description="A step from the list. Alone: what it changed, layer by layer and line by line. Leave out for the list")] = None,
    go_back: Annotated[bool, Field(description="With step: put the wallpaper back as it was before that step, which undoes it and every later one. Going back is a step itself, so it can be undone too")] = False,
) -> dict:
    """Every change the tools made to a wallpaper, newest last: which tool, when, and which files. Show what one step changed, or go back to before it. Keeps the text files (scene.json, shaders, scripts, materials, pages) of the last 40 steps; pictures and sounds are not kept, so they stay as they are now."""
    Project(wallpaper)
    if go_back and step is None:
        raise ValueError("Say which step to go back before, e.g. the newest one from the list to undo the last change.")
    if go_back:
        return {"went_back_to_before_step": step, **history.restore(wallpaper, step)}
    if step is not None:
        return history.show(wallpaper, step)
    found = history.listing(wallpaper)
    return {"steps": found} if found else {"steps": [], "note": "Nothing has been changed with the tools yet, or the changes were made before history was kept."}


@tool("Send to editor", REMOVE)
def send_to_editor(
    wallpaper: Wallpaper,
    update: Annotated[bool, Field(description="Bring the copy from an earlier call up to date instead of making a new one. Only when the user asked for it")] = False,
    folder: Annotated[str | None, Field(description="With update: name of the copy's folder in myprojects. Default: the one made last")] = None,
    thumbnail: Annotated[bool, Field(description="With update: also give the copy this wallpaper's picture for the app's list")] = True,
    replace_changed: Annotated[list[str], Field(description="With update: files to replace, or user settings to reset, although the user changed them in the app. Only when the user agreed")] = [],
) -> dict:
    """Copy a wallpaper into Wallpaper Engine's own project folder (myprojects), where the user can open it in the app's editor or use it. Makes a new folder and never replaces one; later changes here do not reach the copy by themselves. With update, replaced files are backed up first, files the user changed in the editor are left alone and listed, and the user's slider positions stay; the user then picks the wallpaper again in the app to load it. Does not publish anything."""
    p = Project(wallpaper)
    if update:
        return p.update_app_copy(folder, thumbnail, replace_changed)
    target = p.send_to_editor()
    return {"copied_to": str(target), "user_opens_it_with": "Wallpaper Editor, File > Open", "not_included": "the preview picture; the user makes it in the editor before publishing",
            **({"sound": "This wallpaper reacts to sound, also in the copy."} if p.uses_sound() else {})}


def slim(schema):
    """Leave out what an agent does not need from a tool's schema: generated titles and 'or null' for what may be left out. The checks stay the same."""
    if isinstance(schema, list):
        return [slim(v) for v in schema]
    if not isinstance(schema, dict):
        return schema
    out = {k: slim(v) for k, v in schema.items() if not (k == "title" and isinstance(v, str)) and not (k == "default" and v is None)}
    kinds = [v for v in out.get("anyOf", []) if v != {"type": "null"}]
    if "anyOf" in out and len(kinds) < len(out["anyOf"]):
        del out["anyOf"]
        out = {**(kinds[0] if len(kinds) == 1 else {"anyOf": kinds}), **out}
    return out


for registered in mcp._tool_manager.list_tools():
    registered.parameters = slim(registered.parameters)


if __name__ == "__main__":
    mcp.run()
