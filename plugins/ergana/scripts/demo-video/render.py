"""The film (film/) opened in a browser and drawn frame by frame (DR-0503.D1). Loaded by its path, as programs.py is,
by a script the tool's own Python runs with programs.py's environment variables (`in_environment`: the folder of the
tool's own browser and its caches).

    film = open_film(data, browser)         data: window.FILM (its shape is at the top of film/film.js); browser:
                                            programs.py's find_browser answer (kind, value, sandbox)
    film.total, film.problems, film.warnings
    film.draw(frame, path)                  one frame to a .png or .jpg file, 1280 by 720
    film.draw_range(frames, folder)         each frame n to folder/<n + 1, six digits>.jpg, up to four pages at once
    film.close()

`open_film`, `draw` and `draw_range` return a Failure (one line, `.message`) for what can go wrong, never an exception
(DR-0432.D1). The page's files are served by routing under a made-up address; every other request is refused and listed
in `film.refused`. A problem (a text that does not fit, a field that cannot be drawn) is for the caller to fail on;
each warning (a character the typefaces lack) is also printed to stderr. Python 3.9.
"""
import asyncio
import collections
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
FILM = os.path.join(HERE, "film")
ADDRESS = "http://film.invalid/"
FILES = {"film.html": "text/html; charset=utf-8", "film.css": "text/css; charset=utf-8",
         "film.js": "text/javascript; charset=utf-8", "Inter.woff2": "font/woff2", "JetBrainsMono.woff2": "font/woff2"}
FPS = 30
PAGES = 4
SIZE = {"width": 640, "height": 360}
READY_MS = 90000

ARGS = ["--force-color-profile=srgb", "--font-render-hinting=none"]

Failure = collections.namedtuple("Failure", "message")


def load_launch():
    path = os.path.join(HERE, "launch.py")
    scope = {"__name__": "ergana_demo_launch", "__file__": path}
    with open(path, encoding="utf-8") as f:
        exec(compile(f.read(), path, "exec"), scope)
    return scope


LAUNCH = load_launch()


def one_line(error):
    lines = str(error).strip().splitlines()
    return (lines[0] if lines else type(error).__name__)[:400]


class Film:
    def __init__(self, data, browser):
        self.script = "window.FILM = %s;" % json.dumps(data)
        self.chosen = browser
        self.loop = asyncio.new_event_loop()
        self.playwright = self.browser = self.folder = None
        self.pages, self.errors, self.refused = [], [], []
        self.total, self.problems, self.warnings = 0, [], []

    async def serve(self, route):
        url = route.request.url
        name = url[len(ADDRESS):] if url.startswith(ADDRESS) else ""
        if name in FILES:
            with open(os.path.join(FILM, name), "rb") as f:
                body = f.read()
            await route.fulfill(status=200, body=body, headers={"content-type": FILES[name]})
        else:
            self.refused.append(url)
            await route.abort()

    async def start(self):
        from playwright.async_api import async_playwright
        self.playwright = await async_playwright().start()
        self.folder = LAUNCH["short_folder"]()
        started = await LAUNCH["start"](self.playwright, self.chosen, self.folder, ARGS)
        if isinstance(started, str):
            return Failure("the film cannot be opened: " + started)
        self.browser = started
        return None

    async def open_page(self):
        context = await self.browser.new_context(viewport=SIZE, device_scale_factor=2, service_workers="block")
        await context.route("**/*", self.serve)
        page = await context.new_page()
        page.on("pageerror", lambda error: self.errors.append(one_line(error)))
        await page.add_init_script(self.script)
        await page.goto(ADDRESS + "film.html", wait_until="load")
        # Not wait_for_function: it evaluates a text in the page, which the film's own policy forbids.
        end = self.loop.time() + READY_MS / 1000
        while not await page.evaluate("() => !!(window.film && window.film.ready)"):
            if self.errors or self.loop.time() > end:
                raise RuntimeError(self.errors[0] if self.errors else "the film is not ready after %d s" % (READY_MS / 1000))
            await asyncio.sleep(0.05)
        return page

    async def shot(self, page, frame, path):
        await self.in_time(page.evaluate("ms => window.film.seek(ms)", frame * 1000 / FPS))
        options = {"type": "png"} if path.endswith(".png") else {"type": "jpeg", "quality": 92}
        await page.screenshot(path=path, **options)

    async def in_time(self, task):
        """A page busy with something endless answers nothing, and Playwright's evaluate has no limit of its own."""
        try:
            return await asyncio.wait_for(task, READY_MS / 1000)
        except asyncio.TimeoutError:
            raise RuntimeError("the page did not answer in %d s: a simpler picture may help" % (READY_MS / 1000))

    def run(self, what, task):
        try:
            result = self.loop.run_until_complete(task)
        except Exception as error:  # Playwright's, the browser's or the disk's
            return Failure("%s: %s" % (what, one_line(error)))
        if self.errors:
            return Failure("%s: the film's page failed: %s" % (what, self.errors[0]))
        return result

    async def first(self):
        failure = await self.start()
        if failure:
            return failure
        self.pages.append(await self.in_time(self.open_page()))
        found = await self.in_time(self.pages[0].evaluate(
            "({total: window.film.total, problems: window.film.problems, warnings: window.film.warnings})"))
        self.total, self.problems, self.warnings = found["total"], found["problems"], found["warnings"]
        return None

    def draw(self, frame, path):
        return self.run("frame %d cannot be drawn" % frame, self.shot(self.pages[0], frame, path))

    async def many(self, frames, folder, pages):
        while len(self.pages) < min(pages, len(frames)):
            self.pages.append(await self.in_time(self.open_page()))
        left = iter(frames)

        async def work(page):
            for frame in left:
                await self.shot(page, frame, os.path.join(folder, "%06d.jpg" % (frame + 1)))

        tasks = [asyncio.ensure_future(work(page)) for page in self.pages[:pages]]
        try:
            await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    def draw_range(self, frames, folder, pages=PAGES):
        return self.run("the frames cannot be drawn",
                        self.many(list(frames), folder, max(1, min(pages, PAGES))))

    async def stop(self):
        try:
            if self.browser:
                await self.browser.close()
            if self.playwright:
                await self.playwright.stop()
        finally:
            if self.folder:
                shutil.rmtree(self.folder, ignore_errors=True)

    def close(self):
        if self.loop.is_closed():
            return
        try:
            self.loop.run_until_complete(self.stop())
        except Exception as error:
            sys.stderr.write("demo-video: the browser did not close: %s\n" % one_line(error))
        self.loop.close()


def open_film(data, browser):
    """The film, ready to draw, or a Failure."""
    try:
        film = Film(data, browser)
    except (TypeError, ValueError) as error:
        return Failure("the film's data is not JSON: %s" % one_line(error))
    result = film.run("the film cannot be opened", film.first())
    if isinstance(result, Failure):
        film.close()
        return result
    for warning in film.warnings:
        sys.stderr.write("demo-video: warning: %s\n" % warning)
    return film
