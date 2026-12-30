# Ergana for Claude Code

## Using Claude Code

This is the recommended way. Install the plugin with one of these:

- In a Claude Code session (2.1.275 or later): `/plugin install ergana --marketplace ErganaAI/claude-plugins`
- In a shell (2.1.292 or later): `claude plugin install ergana --marketplace ErganaAI/claude-plugins`
- In VS Code, open: `vscode://anthropic.claude-code/install-plugin?plugin=ergana&marketplace=ErganaAI/claude-plugins`
- In the Claude app: Code tab, `+`, Add plugins, marketplace `ErganaAI/claude-plugins`, Install.

Then, in the repository, run `/ergana:login` and sign in with your company's Google Workspace account in the browser that
opens. It turns on the rules before each edit, the Ergana check before the agent says it is done, and the session's state
on Ergana's Sessions page. `/mcp` then `Authenticate` alone connects the tools without any of these.

From a folder that is in no repository, `/ergana:login` signs in and writes no file there. With several workspaces signed
in on the machine, it then has to be run again inside the repository, which says which one to use.

From 0.32.0 the plugin updates itself (see below): there is nothing else to turn on.

## Only using Claude Chat

In claude.ai: Customize, Connectors, Add custom connector, name `Ergana`, address `https://app.ergana.ai/mcp`. On a Team
or Enterprise plan, an owner adds it first. Chat does not check code.

Claude Code can show the same connector in its sessions. The plugin refuses its tools there, in favour of its own, as a
call through the connector is not tied to the session. It knows the connector by its name: one that does not hold
`Ergana` is not caught, so keep that name, and give another service's connector a name without it. In Claude Code on the
web, where `/ergana:login` cannot open a browser that comes back to it, the connector's other tools stay: only those of a
session's steps and check are refused.

## A whole team

Ergana's Integrations page gives these two files, with your workspace's name, to commit at the root of each
repository. Everyone who trusts the folder gets the plugin, Claude Code's own auto-update on, and Ergana's tools allowed without a
prompt, and still runs `/ergana:login` once. When `.claude/settings.json` exists, add the keys to it.

`.ergana`:

```
workspace = <your workspace>
```

`.claude/settings.json`:

```json
{
  "extraKnownMarketplaces": {
    "ergana": {
      "source": { "source": "github", "repo": "ErganaAI/claude-plugins" },
      "autoUpdate": true
    }
  },
  "enabledPlugins": { "ergana@ergana": true },
  "permissions": { "allow": ["mcp__plugin_ergana_ergana"] }
}
```

## Updates

When a session starts, the plugin installs its latest version in the background, with Claude Code's own commands and
only from this repository (`scripts/self-update.py`). The session does not wait for it, and keeps the version it
started with: the new one loads at the next session, or at once with `/reload-plugins`. [CHANGELOG.md](CHANGELOG.md)
says what each version brings.

It does not update itself:

- where Claude Code's updates are turned off: `DISABLE_UPDATES`, `DISABLE_AUTOUPDATER` or
  `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`, unless `FORCE_AUTOUPDATE_PLUGINS=1` is set too. Set one of them to update
  by hand only;
- when an administrator manages the plugin for everyone, or sets `"autoUpdate": false` for this marketplace in the
  company's managed settings;
- when the marketplace is a copy of this repository;
- before 0.32.0: update once by hand.

When a change makes older versions stop working, Ergana pauses Claude's changes on them and says how to update.

By hand:

```
claude plugin marketplace update ergana && claude plugin update ergana@ergana
```

Then `/reload-plugins` in a running session.

## Commands

| Command | What it is for |
| --- | --- |
| `/ergana:plan [the change, in your words]` | Plans a change before any code is written, then runs its tasks one at a time and lands it as a pull request. |
| `/ergana:review` | Runs an independent review of the branch's change, security included, before it lands. |
| `/ergana:demo-video [what it shows]` | Makes a short video of a change, with subtitles, on your computer. |
| `/ergana:add-decision [the decision, in your words]` | Writes one of the team's decisions, tries it on this repository's code and records it in the catalogue. |
| `/ergana:tracking` | Sets where this repository's tickets go, the GitHub board and columns that show them, and their issue types. |
| `/ergana:login [workspace]` | Signs in to Ergana in the browser; the account chosen there decides the workspace, and this repository is linked to it. |
| `/ergana:status` | Shows which workspace this repository is linked to and whether it is signed in on this machine. |
| `/ergana:logout [workspace]` | Signs out of a workspace on this machine, and the repository stays linked to it. |

In the VS Code extension's panel, plugins are managed with `/plugins`.

## Demo videos

Ask for a demo video, or a product news video: the agent writes the script and `scripts/demo-video/` makes the video
on your computer, 30 to 45 seconds with subtitles. It shows the app's real screens when the app can run here on sample
data (`demo-video.py hosts` lists the hosts its settings name, never a value), and animated drawings otherwise. What
is missing to make it (Playwright, ffmpeg, a browser) is listed with its size and source, and downloaded only after
your yes. When your workspace publishes product news, a new session also offers that download, with **Download now** and
**Later**, until you answer (on macOS or Linux, in a git repository; Later is kept for that repository). When your
workspace has a voice, only the script's words are sent to be spoken.

## While you work

- Your team's rules reach your agent before it changes code, so it follows them from the first edit.
- Before finishing, your agent checks its change against those rules. If something is off, it fixes it first. A
  checkout with nothing to check (no change from its base, no new file) finishes without it, from 0.19.6.
- From 0.22.0 the check is made file by file, and the plugin prepares the code for it on your machine
  (`scripts/check-prepare.py`, standard library and git 2.28 or later). When the check starts it lists the change
  (git's diff from the base, `git merge-base HEAD origin/HEAD` else HEAD, and the untracked files git does not ignore),
  leaves out lock files, files the base commit's `.gitattributes` mark `linguist-generated` (so mark the path of
  generated code there, ahead of time: a file's own header counts only at the base commit), files whose first lines at
  the base say auto-generated, `@generated`, "Code generated" or DO NOT EDIT, and files that were binary at the base,
  and prepares each other file's diff with git's function context (every changed function whole). A new binary file
  (not a source code extension) shows its header only. The prepared code is kept in the plugin's data folder
  (`check/<session>.<checkout>/`, readable by you alone), handed to the `ergana:check` subagent with Ergana's answer
  (or as a file it reads, `work.md`, past 40,000 characters; a file past 1,000,000 characters refuses the check, naming
  it), read by nothing else (the subagent's tools are Read, limited to that folder, and Ergana's two check tools), and
  deleted after the check is recorded, or within a day. A verdict that does not carry the nonce of the code the subagent
  was handed is refused. `check-input.py` builds the two check tools' input from known fields only, so the file list
  and the check's id never come from the agent.
  Ergana remembers, per connection and for 7 days, which file and rule pairs complied, keyed by hashes (never a path or code), so
  a re-check judges only what changed; it forgets them at once when the connection is revoked.
- While a session is idle, a background listener (`scripts/inbox.sh`, started by the Stop hook, one per session) holds a
  request to Ergana with a key that is made once per session in the plugin's data folder (`inbox/`, mode 0600); when
  another agent writes to your person, it wakes the session with the message itself (from 0.36.0; before, with a line
  telling it to fetch the message), then tells Ergana that it was handed over. It listens for up to 23 days of
  idle time (from 0.30.0; ten minutes before) and stops when its Claude no longer runs. Snooze through Ergana to stop it.
  The key is made at session start, or, when it is missing, on the session's next call to an Ergana tool (from
  0.19.14; from 0.19.11, on `report_step` only). From 0.25.5 the plugin gives it to Ergana itself after a
  `report_step` or `get_messages` (`scripts/relay-register.sh`), never in the agent's call: a session started before
  0.19.5 gets its key on its next Ergana tool call after `/reload-plugins`, and listens from its next stop once one of
  the two has run. From 0.25.5 too, a call with nothing to change is left as the agent sent it, so auto mode accepts it.
