"""What each of the plugin's hooks prints for the same inputs, to diff a branch against main (hooks-diff.yml):
  python3 -I scripts/hook-output.py <plugin-dir> [inputs.json] > out.txt
Every command hook of <plugin-dir>/hooks/hooks.json that is not async runs once per input of its event
(tests/fixtures/hook-inputs.json) whose tool, notification type, reason or source its matcher takes. Each run
gets a fresh git project with one change since its session started (a stale start fingerprint), a fresh plugin
data folder and a temporary HOME, in English, as Claude Code 2.1.334, signed out of Ergana: ERGANA_AUTH_TEST=1
with a refused loopback origin, so no hook reaches a server. It prints each run's exit code, output and errors;
temporary paths are replaced so that two runs compare. This is what the plugin emits, not how Claude Code
draws it: scripts/screens.sh shows that.
"""

import json
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.realpath(__file__))
SESSION = "hook-output-session"
GIT = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "t",
       "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def matched(matcher, case):
    if not matcher:
        return True
    subject = next((case[k] for k in ("tool_name", "notification_type", "reason", "source") if k in case), "")
    return re.fullmatch(matcher, subject) is not None


def run(plugin, event, hook, case):
    with tempfile.TemporaryDirectory() as tmp:
        tmp = os.path.realpath(tmp)
        project, data, home = (os.path.join(tmp, d) for d in ("project", "data", "home"))
        for d in (home, os.path.join(data, "start")):
            os.makedirs(d)
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": home, "TMPDIR": tmp, "LANG": "en_US.UTF-8",
               "CLAUDE_PLUGIN_ROOT": plugin, "CLAUDE_PLUGIN_DATA": data, "CLAUDE_PROJECT_DIR": project,
               "AI_AGENT": "claude-code_2-1-334_harness", "ERGANA_AUTH_TEST": "1",
               "ERGANA_ORIGIN": "http://127.0.0.1:9", **GIT}
        subprocess.run(["git", "init", "-q", project], env=env, check=True)
        subprocess.run(["git", "-C", project, "commit", "-q", "--allow-empty", "-m", "init"], env=env, check=True)
        with open(os.path.join(project, "hello.txt"), "w") as f:
            f.write("hi\n")
        with open(os.path.join(data, "start", SESSION), "w") as f:
            f.write("0" * 64 + "\n")
        transcript = os.path.join(tmp, "transcript.jsonl")
        open(transcript, "w").close()
        payload = {"session_id": SESSION, "transcript_path": transcript, "cwd": project,
                   "hook_event_name": event, "permission_mode": "default", **case}
        # compact, as Claude Code sends it: the shell hooks match `,"key":` as text
        payload = json.dumps(payload, separators=(",", ":"))
        try:
            p = subprocess.run(["sh", "-c", hook["command"]], input=payload, cwd=project, env=env,
                               capture_output=True, text=True, timeout=hook.get("timeout", 60))
            result = f"exit {p.returncode}\n{p.stdout}" + (f"stderr:\n{p.stderr}" if p.stderr else "")
        except subprocess.TimeoutExpired:
            result = f"timed out after {hook.get('timeout', 60)}s\n"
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
                    print(f"## {event} [{group.get('matcher') or '*'}] {hook['command']}\ninput: {label}")
                    print(run(plugin, event, hook, case).rstrip("\n") + "\n")


if __name__ == "__main__":
    main(sys.argv[1:])
