"""The words spoken by the person's narration command (DR-0479.D1, DR-0481.D1), as the server's scripts/demo_video.py
does it: one call per phrase, at most 20 a minute, retries, a cache by voice, language and text, silence trimmed and
the pace raised. Only {"text": phrase} is given to the command; the command itself goes to bash on its standard input,
never as an argument, and is written to no file.

    speak(command, phrases, work, cache, lang, ffmpeg)   Spoken(wavs, one per phrase) | Silent(why) | Refused(message)

Loaded by its path, as programs.py is. Python 3.9, standard library only.
"""
import collections
import hashlib
import json
import os
import re
import subprocess
import time

RATE = 48000
CALLS_A_MINUTE = 20
PACE = 1.1
# silenceremove keeps its stop_duration, its stop_silence and about 0.06 s more: these give 0.15 s.
PAUSE_PART = 0.045
REFUSED_LINK = "narration link refused: ask record_demo narration=true once again"
# Silence at both ends cut (the end by reversing the audio), pauses over 0.15 s shortened to it, then the pace
# raised with its pitch kept.
SILENCE = "-50dB"
AUDIO_FILTER = (
    "silenceremove=start_periods=1:start_threshold=%(s)s:start_silence=0.02,areverse,"
    "silenceremove=start_periods=1:start_threshold=%(s)s:start_silence=0.02,areverse,"
    "silenceremove=stop_periods=-1:stop_duration=%(p)s:stop_threshold=%(s)s:stop_silence=%(p)s,"
    "atempo=%(pace)s") % {"s": SILENCE, "p": PAUSE_PART, "pace": PACE}

Spoken = collections.namedtuple("Spoken", "wavs")
Silent = collections.namedtuple("Silent", "why")
Refused = collections.namedtuple("Refused", "message")
Answer = collections.namedtuple("Answer", "wav voice")


def status_of(out):
    found = re.search(r"(\d{3})\s*$", out)
    return int(found.group(1)) if found else None


def body_text(path, command):
    """At most 200 characters of an answer's body, one line, printable, and nothing of the link it may repeat."""
    try:
        with open(path, "rb") as f:
            text = f.read(2000).decode("utf-8", "replace")
    except OSError:
        return ""
    text = re.sub(r"[a-z]+://\S+", "<link>", text)
    text = " ".join("<link>" if len(w) >= 12 and w.strip("\"',.;:{}()") in command else w for w in text.split())
    return "".join(c if c.isprintable() else " " for c in text)[:200]


def header(path, pattern):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            found = re.search(pattern, f.read(20000))
    except OSError:
        return None
    return found.group(1) if found else None


def retry_after(headers):
    found = header(headers, r"(?im)^retry-after:\s*(\d+)")
    return min(65.0, float(found)) if found else 5.0


def process_audio(ffmpeg, source, wav):
    done = subprocess.run([ffmpeg, "-v", "error", "-y", "-i", source, "-ar", str(RATE), "-ac", "1", "-af",
                           AUDIO_FILTER, "-c:a", "pcm_s16le", wav], capture_output=True, stdin=subprocess.DEVNULL)
    return done.returncode == 0 and os.path.isfile(wav) and os.path.getsize(wav) > 44


class Narrator:
    def __init__(self, command, work, ffmpeg, clock, env):
        self.command, self.work, self.ffmpeg, self.clock, self.env = command, work, ffmpeg, clock, env
        self.calls, self.sequence = [], 0

    def pace(self):
        """At most CALLS_A_MINUTE calls in any minute."""
        now = self.clock.monotonic()
        self.calls = [t for t in self.calls if now - t < 60]
        if len(self.calls) >= CALLS_A_MINUTE:
            self.clock.sleep(max(0.0, 60 - (now - self.calls[0])))
        self.calls.append(self.clock.monotonic())

    def run(self, env):
        """(exit code or None when bash gave none, what it printed)."""
        try:
            done = subprocess.run(["bash"], input=self.command + "\n", env=env, capture_output=True, text=True,
                                  errors="replace", timeout=180)
        except (OSError, subprocess.TimeoutExpired):  # its message would hold the command: not kept
            return None, ""
        return done.returncode, done.stdout

    def call(self, text):
        self.sequence += 1
        stem = os.path.join(self.work, "narration-%d" % self.sequence)
        script, audio, headers = stem + ".json", stem + ".mp3", stem + ".headers"
        with open(script, "w", encoding="utf-8") as f:
            json.dump({"text": text}, f, ensure_ascii=False)
        env = dict(self.env, NARRATION_SCRIPT=script, NARRATION_OUT=audio, NARRATION_HEADERS=headers)
        retried, waited = False, 0
        while True:
            self.pace()
            for path in (audio, headers):
                if os.path.lexists(path):
                    os.remove(path)
            code, out = self.run(env)
            status = status_of(out)
            if code == 0 and os.path.isfile(audio) and os.path.getsize(audio) and (status is None
                                                                                  or 200 <= status < 300):
                wav = stem + ".wav"
                if not process_audio(self.ffmpeg, audio, wav):
                    return Silent("the narration's audio could not be read")
                return Answer(wav, header(headers, r"(?im)^x-narration-voice:\s*(\S.*?)\s*$") or "unknown")
            body = body_text(audio, self.command)
            why = "HTTP %d: %s" % (status, body) if status else \
                "no HTTP status (the command %s)" % ("did not end" if code is None else "exited %d" % code)
            if status in (401, 404):
                return Refused(REFUSED_LINK)
            if status == 429 and "narration_free_allowance_used" not in body:
                # The Firewall's, not the route's: wait as told and ask again.
                if waited < 3:
                    waited += 1
                    self.clock.sleep(retry_after(headers))
                    continue
                return Silent(why)
            if status is not None and 400 <= status < 500 or retried:
                return Silent(why)
            retried = True


def read(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return None


def keep(path, data):
    """In the cache; a cache that cannot be written only costs the next run its calls."""
    try:
        with open(path, "wb") as f:
            f.write(data)
    except OSError as error:
        os.write(2, ("demo-video: warning: the voice's cache cannot be written: %s\n" % error.strerror).encode())


def speak(command, phrases, work, cache, lang, ffmpeg, clock=time, env=None):
    narrator = Narrator(command, work, ffmpeg, clock, os.environ if env is None else env)
    if cache:
        try:
            os.makedirs(cache, mode=0o700, exist_ok=True)
            os.chmod(cache, 0o700)
        except OSError:
            cache = None
    last = os.path.join(cache, "last-voice-" + lang) if cache else None
    voice = (read(last) or b"").decode("utf-8", "replace").strip() or None if last else None

    def key(of, text):
        return os.path.join(cache, hashlib.sha256(("%s\0%s\0%s" % (of, lang, text)).encode()).hexdigest() + ".wav")

    for _ in range(3):
        wavs, changed = [], False
        for n, text in enumerate(phrases):
            target = os.path.join(work, "phrase-%d.wav" % n)
            data = read(key(voice, text)) if cache and voice else None
            if data is None:
                answer = narrator.call(text)
                if not isinstance(answer, Answer):
                    return answer
                data = read(answer.wav)
                # One video keeps one voice: the phrases taken before are spoken again.
                changed = voice is not None and answer.voice != voice and bool(wavs)
                voice = answer.voice
                if cache:
                    keep(key(voice, text), data)
            with open(target, "wb") as f:
                f.write(data)
            wavs.append(target)
            if changed:
                break
        if not changed:
            if last and voice:
                keep(last, voice.encode())
            return Spoken(wavs)
    return Silent("the narration's voice kept changing")
