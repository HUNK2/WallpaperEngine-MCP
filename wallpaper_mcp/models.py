"""3D shapes: built-in ones, and OBJ, GLB or glTF files, written as the app's model files (.mdl).

A mesh here is {"vertices": [(px,py,pz, nx,ny,nz, u,v), ...], "indices": [...], "look": {...}}
with y up, v from the top of the picture, and triangles counter-clockwise seen from outside.
"""
import base64
import io
import json
import math
import pathlib
import struct

from PIL import Image

MAX_TRIANGLES = 400_000
SHAPES = ("box", "sphere", "plane", "cylinder", "cone", "torus")


def lathe(*parts, turns=64):
    """Turn profiles of (radius, y, normal radius, normal y), listed from the top down, around the y axis.

    The picture wraps once around each part; on a flat end it lies like on a plate.
    """
    vertices, indices = [], []
    for rows in parts:
        start, end = len(vertices), all(r[2] == 0 for r in rows)
        for i, (r, y, nr, ny) in enumerate(rows):
            for j in range(turns + 1):
                a = 2 * math.pi * j / turns
                c, s = math.cos(a), math.sin(a)
                place = (0.5 + r * c, 0.5 + ny * r * s) if end else (1 - j / turns, i / (len(rows) - 1))
                vertices.append((r * c, y, r * s, nr * c, ny, nr * s, *place))
                if i + 1 < len(rows) and j < turns:
                    k, n = start + i * (turns + 1) + j, turns + 1
                    indices += [k, k + 1, k + n, k + 1, k + n + 1, k + n]
    return vertices, indices


def shape(kind):
    """One built-in shape, 1 unit across."""
    top, bottom = [(0, .5, 0, 1), (.5, .5, 0, 1)], [(.5, -.5, 0, -1), (0, -.5, 0, -1)]
    if kind == "sphere":
        vertices, indices = lathe([(math.sin(a) / 2, math.cos(a) / 2, math.sin(a), math.cos(a)) for a in (math.pi * i / 48 for i in range(49))], turns=96)
    elif kind == "torus":
        ring = [2 * math.pi * i / 32 for i in range(33)]
        vertices, indices = lathe([(0.35 + 0.15 * math.cos(a), 0.15 * math.sin(a), math.cos(a), math.sin(a)) for a in reversed(ring)], turns=96)
    elif kind == "cylinder":
        vertices, indices = lathe(top, [(.5, .5, 1, 0), (.5, -.5, 1, 0)], bottom)
    elif kind == "cone":
        n = 1 / math.hypot(1, .5)
        vertices, indices = lathe([(0, .5, n, n / 2), (.5, -.5, n, n / 2)], bottom)
    else:
        vertices, indices = [], []
        sides = [((0, 0, 1), (1, 0, 0), (0, 1, 0))]
        if kind == "box":
            sides += [((0, 0, -1), (-1, 0, 0), (0, 1, 0)), ((1, 0, 0), (0, 0, -1), (0, 1, 0)), ((-1, 0, 0), (0, 0, 1), (0, 1, 0)),
                      ((0, 1, 0), (1, 0, 0), (0, 0, -1)), ((0, -1, 0), (1, 0, 0), (0, 0, 1))]
        depth = 1 if kind == "box" else 0
        for n, a, b in sides:
            k = len(vertices)
            for s, t in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                vertices.append((*((depth * n[i] + s * a[i] + t * b[i]) / 2 for i in range(3)), *n, (s + 1) / 2, (1 - t) / 2))
            indices += [k, k + 1, k + 2, k, k + 2, k + 3]
    return [{"vertices": vertices, "indices": indices, "look": {}}]


