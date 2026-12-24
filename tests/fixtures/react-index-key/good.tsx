type Row = { id: string; text: string };

export function Rows({ rows }: { rows: Row[] }) {
  return (
    <ol>
      {rows.map((row) => (
        <li key={row.id}>{row.text}</li>
      ))}
    </ol>
  );
}
