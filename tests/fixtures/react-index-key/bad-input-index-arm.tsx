// A literal-matched arm that renders an input is no constant placeholder: typed text is lost once rows shift.
export function Rows({ files }: { files: string[] }) {
  return (
    <ul>
      {files.map((f, i) => (f === "new" ? <input key={i} /> : <li key={f}>{f}</li>))}
    </ul>
  );
}
