---
name: demo-video
description: Make a short demo video of what changed, with subtitles and, when available, a voice. Use when the person asks for a demo video, a product news video or a video showing a feature, or when Ergana's landing instructions name /ergana:demo-video.
argument-hint: "[what the video shows]"
allowed-tools:
  - Bash(python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/demo-video/demo-video.py" check)
  - Bash(python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/demo-video/demo-video.py" install)
  - Bash(python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/demo-video/demo-video.py" hosts)
---

Make one subtitled video from a JSON script you write: 30 to 45 s for a release (60 at most), 2 minutes at most for a big feature's tour. Straight to the point, at a sustained pace, with no pause, real motion in every scene, and the app's screens first.

What it shows: $ARGUMENTS

Keep all files you make outside the repository, in one folder made with `mktemp -d` (private to the person): `<folder>` below. With the person, use plain words in their language ("animated drawings", "made-up sample data"), not the field names below.

## 1. The words

Write in the workspace's language (else the person's). `lang` is `en` or `fr`: for another language, ask which of the two.

In this order: what was released, why, how it was before and how it is now, what one gains. **85 to 110 words in all** for 30 to 40 s. One short sentence per phrase (84 characters at most fills one subtitle), two or more per scene: things move on the phrases.

The words are about the change only. Never the code, the plan, this session, a person or a customer. Claim only what works today: try it, or read its code closely when it cannot run here. If it looks broken, tell the person what and where first, and make the video only if they still want it. No logo or company branding.

## 2. The pictures

In this order of preference:

1. **The app's real screens**, when it can run here on sample data: a dev server, a component catalogue (its local address) or a static build (its folder).
2. **Pictures you took**, for a phone or desktop app (simulator or window screenshots).
3. **Animated drawings**, otherwise.

### Before the first real screen: where does the data come from?

Clicks and typing really happen, and a page's own confirm or alert is answered OK. List the hosts the app's settings name, from inside the repository (nothing to install; `demo` is written out in section 4):

```bash
demo hosts
```

It reads the `.env*` files and the shell's variables and prints names and hosts, never a value. Ignore a variable the app never reads. "a file" is a database file: check that its path is local. "cannot tell" is a doubt until the person says which host it is. Then read what it does not: compose files, config files, defaults in the code; print **names and hosts only, never a whole line**. Film only when **all** of this holds:

- every database and service is local (`localhost`, `127.0.0.1`, a container of this project, a local file);
- the data in it is sample or seeded (a seed script or fixtures, not a restored copy of real data);
- nothing forwards a local port elsewhere (an SSH tunnel, a database proxy, a cluster port-forward).

A shared, staging or production one, a tunnel, or any doubt: **do not run or film the app; use drawings**, and tell the person why in one line. Do not edit their settings to get around it. The same rule applies to pictures you take. Typed text and sign-ins use made-up accounts only.

## 3. The script

```json
{
  "title": "Close several tasks at once",
  "subtitle": "New in the task list",
  "kind": "release",
  "lang": "en",
  "scenes": [
    {
      "say": ["You can now close several tasks at once.", "It works right from the task list, with nothing to set up."],
      "screen": {
        "url": "http://localhost:5173/", "title": "Tasks",
        "moves": [
          {"do": "highlight", "target": "#list", "phrase": 0},
          {"do": "zoom", "target": "#close-selected", "phrase": 1, "scale": 1.5}
        ]
      }
    },
    {
      "say": ["Before, every finished task had to be opened and closed, one after the other.", "Now you tick them and close them together."],
      "draw": {
        "piece": "before-after",
        "beforeLabel": "Before", "before": "One task at a time",
        "afterLabel": "Now", "after": "All in one go"
      }
    },
    {
      "say": ["Tick the tasks that are already done.", "Press close, and they all leave the list.", "The count of open tasks updates straight away."],
      "screen": {
        "url": "http://localhost:5173/", "title": "Tasks",
        "moves": [
          {"do": "click", "target": "#task-1", "phrase": 0},
          {"do": "click", "target": "#task-2", "phrase": 0},
          {"do": "click", "target": "#close-selected", "phrase": 1},
          {"do": "zoom", "target": "#count", "phrase": 2, "scale": 2.5},
          {"do": "wide", "phrase": 2, "delay": 45}
        ]
      }
    },
    {
      "say": ["That means less clicking, and a list that shows only what is left to do.", "Try it on your next review."],
      "draw": {"piece": "closing", "title": "Only what is left to do"}
    }
  ]
}
```

`title` is the first frame, not spoken; `subtitle` is optional; `kind` is `release` or `tour`. A scene has `say` and one of `draw` or `screen`.

### Screens

A `screen` has exactly one of:

- `url`: an address on this computer (`localhost`, `*.localhost`, `127.0.0.1`, `[::1]`);
- `folder`: a built site inside the repository you run the tool from, with an optional `path` such as `/index.html`;
- `pictures`: PNG or JPEG files, paths relative to the script (taken at twice the screen's size, and all of one scene the same size).

Optional: `title` (the window bar), `moves`; for `url` and `folder` also `width` (1120), `height` (500), `dark`. The browser starts empty; other hosts' data does not load. A confirm or alert is not in the picture (the tool prints its text), and a page that asks for a text with `prompt()` is refused.

A move has `do`, `phrase` (counted from 0: when it starts) and optionally `delay` (frames, 30 a second). List moves in the order they happen. `target` is a CSS selector, `text=...` or `[x, y, width, height]` in page pixels; on pictures, only a box in the picture's pixels.

| `do` | Also takes | What happens | On pictures |
| --- | --- | --- | --- |
| `zoom` | `target`, `scale?` (`"fit"`, the default, or 1 to 4 times the whole view) | the camera closes in (a high number cuts wide things) | yes |
| `wide` | | back to the whole screen | yes |
| `highlight` | `target` | a ring around it | yes |
| `click` | `target` | the cursor goes there and presses | yes (changes nothing: follow with `next`) |
| `next` | | shows the next picture | only |
| `type` | `target`, `text` | types letter by letter | no |
| `press` | `key` (`Enter`, `Escape`) | presses a key | no |
| `scroll` | `target` (selector or `text=`) | glides to it | no |
| `goto` | `url` (or a path such as `/settings`) | opens another page | no |
| `play` | `seconds` (0.5 to 3, optional) | films the page moving; right after `click` or `goto`, films what that starts | no |

Take targets from the app's markup. Every screen scene needs moves, and reloads its address, but what the app stored stays: a later scene, or a second run, starts from what the earlier one left. Start each run from fresh sample data. A zoom above `fit` cuts what is far from its target: check the sheet.

### Drawings

`draw` is `piece` plus that piece's fields (`?` optional). Keep every text to a few words. Parts arrive one per phrase when there are at least as many phrases as parts, so give a drawing as many phrases as it has parts. In `window` the press, and in `before-after` the second half, come with the second phrase. `closing` has one picture: one phrase is enough.

| `piece` | Fields |
| --- | --- |
| `before-after` | `before`, `after`, `beforeLabel?`, `afterLabel?` |
| `steps` | `steps`: up to 5 of `{title, note?}` |
| `flow` | `boxes`: 2 to 5 of `{title, note?}` |
| `window` | `title`, `side`: up to 5 texts, `heading?`, `rows`: up to 4 of `{text, tag?}`, `button`, `change`: `{row, text?, tag?}` (what the press changes; `row` from 0) |
| `chat` | `title?`, `messages`: up to 4 of `{from, text, me?}` |
| `terminal` | `title?`, `commands`: `{command, output?: [lines]}`, 11 lines in all |
| `numbers` | `figures`: up to 3 of `{value (a number), label, prefix?, suffix?}` |
| `closing` | `title`, `link?` (only a real one) |

Without screens, pick a piece that shows the thing itself (`window` for a screen, `chat` for messages, `terminal` for a command), never the same one twice in a row. Their names and figures are made up; a figure presented as a gain must be true.

## 4. The tool

Below, `demo` stands for `python3 -I "${CLAUDE_PLUGIN_ROOT}/scripts/demo-video/demo-video.py"`; write it out in each command.

1. `demo check`. Exit 0: go on (a browser "without its sandbox" is only for your information). Exit 5: something is missing.
2. `demo install` downloads nothing: it lists what would be downloaded, how big and from where. Ask the person for the download, giving those three, **in its own question**, apart from any question about announcing the change: a no to an announcement is not a no to the download. Only after their yes: `demo install --yes`. A no to the download, or nobody to ask: no video (see "No video").
3. A system library is missing: show the person the command the tool prints, do not run it yourself, and go without a video meanwhile (see "No video").

## 5. A silent trial, and a close look

From inside the repository, with the app running (allow the command 10 minutes). Before you start the app, check that its port is free, or you would film an older copy; keep what it writes, such as a sample database file, outside the repository when a setting allows it, else remove it at the end; run it in the background, stop it at the end, and check that the port is free again:

```bash
demo make <folder>/script.json <folder>/demo.mp4
```

It writes `demo.mp4`, `demo.mp4.txt` (the words), `demo.mp4.png` (first frame) and `demo.mp4.sheet.png` (one frame per phrase). **Read the sheet image** before anything is spoken or sent:

- no real name, email or street address, no key, token or password, nothing of a customer. One found: the data is not sample data, so use drawings and delete the video;
- no unreadable text, nothing that matters cut off, no error page, spinner or empty screen;
- each still shows what its sentence says, and stills of one scene differ (except `closing`);
- the length printed is 30 to 45 s: else add or cut words.

Fix the script and make it again.

| Exit | Meaning | Do |
| --- | --- | --- |
| 0 | made | look at the sheet |
| 2 | script refused, or a screen or text failed; one line says where | fix it, run again |
| 3 | a voice was asked, the video is silent | use it, and say why in one line |
| 4 | the voice's link is refused | get a new command once and write it to the file again (section 6); a second time, stay silent |
| 5 | a program is missing | step 4 |
| 1 | anything else | read the line, try once more, else a picture or words with the reason |

## 6. The voice and the post

Without Ergana's tools, or a change you hold to attach it to, the silent video is the result: give the person its full path.

Otherwise:

1. Call Ergana's `record_demo` with `narration: true`, following its description and any landing instructions for the headline, how to use it, the tags and `transcript` (the words). It answers a `narration_command`. No narration available: keep the silent video and go to 3.
2. The command holds a secret link: write it, exactly as given, to `<folder>/voice` with your file-writing tool, never in a shell command. Then run the same script again:

   ```bash
   demo make <folder>/script.json <folder>/demo.mp4 --voice <folder>/voice
   ```

   Only the words are sent. The file is read once and deleted: before each other run, write it again, with the same command while its link is valid. A run after a fix speaks only what changed. Exit 4: call `record_demo` with `narration: true` once more and write the new command. Read the sheet again.
3. The person watches it and agrees before it is uploaded, unless the landing instructions say to post without asking. Then call `record_demo` with `gif: "new"` and run the upload command it answers on the MP4's full path.

### No video

A picture (on sample data), else words. To record it, give `record_demo` the reason, in one line, in `no_video`, with its `no_video_cause`, only after `demo check` has run for this change and any download was asked for in its own question:

| `no_video_cause` | When | Also give |
| --- | --- | --- |
| `tool_missing` | `demo check`, run now, says something is missing | `missing`: a list among `packages`, `ffmpeg`, `browser` (never the check's output or a path). `install_answer`: `declined` (a no to the download itself, never to the announcement), `no_answer` (asked, or nobody to ask) or `nothing_to_download` (`install` listed nothing to download, such as a system library) |
| `unsupported_system` | the tool says it runs on macOS and Linux only | |
| `failed` | installing after their yes, writing the script, making or uploading was tried for this change and failed; a missing program is never this | `failed_step`: `install`, `script`, `make` or `upload` |
| `no_tool` | never from this skill: it is for an agent that has none | |

When `record_demo` lists no `no_video_cause` field, reconnect Ergana's tools.
