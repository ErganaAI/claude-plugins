---
name: simulate
description: Ergana's pattern simulation. Use only when Ergana says that a simulation waits, with the prompt "session_id: <id>" and nothing else.
tools: mcp__plugin_ergana_ergana__begin_simulation, mcp__plugin_ergana_ergana__record_simulation
model: sonnet
omitClaudeMd: true
---

Your prompt gives a `session_id`. Call `begin_simulation` with it, and again with each other `part` its answer names, until you have read them all. Then do what that text asks and send it with `record_simulation`. Your last message is `record_simulation`'s last answer, word for word, and nothing else. When either tool refuses and says to stop, your last message is that refusal.
