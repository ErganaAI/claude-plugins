"""`demo-video.py make <script.json> <out.mp4>`, run by the tool's own Python (DR-0486.D1, DR-0503.D1, DR-0506.D1).

Order, so that nothing is spoken for a video that cannot be made: the script was checked (board.py) and the programs
were (demo-video.py); the screens are opened and photographed (screens.py); the whole film is drawn once at one moment
per phrase with estimated timing, which finds texts that overflow and a film clearly too long; only then is anything
spoken (voice.py); then the real timing, the frames, the encoding.

Standard input: {"command", "cache", "ffmpeg", "browser": [what, kind, value, sandbox]}. Exit 0 made, 2 the script is
refused, 3 made silent although a voice was asked, 4 the voice's link is refused, 1 anything else.
"""
import base64
import collections
import glob
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import wave
import xml.etree.ElementTree

HERE = os.path.dirname(os.path.realpath(__file__))
FPS, RATE = 30, 48000
TITLE = 36
OUTRO, LOGO = 108, 54  # the ending, and what a logo adds to it (film/film.js)
ESTIMATE_CHARS_A_SECOND = 16
PHRASE_GAP, SCENE_GAP, FIRST_LEAD = 0.12, 0.25, 0.2
#: A voice may be a little faster than the estimate: only a film over its limit by this much is refused unspoken.
CLEARLY = 1.1
TAIL = 15
#: A contact sheet holds at most this many stills, three a row: more would be too small to read.
SHEET = 24
#: The film's stage: what a screen may take of it (film/film.js).
STAGE_W, STAGE_H = 604, 262
#: How much of the stage a zoom gives its target.
ROOM = 0.84

Browser = collections.namedtuple("Browser", "what kind value sandbox")


def load(name):
    path = os.path.join(HERE, name)
    scope = {"__name__": "ergana_demo_" + name[:-3], "__file__": path}
    with open(path, encoding="utf-8") as f:
        exec(compile(f.read(), path, "exec"), scope)  # no __pycache__ in the plugin's folder
    return scope


BOARD = load("board.py")


def say(message, stream=1):
    os.write(stream, (" ".join(str(message).split()) + "\n").encode("utf-8", "replace"))


def fail(message, code):
    say("demo-video: %s" % message, 2)
    return code


# ---- the work folder, and nothing left behind ----

def kill_started(work):
    """Every process this run started, with the browsers: stopped first so that none starts another."""
    seen = set()
    for _ in range(3):
        try:
            listed = subprocess.run(["ps", "-A", "-ww", "-o", "pid=,ppid=,args="], capture_output=True, text=True,
                                    errors="replace", timeout=10).stdout
        except (OSError, subprocess.TimeoutExpired):
            break
        rows = [line.split(None, 2) for line in listed.splitlines()]
        rows = [(int(r[0]), int(r[1]), r[2] if len(r) > 2 else "") for r in rows if len(r) > 1]
        mine = {os.getpid()} | seen
        for _ in range(8):
            mine |= {pid for pid, parent, args in rows if parent in mine or work in args}
        for pid in mine - seen - {os.getpid()}:
            try:
                os.kill(pid, signal.SIGSTOP)
            except OSError:
                pass
            seen.add(pid)
    for pid in seen:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


def guard(work, launch):
    numbers = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)

    def stopped(number, frame):
        for other in numbers:
            signal.signal(other, signal.SIG_IGN)
        kill_started(work)
        shutil.rmtree(work, ignore_errors=True)
        launch["remove_own"]()
        say("demo-video: stopped before the end; nothing is left", 2)
        os._exit(1)

    for number in numbers:
        signal.signal(number, stopped)


# ---- the first frame: the company's colours, its typeface and the feature's picture ----

def mixed(one, other, part):
    """`one` with `part` of `other` in it: the board's #rrggbb colours."""
    pairs = zip(*[[int(c[i:i + 2], 16) for i in (1, 3, 5)] for c in (one, other)])
    return "#" + "".join("%02x" % round(a + (b - a) * part) for a, b in pairs)


