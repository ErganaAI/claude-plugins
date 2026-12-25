"""The app's real screens, photographed in a browser that reaches only this computer (DR-0488.D1, DR-0486.D1).

    film_screens(data, browser, work)   (shots, lines, failure): shots[i] for each scene i with a screen, the lines
                                        to print (what was fetched and refused), a Failure's one line or None

A scene's shots hold no times of their own: each action says which phrase and delay start it, how many frames it
lasts, and its pictures and camera moves as offsets from there; make.py places them once the words are timed.

The browser resolves only this computer's names (--host-resolver-rules), uses no proxy and lets WebRTC use only a
proxy it does not have, so a redirect, a click, a script, a form, a frame, a call or a new window reaches nothing
else. The one exception is a GET for a style, a typeface, a picture or a script, which this tool fetches itself,
without cookies, and hands to the page. Targets and texts reach the page only as Playwright's arguments.

Loaded by its path, as programs.py is; Playwright is imported only when a browser is needed. Python 3.9.
"""
import asyncio
import base64
import collections
import http.server
import json
import mimetypes
import os
import re
import shutil
import socketserver
import threading
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.realpath(__file__))
RULES = "MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE *.localhost, EXCLUDE 127.0.0.1, EXCLUDE [::1]"
ARGS = ["--host-resolver-rules=" + RULES, "--no-proxy-server",
        # Each of the two is the one that works in one kind of browser.
        "--webrtc-ip-handling-policy=disable_non_proxied_udp",
        "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
        "--force-device-scale-factor=2", "--force-color-profile=srgb", "--hide-scrollbars"]
FROM_OUTSIDE = ("stylesheet", "font", "image", "script")
MOST_FETCHED = 10000000
NEW_WINDOW = "a new window was refused while filming: use a goto move to show its page"
TYPES = {".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css", ".json": "application/json",
         ".svg": "image/svg+xml", ".wasm": "application/wasm", ".woff2": "font/woff2", ".html": "text/html"}
#: Frames at 30 a second: the camera's move, the cursor's travel to its press, the picture after it.
ZOOM, PRESS, AFTER = 18, 16, 20
#: How long a ring is seen before the next move may start.
RING = 30
PLAY_SECONDS = 2.5
#: Where the nearest thing that scrolls is and where it must be for the element to show in its middle.
SCROLL_PLAN = """(node) => {
  let box = node.parentElement;
  while (box && !(box.scrollHeight > box.clientHeight + 1 && /(auto|scroll)/.test(getComputedStyle(box).overflowY))) box = box.parentElement;
  const root = !box || box === document.body || box === document.documentElement;
  const scroller = root ? document.scrollingElement : box;
  const top = root ? 0 : scroller.getBoundingClientRect().top;
  const height = root ? innerHeight : scroller.clientHeight;
  const r = node.getBoundingClientRect();
  const to = Math.max(0, Math.min(scroller.scrollHeight - height, scroller.scrollTop + r.top - top - (height - r.height) / 2));
  return {from: scroller.scrollTop, to};
}"""
SCROLL_TO = """(node, y) => {
  let box = node.parentElement;
  while (box && !(box.scrollHeight > box.clientHeight + 1 && /(auto|scroll)/.test(getComputedStyle(box).overflowY))) box = box.parentElement;
  const root = !box || box === document.body || box === document.documentElement;
  (root ? document.scrollingElement : box).scrollTo({top: y, behavior: "instant"});
}"""

Failure = collections.namedtuple("Failure", "message")


def load(name):
    path = os.path.join(HERE, name)
    scope = {"__name__": "ergana_demo_" + name[:-3], "__file__": path}
    with open(path, encoding="utf-8") as f:
        exec(compile(f.read(), path, "exec"), scope)
    return scope


BOARD, LAUNCH = load("board.py"), load("launch.py")


def one_line(error):
    lines = str(error).strip().splitlines()
    return (lines[0] if lines else type(error).__name__)[:300]