def load(path):
    """Read a model file, centre it and scale it so its longest side is 1."""
    path = pathlib.Path(path)
    if not path.is_file():
        raise ValueError(f"No file at {path}")
    readers = {".obj": read_obj, ".glb": read_gltf, ".gltf": read_gltf}
    if path.suffix.lower() not in readers:
        raise ValueError("A model must be an .obj, .glb or .gltf file. For .fbx, the user can import it in the app's editor.")
    try:
        meshes = [m for m in readers[path.suffix.lower()](path) if m["indices"]]
    except (KeyError, IndexError, TypeError, OSError, struct.error, UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ValueError(f"{path.name} is damaged or uses something this reader does not know: {e!r}") from None
    if not meshes:
        raise ValueError(f"{path.name} holds no triangles.")
    count = sum(len(m["indices"]) for m in meshes) // 3
    if count > MAX_TRIANGLES:
        raise ValueError(f"{path.name} has {count:,} triangles; the most is {MAX_TRIANGLES:,}. A wallpaper runs all day, so use a simpler model.")
    for m in meshes:
        if any(v[3:6] == (0, 0, 0) for v in m["vertices"]):
            flat_normals(m)
    points = [v[:3] for m in meshes for v in m["vertices"]]
    low, high = [min(c) for c in zip(*points)], [max(c) for c in zip(*points)]
    size, middle = max(h - l for h, l in zip(high, low)) or 1, [(h + l) / 2 for h, l in zip(high, low)]
    for m in meshes:
        m["vertices"] = [(*((v[i] - middle[i]) / size for i in range(3)), *v[3:]) for v in m["vertices"]]
    return meshes


def flat_normals(mesh):
    """Give every triangle its own corners that face straight out of it."""
    vertices = []
    for i in range(0, len(mesh["indices"]), 3):
        a, b, c = (mesh["vertices"][k] for k in mesh["indices"][i:i + 3])
        u, v = [b[k] - a[k] for k in range(3)], [c[k] - a[k] for k in range(3)]
        n = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        length = math.hypot(*n) or 1
        vertices += [(*p[:3], *(x / length for x in n), *p[6:]) for p in (a, b, c)]
    mesh["vertices"], mesh["indices"] = vertices, list(range(len(vertices)))


def read_obj(path):
    places, pictures, normals, meshes, looks = [], [], [], {}, {}
    current = None

    def mesh(name):
        return meshes.setdefault(name, {"vertices": [], "indices": [], "look": looks.get(name, {}), "known": {}})

    def pick(items, text):
        return items[int(text) - (1 if int(text) > 0 else 0)]

    for line in path.read_text("utf-8", "replace").splitlines():
        words = line.split()
        if not words or words[0].startswith("#"):
            continue
        key, rest = words[0], words[1:]
        if key == "v":
            places.append(tuple(map(float, rest[:3])))
        elif key == "vt":
            pictures.append((float(rest[0]), 1 - float(rest[1]) if len(rest) > 1 else 0))
        elif key == "vn":
            normals.append(tuple(map(float, rest[:3])))
        elif key == "usemtl":
            current = " ".join(rest)
        elif key == "mtllib":
            looks.update(read_mtl(path.parent / " ".join(rest)))
        elif key == "f":
            m, corners = mesh(current), []
            for word in rest:
                if word not in m["known"]:
                    p, t, n = (word.split("/") + ["", ""])[:3]
                    m["known"][word] = len(m["vertices"])
                    m["vertices"].append((*pick(places, p), *(pick(normals, n) if n else (0, 0, 0)), *(pick(pictures, t) if t else (0, 0))))
                corners.append(m["known"][word])
            for i in range(1, len(corners) - 1):
                m["indices"] += [corners[0], corners[i], corners[i + 1]]
    return list(meshes.values())


def read_mtl(path):
    looks, name = {}, None
    if path.is_file():
        for line in path.read_text("utf-8", "replace").splitlines():
            words = line.split()
            if len(words) < 2:
                continue
            if words[0] == "newmtl":
                name = " ".join(words[1:])
                looks[name] = {}
            elif name is not None and words[0] == "Kd":
                looks[name]["color"] = tuple(min(1, max(0, float(v))) for v in words[1:4])
            elif name is not None and words[0] == "map_Kd":
                file = path.parent / " ".join(words[1:])
                if file.is_file() and file.resolve().is_relative_to(path.parent.resolve()):
                    looks[name]["texture"] = Image.open(file).convert("RGBA")
    return looks


def read_gltf(path):
    data = path.read_bytes()
    binary = None
    if data[:4] == b"glTF":
        size, = struct.unpack_from("<I", data, 12)
        text = data[20:20 + size]
        binary = data[20 + size + 8:]
    else:
        text = data
    g = json.loads(text)
    if set(g.get("extensionsRequired", [])) & {"KHR_draco_mesh_compression", "EXT_meshopt_compression", "KHR_mesh_quantization", "KHR_texture_basisu"}:
        raise ValueError(f"{path.name} is compressed ({', '.join(g['extensionsRequired'])}). Export it again without compression.")

    def fetch(uri):
        if uri.startswith("data:"):
            return base64.b64decode(uri.split(",", 1)[1])
        file = path.parent / uri.replace("%20", " ")
        if not file.resolve().is_relative_to(path.parent.resolve()):
            raise ValueError(f"{path.name} refers to a file outside its folder.")
        return file.read_bytes()

    buffers = [fetch(b["uri"]) if "uri" in b else binary for b in g.get("buffers", [])]

    def view(i):
        v = g["bufferViews"][i]
        start = v.get("byteOffset", 0)
        return buffers[v["buffer"]][start:start + v["byteLength"]], v.get("byteStride")

    def accessor(i):
        a = g["accessors"][i]
        kind = {5120: "b", 5121: "B", 5122: "h", 5123: "H", 5125: "I", 5126: "f"}[a["componentType"]]
        n = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[a["type"]]
        raw, stride = view(a["bufferView"])
        one = struct.Struct(f"<{n}{kind}")
        start = a.get("byteOffset", 0)
        out = [one.unpack_from(raw, start + k * (stride or one.size)) for k in range(a["count"])]
        top = {"b": 127, "B": 255, "h": 32767, "H": 65535}.get(kind) if a.get("normalized") else None
        return [tuple(v / top for v in row) for row in out] if top else out

    def picture(ref):
        image = g["images"][g["textures"][ref["index"]]["source"]]
        raw = view(image["bufferView"])[0] if "bufferView" in image else fetch(image["uri"])
        return Image.open(io.BytesIO(raw)).convert("RGBA")

    looks = []
    for m in g.get("materials", []):
        p, look = m.get("pbrMetallicRoughness", {}), {}
        look["color"] = tuple(min(1, c) ** (1 / 2.2) for c in p.get("baseColorFactor", (1, 1, 1, 1))[:3])  # the file has linear light
        look["metallic"], look["roughness"] = p.get("metallicFactor", 1), p.get("roughnessFactor", 1)
        if "metallicRoughnessTexture" in p:
            look.update(metallic=0, roughness=0.6)  # the app wants these packed differently; a plain surface is closer than a mirror
        if "baseColorTexture" in p:
            look["texture"] = picture(p["baseColorTexture"])
        if "normalTexture" in m:
            look["normal_map"] = picture(m["normalTexture"])
        look["see_through"], look["two_sided"] = m.get("alphaMode") in ("BLEND", "MASK"), bool(m.get("doubleSided"))
        looks.append(look)

    meshes = []

    def walk(i, world):
        node = g["nodes"][i]
        world = multiply(world, matrix(node))
        if "mesh" in node:
            for p in g["meshes"][node["mesh"]]["primitives"]:
                if p.get("mode", 4) != 4:
                    continue
                a = p["attributes"]
                places = accessor(a["POSITION"])
                normals = accessor(a["NORMAL"]) if "NORMAL" in a else [(0, 0, 0)] * len(places)
                pictures = accessor(a["TEXCOORD_0"]) if "TEXCOORD_0" in a else [(0, 0)] * len(places)
                indices = [k for k, in accessor(p["indices"])] if "indices" in p else list(range(len(places)))
                vertices = []
                for v, n, t in zip(places, normals, pictures):
                    v = [sum(world[r][c] * v[c] for c in range(3)) + world[r][3] for r in range(3)]
                    n = [sum(world[r][c] * n[c] for c in range(3)) for r in range(3)]
                    length = math.hypot(*n)
                    vertices.append((*v, *(x / length if length else 0 for x in n), *t))
                meshes.append({"vertices": vertices, "indices": indices, "look": looks[p["material"]] if "material" in p else {}})
        for child in node.get("children", []):
            walk(child, world)

    one = [[float(r == c) for c in range(4)] for r in range(4)]
    for root in g["scenes"][g.get("scene", 0)]["nodes"]:
        walk(root, one)
    return meshes


def multiply(a, b):
    return [[sum(a[r][k] * b[k][c] for k in range(4)) for c in range(4)] for r in range(4)]


def matrix(node):
    if "matrix" in node:
        return [[node["matrix"][c * 4 + r] for c in range(4)] for r in range(4)]
    x, y, z, w = node.get("rotation", (0, 0, 0, 1))
    turn = ((1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)),
            (2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)),
            (2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)))
    move, size = node.get("translation", (0, 0, 0)), node.get("scale", (1, 1, 1))
    return [[turn[r][c] * size[c] for c in range(3)] + [move[r]] for r in range(3)] + [[0, 0, 0, 1]]


