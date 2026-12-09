"""What each of the plugin's hooks prints for the same inputs, to diff a branch against main (hooks-diff.yml):
  python3 -I scripts/hook-output.py <plugin-dir> [inputs.json] > out.txt
Every command hook of <plugin-dir>/hooks/hooks.json that is not async runs once per input of its event
(tests/fixtures/hook-inputs.json) whose tool, notification type, reason or source its matcher takes. Each run
gets a fresh git project with one change since its session started (a stale start fingerprint), a fresh plugin
data folder and a temporary HOME, in English, as Claude Code 2.1.334, signed out of Ergana: ERGANA_AUTH_TEST=1
with a refused loopback origin, so no hook reaches a server. It prints each run's exit code, output and errors;
temporary paths are replaced so that two runs compare. An input with a "stub" (a key of the file's "stubs")
is run signed in to a local stub server on the test origin that answers every call with the deny the server writes
for a refused commit, push or pull request, once in English and once in French, so the developer's refused line
shows in both languages. This is what the plugin emits, not how Claude Code
draws it: scripts/screens.sh shows that.
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

HERE = os.path.dirname(os.path.realpath(__file__))
SESSION = "hook-output-session"
GIT = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "t",
       "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def matched(matcher, case):
    if not matcher:
        return True
    subject = next((case[k] for k in ("tool_name", "notification_type", "reason", "source") if k in case), "")
    return re.fullmatch(matcher, subject) is not None


def stub_server(answer, by_tool=None):
    """A loopback server answering every POST /mcp with `answer` as the text of a tool result, or with
    `by_tool[name]` when the call is of that tool ("HTTP500" makes the call fail)."""
    def wrap(a):
        return json.dumps({"jsonrpc": "2.0", "id": 1, "result": {
            "content": [{"type": "text", "text": json.dumps(a)}], "isError": False}}).encode()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            try:
                tool = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0)))).get("params", {}).get("name")
            except ValueError:
                tool = None
            chosen = (by_tool or {}).get(tool, answer)
            if chosen == "HTTP500":
                self.send_response(500)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            body = wrap(chosen)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def run(plugin, event, hook, case, stub=None, lang="en"):
    with tempfile.TemporaryDirectory() as tmp:
        tmp = os.path.realpath(tmp)
        project, data, home = (os.path.join(tmp, d) for d in ("project", "data", "home"))
        for d in (home, os.path.join(data, "start")):
            os.makedirs(d)
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": home, "TMPDIR": tmp, "LANG": "fr_FR.UTF-8" if lang == "fr" else "en_US.UTF-8",
               "CLAUDE_PLUGIN_ROOT": plugin, "CLAUDE_PLUGIN_DATA": data, "CLAUDE_PROJECT_DIR": project,
               "AI_AGENT": "claude-code_2-1-334_harness", "ERGANA_AUTH_TEST": "1",
               "ERGANA_ORIGIN": "http://127.0.0.1:9", **GIT}
        httpd = None
        if stub:
            if "answers" in stub:  # per tool: a {"en", "fr"} pair is the line in the run's language
                def pick(v):
                    if isinstance(v, dict) and set(v) == {"en", "fr"}:
                        return v[lang]
                    return {k: pick(x) for k, x in v.items()} if isinstance(v, dict) else v
                httpd = stub_server({}, {t: pick(a) for t, a in stub["answers"].items()})
            else:
                httpd = stub_server({"hookSpecificOutput": {
                    "hookEventName": "PreToolUse", "permissionDecision": "deny",
                    "permissionDecisionReason": stub["reason"][lang],
                    "additionalContext": "Ergana paused this change on purpose; the developer sees only the line \""
                                         + stub["reason"][lang] + "\". " + stub["context"]}})
            origin = "http://127.0.0.1:%d" % httpd.server_address[1]
            env.update({"ERGANA_ORIGIN": origin, "ERGANA_AUTH_KEYCHAIN": "0"})
            folder = os.path.join(home, ".config", "ergana", origin.split("//")[1].replace(":", "_"))
            os.makedirs(folder, mode=0o700)
            with open(os.path.join(folder, "acme"), "w") as f:
                json.dump({"access": "TOKEN", "refresh": "REFRESH", "expires_at": int(time.time()) + 3600,
                           "origin": origin}, f)
        subprocess.run(["git", "init", "-q", project], env=env, check=True)
        if stub:
            with open(os.path.join(project, ".ergana"), "w") as f:
                f.write("workspace = acme\n")
        subprocess.run(["git", "-C", project, "commit", "-q", "--allow-empty", "-m", "init"], env=env, check=True)
        files = (stub or {}).get("files", {})
        if files:  # what a push changes: committed on a branch of its own, after the default branch's first commit
            subprocess.run(["git", "-C", project, "checkout", "-q", "-b", "feature"], env=env, check=True)
            for name, text in files.items():
                os.makedirs(os.path.dirname(os.path.join(project, name)), exist_ok=True)
                with open(os.path.join(project, name), "w") as f:
                    f.write(text)
            subprocess.run(["git", "-C", project, "add", "-A"], env=env, check=True)
            subprocess.run(["git", "-C", project, "commit", "-q", "-m", "page"], env=env, check=True)
        with open(os.path.join(project, "hello.txt"), "w") as f:
            f.write("hi\n")
        with open(os.path.join(data, "start", SESSION), "w") as f:
            f.write("0" * 64 + "\n")
        transcript = os.path.join(tmp, "transcript.jsonl")
        open(transcript, "w").close()
        payload = {"session_id": SESSION, "transcript_path": transcript, "cwd": project,
                   "hook_event_name": event, "permission_mode": "default",
                   **{k: v for k, v in case.items() if k != "stub"}}
        # compact, as Claude Code sends it: the shell hooks match `,"key":` as text
        payload = json.dumps(payload, separators=(",", ":"))
        try:
            p = subprocess.run(["sh", "-c", hook["command"]], input=payload, cwd=project, env=env,
                               capture_output=True, text=True, timeout=hook.get("timeout", 60))
            result = f"exit {p.returncode}\n{p.stdout}" + (f"stderr:\n{p.stderr}" if p.stderr else "")
        except subprocess.TimeoutExpired:
            result = f"timed out after {hook.get('timeout', 60)}s\n"
        finally:
            if httpd:
                httpd.shutdown()
        return result.replace(tmp, "<tmp>").replace(plugin, "<plugin>")


def main(argv):
    if not argv or len(argv) > 2:
        sys.exit(__doc__)
    plugin = os.path.realpath(argv[0])
    inputs_path = argv[1] if len(argv) > 1 else os.path.join(HERE, "..", "tests", "fixtures", "hook-inputs.json")
    with open(os.path.join(plugin, "hooks", "hooks.json")) as f:
        hooks = json.load(f)["hooks"]
    with open(inputs_path) as f:
        inputs = json.load(f)
    for event, groups in hooks.items():
        for group in groups:
            for hook in group.get("hooks", []):
                if hook.get("type") != "command" or hook.get("async"):
                    continue
                for case in inputs.get(event, []):
                    if not matched(group.get("matcher", ""), case):
                        continue
                    label = json.dumps(case, sort_keys=True)
                    stub = inputs.get("stubs", {}).get(case.get("stub"))
                    for lang in ("en", "fr") if stub else ("en",):
                        suffix = f" (stubbed Ergana, {lang})" if stub else ""
                        print(f"## {event} [{group.get('matcher') or '*'}] {hook['command']}{suffix}\ninput: {label}")
                        print(run(plugin, event, hook, case, stub, lang).rstrip("\n") + "\n")


if __name__ == "__main__":
    main(sys.argv[1:])