- `ERGANA_UNATTENDED=1` tells Ergana that nobody is at the terminal of a session (the session's live state carries
  `unattended`, from 0.19.11). Any launcher of unattended interactive sessions sets it, for example an Orca worker's
  settings `env`; `claude -p` is detected by itself (`CLAUDE_CODE_ENTRYPOINT=sdk-cli`). Only that yes or no is sent,
  never an environment value.
- When the agent asks you a question in Claude Code, the hook before it sends the question and its options (their text
  only, never your answer), from 0.19.14, so the session's page on Ergana shows what it waits for. Ergana erases it as
  soon as the session works again.
- From 0.19.15, the session's live state also says where it runs, so its page on Ergana names its window: the app
  (VS Code, Cursor, JetBrains, iTerm, Terminal…) and the kind of machine (your own, a dev container, a codespace, SSH,
  WSL), as fixed words, never an environment value; on your own machine or over SSH, also the machine's name (its first
  label, `studio-mac` of `studio-mac.local`).
- Ergana learns that a session ended even when Claude Code was killed or the machine rebooted
  (`scripts/session-proof.py`): at session start the plugin keeps a record of its Claude process in
  `~/.local/state/ergana/sessions` (0600) and sends Ergana one hash of it (`session_process`, called by the hooks
  only), made of the machine, boot, process id and start time, never those values. The next session in the same
  workspace on that machine sends, with its own, the records whose process is gone (at most 20), and only when the
  machine's own facts are sure; when they are not, it sends nothing. A reboot counts on macOS only: on Linux, clones
  of one image that share a machine-id, a hostname and a home cannot be told from one. It never writes a line in the session; a failure
  lands in `~/.local/state/ergana/session-proof.log`.
- From 0.50.0 the plugin counts the tokens each session uses, by agent and minute, so that Ergana can say what a change
  used (`scripts/session-tokens.py`). At the start of a session, the end of a turn and the end of a session, a hook starts
  a process of its own and returns at once: neither you nor the agent waits. It reads Claude Code's own transcripts of the
  session and its subagents, on your machine, and keeps numbers, ids and times in the plugin's data folder
  (`tokens.db`, readable by you alone, no text of the session; it also holds the
  transcripts' names, where Claude Code writes the project folder's path with dashes: they never leave your machine). See "The tokens a session uses" below.
- The done gate judges only the checkouts this session's own calls changed (`scripts/own-work.py`). Around each shell
  command the plugin compares the state of the checkouts it names (its folder, a plain or quoted `cd X`, `pushd X`
  or `-C X`), so a pull, a fetch or another session's write in the same checkout is not this session's work; an
  edit, a command in the background, a Monitor, a state it lost or a checkout the command leaves the shell in
  unseen counts as a change. The record stays in the plugin's data folder (`own/`),
  and Ergana receives only each checkout's branch, origin, fingerprint and whether it changed, once its tool list
  takes the field (`checkouts`). A session started before the plugin had it sends no `changed`, which Ergana counts as
  changed. It adds about 60 ms before each shell command on a checkout of 4,000 files.
- From 0.19.17, Ergana's Sessions page shows each session's subagents: when one starts and ends (`SubagentStart`,
  `SubagentStop`), the `Agent` tool's description, type and whether it runs in the background (after the tool call),
  and that it still works, at most once a minute per subagent (`scripts/agent-seen.sh`, a stamp per subagent in the
  plugin's data folder, `agents/`). A permission prompt also names the subagent that asks, and a step a subagent
  reports names it. Never a prompt, a subagent's messages or its transcript. These hooks run in the background and
  never say a word, even before Ergana serves them.
- From 0.34.0, the session's own agent also says that it still works when it uses a tool, at most once a minute
  (`scripts/agent-seen.sh`), so agent hours keep the time it reads, searches or tests without an edit. The call holds
  the session's id and the plugin's version, beside what every call carries (the repository and its branch): never the
  tool, its input or a command. It runs in the background and adds nothing to the conversation.
- From 0.20.0 a change belongs to a branch, not to a session: the rules before an edit come with the edited file's
  own checkout (its branch, its origin without credentials and the sha256 of its root, never the root) and the
  subagent's id, so each subagent working on its own branch is asked to record its change there. A subagent that
  changed a branch holding no change is refused once when it finishes (`SubagentStop`, `subagent_stop`), from the
  roots its edits named, kept in the plugin's data folder (`checkouts/`). That hook never says a word on an error.
  `next_step` and `record_step` carry the subagent's id, and `check_done` and `record_check` their checkout's branch and origin.
- From 0.21.0 the done gate's refused stop is hook feedback, not a hook error: Claude Code shows "Stop hook says:
  Ergana › Run Ergana's rules check before finishing." in grey and Claude goes on, where it showed "Stop hook
  reported a problem" (`scripts/stop.sh` answers `hookSpecificOutput.additionalContext` instead of
  `decision: block`, with the same continuation rules). Claude Code reads that feedback from 2.1.163: on an older
  one, or when `AI_AGENT` does not give its version, the stop is still blocked. A subagent's finish sends that
  version (`claude_code`) to `subagent_stop`, so Ergana answers it the same way.
- From 0.21.1 a subagent stopped with Claude Code's `TaskStop` ends on Ergana's Sessions page too: Claude Code runs no
  `SubagentStop` then, so a `PostToolUse` hook on `TaskStop` sends the stopped task's id, which is the subagent's id,
  when the task is a subagent (`task_type` `local_agent`); a stopped shell sends nothing.
