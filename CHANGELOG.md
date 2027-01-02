# Changelog

What changed in Ergana's Claude Code plugin, for the people who use it. The plugin updates itself from 0.32.0.

## 0.57.8 (2027-01-01)

- A session starts up to 2 seconds sooner: its start no longer waits for the work Ergana does in the background, such as reading the company's settings or updating the plugin.

## 0.57.7 (2027-01-01)

- When the demo video tool checks the browser, it asks again for a picture a busy computer refused. When the browser still gives none, the message says so and no longer asks for a font.

## 0.57.6 (2027-01-01)

- A review of a few changed lines in a very large file (translations, generated types) reads those lines and 10 around each, no longer the whole file.
- The Reviewer is told when a file is shortened, and can open it to read more. Every changed line is still handed over.

## 0.57.5 (2027-01-01)

- The plugin no longer knows the names of the former rule packs' tools, which Ergana removed on 30 December 2026. Nothing changes in your sessions.

## 0.57.4 (2027-01-01)

- Removing a large folder no longer blocks the rules check: past 1,200 files, the deleted ones of a folder are judged together, every name still shown.
- A review takes the deletion of a very large file: the Reviewer reads its name and length instead of refusing it.

## 0.57.3 (2027-01-01)

- Ergana now sees a commit, a push or a pull request wherever it stands in a command: after a variable (`FOO=1 git push`), in a group, in an `if` or in `bash -c "..."`.
- A pull request opened with a quoted branch name (`gh pr create --head 'fix/x'`) is counted on that branch.

## 0.57.2 (2027-01-01)

- When Ergana's Reviewer searches the code, it now also finds lines with accents in files that are not UTF-8.
- It tells better which uncommitted files your session wrote: also names written with backslashes or a range (`shard_{1..3}.py`), no longer those a command only runs or reads.
- A review no longer fails because the folder holds thousands of files git does not know.

## 0.57.1 (2026-12-31)

- A session is no longer asked to check old files of the folder it was started in when it left that folder as it was, even after running a command in the background there.

## 0.57.0 (2026-12-31)

- The rules check reads all of a large change: past 40,000 characters, its answer is refused while a line is unread, and the refusal names the lines left.
- That comparison is made on your machine; when it cannot be made, one line says so.
- The check opens only the code it is given to judge, and a carriage return inside a changed line can no longer pass for a line of its own.

## 0.56.4 (2026-12-31)

- Ergana's Reviewer can search for a text that holds double quotes: `git grep "a \"quoted\" word"` is no longer refused.

## 0.56.3 (2026-12-31)

- Ergana's Reviewer can search the code again in sessions where Claude Code has no Grep tool: it uses `git grep`, on the version under review.
- A long answer of a search or a file list is cut and says so, and a refused command says which search works.

## 0.56.2 (2026-12-31)

- A commit on a line that switches branch first (`git switch -c new && git commit`) is now kept on the branch it was made on: the plugin asks git once the command has ended.

## 0.56.1 (2026-12-30)

- The Dashboard's cards about your computer (Claude tokens, CPU) no longer keep saying that Claude is not signed in after an update removed the folder their helper ran from.
- That helper now ends by itself within a minute, and the end of your next turn in Claude Code starts the current one.

## 0.56.0 (2026-12-30)

- Ergana no longer has rule packs: a push runs no pack check, shows no pack line, and no install is offered at session start.

## 0.55.0 (2026-12-30)

- When a review starts, the plugin can tell Ergana which files the Reviewer could not read: too large, or not committed. A new file counts only when the session wrote it.
- Ergana gets a digest of each file, no path and no code. Nothing is sent, and nothing changes, until your Ergana takes it.
- A review no longer fails when its instructions and the code are too long together for one answer: the code then comes in a file the Reviewer opens.

## 0.54.0 (2026-12-30)

- Ergana can add a Reviewer without a new version of the plugin. When Ergana does not know a Reviewer's name, it refuses it: nothing is handed over or counted as read.
- Ergana now says which files a Reviewer reads, so one about screens is not handed the rest of the code. The general and security Reviewers read what they read before.

## 0.53.2 (2026-12-30)

- Ergana no longer misses some of a session's own changes when it decides whether to ask for the rules check, such as a file written in another folder through a variable (`echo x > $folder/file`).
- It now also sees further edits in a submodule, edits to files that git was told to skip, and files written in a worktree that the same command creates.
- When a command does not plainly say where it writes, Ergana no longer takes the session's folders for unchanged. A command that only reads, or writes to a temporary folder, still asks for nothing.

## 0.53.1 (2026-12-30)

- Ergana's Reviewer now starts even when the call names a model, as a hook of your own may ask of every agent. The name is left out, the Reviewer runs on its own model, and the session is told so.
- The Reviewer's start is now checked however its name is written. Before, `Ergana:Reviewer` could start it on another model or with other options.