def tangents(vertices, indices):
    """Which way the picture's x axis runs over the surface; normal maps need it."""
    along, up = [[0.0] * 3 for _ in vertices], [[0.0] * 3 for _ in vertices]
    for i in range(0, len(indices), 3):
        a, b, c = (vertices[k] for k in indices[i:i + 3])
        e, f = [b[k] - a[k] for k in range(3)], [c[k] - a[k] for k in range(3)]
        s, t, p, q = b[6] - a[6], b[7] - a[7], c[6] - a[6], c[7] - a[7]
        d = s * q - p * t
        if abs(d) < 1e-12:
            continue
        for k in indices[i:i + 3]:
            for x in range(3):
                along[k][x] += (e[x] * q - f[x] * t) / d
                up[k][x] += (f[x] * s - e[x] * p) / d
    out = []
    for v, a, u in zip(vertices, along, up):
        n = v[3:6]
        dot = sum(x * y for x, y in zip(n, a))
        a = [x - y * dot for x, y in zip(a, n)]
        length = math.hypot(*a)
        a = [x / length for x in a] if length > 1e-9 else [1.0, 0.0, 0.0]
        cross = (n[1] * a[2] - n[2] * a[1], n[2] * a[0] - n[0] * a[2], n[0] * a[1] - n[1] * a[0])
        out.append((*a, -1.0 if sum(x * y for x, y in zip(cross, u)) < 0 else 1.0))
    return out


