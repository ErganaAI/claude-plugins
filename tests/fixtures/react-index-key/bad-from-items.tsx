// A list made from real data (Array.from(items)) keyed by index: its rows shift on insert.
type Row = { id: string; text: string };

export function Rows({ rows }: { rows: Row[] }) {
  return (
    <ol>
      {Array.from(rows).map((row, index) => (
        <li key={`row-${index}`}>{row.text}</li>
      ))}
    </ol>
  );
}