## 0.53.0 (2026-12-30)

- Ergana has a Reviewer of its own, started when its review instructions ask for it. Ergana can then prove that every file of the change was handed to it.
- The Reviewer changes nothing: it only reads the change's folder and git's history.
- After a fix, it is handed only the files that changed. Reviews run as before until Ergana serves the new instructions.

## 0.52.2 (2026-12-29)

- A pull in a shared folder that holds an edit from before the session no longer makes Ergana ask the session to record a change it did not make. The session's own edits and commits still count.

## 0.52.1 (2026-12-29)

- A rules check run before a merge now reads the worktree where the session worked, even when the main folder holds old files that were never committed. Before, it read those files instead.

## 0.52.0 (2026-12-28)

- The tokens a change used now reach Ergana even while an older session is still open on the same computer. Before, it could block every count. Nothing counted since 0.50.0 is lost.
- When nothing is sent because Ergana did not say that it takes the counts, `session-proof.log` now says so.

## 0.51.0 (2026-12-28)

- SQL checks now show a finding inside a SQL function on its own line, and tell the statements your push changes from the older ones around them.
- A push now says when a check left a hidden file unread, or SQL in an `sql` template that PostgreSQL refuses. Before, both passed without a word.
- A file full of comment openings no longer slows the push: it is left unread, and the push says so.

## 0.50.0 (2026-12-28)

- Ergana can now show the tokens a change used. The plugin counts them on your computer as you work, in the background, and never makes you wait.
- Only numbers, times, and session and agent ids are sent, never your words, code or file names, and only to a company workspace that has turned this on.
- The README says what is sent, what is not counted and which sessions can be missed.

## 0.49.0 (2026-12-27)

- The tokens Ergana shows for a rules check and for a pattern's trial now count the helper agent's last replies, which were left out.

## 0.48.0 (2026-12-27)

- `/ergana:login` now works from any folder. With several workspaces, it says to run it again in the repository. When git cannot read the folder, it says why.
- With an Ergana connector from claude.ai, Claude Code now uses the plugin's own tools only, so nothing is recorded outside the session. A call that leaves the session out is no longer refused.
- One command installs the plugin, and the README says how to do it from VS Code and the Claude app.

## 0.47.0 (2026-12-27)

- SQL checks can now follow the order of a migration's statements, what runs in one transaction, and SQL run by EXECUTE. Two false alarms are gone, on materialized views and partitions' foreign keys.
- A file ending in .SQL, or in capitals in any other language, is now checked too. A file with a SQL function the parser cannot read is now reported as not fully read.
- Long sessions answer sooner: naming the session no longer reads its whole history at each message.

## 0.46.0 (2026-12-27)

- Getting ready for patterns, single rules that replace several decisions: a session can now try one on invented code, to see that it asks the same as those decisions. Nothing starts a trial yet.
- A trial runs in helper agents that only read what Ergana gives them and answer: they open no file, run no command and never see your code.
- Those helper agents' calls to Ergana ask no permission, like the rules check's. Your own deny rules still hold.

## 0.45.0 (2026-12-26)

- A demo video is now always made at full quality: it is no longer squeezed to fit 4 MB, and only a video over 100 MB is refused.
- A tour of a very complex feature can now last up to 10 minutes, instead of 2. A long one is made in the background, and takes a few minutes.
- A long video comes with several sheets of still pictures, so that each still stays readable.

## 0.44.2 (2026-12-26)

- The end of a demo video no longer jumps to a dark screen: the last scene darkens slowly, then the first picture comes back and stays. This does not count in the video's length.
- Demo videos now go into the details, with the edge cases a person would ask about.
- The before and after drawing, the same in every video, is gone. A before and after is now shown with the feature's own screens, when there is one worth seeing.

## 0.44.1 (2026-12-26)

- Someone's `git pull` in the folder a session works in no longer counts as that session's change, unless a tracked file there was already edited.
- When Ideation jobs wait for you, the session start tells the agent how many, and how to take one.

## 0.44.0 (2026-12-26)

- A demo video now opens on a picture drawn for its feature, beside a white title on a dark ground, in your design system's colours and typeface. Before, every video opened on the same grey cards.
- A video no longer stops short: its first picture comes back, then fades away.
- A closing message, and now your logo, are for videos shown outside your company. Product news for colleagues ends on the change itself.

## 0.43.1 (2026-12-25)

- Demo videos no longer zoom slowly all along: the camera goes to what is shown, then holds still. A screen's picture now fills its whole frame.
- Nothing floats up and down any more: cards, panels and the background hold still once they have arrived.
- A highlight closes on its target once, smoothly, and stays there. The accent colour is now a deep purple instead of blue.

## 0.43.0 (2026-12-25)

