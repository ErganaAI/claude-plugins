// A list made from a length whose index reads real data (names[i]): the index is that data's key.
export function Names({ names }: { names: string[] }) {
  return (
    <ul>
      {Array.from({ length: names.length }).map((_, i) => (
        <li key={i}>{names[i]}</li>
      ))}
    </ul>
  );
}
