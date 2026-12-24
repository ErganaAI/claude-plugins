// The lines of a text written in the file: they never move.
const patch = `+ one
- two`;
const [error, ...frames] = "Error\n  at a\n  at b".split("\n").map((line) => line.trim());

export function Lines() {
  const lines = patch.split(/\n/);
  return (
    <pre title={error}>
      {patch.split("\n").map((line, i) => <p key={i}>{line}</p>)}
      {lines.map((line, i) => <p key={i}>{line}</p>)}
      {frames.map((frame, i) => <p key={i}>{frame}</p>)}
    </pre>
  );
}
