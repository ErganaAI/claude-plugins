---
name: tracking
description: Set where this repository's tickets go, which GitHub board shows them, its columns and the issue types its tickets and tasks get. For an owner, admin or architect.
disable-model-invocation: true
---

Call Ergana's `repo_tracking_guide` tool with this session's id (from the Ergana line at session start) and follow the instructions it returns, step by step.

If Ergana's tools are not available, tell the person, in their language: run `/ergana:login` in the repository (it signs in on this machine and links the repository to its workspace); only if a tool still says the server is not connected after it, in `/mcp` choose `plugin:ergana:ergana`, then `Reconnect`. These labels stay as Claude Code shows them, in code style, untranslated.
