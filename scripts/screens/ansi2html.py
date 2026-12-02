"""A tmux capture (capture-pane -p -e: text and SGR escapes) to an HTML page, for scripts/screens.sh:
  python3 -I ansi2html.py [--replace OLD NEW]... --text <plain.txt> < capture > page.html
Each OLD is replaced by NEW in the text before anything is written (the longest first), so a home folder
or an email never reaches the image. The plain text, escapes removed, goes to --text for grep.
Colours are the terminal's own: 16 named colours, the 256-colour palette and 24-bit RGB, on a dark
background (Claude Code's default theme). Stdlib only.
"""

import html
import re
import sys

BG, FG = "#1e1e1e", "#d4d4d4"
NAMED = ["#000000", "#cd3131", "#0dbc79", "#e5e510", "#2472c8", "#bc3fbc", "#11a8cd", "#e5e5e5",
         "#666666", "#f14c4c", "#23d18b", "#f5f543", "#3b8eea", "#d670d6", "#29b8db", "#ffffff"]
SGR = re.compile(r"\x1b\[([0-9;]*)m")


def c256(n):
    if n < 16:
        return NAMED[n]
    if n < 232:
        n -= 16
        steps = [0, 95, 135, 175, 215, 255]
        return "#%02x%02x%02x" % (steps[n // 36], steps[n // 6 % 6], steps[n % 6])
    v = 8 + (n - 232) * 10
    return "#%02x%02x%02x" % (v, v, v)


def colour(codes):
    """The colour a 38/48 sequence names, and how many codes it used (after the 38/48)."""
    if codes[:1] == [5] and len(codes) >= 2:
        return c256(codes[1] % 256), 2
    if codes[:1] == [2] and len(codes) >= 4:
        return "#%02x%02x%02x" % tuple(min(c, 255) for c in codes[1:4]), 4
    return None, len(codes)


def apply(state, params):
    codes = [int(p) if p else 0 for p in params.split(";")] if params else [0]
    i = 0
    while i < len(codes):
        c = codes[i]
        i += 1
        if c == 0:
            state.clear()
        elif c in (1, 2, 3, 4, 7, 9):
            state[c] = True
        elif c == 22:
            state.pop(1, None), state.pop(2, None)
        elif c in (23, 24, 27, 29):
            state.pop(c - 20, None)
        elif 30 <= c <= 37 or 90 <= c <= 97:
            state["fg"] = NAMED[c - 30 if c < 90 else c - 82]
        elif 40 <= c <= 47 or 100 <= c <= 107:
            state["bg"] = NAMED[c - 40 if c < 100 else c - 92]
        elif c in (38, 48):
            value, used = colour(codes[i:])
            i += used
            if value:
                state["fg" if c == 38 else "bg"] = value
        elif c == 39:
            state.pop("fg", None)
        elif c == 49:
            state.pop("bg", None)


def style(state):
    fg, bg = state.get("fg"), state.get("bg")
    if state.get(7):
        fg, bg = bg or BG, fg or FG
    css = []
    if fg:
        css.append("color:" + fg)
    if bg:
        css.append("background:" + bg)
    if state.get(1):
        css.append("font-weight:bold")
    if state.get(2):
        css.append("opacity:.6")
    if state.get(3):
        css.append("font-style:italic")
    deco = [d for k, d in ((4, "underline"), (9, "line-through")) if state.get(k)]
    if deco:
        css.append("text-decoration:" + " ".join(deco))
    return ";".join(css)


def to_html(text):
    out, state, pos = [], {}, 0
    for m in list(SGR.finditer(text)) + [None]:
        chunk = text[pos:m.start() if m else len(text)]
        if chunk:
            css = style(state)
            out.append(f'<span style="{css}">{html.escape(chunk)}</span>' if css else html.escape(chunk))
        if m:
            apply(state, m.group(1))
            pos = m.end()
    return "".join(out)


def main(argv):
    pairs, text_path, i = [], None, 0
    while i < len(argv):
        if argv[i] == "--replace" and i + 2 < len(argv):
            if argv[i + 1]:
                pairs.append((argv[i + 1], argv[i + 2]))
            i += 3
        elif argv[i] == "--text" and i + 1 < len(argv):
            text_path, i = argv[i + 1], i + 2
        else:
            sys.exit(__doc__)
    raw = sys.stdin.read()
    for old, new in sorted(pairs, key=lambda p: -len(p[0])):
        raw = raw.replace(old, new)
    raw = re.sub(r"\x1b\[[0-9;?]*[A-Za-ln-z]", "", raw)  # anything but colour (m) is dropped
    raw = "\n".join(line.rstrip() for line in raw.rstrip("\n").split("\n"))
    if text_path:
        with open(text_path, "w", encoding="utf-8") as f:
            f.write(SGR.sub("", raw) + "\n")
    sys.stdout.write(
        "<!doctype html><meta charset=utf-8><style>"
        f"html,body{{margin:0;background:{BG}}}"
        f"pre{{margin:0;padding:16px;color:{FG};font:13px/17px Menlo,'SF Mono',monospace;white-space:pre}}"
        "</style><pre>" + to_html(raw) + "</pre>\n")


if __name__ == "__main__":
    # a self-check: python3 ansi2html.py --self-test
    if sys.argv[1:] == ["--self-test"]:
        assert c256(16) == "#000000" and c256(231) == "#ffffff" and c256(244) == "#808080"
        h = to_html("a\x1b[38;5;174mb\x1b[1mc\x1b[0md<e>")
        assert h == 'a<span style="color:#d78787">b</span><span style="color:#d78787;font-weight:bold">c</span>d&lt;e&gt;', h
        assert 'color:#0a141e' in to_html("\x1b[38;2;10;20;30mx")
        print("ok")
    else:
        main(sys.argv[1:])
