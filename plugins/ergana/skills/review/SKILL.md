---
name: review
description: Run Ergana's independent review of this branch's change before it lands - a fresh reviewer and a security pass, defects fixed and checked again, and the pull request kept a draft while one of the team's rules is still broken.
disable-model-invocation: true
---

Call Ergana's `review_guide` tool with this session's id (from the Ergana line at session start) and follow the instructions it returns, step by step.

If Ergana's tools are not available, tell the person, in their language: run `/ergana:login` in the repository (it signs in on this machine and links the repository to its workspace); only if a tool still says the server is not connected after it, in `/mcp` choose `plugin:ergana:ergana`, then `Reconnect`. These labels stay as Claude Code shows them, in code style, untranslated.
