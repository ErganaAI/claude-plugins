"""The script of a video (board, version 3), checked strictly before anything is opened, spoken or drawn (DR-0503.D1).

    load(path, cwd)   the Board with its paths resolved, or a Refused whose one line names the scene and what is
                      accepted (DR-0432.D1)

    {"title", "subtitle"?, "kind": "release"|"tour", "lang": "en"|"fr", "picture": the first frame's drawing (SVG),
     "colors"?: {"ground"?: [two dark colours], "accent"?, "highlight"?}, "font"?, "audience"?: "company"|"public",
     "logo"? (public only),
     "scenes": [{"say": [phrases], "draw": {"piece", ...} | "screen": {...}}]}
    screen: {"url" | "folder" (+"path"?) | "pictures", "title"?, "width"?, "height"?, "dark"?, "moves"?}
    move:   {"do", "phrase" (from 0), "delay"? (frames), ...MOVES[do]}

A `folder`, the `font` and the `logo` are relative to the current directory and inside its repository; pictures, the
first frame's included, are relative to the script.
Loaded by its path, as programs.py is. Python 3.9, standard library only.
"""
import collections
import json
import math
import os
import re
import urllib.parse
import xml.etree.ElementTree

#: The limits of a video (DR-0506.D1), here only: its length without the ending, its script, its file.
MAX_SECONDS = {"release": 60.0, "tour": 600.0}
MAX_CHARS, MAX_BYTES = 12000, 100000000
MAX_PHRASE_BYTES, MAX_TYPED, MAX_PICTURE_BYTES = 4800, 200, 8000000
#: Each drawn piece: its fields, and the fields of the items of those that hold objects (film/film.js draws them).
PIECES = {
    "steps": ({"steps"}, {"steps": {"title", "note"}}),
    "flow": ({"boxes"}, {"boxes": {"title", "note"}}),
    "window": ({"title", "side", "heading", "rows", "button", "change"},
               {"rows": {"text", "tag"}, "change": {"row", "text", "tag"}}),
    "chat": ({"title", "messages"}, {"messages": {"from", "text", "me"}}),
    "terminal": ({"title", "commands"}, {"commands": {"command", "output"}}),
    "numbers": ({"figures"}, {"figures": {"value", "label", "prefix", "suffix"}}),
    "closing": ({"title", "link"}, {}),
}
#: Each move: (fields it needs, fields it may have), besides do, phrase and delay.
MOVES = {"zoom": (("target",), ("scale",)), "wide": ((), ()), "highlight": (("target",), ()),
         "click": (("target",), ()), "type": (("target", "text"), ()), "press": (("key",), ()),
         "scroll": (("target",), ()), "goto": (("url",), ()), "play": ((), ("seconds",)), "next": ((), ())}
PICTURE_MOVES = ("zoom", "wide", "highlight", "click", "next")
SCREEN = ("url", "folder", "path", "pictures", "title", "width", "height", "dark", "moves")
SIZES = {"width": (320, 1920, 1120), "height": (240, 1200, 500)}
SCRIPT = ("title", "subtitle", "kind", "lang", "picture", "colors", "font", "audience", "logo", "scenes")
COLORS = ("ground", "accent", "highlight")
GROUND = ["#0f1626", "#233252"]  # film.css's --deep-a and --deep-b, which a script without a ground gets
SVG = "{http://www.w3.org/2000/svg}"
MAX_DRAWING_BYTES, MAX_FONT_BYTES = 300000, 2000000
MAX_ELEMENTS, MAX_DEPTH, MAX_USES = 3000, 40, 100
PART = re.compile(r"#[A-Za-z0-9_.:-]+")  # a browser decodes any other spelling its own way
INSIDE = re.compile(r"\s*(#|data:image/(png|jpe?g|webp|gif)\b)", re.I)
OUTSIDE = re.compile(r"@import|\\|image-set|\bsrc\(|\bimage\(|url\(\s*['\"]?(?!\s*['\"]?(#|data:image/(png|jpe?g|webp|gif)))", re.I)
FONTS = {b"wOF2", b"wOFF", b"OTTO", b"\0\1\0\0", b"true"}
LOGO = '"logo" is an SVG, PNG or JPEG file of at most 300 KB inside the repository you run this in'
DRAWING = '"picture" is an SVG file drawn for the first frame, viewBox="0 0 640 360", at most 300 KB'
LOCAL = re.compile(r"(localhost|([a-z0-9-]+\.)*localhost|127\.0\.0\.1|\[::1\])(:\d{1,5})?", re.I)
ONLY_HERE = "only an app on this computer can be filmed: http://localhost, *.localhost, 127.0.0.1 or [::1]"

