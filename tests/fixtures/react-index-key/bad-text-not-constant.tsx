// Lines of a text that may change, or made by code this file does not show.
import { useLines } from "./useLines";

const code = "a\nb";

export function Lines({ text, separator, hidden }: { text: string; separator: string; hidden: string[] }) {
  const lines = useLines(code);
  const quoted = `> ${text}`;
  return (
    <pre>
      {text.split("\n").map((line, i) => <p key={i}>{line}</p>)}
      {quoted.split("\n").map((line, i) => <p key={i}>{line}</p>)}
      {code.split(separator).map((line, i) => <p key={i}>{line}</p>)}
      {code.split("\n").filter((line) => !hidden.includes(line)).map((line, i) => <p key={i}>{line}</p>)}
      {lines.map((line, i) => <p key={i}>{line}</p>)}
    </pre>
  );
}