- A push on the same line as its commit now gets its rule pack checks. A line that cannot be judged beforehand goes through and says so.
- What helper agents commit and push from other worktrees now gets its rules check before the session finishes.
- A session name you choose is kept, a slow Ergana no longer stops a commit's checks, demo videos start without a slow name lookup, and a rules check says when it ran without similar existing code.

## 0.42.0 (2026-12-25)

- A rule pack check can now set a minimum version of a library, and skips a project on an older one. When the version cannot be told, the check runs as before.
- Fewer false alarms from the React checks: methods called on a ref just filled on first render, refs read in a lodash debounce callback, and DOM elements held in state and changed in an Effect.

## 0.41.1 (2026-12-25)

- Fewer false alarms from the React check on array indexes used as keys: a list the file itself proves constant no longer raises an alert, nor do lines cut from a constant text.

## 0.41.0 (2026-12-24)

- With product news on, a session start offers to download the demo video tool, with its size and sources: Download now, or Later for that repository.
- When there is no demo video, the reason now comes from the tool's own check, and a no to announcing a change is no longer read as a no to the download.

## 0.40.3 (2026-12-24)

- Fewer false alarms from the TypeScript checks: a method that is only tested, compared, called with its own object or put back in place no longer raises a "detached from its object" alert.
- A static method whose code never uses `this` no longer raises that alert either.

## 0.40.2 (2026-12-24)

- Fewer false alarms from the SQL checks: an index on a partitioned table is no longer asked to be built `CONCURRENTLY`, which PostgreSQL refuses there.
- A unique constraint or a column default on a table the migration just created no longer raises a lock alert.
- When a migration drops, renames or moves a table of the same name, the alert now stays.

## 0.40.1 (2026-12-24)

- A rule pack alert can now be shown as fixed: a check names the changed files it read in full, by a hash of their path, and leaves out any file in doubt.
- Fewer false alarms from the SQL checks: no lock alert on a table the migration itself proves empty.
- The rules check reads the right checkout when your agent worked in several, with no folder to change first.

## 0.40.0 (2026-12-23)

- A repository can list its quick checks in `.ergana` on its default branch: they run when your agent commits, and a failing one refuses the commit until it passes or you allow that one commit.
- With no list, Ergana offers once to have your agent write one. Ergana receives each check's name, result and duration: never a command, an output or a file name.
- Rule pack checks report every result, count findings per rule and name the rules that could not run.

## 0.39.0 (2026-12-23)

- Ask for a demo video, or use /ergana:demo-video: made on your computer from your app's real screens, or animated drawings. A missing program is downloaded only after your yes.

## 0.38.1 (2026-12-23)

- Fewer false alarms from rule pack checks, on two TypeScript rules and on tables a SQL file just created. One file ESLint cannot read no longer stops the others.
- Ergana knows when a session has really ended: your computer keeps a private record of Claude's process and sends only a hash. When it is not sure, it says nothing.
- Ergana holds a session only for the checkouts it changed itself, shell commands included. Before you approve a command, no program set in a repository's git config runs.

## 0.38.0 (2026-12-22)

- Rule pack checks now also read Vue files, SQL (in .sql files and inside your code's strings) and Python. A SQL file the checker cannot read is skipped, and the push says so.
- Once Ergana asks for it, a push is refused only for findings on the lines it adds or changes. Findings on older lines are reported apart.
- Lint checks run only your rule packs' rules, and a rule your project never turns on is reported as not run instead of passing.

## 0.37.1 (2026-12-22)

- Several reports your agent sends in one call keep the subagent that sent them, as when sent one by one.

## 0.37.0 (2026-12-18)

- Ergana asks for the rules check once, when a change lands (its pull request is ready, or the work is finished without one): a stop while you work no longer costs your agent a turn.
- The check no longer loads your CLAUDE.md. It is shown the closest existing code, found on your computer, which never leaves it.
- Each check reports its tokens, four numbers and nothing else. An older Ergana keeps working.

## 0.36.0 (2026-12-17)

- A message that wakes your agent now comes with its text: the agent no longer reads its whole conversation a second time to fetch it.
- A message counts as read only once your agent has it: if the connection drops or Claude closes first, it is given again.

## 0.35.0 (2026-12-17)

- The Dashboard's widgets can show figures read on your own computer: with a widget's script installed, a small helper answers Ergana's page, for you alone, and no figure leaves the computer.
- If that helper cannot run, your next session says why and what to do.

## 0.34.0 (2026-12-16)

- Agent hours now keep the time an agent reads, searches or tests for more than 30 minutes without an edit.

## 0.33.0 (2026-12-16)

- Accessibility push checks no longer flag a link, heading or label whose content comes from spread props or a render prop.

## 0.32.0 (2026-12-15)

- The plugin now updates itself when a session starts. The new version loads at the next session, or with /reload-plugins.
