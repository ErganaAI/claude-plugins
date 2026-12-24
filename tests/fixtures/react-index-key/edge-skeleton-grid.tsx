// A skeleton grid made from lengths: its cells hold no data, the index only sizes them.
export function TableSkeleton({ rows, columns, widths }: { rows: number; columns: number; widths: number[] }) {
  return (
    <table>
      <tbody>
        {[...Array(rows)].map((_, rowIndex) => (
          <tr key={`row-${rowIndex}`}>
            {[...Array(columns)].map((_, colIndex) => (
              <td key={`cell-${rowIndex}-${colIndex}`} style={{ width: widths[colIndex] ?? 200 }} />
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}