def data_url(data):
    kind = "png" if data[:4] == b"\x89PNG" else "jpeg"
    return "data:image/%s;base64,%s" % (kind, base64.b64encode(data).decode("ascii"))


# ---- a folder served to this computer only ----

def served_file(root, path):
    """The file of a request's path, or None: nothing hidden, nothing outside the folder, through a link or not."""
    parts = [p for p in urllib.parse.unquote(path).split("/") if p]
    if any(p.startswith(".") or "\\" in p or "\0" in p for p in parts):
        return None
    full = os.path.join(root, *parts)
    if os.path.isdir(full):
        full = os.path.join(full, "index.html")
    real = os.path.realpath(full)
    if not real.startswith(root + os.sep) or not os.path.isfile(real):
        return None
    if any(p.startswith(".") for p in os.path.relpath(real, root).split(os.sep)):
        return None
    return real


class Folder(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        parts = BOARD["split_url"](self.path)
        path = parts.path if parts else ""
        found = None
        if parts and BOARD["LOCAL"].fullmatch(self.headers.get("host", "")):  # not another name that leads here
            found = served_file(self.server.root, path)
        body = b""
        if found and os.path.isdir(os.path.join(self.server.root, urllib.parse.unquote(path).lstrip("/"))) \
                and not path.endswith("/"):
            self.send_response(301)  # so that the page's relative addresses stay under it
            self.send_header("location", path + "/")
        elif found:
            with open(found, "rb") as f:
                body = f.read()
            extension = os.path.splitext(found)[1].lower()
            self.send_response(200)
            self.send_header("content-type", TYPES.get(extension) or mimetypes.guess_type(found)[0]
                             or "application/octet-stream")
        else:
            self.send_response(404)
        self.send_header("content-length", str(len(body)))
        self.send_header("cache-control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    do_HEAD = do_GET


class Server(http.server.ThreadingHTTPServer):
    # http.server's own server_bind asks for the name of 127.0.0.1, a lookup of 35 s on a slow resolver.
    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def serve_folder(folder):
    server = Server(("127.0.0.1", 0), Folder)
    server.daemon_threads = True
    server.root = os.path.realpath(folder)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


# ---- what comes from outside ----

class OnlyWeb(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new):
        if urllib.parse.urlsplit(new).scheme not in ("http", "https") or BOARD["local_url"](new):
            return None
        return super().redirect_request(request, fp, code, message, headers, new)


def fetch(url, agent, accept):
    """(content type, body, the address it came from) of an outside file, or None. No cookie is ever sent."""
    request = urllib.request.Request(url, headers={"User-Agent": agent, "Accept": accept})
    try:
        with urllib.request.build_opener(OnlyWeb()).open(request, timeout=10) as answer:
            body = answer.read(MOST_FETCHED + 1)
            kind = answer.headers.get("content-type", "application/octet-stream")
            return (kind, body, answer.geturl()) if len(body) <= MOST_FETCHED else None
    except Exception:  # urllib and http.client raise many kinds: the page goes without the file
        return None


class Outside:
    """What the pages asked of other hosts: the few files fetched for them, and everything refused."""

    def __init__(self):
        self.fetched, self.refused, self.failed, self.new_window = set(), set(), set(), False
        self.dialogs = []

    def note(self, url):
        parts = BOARD["split_url"](url)
        if parts and parts.scheme in ("http", "https", "ws", "wss") and parts.netloc \
                and not BOARD["LOCAL"].fullmatch(parts.netloc):
            self.refused.add(parts.netloc.rpartition("@")[2])

    async def route(self, route):
        request = route.request
        url = request.url
        try:
            parts = urllib.parse.urlsplit(url)
            if parts.scheme not in ("http", "https") or BOARD["LOCAL"].fullmatch(parts.netloc):
                await route.continue_()
                return
            if request.method == "GET" and request.resource_type in FROM_OUTSIDE:
                headers = request.headers
                got = await asyncio.get_running_loop().run_in_executor(
                    None, fetch, url, headers.get("user-agent", "demo-video"), headers.get("accept", "*/*"))
                if got:
                    kind, body, came_from = got
                    self.fetched.update((parts.netloc, urllib.parse.urlsplit(came_from).netloc))
                    await route.fulfill(status=200, body=body, headers={"content-type": kind,
                                                                        "access-control-allow-origin": "*"})
                    return
                self.failed.add(parts.netloc)
            else:
                self.note(url)
            await route.abort("aborted")  # a refused navigation leaves the page as it is
        except Exception:  # the page or its frame is gone: the request goes nowhere
            pass

    def answered(self, response):
        """A redirect's hops are not routed: the address it points to is said here (the browser cannot reach it)."""
        location = response.headers.get("location")
        if 300 <= response.status < 400 and location:
            try:
                self.note(urllib.parse.urljoin(response.url, location))
            except ValueError:  # malformed: the browser goes nowhere either, and the page's failure is said
                pass

    def lines(self):
        made = []
        if self.fetched:
            made.append("fetched from outside, without cookies: " + ", ".join(sorted(self.fetched)))
        if self.refused:  # a host may be both: a style fetched from it, its data refused
            made.append("refused, nothing was sent to: " + ", ".join(sorted(self.refused)))
        if self.failed:
            made.append("could not be fetched, so the pages went without: " + ", ".join(sorted(self.failed)))
        if self.new_window:
            made.append(NEW_WINDOW)
        return made + self.dialogs


# ---- the screens ----

class Scene:
    """One screen scene being photographed."""

    def __init__(self, context, page, screen, size, at):
        self.context, self.page, self.screen, self.size, self.at = context, page, screen, size, at
        self.actions = []
        self.cast = None
        self.where, self.unanswered = at, None

    async def answer(self, dialog, outside):
        """The page's own dialogs, answered as a person pressing OK; nobody can fill a prompt."""
        said = "a %s dialog (%s)" % (dialog.type, json.dumps(" ".join(dialog.message.split())[:200],
                                                             ensure_ascii=False))
        if dialog.type == "prompt":
            self.unanswered = self.unanswered or Failure(
                "%s: %s asks for a text, which cannot be filled in" % (self.where, said))
        else:
            line = "%s: %s was answered OK; the dialog itself is not in the picture" % (self.where, said)
            if line not in outside.dialogs:
                outside.dialogs.append(line)
        try:
            await (dialog.dismiss() if dialog.type == "prompt" else dialog.accept())
        except Exception:  # its page is gone, and the dialog with it
            pass

    async def shot(self, **options):
        options = dict({"type": "png", "animations": "disabled"}, **options)
        return data_url(await self.page.screenshot(**options))

    async def still(self):
        """The page once it has stopped changing (3 s at most)."""
        for state, ms in (("load", 10000), ("networkidle", 2000)):
            try:
                await self.page.wait_for_load_state(state, timeout=ms)
            except Exception:  # a page that keeps asking is photographed as it is
                pass
        await self.page.evaluate("() => document.fonts.ready.then(() => 0)")
        before = await self.shot()
        for _ in range(12):
            await asyncio.sleep(0.2)
            after = await self.shot()
            if after == before:
                break
            before = after
        return before

    async def start_cast(self):
        """Films the page in motion, at twice its size, as the browser paints it."""
        session = await self.context.new_cdp_session(self.page)
        frames = []

        async def frame(event):
            frames.append((event["metadata"].get("timestamp", 0), event["data"]))
            try:
                await session.send("Page.screencastFrameAck", {"sessionId": event["sessionId"]})
            except Exception:  # the cast ended meanwhile
                pass

        session.on("Page.screencastFrame", lambda event: asyncio.ensure_future(frame(event)))
        await session.send("Page.startScreencast", {"format": "jpeg", "quality": 90, "everyNthFrame": 1,
                                                    "maxWidth": 2 * self.size["width"],
                                                    "maxHeight": 2 * self.size["height"]})
        self.cast = (session, frames)

    async def end_cast(self, seconds):
        """[(offset in frames, picture, True)] of what was painted in `seconds`, at its real pace."""
        session, frames = self.cast
        self.cast = None
        await asyncio.sleep(seconds)
        await session.send("Page.stopScreencast")
        await session.detach()
        shown = {}
        for stamp, data in list(frames):
            at = round((stamp - frames[0][0]) * 30)
            if at <= round(seconds * 30) + 15:
                shown[at] = data
        made, last = [], None
        for at, data in sorted(shown.items()):
            if data != last:
                made.append((at, "data:image/jpeg;base64," + data, True))
                last = data
        return made

    async def find(self, target):
        """(locator or None, box) of a move's target, shown in the viewport; or a Failure."""
        if isinstance(target, list):
            x, y, w, h = target
            if x >= self.size["width"] or y >= self.size["height"]:
                return Failure("the box %s is outside the page" % target)
            return None, {"x": x, "y": y, "w": w, "h": h}
        name = json.dumps(target, ensure_ascii=False)[:120]
        found = self.page.locator(target)
        try:
            await found.first.wait_for(state="attached", timeout=3000)
        except Exception as error:
            if "Timeout" in type(error).__name__:
                return Failure("no element matches %s" % name)
            return Failure("%s is not a CSS selector or text=...: %s" % (name, one_line(error)))
        visible = found.filter(visible=True).first
        try:
            await visible.wait_for(state="visible", timeout=3000)
            await visible.scroll_into_view_if_needed(timeout=3000)
            box = await visible.bounding_box()
        except Exception:
            box = None
        if not box:
            return Failure("%s is hidden" % name)
        return visible, {"x": box["x"], "y": box["y"], "w": max(1, box["width"]), "h": max(1, box["height"])}

    async def press_on(self, locator, box):
        if locator:
            await locator.click(timeout=5000)
        else:
            await self.page.mouse.click(box["x"] + box["w"] / 2, box["y"] + box["h"] / 2)

    async def move(self, move, following, before):
        """One move: its action is appended. Returns the picture the page is left on, or a Failure."""
        do = move["do"]
        action = {"phrase": move["phrase"], "delay": move.get("delay", 0), "length": ZOOM, "moves": [],
                  "pictures": []}
        start = 0
        locator = box = None
        if "target" in move:
            found = await self.find(move["target"])
            if isinstance(found, Failure):
                return found
            locator, box = found
            shown = await self.shot()
            if shown != before and do != "scroll":  # it had to be scrolled into view
                action["pictures"].append((0, shown, False))
                before, start = shown, 10
        if do in ("zoom", "highlight"):
            action["moves"].append((start, dict({"do": do, "box": box}, scale=move.get("scale", "fit"))
                                    if do == "zoom" else {"do": do, "box": box}))
            action["length"] = start + (ZOOM if do == "zoom" else RING)
        elif do == "wide":
            action["moves"].append((0, {"do": "wide"}))
        elif do == "click":
            action["moves"].append((start, {"do": "cursor", "box": box}))
            if following == "play":  # the motion the click starts is what is shown: film it from the press
                await self.start_cast()
                await self.press_on(locator, box)
                action["length"] = start + PRESS + 2
            else:
                await self.press_on(locator, box)
                before = await self.still()
                action["pictures"].append((start + AFTER, before, False))
                action["length"] = start + AFTER + 10
        elif do == "type":
            action["moves"].append((start, {"do": "cursor", "box": box}))
            await self.press_on(locator, box)
            action["pictures"].append((start + PRESS + 2, await self.shot(), True))
            text = move["text"]
            step = max(1, -(-len(text) // 30))
            for at in range(0, len(text), step):
                await self.page.keyboard.type(text[at:at + step])
                action["pictures"].append((start + AFTER + 2 * min(len(text), at + step), await self.shot(), True))
            before = await self.still()
            end = start + AFTER + 2 * len(text)
            action["pictures"].append((end + 2, before, True))
            action["length"] = end + 10
        elif do == "press":
            await self.page.keyboard.press(move["key"])
            before = await self.still()
            action["pictures"].append((2, before, False))
            action["length"] = 14
        elif do == "scroll":
            # find() may have jumped there: go back to where the picture was, then glide.
            plan = await locator.evaluate(SCROLL_PLAN) if locator else None
            here = plan["from"] if plan else 0
            await locator.evaluate(SCROLL_TO, self.scrolled_from)
            origin, steps = self.scrolled_from, 12
            for i in range(1, steps + 1):
                p = i / steps
                eased = 4 * p ** 3 if p < 0.5 else 1 - (-2 * p + 2) ** 3 / 2
                await locator.evaluate(SCROLL_TO, origin + (here - origin) * eased)
                before = await self.shot()
                action["pictures"].append((2 * i, before, True))
            action["length"] = 2 * steps + 6
        elif do == "goto":
            url = urllib.parse.urljoin(self.page.url, move["url"])
            if following == "play":
                await self.start_cast()
                answer = await self.page.goto(url, wait_until="commit", timeout=20000)
                action["length"] = 1
            else:
                answer = await self.page.goto(url, wait_until="load", timeout=20000)
            if answer and answer.status >= 400:
                return Failure("the page answered %d" % answer.status)
            if following != "play":
                before = await self.still()
                action["pictures"].append((0, before, False))
                action["length"] = 14
        elif do == "play":
            if not self.cast:
                await self.start_cast()
            action["pictures"] = await self.end_cast(move.get("seconds", PLAY_SECONDS))
            before = await self.still()
            end = action["pictures"][-1][0] if action["pictures"] else 0
            action["pictures"].append((end + 2, before, True))
            action["length"] = end + 8
        if self.page.url.startswith("chrome-error:"):
            return Failure("the page left this computer, or did not load")
        self.actions.append(action)
        return before

    async def film(self):
        """The scene's first picture, or a Failure. A prompt nobody could fill explains whatever failed after it."""
        try:
            first = await self.film_moves()
        except Exception:
            if self.unanswered:
                return self.unanswered
            raise
        return self.unanswered or first

    async def film_moves(self):
        moves = self.screen.get("moves", [])
        early = bool(moves) and moves[0]["do"] == "play"
        answer = await self.page.goto(self.screen["address"], wait_until="commit" if early else "load",
                                      timeout=20000)
        if answer and answer.status >= 400:
            return Failure("%s: the page answered %d" % (self.at, answer.status))
        if early:
            await self.page.wait_for_load_state("domcontentloaded")
            await self.start_cast()
            first = before = await self.shot(animations="allow")
        else:
            first = before = await self.still()
        for n, move in enumerate(moves):
            following = moves[n + 1]["do"] if n + 1 < len(moves) else None
            where = self.where = "%s, move %d" % (self.at, n + 1)
            try:
                if move["do"] == "scroll":  # where the glide starts, before find() jumps to the target
                    found = self.page.locator(move["target"]).filter(visible=True).first
                    self.scrolled_from = (await found.evaluate(SCROLL_PLAN))["from"] if await found.count() else 0
                before = await self.move(move, following, before)
            except Exception as error:  # Playwright's: the page, the click or the key
                return Failure("%s (%s): %s" % (where, move["do"], one_line(error)))
            if isinstance(before, Failure):
                return Failure("%s: %s" % (where, before.message))
            if self.unanswered:
                return self.unanswered
        return first


def pictures_scene(screen):
    """A scene made of pictures the agent took: no browser."""
    pictures, sizes = [], []
    for path in screen["pictures"]:
        with open(path, "rb") as f:
            data = f.read()
        pictures.append(data_url(data))
        sizes.append(BOARD["image_size"](data))
    actions, shown = [], 0
    for move in screen.get("moves", []):
        do = move["do"]
        action = {"phrase": move["phrase"], "delay": move.get("delay", 0), "length": ZOOM, "moves": [],
                  "pictures": []}
        box = dict(zip("xywh", move["target"])) if "target" in move else None
        if do == "zoom":
            action["moves"].append((0, {"do": do, "box": box, "scale": move.get("scale", "fit")}))
        elif do == "highlight":
            action["moves"].append((0, {"do": do, "box": box}))
            action["length"] = RING
        elif do == "wide":
            action["moves"].append((0, {"do": do}))
        elif do == "click":
            action["moves"].append((0, {"do": "cursor", "box": box}))
            action["length"] = AFTER
        else:
            shown += 1
            action["pictures"].append((0, pictures[shown], False))
            action["length"] = 12
        actions.append(action)
    return {"size": {"w": sizes[0][0], "h": sizes[0][1]}, "native": 0.5, "first": pictures[0], "actions": actions}


async def film_web(scenes, browser, outside, shots, servers, folder):
    """Fills `shots` for the scenes {index: screen} a browser opens: None, or a Failure."""
    from playwright.async_api import async_playwright
    async with async_playwright() as playwright:
        running = await LAUNCH["start"](playwright, browser, folder, ARGS)
        if isinstance(running, str):
            return Failure("the screens cannot be filmed: " + running)
        try:
            # New and empty: never the person's profile.
            context = await running.new_context(device_scale_factor=2, service_workers="block",
                                                accept_downloads=False)
            await context.route("**/*", outside.route)
            context.on("response", outside.answered)
            context.on("request", lambda request: request.redirected_from and outside.note(request.url))

            async def closed(popup):
                outside.new_window = True
                outside.note(popup.url)
                try:
                    await popup.close()
                except Exception:  # it closed by itself, or with the browser
                    pass

            for index, screen in scenes.items():
                page = await context.new_page()
                page.on("popup", lambda popup: asyncio.ensure_future(closed(popup)))
                page.on("websocket", lambda socket: outside.note(socket.url))
                size = {name: screen.get(name, default) for name, (_, _, default) in BOARD["SIZES"].items()}
                await page.set_viewport_size(size)
                await page.emulate_media(color_scheme="dark" if screen.get("dark") else "light")
                if "folder" in screen:
                    server = next((s for s in servers if s.root == screen["folder"]), None)
                    if not server:  # one address per folder: what the app stores carries to its later scenes
                        server = serve_folder(screen["folder"])
                        servers.append(server)
                    screen = dict(screen, address="http://127.0.0.1:%d%s" % (server.server_port,
                                                                             screen.get("path", "/")))
                else:
                    screen = dict(screen, address=screen["url"])
                scene = Scene(context, page, screen, size, "Scene %d" % (index + 1))
                page.on("dialog", lambda dialog, scene=scene: asyncio.ensure_future(scene.answer(dialog, outside)))
                try:
                    first = await scene.film()
                except Exception as error:  # Playwright's: the address does not answer, the page crashed
                    return Failure("Scene %d: the page cannot be filmed: %s" % (index + 1, one_line(error)))
                if isinstance(first, Failure):
                    return first
                shots[index] = {"size": {"w": size["width"], "h": size["height"]}, "native": 1.0,
                                "first": first, "actions": scene.actions}
                await page.close()
        finally:
            await running.close()
    return None


def film_screens(data, browser, work):
    shots, web, outside, servers, folder = {}, {}, Outside(), [], None
    for index, scene in enumerate(data["scenes"]):
        screen = scene.get("screen")
        if screen and "pictures" in screen:
            shots[index] = pictures_scene(screen)
        elif screen:
            web[index] = screen
    failure = None
    try:
        if web:
            folder = LAUNCH["short_folder"]()
            failure = asyncio.run(film_web(web, browser, outside, shots, servers, folder))
    except Exception as error:  # the browser itself
        failure = Failure("the screens cannot be filmed: %s" % one_line(error))
    finally:
        if folder:
            shutil.rmtree(folder, ignore_errors=True)
        for server in servers:
            server.shutdown()
            server.server_close()
    for index, scene in shots.items():
        scene["title"] = data["scenes"][index]["screen"].get("title", "")
    return shots, outside.lines(), failure