Board = collections.namedtuple("Board", "data")
Refused = collections.namedtuple("Refused", "message")


def words(text):
    return " ".join(text.split())


def split_url(address):
    """An address in its parts, or None when it is malformed ("http://[::1:3000/")."""
    try:
        return urllib.parse.urlsplit(address)
    except ValueError:
        return None


def local_url(address):
    """Whether an http(s) address is this computer's, read the way a browser reads it."""
    if not isinstance(address, str) or "\\" in address or any(c <= " " or c == "\x7f" for c in address):
        return False
    parts = split_url(address)
    if not parts:
        return False
    found = LOCAL.fullmatch(parts.netloc)
    return parts.scheme in ("http", "https") and bool(found) and int((found[3] or ":0")[1:]) < 65536


def repository(cwd):
    folder = os.path.realpath(cwd)
    while not os.path.exists(os.path.join(folder, ".git")):
        if os.path.dirname(folder) == folder:
            return None
        folder = os.path.dirname(folder)
    return folder


def image_size(data):
    """(width, height) of a PNG or a JPEG, else None."""
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) > 24:
        return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    if data[:2] != b"\xff\xd8":
        return None
    at = 2
    while at + 9 < len(data) and data[at] == 0xFF:
        marker, length = data[at + 1], int.from_bytes(data[at + 2:at + 4], "big")
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            return int.from_bytes(data[at + 7:at + 9], "big"), int.from_bytes(data[at + 5:at + 7], "big")
        at += 2 + length
    return None


def channels(colour):
    return [int(colour[i:i + 2], 16) for i in (1, 3, 5)]


