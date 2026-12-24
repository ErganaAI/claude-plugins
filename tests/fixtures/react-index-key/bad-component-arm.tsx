// A literal-matched arm rendering a component keyed by index: the component's state moves to the wrong row.
import { Input } from "./Input";

export function Rows({ files }: { files: string[] }) {
  return (
    <ul>
      {files.map((f, i) => (f === "new" ? <Input key={i} /> : <li key={f}>{f}</li>))}
    </ul>
  );
}
