"""The script of a video (board, version 3), checked strictly before anything is opened, spoken or drawn (DR-0488.D1).

    load(path, cwd)   the Board with its paths resolved, or a Refused whose one line names the scene and what is
                      accepted (DR-0432.D1)

    {"title", "subtitle"?, "kind": "release"|"tour", "lang": "en"|"fr",
     "scenes": [{"say": [phrases], "draw": {"piece", ...} | "screen": {...}}]}
    screen: {"url" | "folder" (+"path"?) | "pictures", "title"?, "width"?, "height"?, "dark"?, "moves"?}
    move:   {"do", "phrase" (from 0), "delay"? (frames), ...MOVES[do]}

A `folder` is relative to the current directory and inside its repository; pictures are relative to the script.
Loaded by its path, as programs.py is. Python 3.9, standard library only.
"""
import collections
import json
import math
import os
import re
import urllib.parse

MAX_SECONDS = {"release": 60.0, "tour": 120.0}
MAX_CHARS, MAX_PHRASE_BYTES, MAX_TYPED, MAX_PICTURE_BYTES = 6000, 4800, 200, 8000000
#: Each drawn piece: its fields, and the fields of the items of those that hold objects (film/film.js draws them).
PIECES = {
    "before-after": ({"before", "after", "beforeLabel", "afterLabel"}, {}),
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
        real = os.path.realpath(os.path.join(cwd, folder)) if isinstance(folder, str) and "\0" not in folder else ""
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
        except OSError:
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
    yield from unknown(data, ("title", "subtitle", "kind", "lang", "scenes"), "the script", "the script")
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
    if total > MAX_CHARS:
        yield "the script says %d characters, over %d: shorten it" % (total, MAX_CHARS)


def resolved(data, cwd, base):
    """The checked script with its phrases tidied and its files as full paths."""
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
