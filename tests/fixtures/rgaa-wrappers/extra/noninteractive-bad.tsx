export function List({ go }: { go: () => void }) {
  return (
    <ul>
      <li onClick={go}>Open</li>
    </ul>
  );
}
