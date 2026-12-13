"""Show a project in its own window of the running app and take pictures of it.

Uses the app's documented command line and captures only that one window, never
the rest of the desktop. The user's desktop wallpaper is not touched.
"""
import ctypes
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.parse
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PIL import Image, ImageChops, ImageStat

import catalog

user, gdi = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
user.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
user.FindWindowW.argtypes, user.FindWindowW.restype = [wintypes.LPCWSTR, wintypes.LPCWSTR], wintypes.HWND
user.GetDC.argtypes, user.GetDC.restype = [wintypes.HWND], wintypes.HDC
user.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
gdi.CreateCompatibleDC.argtypes, gdi.CreateCompatibleDC.restype = [wintypes.HDC], wintypes.HDC
gdi.CreateCompatibleBitmap.argtypes, gdi.CreateCompatibleBitmap.restype = [wintypes.HDC, ctypes.c_int, ctypes.c_int], wintypes.HBITMAP
gdi.SelectObject.argtypes, gdi.SelectObject.restype = [wintypes.HDC, wintypes.HGDIOBJ], wintypes.HGDIOBJ
gdi.DeleteObject.argtypes, gdi.DeleteDC.argtypes = [wintypes.HGDIOBJ], [wintypes.HDC]
gdi.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]
user.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
user.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
user.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # real pixels on scaled screens


def title(name):
    return f"Agent preview - {name}"


def find(name):
    return user.FindWindowW(None, title(name))


APPS = ("wallpaper64.exe", "wallpaper32.exe")  # the user may run either build


def running_app():
    """The file name of the app that runs now, or None."""
    listed = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True,
                            stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW).stdout.lower()
    return next((a for a in APPS if f'"{a}"' in listed), None)


