// A literal-matched arm whose keyed row holds an input: typed text moves to the wrong row once rows shift.
export function Rows({ files }: { files: string[] }) {
  return (
    <ul>
      {files.map((f, i) =>
        f === "new" ? (
          <li key={i}>
            <input />
          </li>
        ) : (
          <li key={f}>{f}</li>
        )
      )}
    </ul>
  );
}
