# Changelog

What changed in Ergana's Claude Code plugin, for the people who use it. The plugin updates itself from 0.32.0.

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