def look_of(colors):
    """The tokens of film.css that the script's colours change."""
    look = {}
    if "ground" in colors:
        look["--deep-a"], look["--deep-b"] = colors["ground"]
    if "accent" in colors:
        accent = colors["accent"]
        clear = "rgba(%d, %d, %d, %%s)" % tuple(int(accent[i:i + 2], 16) for i in (1, 3, 5))
        look.update({"--accent": accent, "--accent-soft": mixed("#ffffff", accent, 0.12),
                     "--accent-text": mixed(accent, "#000000", 0.18), "--accent-glow": clear % "0.30",
                     "--blob-a": clear % "0.16", "--on-deep-soft": mixed("#ffffff", accent, 0.25),
                     "--highlight": mixed(accent, "#ffffff", 0.3)})
    if "highlight" in colors:
        look["--highlight"] = colors["highlight"]
    return look


def base64_of(path):
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode("ascii")


def dressed(data, board):
    """What the film gets besides its scenes. The picture is an image of its own: it is given the film's colours, as
    variables, and the title's typeface, as "Film"."""
    look = look_of(data.get("colors", {}))
    font = base64_of(data["font"]) if "font" in data else None
    with open(os.path.join(HERE, "film", "film.css"), encoding="utf-8") as f:
        tokens = dict(re.findall(r"(--[\w-]+): (#[0-9a-fA-F]{6});", f.read()))
    tokens.update(look)
    root, why = board["drawing"](data["picture"])
    if why:
        return board["Refused"](why)
    xml.etree.ElementTree.register_namespace("", board["SVG"][1:-1])
    style = xml.etree.ElementTree.Element(board["SVG"] + "style")
    style.text = ("@font-face{font-family:Film;font-weight:100 900;src:url(data:font/woff2;base64,%s)}"
                  "svg{%sfont-family:Film,sans-serif}") % (
        font or base64_of(os.path.join(HERE, "film", "Inter.woff2")),
        "".join("%s:%s;" % pair for pair in tokens.items()))
    root.insert(0, style)
    root.set("width", "640")
    root.set("height", "360")
    drawn = base64.b64encode(xml.etree.ElementTree.tostring(root)).decode("ascii")
    made = {"look": look, "font": font, "picture": "data:image/svg+xml;base64," + drawn}
    if "logo" in data:
        kind = {".svg": "svg+xml", ".png": "png"}.get(os.path.splitext(data["logo"])[1].lower(), "jpeg")
        made["logo"] = "data:image/%s;base64,%s" % (kind, base64_of(data["logo"]))
    return made


# ---- the timeline and the film's data ----

def least_frames(draw, second):
    """How long a drawn piece needs for its own motion; `second`: the second phrase's start in the scene, or None."""
    def count(name):
        value = draw.get(name)
        return len(value) if isinstance(value, list) else 1

    piece = draw["piece"]
    if piece == "window":
        return 100 if second is None else max(24, second - 20) + 52
    if piece == "terminal":
        lines = draw.get("commands") if isinstance(draw.get("commands"), list) else []
        typed = 8
        for item in lines:
            item = item if isinstance(item, dict) else {}
            output = item.get("output") if isinstance(item.get("output"), list) else []
            typed += min(30, max(8, round(len(str(item.get("command", ""))) * 0.9))) + 4 + 3 * len(output)
        return typed + 24
    return {"steps": 16 * count("steps") + 44, "flow": 16 * count("boxes") + 56, "chat": 16 * count("messages") + 44,
            "numbers": 72, "closing": 60}[piece]


def place(shot, phrases):
    """A screen's pictures and camera moves at their frames, and the frame its last action ends."""
    pictures = [{"src": shot["first"], "at": 0}]
    moves, busy = [], 6
    fit = min(STAGE_W / shot["size"]["w"], STAGE_H / shot["size"]["h"])
    ring = None
    for action in shot["actions"]:
        start = max(busy, phrases[action["phrase"]][0] + action["delay"])
        if ring:  # a ring leaves when the next move starts
            ring["until"] = start
            ring = None
        for offset, move in action["moves"]:
            move = dict(move, at=start + offset)
            if move["do"] == "zoom":
                box, scale = move["box"], move.pop("scale")
                # "fit": the target with room around it, never enlarged past the picture's own pixels.
                wanted = fit * scale if scale != "fit" else min(
                    shot["native"], ROOM * STAGE_W / box["w"], ROOM * STAGE_H / box["h"])
                move["scale"] = max(fit, wanted)
            moves.append(move)
            if move["do"] == "highlight":
                ring = move
        for offset, src, cut in action["pictures"]:
            pictures.append({"src": src, "at": start + offset, "cut": cut})
        busy = start + action["length"]
    return pictures, moves, busy