def control(*args, raw=""):
    """`raw` is added to the command line as it is; the app reads settings in its own way of quoting."""
    app = running_app()
    if app is None:
        raise ValueError("Wallpaper Engine is not running. Ask the user to start it, then try again.")
    subprocess.Popen(subprocess.list2cmdline([str(catalog.APP / app), "-control", *map(str, args)]) + raw,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def capture(hwnd):
    r = wintypes.RECT()
    user.GetClientRect(hwnd, ctypes.byref(r))
    w, h = r.right, r.bottom
    if not w or not h:
        raise ValueError("The preview window is minimised. Ask the user to restore it, or close the preview and try again.")
    dc = user.GetDC(hwnd)
    mem, bmp = gdi.CreateCompatibleDC(dc), gdi.CreateCompatibleBitmap(dc, w, h)
    old = gdi.SelectObject(mem, bmp)
    ok = user.PrintWindow(hwnd, mem, 3)  # client area only + GPU-drawn content
    gdi.SelectObject(mem, old)
    header = (ctypes.c_int32 * 10)(40, w, -h, 1 | (32 << 16), 0, 0, 0, 0, 0, 0)
    buf = ctypes.create_string_buffer(w * h * 4)
    gdi.GetDIBits(dc, bmp, 0, h, buf, header, 0)
    gdi.DeleteDC(mem)
    gdi.DeleteObject(bmp)
    user.ReleaseDC(hwnd, dc)
    if not ok:
        raise ValueError("Windows refused to draw the preview window.")
    return Image.frombuffer("RGB", (w, h), buf, "raw", "BGRX", 0, 1).copy()


def blank(im):
    return max(ImageStat.Stat(im).stddev) < 0.5


def motion_grid(a, b):
    """Average change of each ninth of the picture, 0 (still) to 255."""
    diff = ImageChops.difference(a, b).convert("L")
    w, h = diff.size
    return [[round(ImageStat.Stat(diff.crop((w * c // 3, h * r // 3, w * (c + 1) // 3, h * (r + 1) // 3))).mean[0], 2)
             for c in range(3)] for r in range(3)]


LOG = catalog.APP / "log.txt"
ENTRY = re.compile(r"^\d{4}-\d\d-\d\dT[\d:]+Z, \d+: ", re.M)
NOISE = ("icon create err", "Forcing update", "Error: LABLOG ")
opened = {}  # wallpaper name -> size of the app's log when its preview was last (re)opened


def log_size():
    return LOG.stat().st_size if LOG.exists() else 0


def errors(name):
    """What the app logged since this preview was opened: shader and script errors, missing files. For a web page, its own errors."""
    if name in web_errors:
        return web_errors[name][:20]
    if not LOG.exists():
        return []
    start = opened.get(name, 0)
    with LOG.open("rb") as f:
        f.seek(start if start <= log_size() else 0)
        text = f.read(200_000).decode("utf-8", "replace").replace("\r", "")
    out = []
    for item in ENTRY.split(text)[1:]:
        item = item.strip().replace(str(catalog.APP) + "\\", "")[:1500]
        if item and item not in out and not item.startswith(NOISE):
            out.append(item)
    return out[:20]


def printed(name):
    """Lines a Test Lab copy's scripts printed with console.log, in order, repeats included."""
    if not LOG.exists():
        return []
    start = opened.get(name, 0)
    with LOG.open("rb") as f:
        f.seek(start if start <= log_size() else 0)
        text = f.read(400_000).decode("utf-8", "replace").replace("\r", "")
    lines = [item.strip()[len("Error: LABLOG "):][:300] for item in ENTRY.split(text)[1:] if item.startswith("Error: LABLOG ")]
    return lines[:100]


# web pages: the app does not log their errors, so the preview runs a copy that reports them to this server

web_errors = {}
REPORTER = """<script>(function(){var n=0,send=function(t){if(n++<50)new Image().src='http://127.0.0.1:%d/%s?'+encodeURIComponent(t.slice(0,500))};
addEventListener('error',function(e){send(e.message?e.message+' ('+decodeURIComponent((e.filename||'').split('/').pop())+', line '+e.lineno+')':'Could not load '+decodeURIComponent((e.target.src||e.target.href||'a file').split('/').pop()))},true);
addEventListener('unhandledrejection',function(e){send('Unhandled promise: '+e.reason)});
['error','warn'].forEach(function(k){var old=console[k];console[k]=function(){send('console.'+k+': '+[].join.call(arguments,' '));old.apply(console,arguments)}})})()</script>"""


class Reports(BaseHTTPRequestHandler):
    port = None

    def do_GET(self):
        name, _, text = self.path[1:].partition("?")
        found, text = web_errors.get(urllib.parse.unquote(name)), urllib.parse.unquote(text)
        if found is not None and text not in found and len(found) < 50:
            found.append(text)
        self.send_response(204)
        self.end_headers()

    def log_message(self, *args):
        pass  # stdout belongs to the MCP connection


def web_copy(project):
    """A folder beside the projects with the same files (as links, not copies) and a main page that reports its errors."""
    if not Reports.port:
        server = ThreadingHTTPServer(("127.0.0.1", 0), Reports)
        Reports.port = server.server_port
        threading.Thread(target=server.serve_forever, daemon=True).start()
    out = project.dir.parent / "_preview" / project.name
    shutil.rmtree(out, ignore_errors=True)
    main = project.dir / project.info["file"]
    for file in project.dir.rglob("*"):
        target = out / file.relative_to(project.dir)
        if file.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif file != main:
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.link(file, target)
            except OSError:  # a disk without links, or a file the open page still uses
                if not (target.exists() and os.path.samefile(file, target)):
                    shutil.copyfile(file, target)
    page = main.read_text("utf-8", "replace")
    at = re.search(r"<head[^>]*>|<html[^>]*>|<!doctype[^>]*>", page, re.I)
    at = at.end() if at else 0
    (out / project.info["file"]).write_text(page[:at] + REPORTER % (Reports.port, urllib.parse.quote(project.name)) + page[at:], "utf-8")
    web_errors[project.name] = []
    return out / "project.json"


def apply_settings(name, values):
    """Show other values of the user settings in the open window. Nothing is saved."""
    text = json.dumps(values, separators=(",", ":"))
    if ")~END" in text:
        raise ValueError("A setting's text cannot contain ')~END'.")
    control("applyProperties", "-location", title(name), raw=f" -properties RAW~({text})~END")


def hover(hwnd, spot, seconds=0.6):
    """Hold the window so that the user's real cursor, which is never moved, is over `spot`. Returns how far off it ended."""
    end = time.monotonic() + seconds
    while True:
        point, box = wintypes.POINT(), wintypes.RECT()
        user.GetCursorPos(ctypes.byref(point))
        user.ScreenToClient(hwnd, ctypes.byref(point))
        user.GetWindowRect(hwnd, ctypes.byref(box))
        dx, dy = point.x - spot[0], point.y - spot[1]
        if time.monotonic() > end:
            return max(abs(dx), abs(dy))
        user.SetWindowPos(hwnd, None, box.left + dx, box.top + dy, 0, 0, 0x1 | 0x4 | 0x10)  # keep size, order and focus
        time.sleep(0.03)


def hovered(name, spot, count, gap):
    """Pictures with the cursor at `spot` (fractions of the window), and whether it stayed there."""
    hwnd, box, size = find(name), wintypes.RECT(), wintypes.RECT()
    user.GetWindowRect(hwnd, ctypes.byref(box))
    user.GetClientRect(hwnd, ctypes.byref(size))
    target, out, steady = (round(spot[0] * size.right), round(spot[1] * size.bottom)), [], True
    try:
        for i in range(count):
            for _ in range(4):
                off = hover(hwnd, target, 0.6 if i == 0 else gap)
                if off <= size.right * 0.02:
                    break
            steady &= off <= size.right * 0.02
            out.append(capture(hwnd))
    finally:
        user.SetWindowPos(hwnd, None, box.left, box.top, 0, 0, 0x1 | 0x4 | 0x10)
    return out, steady


def new_sheets(project):
    """Sprite sheets the app has no texture file for yet. It makes one on opening, but shows the frames only from the next opening."""
    out = []
    for info in (project.dir / "materials").rglob("*.tex-json"):
        made = info.with_suffix(".tex")
        if (not made.exists() or made.stat().st_mtime < info.stat().st_mtime) and "spritesheetsequences" in info.read_text("utf-8", "replace"):
            out.append(made)
    return out


def show(project, wait, gap, full=False):
    """Open or reload the window, at most 1280x720 or at the canvas's own size."""
    w, h = project.window
    ratio = min(1, 3840 / w, 2160 / h) if full else min(1280 / w, 720 / h)
    size = round(w * ratio), round(h * ratio)
    if find(project.name):
        r = wintypes.RECT()
        user.GetClientRect(find(project.name), ctypes.byref(r))
        if (r.right, r.bottom) != size:  # reopening keeps the old size
            close(project.name)
            time.sleep(0.5)
    sheets, start = new_sheets(project), time.time()
    opened[project.name] = log_size()
    command = ("openWallpaper", "-file", web_copy(project) if project.kind == "web" else project.dir / "project.json", "-playInWindow", title(project.name),
               "-width", size[0], "-height", size[1])
    control(*command)
    end = time.monotonic() + 15
    if sheets:
        while time.monotonic() < end - 7 and not all(s.exists() and s.stat().st_mtime >= start - 2 for s in sheets):
            time.sleep(0.25)
        time.sleep(1)
        control(*command)
    while not find(project.name):
        if time.monotonic() > end:
            raise ValueError("The preview window did not open within 15 seconds. Wallpaper Engine may be showing an error.")
        time.sleep(0.25)
    time.sleep(wait)  # a window that was already open still shows the old version at first
    first = capture(find(project.name))
    while blank(first) and time.monotonic() < end:
        time.sleep(0.5)
        first = capture(find(project.name))
    time.sleep(gap)
    return first, capture(find(project.name))


def frames(name, count, gap):
    """`count` pictures, `gap` seconds apart, and the seconds they really took."""
    out, start = [], time.monotonic()
    for i in range(count):
        time.sleep(max(0, start + i * gap - time.monotonic()))
        if not find(name):
            raise ValueError("The preview window was closed while taking pictures.")
        out.append(capture(find(name)))
    return out, max(time.monotonic() - start, count * gap)


def save_clip(pictures, seconds, path, width):
    """Animated WebP keeps the colors; GIF opens everywhere but has only 256."""
    size = width, round(pictures[0].height * width / pictures[0].width)
    pictures = [p.resize(size, Image.Resampling.LANCZOS) for p in pictures]
    timing = dict(save_all=True, duration=round(1000 * seconds / len(pictures)), loop=0)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix == ".gif":
        palette = pictures[len(pictures) // 2].quantize(256)
        pictures = [p.quantize(palette=palette, dither=Image.Dither.NONE) for p in pictures]
        pictures[0].save(path, append_images=pictures[1:], **timing)
    else:
        pictures[0].save(path, append_images=pictures[1:], quality=82, method=3, **timing)


def close(name):
    """Only acts when our own window exists, so it can never close the desktop wallpaper."""
    if not find(name):
        return False
    control("closeWallpaper", "-location", title(name))
    for _ in range(20):
        if not find(name):
            return True
        time.sleep(0.25)
    raise ValueError("The preview window did not close. The user can close it by hand.")


def forget(project):
    """Remove the copy made for a web preview."""
    if project.kind == "web":
        shutil.rmtree(project.dir.parent / "_preview" / project.name, ignore_errors=True)
