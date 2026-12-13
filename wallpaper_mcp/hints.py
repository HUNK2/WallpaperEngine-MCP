"""Explain the app's error messages: where in the wallpaper they come from, and how to fix them."""
import re

import check

SHADER = [
    (r"undeclared identifier 'fract'", "Write frac instead of fract."),
    (r"undeclared identifier 'texture2D'|untyped textures are deprecated", "Read a picture with texSample2D(g_Texture0, uv)."),
    (r"undeclared identifier 'dFd([xy])'", "Write dd{0} instead (fwidth also works)."),
    (r"'atan': no matching 2 parameter", "atan with two values is atan2(y, x)."),
    (r"undeclared identifier '(v_\w+)'", "Only main can see varyings such as {0}. Pass the value in as an argument to the function that needs it."),
    (r"undeclared identifier '(g_\w+)'", "Declare it at the top, e.g. 'uniform float g_Time;' or 'uniform vec2 g_PointerPosition;', each on its own line."),
    (r"undeclared identifier '(\w+)'", "{0} is not declared before it is used. Check its spelling, or declare it first."),
    (r"incorrect number of arguments to numeric-type constructor", "To make a vector from one number, write CAST2(x), CAST3(x) or CAST4(x)."),
    (r"cannot (?:implicitly )?convert from '\w*?([234]?)' to '\w*?([234]?)'", "The sizes do not match. Pick parts with .xy or .rgb, or make a vector with CAST2(), CAST3() or CAST4()."),
    (r"invalid subscript '(\w+)'", "That vector has no .{0}; a vec2 has only .x and .y."),
    (r"unable to unroll loop|loop does not appear to terminate", "Give the loop a fixed number of steps, e.g. for (int i = 0; i < 16; i++), and leave it early with break."),
    (r"not natively addressable|cannot be used as an l-value", "An array can only be written at a fixed index, or use separate variables."),
    (r"use of potentially uninitialized variable '?(\w+)", "Give {0} a value where it is declared."),
    (r"not completely initialized", "Set gl_FragColor on every path through main."),
    (r"syntax error", "A typing mistake near there: look for a missing ';', bracket or comma."),
    (r"redefinition of '?(\w+)", "{0} is declared twice. Rename one, or remove the second declaration."),
]
SCRIPT = [
    (r"Cannot read properties of null \(reading '(\w+)'\)", "Something was null when .{0} was read: usually getLayer with a name that does not exist (names are case sensitive) or a layer made later."),
    (r"Cannot (?:read|set) properties of undefined \(\w+ '(\w+)'\)", "Something was undefined when .{0} was used: often engine.userProperties with a wrong key, or a misspelled property. check_wallpaper finds both."),
    (r"(\w+) is not defined", "{0} does not exist. Check its spelling; search_reference 'script api' lists what the app has."),
    (r"(\w+) is not a function", "{0} is not a function here. Check its spelling and what it belongs to in search_reference 'script api'."),
    (r"SyntaxError", "A typing mistake, so the script does not run at all."),
]
OTHER = [
    (r"Failed opening: (\S+)", "{0} is not in the project. Import it with import_file or correct the path; read_file without a path lists the files."),
    (r"Failed opening:\s*$", "A file name is empty; this usually follows the missing file before it."),
    (r"Material\s+error:[\s\S]*Syntax error", "A material is empty or not valid JSON; this usually follows a missing file. check_wallpaper lists broken files."),
    (r"^Error: ", "Printed by a script with console.error."),
]


def first(rules, text):
    for pattern, fix in rules:
        m = re.search(pattern, text, re.M)
        if m:
            return fix.format(*[g or "" for g in m.groups()])
    return None


def explain(errors, project):
    """The errors, each with where it comes from and a fix where one is known."""
    if not errors:
        return errors
    found = check.scripts(project.scene) if project.kind == "scene" else []
    out = []
    for e in errors:
        text = str(e)
        notes = []
        shader = re.search(r"(shaders[\\/][\w\\/.-]+\.(?:frag|vert))\(\d+", text)
        if shader:
            fix = first(SHADER, text)
            word = re.search(r"undeclared identifier '(\w+)'|'(\w+)': no matching", text)
            if word:
                where = own_line(project, shader[1], word[1] or word[2])
                if where:
                    notes.append(where)
            if fix:
                notes.append("Fix: " + fix)
        elif text.startswith("Uncaught"):
            where = script_of(text, found, project)
            if where:
                notes.append(where)
            fix = first(SCRIPT, text)
            if fix:
                notes.append("Fix: " + fix)
        else:
            fix = first(OTHER, text)
            if fix:
                notes.append("Fix: " + fix)
        out.append(text + "".join("\n" + n for n in notes))
    return out


def own_line(project, path, word):
    """The first line of the project's own shader that uses `word`."""
    file = project.dir / path.replace("\\", "/")
    if not file.is_file():
        return None
    for n, line in enumerate(file.read_text("utf-8", "replace").splitlines(), 1):
        code = line.split("//")[0]
        if re.search(rf"\b{re.escape(word)}\b", code) and not re.match(r"\s*(varying|uniform|attribute)\b", code):
            return f"In your file {path.replace(chr(92), '/')} this is line {n}: {line.strip()[:120]}"
    return None


def script_of(text, found, project):
    """Which script an error comes from. The app's message does not say."""
    line = re.search(r"\(line (\d+), col \d+\)", text)
    line = int(line[1]) if line else 0
    if "SyntaxError" in text:
        said = {"problems": [], "warnings": []}
        check.syntax(found, said)
        hits = [p.split(". The script")[0] for p in said["problems"]]
        return ("From: " + "; ".join(hits[:3])) if hits else None
    word = re.search(r"reading '(\w+)'|setting '(\w+)'|(\w+) is not (?:defined|a function)", text)
    if not word:
        return None
    word = next(g for g in word.groups() if g)
    pattern = re.compile(rf"\b{re.escape(word)}\b")
    exact = [(w, c) for w, c in found if 0 < line <= len(c.splitlines()) and pattern.search(c.splitlines()[line - 1])]
    loose = exact or [(w, c) for w, c in found if pattern.search(c)]
    if not loose:
        return None
    places = []
    for where, code in loose[:3]:
        lines = code.splitlines()
        n = line if exact else next(i for i, l in enumerate(lines, 1) if pattern.search(l))
        places.append(f"the script of {where}, line {n}: {lines[n - 1].strip()[:100]}")
    return ("From " if len(places) == 1 else "Probably from one of: ") + "; ".join(places)