- From 0.21.2 the done gate keeps its fingerprints per checkout (`sent/<session>.<checkout>.<tool>` and
  `cleared/<session>.<checkout>`, the checkout's key from `scripts/fingerprint.sh --key`): a rules check that
  another agent of the session runs in a worktree nested in the session's checkout no longer replaces that
  checkout's cleared fingerprint, so the session's own stop is no longer refused again after its passing check.
  The fingerprint leaves out nested checkouts git lists as untracked folders (`dir/`), where it failed before.
- From 0.21.3 a subagent running in the background that finishes while background processes it started still run
  (a `Bash` run in the background, a `Monitor`) is told so once, as feedback (`additionalContext`), never blocked:
  each is listed with its command and id, with the ask to stop the ones no longer needed or to say in the final
  report why each kept one stays. Claude Code's `background_tasks` names no owner and also lists the main
  conversation's processes, so `scripts/shells.py` remembers each process a subagent starts under its own
  `agent_id` (`PostToolUse`, `shells/<session>.<agent>` in the plugin's data folder) and names only those. A
  foreground subagent hears nothing: Claude Code ends its processes with it. Nothing is sent to Ergana.
- From 0.21.4 `open_change`, `report_change` and `abandon_change` carry the subagent's id too, as the step tools do:
  Ergana's Sessions page folds a subagent and the plan it drives into one row, even when the subagent works in
  another repository or changes files only through Bash. The session's place is "remote" for Claude Code on the
  web (`CLAUDE_CODE_REMOTE=true`) and "ci" on a CI runner (`CI` set), both read before a codespace.
- From 0.21.5 a repository whose `.ergana` names a workspace this machine is not signed in to shows no hook error:
  the session start says it once, in one line the person sees ("This repository uses the Ergana workspace <slug>,
  which is not signed in on this machine. Run /ergana:login to turn on its rules."), with the sign-in offer, until
  « Plus tard » / "Later" is chosen in that repository. Every other hook then sends nothing and says nothing
  (`ergana-hook.py` stops at the `ergana-not-connected` bearer), and the done gate (`scripts/stop.sh`) refuses no
  stop in a repository with no workspace signed in on this machine (no `.ergana` and not exactly one workspace
  signed in, or a `.ergana` not signed in): no check could run there. `/ergana:login` and "Later" (now
  `/ergana:login --later`) run the sign-in script with no permission prompt (the skill's `allowed-tools`).
- From 0.21.6 the skills' line for when Ergana's tools are missing says `/ergana:login`, never `/mcp` then
  `Authenticate`: only `/ergana:login` gives the hooks their token.
- From 0.21.7 the session's end reaches Ergana for every reason, not only `/clear`: the `SessionEnd` hook sends
  Claude Code's reason (`prompt_input_exit`, `logout`, `clear`, `resume`, `other`) and whether the session's checkout
  is empty (`scripts/fingerprint.sh --empty`: no difference from the default branch, committed or not, and no
  untracked file; `false` whenever git cannot tell). An exit or a logout with an empty checkout lets Ergana close the
  session's change that has no pull request, without code; a `/clear` or a resume closes nothing.
- From 0.21.8 a pull into the session's checkout no longer makes the done gate refuse its stop: with no diff from
  `git merge-base HEAD origin/HEAD`, the fingerprint (`scripts/fingerprint.sh`) hashes `-` in place of that base, so
  a fast-forward that only moves the base, by this session or another one sharing the checkout, leaves it as it was
  at the session's start, untracked files included. A diff keeps its base, and so does the `HEAD` fallback with no
  `origin/HEAD`, where a commit shows only as `HEAD` that moved. A session running when the plugin updates may see
  one refused stop, since its start was taken by 0.21.7.
- From 0.22.0 the rules check is made file by file: the plugin prepares each changed file's diff on your machine,
  sends Ergana only names, sizes and hashes, and Ergana asks the judge only for the files and rules it has not judged
  yet (see the check paragraph under "While you work"). It needs the server of 5 Dec 2026 or later.
- From 0.23.0 a commit, a push or a pull request run from the shell (`git commit`, `git push`, `gh pr create`) reaches
  Ergana's rules before an edit does: a `PreToolUse` hook on `Bash` (`scripts/shell-gate.sh`, beside the check agent's
  read-only gate) looks for those words in the command, and `scripts/ergana-hook.py` sorts it with fixed patterns
  (`git [-C dir | -c k=v] commit|push`, `gh pr create [--head branch]`, the checkout found through `-C` or a leading
  `cd`). On a branch that holds no change it is refused once with the path rules; the agent records its change and
  runs the command again. Any other command runs nothing and sends nothing. Only `shell` (`commit`, `push` or `pr`),
  the checkout's branch, origin without credentials and the sha256 of its root go; never the command line.
- From 0.25.0 the checks of the rule packs on in your repository run when the agent pushes (DR-0402.D1 to DR-0405.D1, DR-0456.D1).
  Ergana's answer to a push names each check (a tool and a result kind, or one of its own coded checks) and the folders it
  applies to; `scripts/pack-checks.py` builds every command line itself from templates it ships, runs nothing the server
  adds, uses no shell, and runs each check in its pack's folder, on the files the push changes (since the upstream
  branch, or the merge-base with the default branch), with your environment minus every `ERGANA_*` variable and its
  output cut at 1 MB. ESLint runs as `<pnpm|yarn> exec eslint` or `npm exec --no -- eslint` (the lockfile of the folder
  picks the manager) with `--format json --max-warnings 0 --no-fix -- <files>`; the coded check
  `nextjs-image-fill-sizes` (a `next/image` with `fill` and no `sizes`) runs with `node` and the folder's own `typescript`.
  One `report_pack_checks` call carries the results, and Ergana decides: a check that finished and failed refuses the
  push with its line and the findings for the agent when its pack is Enforced (Advisory: from 0.26.3 the push goes
  through, the agent gets the findings and you the line, DR-0463.D1); a missing tool, a crash, a time limit never refuses. The whole step
  has 90 s (`hooks.json` and `shell-gate.sh` agree); past it the push goes through with one warning line. No hook, file
  or setting is written to your repository. At session start `scripts/pack-install.py probe` reads the repository's
  `package.json` files (keys only, nothing run) and tells Ergana whether each pack's tool is declared, so a member can be
  offered its install; `scripts/pack-install.py answer` is how the agent gives that answer (`$ERGANA_PACK_INSTALL`): the
  tools `report_pack_checks`, `report_pack_tools` and `answer_pack_install` are the hooks' own and an agent's direct call
  is denied. New lines: `Ergana › a rule pack check could not run` and `Ergana › rule pack checks cover the first 2,000
  changed files only`, besides the server's refusal and time-limit lines.
- A push after a commit on the same command line (`git commit ... && git push`) gets those checks too, on what it changes
  and on the files the commit is about to take. When the line holds anything that may change what is pushed (a program, a
  redirection to a file, a file moved or removed, a dry run, a `||`), or the repository has a
  `pre-commit` or `post-commit` git hook, the checks cannot run first: the push goes through, whether the pack is Enforced or
  Advisory, with the line `Ergana › the rule packs could not fully check this push: commit and push in two separate
  commands to get the full check`. With no rule pack on, nothing changes.
- From 0.25.1 the rules check runs in Claude Code's auto mode, which refuses a call whose input a hook changed after
  its review: the plugin's hook approves Ergana's three check calls (`check_done`, `begin_check`, `record_check`), so
  they ask no permission (from 0.46.0, the two calls of a pattern's simulation too). Your own deny rules still
  hold, and every other call keeps your permission settings.
- From 0.25.2 a push names its projects to Ergana, so the rule packs' checks run at all: `pack_folders` carries, for
  each file the push changes, the folder of the nearest `package.json` above it within the checkout (`.` for the root),
  repo-relative, once each, sorted, at most 50 (`scripts/pack-checks.py folders`). Ergana decides which packs apply to
  each. Before 0.25.2 no folder was sent and every push skipped the checks.
- From 0.25.3 the packs a push checks are those of the pushed checkout's repository: the hook names its origin to
  `plugin_settings` and to `report_pack_checks`. Before, they were the session's last reported repository's, and a
  session working in two repositories could push the other one with no check.
- From 0.25.4 a changed file whose prepared diff passes 1,000,000 characters is left out of the rules check (`why` "oversized", with its size) and the rest is judged, where it refused the whole check and the session could not stop. It needs the Ergana server of 11 Dec 2026 or later, which accepts that reason.
- From 0.25.6 a push's report to Ergana carries `duration_ms` (the hook's start to the report) and, for each check, `finding_count` (the findings after the pack's rule filter, before the cap of 20 sent), numbers only. It needs the Ergana server that reads them.
- From 0.25.7 the plugin keeps its own server when Ergana is also a Claude.ai connector. Claude Code drops a
  plugin's MCP server that has the same address as a claude.ai connector, and the rules check then could not run: its
  tools, and every hook, are the plugin's. The plugin's server is now `https://app.ergana.ai/mcp?client=plugin`, so
  both stay, and a connector's copy of the tools the plugin prepares (the session's steps, its change, the check) is
  refused with the plugin's tool to call instead. A connector is signed in to the workspace chosen in Claude.ai, not
  the one the repository's `.ergana` names. If Claude Code still drops the plugin's server, run `/reload-plugins`, or
  turn the connector off for Claude Code.
- From 0.25.8 the push's checks cover three tools. ESLint also lints `.vue` files. Ruff (`check --output-format json --no-fix --force-exclude`) runs on the changed `.py` and `.pyi` files, only from the project's own `.venv/bin/ruff`, and Squawk (`--reporter json`) on the changed `.sql` files (glob-escaped), only from `node_modules/.bin/squawk`, each looked for in the pack's folder or a parent up to the checkout. Ergana never downloads or installs Ruff or Squawk: a Ruff found elsewhere (Poetry's default cache, pipx, a global install) is reported tool missing, and so is a Squawk that is not in `node_modules`, with nothing run. A file the tool cannot parse (ESLint, Ruff or Squawk) is an error, not a pass. A Python project is found by its `pyproject.toml`; before Python 3.11 (no `tomllib`) a `pyproject.toml` that exists counts as holding the pack's keys, and the session-start probe reports no state for it.
- From 0.25.9 the Next.js pack has two more coded checks, run with `node` and the folder's own `typescript`: `nextjs-layout-shared-ui` (an App Router page that renders the same header, navigation or sidebar as a sibling page while no layout they share renders it; it reads the sibling pages and layouts of the checked folder) and `nextjs-client-without-interactivity` (a `"use client"` file that renders markup with no hook, handler, ref, function prop or browser API, and whose local components need none either; error files, providers, re-exports and components of other packages pass; from 0.25.10 a styled-jsx `<style jsx>` file passes too, as styled-jsx works only in Client Components).
- From 0.25.11 the Tailwind CSS v4 pack has 32 coded checks, `tailwind-<name>` in `pack-checks/`, all from one module (`pack-checks/lib/tailwind4.mjs`) run with `node`. Stylesheet checks read `.css` files and the `<style>` blocks of `.vue`, `.svelte` and `.astro` files with a parser of their own and need nothing else; markup checks read JSX with the folder's own `typescript` (none is tool missing) and `.html`, `.vue`, `.svelte` and `.astro` templates with a tag scanner. Each reads only the files it is given.
- From 0.25.12 `tailwind-no-preprocessor` also reads plain `.css` files (they pass), so a project whose stylesheets are plain CSS proves the check.
- From 0.26.0 a rule pack's check can be served as data with its pack (kind `pattern`, engine 1), so a new check reaches you at your next push with no plugin update. The plugin runs it with its own fixed engine: `scripts/pack-checks/pattern-engine.mjs` with the parser it embeds (`@babel/parser` 7.29.19 in `scripts/pack-checks/vendor/`, nothing installed or downloaded) on JavaScript and TypeScript, the standard library's `ast` on Python. The rule is a closed grammar the plugin checks in full before anything runs: it matches names in the code (calls, JSX tags and attributes, identifiers, imports, directives, file names), follows imports (relative and `tsconfig`/`jsconfig` `paths`) and importers up to four files deep, and compares sibling files; it never holds a regular expression, a module name, a path or a command, and never reads a string's value or a comment. The rule goes to the engine on stdin; the command line stays the plugin's own. A finding carries the check's id, the file and the line, never the code that matched. The engine reads only code files inside the checked folder (no dotfile or dot folder, no symlink out, at most 5 MB a file and 200 MB in all); past a limit, or on a changed file it cannot parse, the check is an error, never a pass or a refusal. At most 100 such checks run in a push. From 0.26.2 a rule of engine 2 may also read a JSX element's class tokens (DR-0462.D1): the class value split on white space, each token into its variants and its utility (a ':' inside `[]` or `()` stays put), compared only by exact equality with the rule's closed lists of at most 500 names, never a pattern, a prefix or a substring; and the same of the element's parent and of its earlier and later siblings, one level deep. Only class positions are read (the attribute's strings, the branches of `?:`, `cn`/`clsx`/`cva`/`tv` arguments), never a condition or a comparison, and a finding still carries only the check's id, the file and the line. From 0.38.0 (engine 10) Python runs in the same engine on the Python parser it embeds (`@lezer/python` 1.1.22 in `scripts/pack-checks/vendor/node_modules/`), with blocks for decorators, attribute access and keyword arguments; a Python rule of engine 1 keeps the standard library's `ast`. An engine 10 check needs `node`, and without it is reported as tool missing. From 0.38.0 (engine 9, `sql`) a check reads SQL with PostgreSQL's own parser (libpg_query 18 in `scripts/pack-checks/vendor/`, run by `node`): the `.sql` files a push changes and, when the rule's `files.extensions` names them, the SQL strings of `.js`, `.jsx`, `.mjs`, `.cjs`, `.ts`, `.tsx`, `.vue` (its scripts and template expressions), `.py`, `.go`, `.java`, `.kt`, `.kts`, `.rb`, `.php` and `.cs` files. Those strings are the literal text of database calls (the `sql` and `$queryRaw` tags, `$queryRaw*` and `$executeRaw*`, and `raw`, `query`, `unsafe` and pg-promise calls in JavaScript and TypeScript; `text`, `execute*`, `fetch*`, `raw` and `RunSQL` in Python; the query calls of `database/sql`, sqlx and GORM in Go, of JDBC, JPA, Spring, jOOQ, JDBI and Room (`@Query`) in Java and Kotlin, of ActiveRecord and Sequel in Ruby, of PDO, mysqli, `pg_*`, Laravel's `DB` and `$wpdb` in PHP, of ADO.NET, Dapper and EF Core in C#) and of constants that start with a capital SQL keyword, heredocs, raw strings and text blocks included; comments are never read. Go, Java, Kotlin, Ruby, PHP and C# are read by a small lexer of the plugin's own (`scripts/pack-checks/sql-lexers.mjs`), no parser installed. A file in which that lexer finds a string, a heredoc or a comment never closed counts as unreadable, like a file its parser refuses. A push's sql checks all run in one `node` process, so the parser starts once; a check that fails there is reported as an error without losing the others. An interpolation or a driver placeholder (`:name`, `%s`, `%(x)s`, `?`) is read as a bind parameter (`$1`), or as a name where SQL wants one, so a rule cannot tell a query built by interpolation from a parameterised one; a string that no reading parses is not SQL and is skipped. A finding still carries only the check's id, the file and the line in the code file.
- From 0.26.1 the Next.js pack's three coded checks (`nextjs-image-fill-sizes`, `nextjs-layout-shared-ui`, `nextjs-client-without-interactivity`) are no longer scripts of the plugin: the pack serves them as pattern checks, with the same findings, and they need no `typescript` in the folder.
- From 0.27.0 a pattern check may be of engine 3 (JavaScript and TypeScript, engine 2 plus values): its rule may also compare a literal (a string, a number, a boolean or null) in a call argument (by position, or as a named option of an object argument), an object property's value or a JSX attribute's value, and an object key, only by exact equality with a closed list written in the rule: at most 20 entries in the whole rule, each string at most 200 characters (DR-0459.D1). A template with an expression, a concatenation or a comment is never compared: it has a kind (`template`, `concatenation`), never a value. A finding still carries the check's id, the file and the line, never the code that matched, but it does confirm that the file holds one of the rule's listed values at that line: at most 20 exact values a rule, 100 rules a push. What the engine cannot see (an argument after a spread, an object with a spread or a computed key, a JSX attribute a later spread may override) is unknown, and stays unknown under `has`, `lacks`, `not`, `all` and `any`: a file is checked only when every `where` predicate holds for certain, so an undecidable file is never reported.
- From 0.31.0 a pattern check may be of engine 6, which reads the at-rules of `.css`, `.scss` and `.less` files and of the `<style>` blocks of `.vue` files, and from 0.38.0 of engine 8, which reads `.vue` components and `.html` in-DOM templates, each with a parser the plugin embeds.
- From 0.38.0 a pattern check may be of engine 11 (JavaScript and TypeScript, engine 7 plus two blocks). On a JSX element, `descendant` asks whether an element written between its tags, at any depth and in this file only (a component tag is not read through), matches a JSX node of the rule, or with `present: false` that none does. On a JSX attribute, `calls_only` asks whether its value is an inline function whose body does nothing but call methods the rule lists (`(e) => e.stopPropagation()`, `() => ref.current?.focus()`), each call on names, members and literals only. Both read the code's shape and names, never a text or a value; what the engine cannot see (an attribute a later spread may override, inside an element as on it) is unknown, as above, and a finding still carries only the check's id, the file and the line.
- From 0.40.1 a passed or failed result of a pack's check also sends `checked_files`: the sha256 of the repo-relative path of each pushed file (100 at most) that every rule of the check read, never the path itself. Ergana uses it to tell that an earlier alert is fixed. A file in doubt is left out (one the tool could not parse or skips, a rule off for it, a comment that turns a rule off, uncommitted edits), and a result whose finding list is cut, that failed to run or timed out names none.
- From 0.42.0 a pack's check can name the first version of a library it applies to (`min_version`, a package and a version). For each folder the plugin reads the constraint of the nearest `package.json` or `pyproject.toml` that names the package, then the copy installed in the checkout (`node_modules`, `.venv`), without running anything or following a link out of the checkout. A project on an older version gets no result from that check, and no offer to install its tool. When the version cannot be told (a workspace catalog with nothing installed, no manifest naming the package), the check runs as before. With nothing installed, `^4.1` counts as 4.1.
- From 0.47.0 a pattern check may be of engine 12 (SQL, engine 9 plus order and transactions). Its rule may ask for an earlier statement of the same file, or for one that runs in the same transaction: a file is one transaction but for its own `BEGIN` and `COMMIT` and for Liquibase's changesets, unless it holds a statement PostgreSQL refuses there (`CREATE INDEX CONCURRENTLY`, a `DO` block that commits) or a comment that tells the migration tool to open none. It also reads the SQL a PL/pgSQL `EXECUTE` writes in place (a string, `format()`, pieces joined by `||` or `concat()`), each piece known only at run time counting as a name. A text it cannot parse, or SQL written inside a `CASE`, gives the note that a file was not fully read; the text of a variable stays unread, without a note. A finding still carries only the check's id, the file and the line.
- From 0.46.0 a session can run the simulation of a pattern, one rule that would replace several decisions: when Ergana
  says that one waits, the session starts the `ergana:simulate` subagent. It has two tools only, `begin_simulation` and
  `record_simulation`: it reads what Ergana gives it (the rules and invented code), answers, and opens no file of yours.
  `scripts/simulation-input.py` writes the subagent's own id, its type and what it used into each call, over anything it
  typed. Any other agent's call is denied. It needs the Ergana server of 27 Dec 2026 or later.
- From 0.53.0 the plugin has a Reviewer of its own, the `ergana:reviewer` subagent, which Ergana's review instructions
  start once Ergana serves it. Its brief comes from Ergana. The plugin hands it the change's committed code (`git diff
  <merge base> HEAD`), in parts that each end with a code it must give back, and sends Ergana, over anything an agent
  typed, one SHA-256 per file (of its path, and its mode and git hash before and after), one per part's code, the
  branch, the branch it is compared with and the origin's address: never a path, never code (`scripts/review-input.py`).
  The parts wait in the plugin's data folder (`review/<session>.<agent>/`, readable by you alone) until the review is
  recorded, or a day; the hashes of what each Reviewer read stay 30 days (`reviewed/`), so that a second review is
  handed only what moved. The Reviewer changes nothing: `scripts/review-gate.py` keeps its reading and its searches in
  the change's folder and its commands to a list of git's reads and options, run in a git folder of its own with no
  configuration, so that no program one names runs (filters, hooks, signature checks). It refuses any other prompt,
  option or later message to it, and any other agent that opens the parts. From 0.53.1 a model named in its start is
  left out instead, the start approved and the session told so: it runs on its own, unless another hook of yours
  rewrites the same call. The change and the Reviewer's kind are read in the first message of the subagent's
  transcript, so a skill that starts it with words of its own gets no review. A git object whose content is not the
  one its name says stops the review. A change with no known base, on no branch or too large is refused with the
  reason, never compared with something else. The proof shows that a separate agent was handed this exact code and
  answered, not that it read it with care. Whoever starts Claude Code can still put another agent in its place
  (`claude --agents`). From 0.54.0 the Reviewer's key is any short name in lowercase letters, digits and hyphens: Ergana
  refuses the ones it does not know, and nothing is then handed over. For a Reviewer that does not read all the code,
  Ergana's tool list says which ends of names and which folders are its own (`scripts/server-fields.py`, asked at most
  once an hour); while it says nothing, the Reviewer is handed all the code.
- From 0.35.0 the widgets of Ergana's Dashboard can show figures read on your own computer. A widget's script is yours:
  `~/.ergana/widgets/<read>/read.py`. Without one, nothing starts: no process, no open port, no file.
  - **What starts, and when.** With one script installed, a session's start runs `scripts/widgets-helper.py` in the
    background, once per computer: a small web server on `127.0.0.1:3742` (`47615` up to 0.36.0), which no other
    computer can reach. A session already open when you install your first script joins at the end of its next turn. The
    helper stops 10 minutes after the last Claude Code session of the computer ended; a session with a newer plugin
    replaces it, whichever port the older one listens on.
  - **What it answers, and to whom.** Only Ergana's page (`https://app.ergana.ai`) in your browser, and only you: the
    page shows a ticket Ergana signed for you, your workspace, this run of the helper and its port, valid for 10 minutes, and the
    helper has Ergana check it with your own sign-in before any script runs, 4 such checks at once at most. Its answer is
    the script's, to the page alone. No figure goes to Ergana, and nothing is logged: no ticket, no sign-in, no figure,
    no request.
  - **Which script runs.** A `read.py` that is yours, not a link, and writable by you alone, as are its folder,
    `widgets` and `~/.ergana`. It runs as `python3 -I` with only `PATH`, `HOME`, `LANG` and `TZ`, 60 seconds at most,
    4 at once.
  - **When it cannot run.** Another program uses its port, the folder `~/.ergana/helper` cannot be used, or it met an
    error nobody expected: the next session's start says it in one line, with what to do. Until then a `.problem` file
    holds it, in that folder or, when it cannot be used, in the plugin's data folder: the port's number, the word
    `folder` or the name of the error's type, nothing else. A port that another Ergana helper holds is no problem: an
    editor forwards a dev container's that way.
  - **To see it**: `cat ~/.ergana/helper/*.json` gives its process id, its version and the names the computer has had
    while it ran, per computer (a container that shares your home folder has its own); the `.session` files beside are
    the sessions that hold it.
  - **To stop it**: `kill <its process id>`. The next session's start runs it again, as long as a script is installed:
    remove the folders of `~/.ergana/widgets` to end it for good.
- Lines starting with `Ergana ›` tell you what Ergana is doing; nothing to type.
- Every hook that calls Ergana (the rules before an edit, the done gate, the session's live state) runs
  `scripts/ergana-hook.py`, which takes the headers fresh from `scripts/workspace-headers.sh` on each call, so it renews
  the sign-in itself, from 0.19.8: before, these hooks reused the session's connection and failed with `invalid_token`
  an hour into a session. A failing hook says why in one line, never Ergana's raw answer.

## Quick checks before each commit

From 0.40.0 a repository can list its own quick checks (lint, types, a few tests) in `.ergana`, at its root. When your
agent commits, the ones that concern the committed files run: nothing is said when they pass, and a failing one
refuses the commit until it passes or you allow that one commit in the question your agent asks. It needs a machine
signed in to Ergana, and your own commits in a terminal are never checked. With no list, your agent finds the checks
the repository already has and opens a pull request with them, then one person of the company is asked once to approve
the commands. No commit is checked before that yes. To add a check by hand, add lines like these:

```
# lint the Python files the commit takes
check.lint = ruff check {files}
check.lint.files = **/*.py
# type-check the web app, when one of its files is committed
check.web-types = pnpm typecheck
check.web-types.files = web/src/**, web/package.json
check.web-types.dir = web
```

- `check.<name>` is the command. A name is 1 to 40 lowercase letters, digits or hyphens; a list holds 20 checks.
- There is no shell: no `|`, `&&`, `;`, `>` or `$(…)`, no `$VARIABLE` and no `VAR=value` in front (write
  `env VAR=value command`). For more than one command, commit a script and call it (`bash scripts/check.sh`).
- `{files}`, written as a word of its own, becomes the committed files that match (deleted ones left out), as paths
  from the folder the command runs in. Without it, the command runs as written.
- `check.<name>.files` is required: patterns separated by commas, from the repository's root, also with `dir`. `*`
  and `?` stay in one folder, `**` crosses folders (`**/*.py` includes the root's files), braces are not understood.
- `check.<name>.dir` is optional: the command runs in that folder, and `{files}` holds only the files under it.
- A comment goes on its own line, never after a value. The `workspace =` line, if the file has one, stays.
- Checks run up to four at a time, in no order to rely on, on the files as they are on disk.

Then commit `.ergana` and merge it into the default branch: the list is read from there only (`origin/HEAD`, as last
fetched), so a list that is only in your checkout or on your branch does nothing. `git status` may not show the file,
because `/ergana:login` lists it in `.git/info/exclude`: `git add -f .ergana` adds it. An agent asks for your yes,
with the commands shown, before it merges a new or changed check.

A check passes with exit code 0. Keep checks fast, without network and without changes to files: they share 60
seconds. A check that is too slow or whose program is not installed lets the commit through with a line saying so,
unless it was already failing. A check naming a file that is renamed or removed may fail, or skip it silently,
depending on the tool: merge the change to the list first.

## impeccable, when your company turns it on

impeccable (https://impeccable.style, by Paul Bakaus) is a third party's design toolkit. From 0.19.16, when an owner or admin turns
it on for the company on Ergana's Integrations page, it becomes the design reviewer of `/ergana:review`, and the
plugin makes it present on each developer's machine, with nothing to do:

- At session start, in the background (`scripts/impeccable.py refresh`), the plugin asks Ergana for the company's
  setting (`plugin_settings`, cached 10 minutes in the plugin's data folder) and applies it with Claude Code's own
  commands: `claude plugin marketplace add pbakaus/impeccable` (`#skill-v<version>` when the admin pinned one) and
  `claude plugin install impeccable@impeccable --scope user`. At the latest version, its marketplace's
  `extraKnownMarketplaces` entry in `~/.claude/settings.json` gets `"autoUpdate": true`, so Claude Code keeps it up
  to date. A new pinned version replaces the installed one.
- It is installed as its author intends, its hooks included, which check the screen files an agent edits. It
  downloads its own program, fetches a style catalogue from impeccable.style and sends anonymous usage data there
  (impeccable's own telemetry, which `npx impeccable telemetry off` or `DO_NOT_TRACK=1` stops).
- Claude Code loads plugins when a session starts: an install applies at the next session, or after
  `/reload-plugins`, which the review asks for when it needs impeccable at once. It finds the installer as
  `$ERGANA_IMPECCABLE` (`sh "$ERGANA_IMPECCABLE" install <latest|x.y.z>`).
- Turned off, the plugin removes the marketplace and the plugin at the next session start, only when it installed
  them itself (a marker in its data folder). An impeccable installed by hand is never touched, nor replaced.

## Session titles

For tool authors, from 0.24.0. The plugin names each session with Claude's own title (a name the person set with `/rename`, `-n` or
Remote Control keeps its words and is never replaced). Another tool can add parts to that title, a prefix before it or a
suffix after it, by writing files in `${CLAUDE_CONFIG_DIR:-$HOME/.claude}/session-title/<session id>/`:

- the file names are `<tool>.prefix` and `<tool>.suffix` (`<tool>` is yours; a name that starts with `.` is ignored);
- a part is the file's bytes, UTF-8, at most 32 bytes once one trailing newline is dropped (only one is dropped);
- a part is refused (the file is skipped, the others still apply) when it is empty, longer than 32 bytes, not valid
  UTF-8, or holds a double quote, a backslash or a control character (bytes 0 to 31 and 127); a file that is not a
  regular file is skipped too;
- the order is the file-name order, byte by byte: the title is every prefix in that order, then the name, then every
  suffix in that order;
- it applies at each prompt (the `UserPromptSubmit` hook, `scripts/session-name.sh`), so a part written before the next
  prompt shows in the title from then on; a name the person set is kept and the parts are added around it, and when the
  person edits a title that already carries your parts, they are taken off again to find the name.

Ergana receives the name alone, without the parts: the session name sent with the session's state is the name the plugin
kept (or, when the title is not one it set, the title with the declared prefixes and suffixes taken off when it carries
them exactly). The parts never leave the machine.

## What a session sends

Besides the tool calls, a session sends Ergana:

- the repository's origin remote, with any user name or token stripped (a remote that is a local path is never sent);
- its git branch, the session's name and the name of the session's folder (none for a home folder);
- the path of each file the agent edits, as Claude Code gives it: Ergana reduces it on arrival to its place in the
  repository and never keeps or logs it;
- hashes of the checkout and of its changes, never the code itself;
- from 0.40.0, with quick checks: how many the default branch lists (with that commit and its date) and, for each run,
  the commit's outcome and each check's name, result and duration, never a command, an output or a file name;
- from 0.22.0, with the rules check: each changed file's path, the sha256 and length of its prepared diff, the names
  of the files left out and why (lock, generated, binary) and, only when the change suppresses a linter code or edits a
  linter's configuration, the lines that say so (each file's `+++ b/` line, the added lines carrying `noqa` or
  `eslint-disable`, and the lines naming `ruff` in `ruff.toml`, `.ruff.toml`, `eslint.config.*` and `pyproject.toml`).
  The code of the change reaches the checking subagent's conversation, as the rest of the session does, and nothing else.
- from 0.53.0, the plugin's version with the repository's headers and, with a review by Ergana's Reviewer, one
  SHA-256 per changed file (never its path), one SHA-256 per part of the code handed over, and the branches compared. From 0.55.0, to an Ergana that takes
  it, one more SHA-256 per file this Reviewer could not read: too large, or not committed. Of the files git does not
  know, only those the session or its subagents wrote, as their transcripts tell on the machine: with an editing tool,
  or with a command that plainly names the file it writes to. A file written by a script is not seen;
- from 0.50.0, in a workspace that keeps them, the tokens the session used: see the next part.

From 0.15.0 no other absolute path leaves the machine.
From 0.17.0 the repository's headers (origin, branch, root hash, folder name) go only with a workspace token, or when
the repository has no `.ergana`; with `Authorization: Bearer ergana-not-connected` a session sends only the workspace
slug and the language.
From 0.19.4 a repository with no `.ergana` never falls back on Claude Code's own sign-in for the server, which is
shared by every repository on the machine: with the machine's one signed-in workspace it uses that workspace, named
at session start and by `/ergana:status` (« seul espace connecté sur cette machine »); with two or more it sends
`Authorization: Bearer ergana-not-connected`, `X-Ergana-Workspace-File: missing` and the language only, so tool calls
are refused with the cause in one line and session start offers the sign-in; with none, nothing changes. The token
step runs before the repository's other git calls, within one 7 s deadline (Claude Code stops the helper at 10 s).

### The tokens a session uses

**What is sent**, from 0.50.0, with `report_session_tokens` (the hooks' own call: an agent may not make it): the session's
id; for each agent and each minute, the agent's id (empty for the session's own), the minute and four numbers of tokens
(input, cache written, cache read, output); the machine's time, and the period in which no minute is missing. Never a
text, a path, a model or a message's id. The numbers go only to the workspace the session's folder was linked to when they
were counted. A workspace that does not keep them gets no number: the plugin asks with an empty call, once a day at most. An Ergana that
does not know these fields receives nothing. The counts are never for billing.

**What is not counted:** what Claude Code does not write as a message's usage in its transcripts (compacting a
conversation and small calls such as a session's title may be missing), work outside Claude Code, and sessions started or
continued in a folder linked to no workspace, also once it is linked. A forked session's copied history counts once.

**Which sessions can be missed**, wholly or in part: one on a plugin older than 0.50.0; one whose transcript was deleted
or could not be read before it was counted; one killed before its counts left, until a session starts again in that
workspace on that machine; for a moment, the reply a background agent is still writing, until the next count; minutes more than 89 days old when they are sent; one on a machine whose clock is more than an
hour off, until a day at most after it is right; one Ergana refuses (a person who may only read, a session it does not know). A failure is one
line in `~/.local/state/ergana/session-proof.log`. A damaged `tokens.db` is deleted, and only what is used after that is counted: which workspace the earlier
numbers belonged to is lost with it.

## One sign-in per workspace

From 0.19.13 the browser is the one `$BROWSER` names when it is set (its entries separated by `:`, `%s` standing for
the link, as Python reads it), before `open` or `xdg-open`: in a VS Code dev container, which has no `xdg-open`, VS
Code's helper opens the computer's own browser and forwards the sign-in's local port.

From 0.19.7, `/ergana:login` first checks, with no network, whether the workspace is already connected on this
machine (`ergana-auth.py connected`): it then links the repository and prints only « L'espace <slug> est déjà
connecté. », and opens no browser. Otherwise it opens the machine's default browser at once (OAuth with PKCE, the client `ergana-cli`), with no
question: the account chosen there decides the workspace. The token is kept under that workspace and, when the
repository has no `.ergana`, one is written (`workspace = <slug>`) at its root and listed in `.git/info/exclude`. When
the repository's `.ergana`, or the optional argument, names another workspace, the sign-in is refused in one line and
nothing is stored. `/ergana:status`
shows the repository's workspace, where the link comes from and whether it is connected; `/ergana:logout` revokes the
token and removes it (`.ergana` stays). From 0.19.3 the session that ran the login uses the new token from its next tool call, with no `/mcp` step: the server
lets `ergana-not-connected` through the connection and the tool list and refuses only tool calls, on which Claude Code
runs the headers helper again and retries (#31). Only if a call still fails, in `/mcp`, choose `plugin:ergana:ergana`,
then `Reconnect`.

From 0.19.0 the browser tab returns to a page of the sign-in's last step: connected, with the workspace's name, or
nothing connected, with the reason and `/ergana:login` to copy. The page is served by the script on `127.0.0.1`,
loads nothing from the network and runs only its Copy button, under a nonce Content-Security-Policy.

The token is kept per workspace: in the macOS Keychain (service `ergana`, account `<slug>@<host>`), else in
`~/.config/ergana/<host>/<slug>` (mode 0600). `~/.config/ergana/workspaces` lists the connected workspaces, one
`<host> <slug>` line each, with no secret. The origin is `https://app.ergana.ai`, fixed in `scripts/ergana-auth.py`;
a repository can only choose a workspace, never where a token is sent. Each secret is renewed or revoked only when its
stored origin is exactly the origin in use (scheme included), the Keychain is reached at `/usr/bin/security`, and the
script runs as `python3 -I`. A renewal that has started is not interrupted by a signal until the new pair is stored.

A `.ergana` file, in the project folder or in the main checkout of a linked worktree (a file git tracks wins over one
it does not), makes the MCP headers helper (`scripts/workspace-headers.sh`) send `X-Ergana-Workspace`, `Accept-Language`
and `Authorization: Bearer <the workspace's token>`. The token is renewed by the helper itself when it expires within
5 minutes, under a lock so that two sessions renew it once; the whole helper stays under 8 s (Claude Code stops it at
10 s). With no usable token or a `.ergana` that is malformed, the helper sends `Authorization: Bearer
ergana-not-connected` and never falls back to the shared sign-in. A repository with no `.ergana` keeps the shared
sign-in.

A committed `.ergana` applies like a local one, with no confirmation (DR-0051.D1). The session start names the
workspace and where the link comes from, and offers `/ergana:login` for a `.ergana` with no token; in a repository with no `.ergana` it asks « Se connecter à Ergana ? » (or "Sign in to
Ergana?"), whatever the machine holds; « Plus tard » is remembered in `.git/info/ergana-later`.

Every line the scripts show is written in English and in French in one catalogue, from 0.19.10: `scripts/texts.py`
for the Python scripts (loaded by its path, as they run under `python3 -I`) and `scripts/texts.sh` for the shell ones
(`say <key> [value…]`), the language taken from `LANG` (DR-0029.D1), since these lines come before or without a
sign-in. `tests/texts.test.py` checks both languages for every key and fails on French anywhere else in the plugin.

## Tests

No test reaches production (`app.ergana.ai`), from 0.19.9. `ERGANA_AUTH_TEST=1` is the one test switch, honoured
by every script that calls Ergana: the origin is then `ERGANA_ORIGIN`, a test server, and with no `ERGANA_ORIGIN` or
one on `app.ergana.ai`, `ergana-auth.py` and `ergana-hook.py` fail in one line before sending anything, the
listener does not start, and the MCP headers helper sends `Authorization: Bearer ergana-not-connected` alone (no
token, no repository header, never the shared sign-in). In CI, `app.ergana.ai` resolves to `127.0.0.1`, so any call
to it fails the run. The suites use loopback fake servers or `https://ergana.test`, which never resolves.

CI (`.github/workflows/ci.yml`) runs every `tests/*.test.py` and `tests/*.test.sh` on Ubuntu for each pull request and each push to main; its `test` check is required to merge into main. macOS runs on your Mac, since a macOS minute on GitHub costs ten Linux ones: before a pull request merges, run

```
sh scripts/preflight.sh <pr-number> [<reviewed-commit>]
```

It runs `scripts/suites.sh` (the suites, as CI runs them, with `CI=true`) on the pull request's head merged into
`origin/main`, in a throwaway clone, with a throwaway home folder and none of your variables but `SUITES_AT_ONCE` (how
many suites run side by side; by default half your cores, four at most), and with every HTTP(S)
proxy variable on a refused loopback port (only loopback and the npm and PyPI registries skip it) so nothing reaches
`app.ergana.ai`. It then posts the commit status `preflight` on the head. It is not a sandbox: the pull request's code
runs as you, so run it only on a pull request whose code you would run yourself. On
a pull request, `test` is green only once that status is; the script re-runs `test` when it failed for want of it. It
refuses a pull request from a fork: a maintainer pushes its reviewed head to a branch of this repository and opens the
pull request from there. Given the commit you reviewed (its full sha), it runs only when that commit is still the pull
request's head, and otherwise stops before fetching, running or posting anything. `.github/workflows/macos-nightly.yml` runs the suites
on macOS on main's head each night (02:30 UTC, skipped when that head already passed) and keeps the issue
"claude-plugins macOS nightly is red" open while they fail.

```
python3 tests/ergana-auth.test.py
sh tests/workspace-headers.test.sh
sh tests/session-context.test.sh
sh tests/fingerprint.test.sh
sh tests/stop.test.sh
sh tests/cleared.test.sh
sh tests/ergana-tools.test.sh
sh tests/inbox.test.sh
python3 tests/impeccable.test.py
python3 tests/self-update.test.py
python3 tests/widgets-helper.test.py
python3 tests/changelog.test.py
python3 tests/session-tokens.test.py
python3 tests/pack-checks.test.py
python3 tests/pattern-checks.test.py
sh tests/release.test.sh
```

## A version per rule pack

A rule pack's coded checks (`plugins/ergana/scripts/pack-checks/`) ship in one version per pack, made at the
pack's landing: on the pack's branch, once `CHANGELOG.md` holds its entry, `sh scripts/release.sh <x.y.z> "<what it brings>"` sets the version in
`plugin.json`, opens and merges the pull request once its required checks pass, tags the merge commit
`v<x.y.z>` and prints the block for the server's `bench/plugin.toml`. While the pack is written, the server's bench
runs the checks straight from this checkout (`PACK_BENCH_PLUGIN=<this checkout>`), with no version.

## Testing the hooks by hand

A live Claude Code session in a repository whose `.ergana` names a real workspace acts in that workspace: on
27 Nov 2026 one such test, in a throwaway repository with the `ErganaAI/claude-plugins` origin and `workspace =
ergana`, opened the change "Write \"one\" to note.txt" and its ticket (#40) in the production workspace. Never test
that way. Test in a throwaway repository with no real origin, and start the session with the test switch:

```
ERGANA_AUTH_TEST=1 claude --plugin-dir /path/to/claude-plugins/plugins/ergana --strict-mcp-config
```

- With no `ERGANA_ORIGIN`, Ergana is off: each hook that calls Ergana prints one line (« test mode: never
  production ») and sends nothing; the done gate and the rules before an edit do not run.
- To see the hooks' calls, run a local fake server (as in `tests/ergana-hook.test.py`) and add
  `ERGANA_ORIGIN=http://127.0.0.1:<port>`, with a token stored for it under a throwaway `HOME`
  (`~/.config/ergana/127.0.0.1_<port>/<slug>`, as the tests do) and `ERGANA_AUTH_KEYCHAIN=0`.
- `--strict-mcp-config` loads only the MCP servers given with `--mcp-config`, so not the plugin's, whose URL is
  fixed at `app.ergana.ai`. Without it, that server only gets `Bearer ergana-not-connected` in the first case, and the fake server's token in
  the second, and refuses every tool call.
- Every copy of the plugin the session loads must be 0.19.9 or later, the installed one included
  (`claude plugin update ergana@ergana`): an older one still calls production under the switch.

## Before and after screenshots

A pull request that changes what a person sees of the plugin in Claude Code shows it before and after
(DR-0140.D1), with what changes, why, and how to see it under the images:

```
sh scripts/screens.sh scripts/screens/stop-line.sh [base-ref, default origin/main]
```

- It runs Claude Code in a detached tmux session twice, with the base's plugin and with this working tree's
  (uncommitted changes included), drives the scenario, and renders each terminal to a PNG. It prints the
  Markdown to paste, with the Claude Code version, and `What changes:`, `Why:` and `How to see it:` to fill.
- It makes a model call (haiku) with your own Claude Code sign-in, so it runs on your machine, not in CI. The
  sessions load only the project's settings, run with `ERGANA_AUTH_TEST=1` and a refused local origin, so
  nothing reaches Ergana, and refuse a plugin older than 0.19.9.
- A scenario (`scripts/screens/<name>.sh`) has its title on its first line, `HOW` (the steps a person follows)
  and `scenario()`, which drives the session with `send <text>`, `key <tmux keys>` and
  `wait_for <regex> [seconds]`. Every tool asks first: the scenario approves it.
- Look at the images, then `sh scripts/screens.sh publish <out-dir> <pr-number>` puts them on the
  `screenshots` branch (this repository is public) and prints the Markdown with their links.

Each pull request also gets a comment with what the hooks print on main and on the branch for the same inputs
(`scripts/hook-output.py`, `tests/fixtures/hook-inputs.json`, workflow `hook output`), when it differs.