def contrast(one, other):
    """The WCAG contrast of two #rrggbb colours, 1 to 21."""
    def light(colour):
        r, g, b = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
                   for c in (v / 255 for v in channels(colour))]
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    high, low = sorted((light(one), light(other)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def read_file(path, most):
    """The file's bytes, or None when it cannot be read, is empty or is larger than `most`."""
    try:
        with open(path, "rb") as f:
            data = f.read(most + 1)
    except (OSError, ValueError):
        return None
    return data if 0 < len(data) <= most else None


def drawing(path, what=DRAWING, frame=True):
    """(the SVG's root element, None), or (None, why not): a still picture with nothing outside the file, nothing that
    runs and nothing that takes the browser long. `frame`: it has the first frame's size."""
    data = read_file(path, MAX_DRAWING_BYTES)
    if data is None:
        return None, "%s: this one cannot be read, is empty or is larger" % what
    if re.search(rb"<!(DOCTYPE|ENTITY)", data, re.I) or b"\0" in data:
        return None, "%s, in UTF-8, without a DOCTYPE" % what
    if re.search(rb"<\?(?!xml\s)", data):  # a stylesheet's, which the parser drops and a browser applies
        return None, "%s, without a <? line other than <?xml" % what
    try:
        root = xml.etree.ElementTree.fromstring(data)
    except (xml.etree.ElementTree.ParseError, ValueError, LookupError, RecursionError) as error:
        return None, "%s: this one is not well formed (%s)" % (what, words(str(error))[:80])
    if root.tag != SVG + "svg" or frame and (
            (root.get("viewBox") or "").replace(",", " ").split() != ["0", "0", "640", "360"]):
        return None, '%s, with xmlns="http://www.w3.org/2000/svg"' % what
    count, uses, holders, left = 0, [], set(), [(root, ())]
    while left:  # not a recursion: the depth is the file's
        node, above = left.pop()
        count += 1
        if count > MAX_ELEMENTS or len(above) > MAX_DEPTH:
            return None, "%s, with at most %d elements, %d deep" % (what, MAX_ELEMENTS, MAX_DEPTH)
        name = node.tag.rsplit("}", 1)[-1].lower() if isinstance(node.tag, str) else ""
        shown = node.tag.rsplit("}", 1)[-1] if name else ""
        if name in ("script", "foreignobject", "iframe", "set") or name.startswith("animate"):
            return None, "%s, without <%s>: a still picture" % (what, shown)
        if name == "style" and len(node):
            return None, "%s: a <style> holds only text" % what
        texts, styles = ([node.text or ""] if name == "style" else []), [node.get("style") or ""]
        styles += texts
        above += (node.get("id"),)
        for key, value in node.attrib.items():
            key = key.rsplit("}", 1)[-1].lower()
            if key.startswith("on") or key == "href" and not INSIDE.match(value):
                return None, '%s: "%s" is refused, only #ids and pictures in data:image (PNG, JPEG) are drawn' % (what, key[:40])
            if key == "href" and name == "use":
                if not PART.fullmatch(value):
                    return None, '%s: a <use> names its part "#" then letters, digits, - _ . or :' % what
                uses.append(value[1:])
                holders.update(above)
            texts.append(value)
        for text in texts:
            if OUTSIDE.search(text):
                return None, "%s: an outside address or a CSS escape is refused, only #ids and pictures in data:image (PNG, JPEG) are drawn" % what
        if any(re.search(r"\banimation\b|@keyframes", text, re.I) for text in styles):
            return None, "%s, without an animation in its styles: a still picture" % what
        left += [(child, above) for child in node]
    if len(uses) > MAX_USES or holders.intersection(uses):
        return None, "%s, with at most %d <use>, none of a part that holds a <use>" % (what, MAX_USES)
    return root, None


def in_repository(name, cwd):
    """The real path of a file inside the repository, or None."""
    root = repository(cwd)
    if not root or not isinstance(name, str) or not name.strip() or "\0" in name:
        return None
    try:
        real = os.path.realpath(os.path.join(cwd, name))
        return real if real.startswith(root + os.sep) and os.path.isfile(real) else None
    except (OSError, ValueError):  # a name no file can have
        return None


def check_look(data, cwd, base):
    """The first frame's picture, the company's colours, typeface and logo, and who the video is for."""
    name = data.get("picture")
    if not isinstance(name, str) or not name.strip() or "\0" in name:
        yield 'the script needs "picture": %s' % DRAWING
    else:
        why = drawing(os.path.join(base, name))[1]
        if why:
            yield why
    colors = data.get("colors", {})
    if not isinstance(colors, dict):
        yield '"colors" is an object: %s' % ", ".join(COLORS)
        return
    yield from unknown(colors, COLORS, "colors", "the colours")
    ground = colors.get("ground", GROUND)
    asked = (ground if isinstance(ground, list) else [None]) + [colors[k] for k in COLORS[1:] if k in colors]
    if not isinstance(ground, list) or len(ground) != 2 \
            or not all(isinstance(c, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", c) for c in asked):
        yield 'colors: "ground" is two colours, "accent" and "highlight" one each, all written #rrggbb'
        return
    for colour in ground:
        if contrast(colour, "#ffffff") < 10:
            yield 'colors: the ground %s is too light under a white title: take a darker one' % colour
    for colour in ground if "highlight" in colors else []:
        if contrast(colour, colors["highlight"]) < 3:
            yield 'colors: the highlight %s does not show on the ground %s: take a lighter one' % (
                colors["highlight"], colour)
            break
    if "accent" in colors and contrast(colors["accent"], "#ffffff") < 4.5:
        yield 'colors: white text cannot be read on the accent %s: take a darker shade of it, and give this one as ' \
              '"highlight"' % colors["accent"]
    if "font" in data:
        path = in_repository(data["font"], cwd)
        if not path or (read_file(path, MAX_FONT_BYTES) or b"")[:4] not in FONTS:
            yield '"font" is a WOFF2, WOFF, TTF or OTF file of at most 2 MB inside the repository you run this in'
    audience = data.get("audience", "company")
    if audience not in ("company", "public"):
        yield '"audience" is "company" (the default) or "public"'
    if "logo" in data:
        path = in_repository(data["logo"], cwd)
        if audience != "public":
            yield 'a "logo" ends a video for people outside the company only: "audience": "public"'
        elif not path:
            yield LOGO
        elif path.lower().endswith(".svg"):
            why = drawing(path, LOGO, frame=False)[1]
            if why:
                yield why
        elif not image_size(read_file(path, MAX_DRAWING_BYTES) or b""):
            yield LOGO


def number(value, least, most):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and least <= value <= most


def whole(value, least, most):
    return number(value, least, most) and isinstance(value, int)


def unknown(found, accepted, where, what):
    for name in found:
        if name not in accepted:
            yield '%s: unknown field "%s" of %s: %s' % (where, words(str(name))[:40], what, ", ".join(accepted))


def check_draw(draw, at):
    piece = draw.get("piece") if isinstance(draw, dict) else None
    if not isinstance(piece, str) or piece not in PIECES:
        yield "%s: unknown piece %s. The pieces are: %s" % (at, json.dumps(piece)[:40], ", ".join(sorted(PIECES)))
        return
    fields, items = PIECES[piece]
    yield from unknown(draw, ["piece"] + sorted(fields), at, "the piece " + piece)
    for name, accepted in items.items():
        value = draw.get(name)
        for item in value if isinstance(value, list) else [value]:
            if isinstance(item, dict):
                yield from unknown(item, sorted(accepted), at, "an item of " + name)


def check_target(target, pictures, at):
    if isinstance(target, list) and len(target) == 4 and all(number(v, 0, 100000) for v in target) \
            and target[2] > 0 and target[3] > 0:
        return
    if not pictures and isinstance(target, str) and target.strip() and len(target) <= 500:
        return
    yield '%s: "target" is %s' % (at, "a box [x, y, width, height] in the picture" if pictures else
                                  "a CSS selector, text=..., or a box [x, y, width, height]")


def check_move(move, phrases, pictures, at):
    do = move.get("do") if isinstance(move, dict) else None
    accepted = PICTURE_MOVES if pictures else tuple(m for m in MOVES if m != "next")
    if do not in accepted:
        yield "%s: unknown move %s: %s" % (at, json.dumps(do)[:40], ", ".join(accepted))
        return
    needed, more = MOVES[do]
    yield from unknown(move, ("do", "phrase", "delay") + needed + more, at, "the move " + do)
    phrase = move.get("phrase")
    if not whole(phrase, 0, phrases - 1):
        yield "%s is keyed to phrase %s, and the scene has %d (counted from 0)" % (
            at, json.dumps(phrase)[:20], phrases)
    if not whole(move.get("delay", 0), 0, 600):
        yield '%s: "delay" is a whole number of frames, 0 to 600' % at
    for name in needed:
        if name not in move:
            yield '%s: the move %s needs "%s"' % (at, do, name)
            return
    if "target" in needed:
        yield from check_target(move["target"], pictures, at)
        if do == "scroll" and not isinstance(move["target"], str):
            yield '%s: scroll takes a CSS selector or text=...' % at
    for name, most in (("text", MAX_TYPED), ("key", 40)):
        if name in needed and not (isinstance(move[name], str) and 0 < len(move[name]) <= most):
            yield '%s: "%s" is a text of at most %d characters' % (at, name, most)
    if "scale" in move and move["scale"] != "fit" and not number(move["scale"], 1, 4):
        yield '%s: "scale" is "fit" or a number from 1 to 4' % at
    if "seconds" in move and not number(move["seconds"], 0.5, 3):
        yield '%s: "seconds" is a number from 0.5 to 3' % at
    if do == "goto":
        url = move["url"]
        relative = isinstance(url, str) and url.startswith("/") and not url.startswith("//") and "\\" not in url
        if not relative and not local_url(url):
            yield "%s: %s, or a path of it" % (at, ONLY_HERE)


def check_screen(screen, phrases, at, cwd, base):
    if not isinstance(screen, dict):
        yield "%s: a screen is an object: %s" % (at, ", ".join(SCREEN))
        return
    yield from unknown(screen, SCREEN, at, "a screen")
    kinds = [k for k in ("url", "folder", "pictures") if k in screen]
    if len(kinds) != 1:
        yield '%s: a screen has exactly one of "url", "folder" or "pictures"' % at
        return
    kind = kinds[0]
    if "path" in screen:
        path = screen["path"]
        if kind != "folder" or not isinstance(path, str) or not path.startswith("/") or "\\" in path:
            yield '%s: "path" goes with "folder" and starts with /' % at
    for name, (least, most, _) in SIZES.items():
        if name in screen and (kind == "pictures" or not whole(screen[name], least, most)):
            yield '%s: "%s" is from %d to %d, for a url or a folder' % (at, name, least, most)
    if "dark" in screen and not isinstance(screen["dark"], bool):
        yield '%s: "dark" is true or false' % at
    if "title" in screen and not isinstance(screen["title"], str):
        yield '%s: "title" is a text' % at
    if kind == "url" and not local_url(screen["url"]):
        yield "%s: %s" % (at, ONLY_HERE)
    if kind == "folder":
        folder, root = screen["folder"], repository(cwd)
        try:
            real = os.path.realpath(os.path.join(cwd, folder)) if isinstance(folder, str) else ""
        except (OSError, ValueError):  # a name no folder can have
            real = ""
        if not root or not (real == root or real.startswith(root + os.sep)):
            yield '%s: "folder" is a folder inside the repository you run this in' % at
        elif not os.path.isdir(real):
            yield '%s: there is no such folder in the repository' % at
    if kind == "pictures":
        yield from check_pictures(screen["pictures"], at, base)
    moves = screen.get("moves", [])
    if not isinstance(moves, list) or len(moves) > 40:
        yield '%s: "moves" is a list of at most 40' % at
        return
    for i, move in enumerate(moves, 1):
        yield from check_move(move, phrases, kind == "pictures", "%s, move %d" % (at, i))
    shown = 1 + sum(1 for m in moves if isinstance(m, dict) and m.get("do") == "next")
    if kind == "pictures" and isinstance(screen["pictures"], list) and shown > len(screen["pictures"]):
        yield '%s: more "next" moves than pictures after the first' % at


def check_pictures(pictures, at, base):
    if not isinstance(pictures, list) or not 1 <= len(pictures) <= 40 \
            or not all(isinstance(p, str) and "\0" not in p for p in pictures):
        yield '%s: "pictures" is a list of 1 to 40 PNG or JPEG files' % at
        return
    first = None
    for name in pictures:
        path = os.path.join(base, name)
        try:
            with open(path, "rb") as f:
                size = image_size(f.read(MAX_PICTURE_BYTES)) if os.path.getsize(path) <= MAX_PICTURE_BYTES else None
        except (OSError, ValueError):  # ValueError: a name no file can have
            size = None
        if not size or min(size) < 1:
            yield '%s: %s is not a PNG or JPEG file of at most 8 MB' % (at, json.dumps(name)[:80])
            return
        first = first or size
        if size != first:  # the scene has one size: another would be stretched, its boxes in the wrong place
            yield "%s: %s is %d x %d pixels and the first picture %d x %d: a scene's pictures have the same size" % (
                (at, json.dumps(name)[:80]) + size + first)


def problems(data, cwd, base):
    if not isinstance(data, dict):
        yield "the script is a JSON object: title, kind, lang, scenes"
        return
    yield from unknown(data, SCRIPT, "the script", "the script")
    title = data.get("title")
    if not isinstance(title, str) or not title.strip():
        yield 'the script needs a "title"'
    if not isinstance(data.get("subtitle", ""), str):
        yield '"subtitle" is a text'
    if data.get("kind") not in ("release", "tour"):
        yield 'the script\'s "kind" is "release" or "tour"'
    if data.get("lang") not in ("en", "fr"):
        yield 'the script\'s "lang" is "en" or "fr"'
    scenes = data.get("scenes")
    if not isinstance(scenes, list) or not 1 <= len(scenes) <= 60:
        yield 'the script needs "scenes", 1 to 60'
        return
    total = 0
    for n, scene in enumerate(scenes, 1):
        at = "Scene %d" % n
        if not isinstance(scene, dict):
            yield "%s is an object: say, and draw or screen" % at
            return
        yield from unknown(scene, ("say", "draw", "screen"), at, "a scene")
        say = scene.get("say")
        if not isinstance(say, list) or not say or not all(isinstance(p, str) and p.strip() for p in say):
            yield '%s needs "say": a list of phrases, each with words' % at
            return
        for phrase in say:
            if len(words(phrase).encode("utf-8", "replace")) > MAX_PHRASE_BYTES:
                yield "%s has a phrase of more than %d bytes: split it" % (at, MAX_PHRASE_BYTES)
            total += len(words(phrase))
        if ("draw" in scene) == ("screen" in scene):
            yield '%s has exactly one of "draw" or "screen"' % at
        elif "draw" in scene:
            yield from check_draw(scene["draw"], at)
        else:
            yield from check_screen(scene["screen"], len(say), at, cwd, base)
        if data.get("audience", "company") == "company" and isinstance(scene.get("draw"), dict) \
                and scene["draw"].get("piece") == "closing":
            yield '%s: a closing message is for people outside the company ("audience": "public"). End on the change ' \
                  'itself: the video closes by itself' % at
    yield from check_look(data, cwd, base)
    if total > MAX_CHARS:
        yield "the script says %d characters, over %d: shorten it" % (total, MAX_CHARS)


def resolved(data, cwd, base):
    """The checked script with its phrases tidied and its files as full paths."""
    data["picture"] = os.path.realpath(os.path.join(base, data["picture"]))
    for name in ("font", "logo"):
        if name in data:
            data[name] = in_repository(data[name], cwd)
    for scene in data["scenes"]:
        scene["say"] = [words(p) for p in scene["say"]]
        screen = scene.get("screen")
        if screen and "folder" in screen:
            screen["folder"] = os.path.realpath(os.path.join(cwd, screen["folder"]))
        if screen and "pictures" in screen:
            screen["pictures"] = [os.path.realpath(os.path.join(base, p)) for p in screen["pictures"]]
    return data


def load(path, cwd):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.loads(f.read(1000000))
    except (OSError, ValueError, RecursionError) as error:
        return Refused("the script is not readable JSON: %s" % words(str(error))[:200])
    base = os.path.dirname(os.path.abspath(path))
    found = next(problems(data, cwd, base), None)
    return Refused(found) if found else Board(resolved(data, cwd, base))
