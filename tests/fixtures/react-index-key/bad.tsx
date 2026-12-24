type Row = { id: string; text: string };

export function Rows({ rows }: { rows: Row[] }) {
  return (
    <ol>
      {rows.map((row, index) => (
        <li key={index}>{row.text}</li>
      ))}
    </ol>
  );
}