def split(mesh, most=65535):
    """The file format numbers corners with 16 bits, so larger meshes become several."""
    if len(mesh["vertices"]) <= most:
        yield mesh["vertices"], mesh["indices"]
        return
    known, vertices, indices = {}, [], []
    for i in range(0, len(mesh["indices"]), 3):
        if len(vertices) > most - 3:
            yield vertices, indices
            known, vertices, indices = {}, [], []
        for k in mesh["indices"][i:i + 3]:
            if k not in known:
                known[k] = len(vertices)
                vertices.append(mesh["vertices"][k])
            indices.append(known[k])
    yield vertices, indices


def write(path, meshes):
    """`meshes` is [(mesh, material file)]. The oldest file version: simple, and the app's own projects use it."""
    parts = [(v, i, material) for mesh, material in meshes for v, i in split(mesh)]
    out = [b"MDLV0004\0", struct.pack("<III", 15, 1, len(parts))]  # 15: position, normal, tangent and picture position per corner
    for vertices, indices, material in parts:
        body = b"".join(struct.pack("<12f", *v[:6], *t, *v[6:8]) for v, t in zip(vertices, tangents(vertices, indices)))
        numbers = struct.pack(f"<{len(indices)}H", *indices)
        out += [material.encode() + b"\0", struct.pack("<II", 0, len(body)), body, struct.pack("<I", len(numbers)), numbers]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"".join(out))