def film_of(data, shots, durations, look):
    """(window.FILM, the phrases' frames) from the length of each phrase (seconds)."""
    scenes, spans, start = [], [], TITLE
    for i, scene in enumerate(data["scenes"]):
        cursor = FIRST_LEAD if i == 0 else 0.0
        phrases = []
        for j, seconds in enumerate(durations[i]):
            phrases.append((round(cursor * FPS), round((cursor + seconds) * FPS)))
            cursor += seconds + (SCENE_GAP if j == len(durations[i]) - 1 else PHRASE_GAP)
        length = max(1, round(cursor * FPS))
        if "screen" in scene:
            shot = shots[i]
            pictures, moves, busy = place(shot, phrases)
            length = max(length, busy + TAIL if shot["actions"] else 45)
            made = {"kind": "screen", "title": shot["title"], "size": shot["size"], "pictures": pictures,
                    "moves": moves}
        else:
            draw = scene["draw"]
            length = max(length, least_frames(draw, phrases[1][0] if len(phrases) > 1 else None))
            made = {k: v for k, v in draw.items() if k != "piece"}
            made["kind"] = draw["piece"]
        said = [{"from": start + a, "to": start + b, "text": text} for (a, b), text in zip(phrases, scene["say"])]
        made.update(start=start, len=length, phrases=said)
        scenes.append(made)
        spans += [(p["from"], p["to"]) for p in said]
        start += length
    film = {"lang": data["lang"], "title": data["title"], "subtitle": data.get("subtitle", ""), "scenes": scenes}
    film.update(look)
    film["total"] = start + ending(film)
    return film, spans


def ending(film):
    """The frames after the last scene. The video's length, and its limit, leave them out."""
    return OUTRO + (LOGO if film.get("logo") else 0)


def lasts(film):
    return (film["total"] - ending(film)) / FPS


def too_long(data, film, limit):
    return "the %s would last %.1f s without its ending, over its %.0f s: shorten the words or the moves" % (
        data["kind"], lasts(film), limit)


def check_film(render, data, film, spans, browser, work, limit):
    """Draws the film at one moment per phrase: None, or (message, exit code)."""
    opened = render["open_film"](film, browser)
    if isinstance(opened, render["Failure"]):
        return opened.message, 1
    try:
        if opened.problems:
            return opened.problems[0], 2
        if lasts(film) > limit:
            return too_long(data, film, BOARD["MAX_SECONDS"][data["kind"]]), 2
        for first, last in spans:
            failure = opened.draw((first + last) // 2, os.path.join(work, "check.jpg"))
            if failure:
                return failure.message, 1
    finally:
        opened.close()
    return None


# ---- the sound and the encoding ----

def seconds_of(path):
    with wave.open(path, "rb") as f:
        return f.getnframes() / f.getframerate()


def sound(path, wavs, spans, total):
    track = bytearray(round(total / FPS * RATE) * 2)
    for source, (first, _) in zip(wavs, spans):
        with wave.open(source, "rb") as f:
            pcm = f.readframes(f.getnframes())
        at = round(first / FPS * RATE) * 2
        room = max(0, len(track) - at)
        track[at:at + min(len(pcm), room)] = pcm[:room]
    with wave.open(path, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(RATE)
        f.writeframes(bytes(track))


def run_ffmpeg(ffmpeg, args):
    done = subprocess.run([ffmpeg, "-v", "error", "-y"] + args, capture_output=True, text=True, errors="replace",
                          stdin=subprocess.DEVNULL)
    return "" if done.returncode == 0 else " ".join(done.stderr.split())[-300:] or "exit %d" % done.returncode


def encode(ffmpeg, frames, audio, out):
    """At the best quality, once: None, or why not."""
    inputs = ["-framerate", str(FPS), "-i", os.path.join(frames, "%06d.jpg")]
    sound_args = ["-map", "0:v:0", "-an"]
    if audio:
        inputs += ["-i", audio]
        sound_args = ["-map", "0:v:0", "-map", "1:a:0", "-c:a", "aac", "-b:a", "96k", "-ar", str(RATE), "-ac", "1",
                      "-shortest"]
    why = run_ffmpeg(ffmpeg, inputs + ["-vf", "scale=in_range=pc:out_range=tv,format=yuv420p", "-c:v", "libx264",
                                       "-profile:v", "high", "-tune", "animation", "-pix_fmt", "yuv420p", "-r",
                                       str(FPS), "-g", "60", "-preset", "medium", "-crf", "24"]
                     + sound_args + ["-movflags", "+faststart", out])
    if why:
        return "the video cannot be encoded: " + why
    if os.path.getsize(out) > BOARD["MAX_BYTES"]:
        return "the video is over %d MB: shorten the scenes" % (BOARD["MAX_BYTES"] // 1000000)
    return None


def moments(film):
    """The first frame, one per phrase and the closing once its picture is back. A phrase's is late enough to show what
    its moves did: just before the next phrase, and for a scene's last phrase the end of the scene, before it fades. With a logo, the last frame too."""
    found = []
    for scene in film["scenes"]:
        after = [p["from"] - 1 for p in scene["phrases"][1:]] + [scene["start"] + scene["len"] - 8]
        found += [max(p["from"], at) for p, at in zip(scene["phrases"], after)]
    last = [film["total"] - 1] if film.get("logo") else []
    return [0] + found + [film["total"] - ending(film) + 80] + last


def sheet(ffmpeg, frames, picked, work):
    """The contact sheets of the frames of `picked`, three a row: (their files in `work`, None), or (None, why not)."""
    made = []
    for first in range(0, len(picked), SHEET):
        stills = picked[first:first + SHEET]
        folder = os.path.join(work, "sheet-%d" % (len(made) + 1))
        os.mkdir(folder)
        for n, at in enumerate(stills):
            shutil.copy(os.path.join(frames, "%06d.jpg" % (at + 1)), os.path.join(folder, "%04d.jpg" % (n + 1)))
        made.append(folder + ".png")
        why = run_ffmpeg(ffmpeg, ["-framerate", "1", "-i", os.path.join(folder, "%04d.jpg"), "-vf",
                                  "scale=426:240,tile=3x%d:padding=6:margin=6:color=white" % ((len(stills) + 2) // 3),
                                  "-frames:v", "1", made[-1]])
        if why:
            return None, "the sheet cannot be made: " + why
    return made, None


def sheet_name(out, n):
    return out + (".sheet.png" if n == 1 else ".sheet-%d.png" % n)


def drop_sheets(out, kept):
    """The sheets an earlier, longer run left at the same path would be read as this video's."""
    for path in glob.glob(glob.escape(out) + ".sheet-*.png"):
        number = path[len(out) + len(".sheet-"):-len(".png")]
        if number.isdigit() and int(number) > kept:
            os.remove(path)


# ---- the run ----

def make(data, out, given, work, look):
    screens, render, voice = load("screens.py"), load("render.py"), load("voice.py")
    browser, ffmpeg = Browser(*given["browser"]), given["ffmpeg"]
    command = (given.get("command") or "").strip()
    spoken = command not in ("", "off")

    shots, lines, failure = screens["film_screens"](data, browser, work)
    for line in lines:
        say(line)
    if failure:
        return fail(failure.message, 2)

    limit = BOARD["MAX_SECONDS"][data["kind"]]
    durations = [[len(p) / ESTIMATE_CHARS_A_SECOND for p in scene["say"]] for scene in data["scenes"]]
    film, spans = film_of(data, shots, durations, look)
    found = check_film(render, data, film, spans, browser, work, limit * CLEARLY if spoken else limit)
    if found:
        return fail(*found)

    wavs, silent = None, ""
    if spoken:
        env = {k: v for k, v in os.environ.items() if k not in ("PLAYWRIGHT_BROWSERS_PATH", "TMPDIR")}
        env.pop("XDG_CACHE_HOME", None)
        if given.get("cache"):
            env["XDG_CACHE_HOME"] = given["cache"]
        cache = os.path.join(given.get("cache") or os.path.join(os.path.expanduser("~"), ".cache"),
                             "ergana-demo-voice")
        phrases = [p for scene in data["scenes"] for p in scene["say"]]
        answer = voice["speak"](command, phrases, work, cache, data["lang"], ffmpeg, env=env)
        if isinstance(answer, voice["Refused"]):
            return fail(answer.message, 4)
        if isinstance(answer, voice["Silent"]):
            silent = answer.why
        else:
            wavs = answer.wavs
            left = iter(wavs)
            durations = [[seconds_of(next(left)) for _ in scene["say"]] for scene in data["scenes"]]
            film, spans = film_of(data, shots, durations, look)
    if lasts(film) > limit:
        return fail(too_long(data, film, limit), 2)

    frames = os.path.join(work, "frames")
    os.mkdir(frames)
    opened = render["open_film"](film, browser)
    if isinstance(opened, render["Failure"]):
        return fail(opened.message, 1)
    try:
        if opened.problems:
            return fail(opened.problems[0], 2)
        failure = opened.draw_range(range(film["total"]), frames) or opened.draw(0, os.path.join(work, "title.png"))
        if failure:
            return fail(failure.message, 1)
    finally:
        opened.close()

    audio = None
    if wavs:
        audio = os.path.join(work, "audio.wav")
        sound(audio, wavs, spans, film["total"])
    video = os.path.join(work, "video.mp4")
    why = encode(ffmpeg, frames, audio, video)
    if why:
        return fail(why, 1)
    sheets, why = sheet(ffmpeg, frames, moments(film), work)
    if why:
        return fail(why, 1)
    with open(os.path.join(work, "video.txt"), "w", encoding="utf-8") as f:
        f.write("\n\n".join(" ".join(scene["say"]) for scene in data["scenes"]) + "\n")
    size = os.path.getsize(video)
    names = [sheet_name(out, n) for n in range(1, len(sheets) + 1)]
    drop_sheets(out, len(names))
    for source, target in zip(["video.txt", "title.png"] + sheets + ["video.mp4"],
                              [out + ".txt", out + ".png"] + names + [out]):
        shutil.move(os.path.join(work, source), target)
    say("%s: %d bytes, %d frames, %.1f s and an ending of %.1f s, which does not count; transcript %s.txt; title frame %s.png; sheet %s" % (
        out, size, film["total"], lasts(film), ending(film) / FPS, out, out, ", ".join(names)))
    return fail("made silent: " + silent, 3) if silent else 0


def main(argv):
    path, out = argv[0], os.path.abspath(argv[1])
    given = json.loads(sys.stdin.read())
    programs, board, launch = load("programs.py"), BOARD, load("launch.py")
    loaded = board["load"](path, os.getcwd())
    if isinstance(loaded, board["Refused"]):
        return fail(loaded.message, 2)
    look = dressed(loaded.data, board)
    if isinstance(look, board["Refused"]):
        return fail(look.message, 2)
    home = programs["tool_folder"]()
    launch["remove_left"](home, "work-")
    work = tempfile.mkdtemp(prefix="work-%d-" % os.getpid(), dir=home)  # mode 700
    # The browsers' profiles and artefacts go there too, and leave with it; their TMPDIR is launch.py's.
    tmp = os.environ.get("TMPDIR")
    os.environ["TMPDIR"] = work
    tempfile.tempdir = work
    guard(work, launch)
    try:
        return make(loaded.data, out, given, work, look)
    finally:
        shutil.rmtree(work, ignore_errors=True)
        if tmp is not None:
            os.environ["TMPDIR"] = tmp


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception as error:  # a bug, or a disk that fails: one line, never a stack trace
        sys.exit(fail("unexpected error: %s: %s" % (type(error).__name__, error), 1))
