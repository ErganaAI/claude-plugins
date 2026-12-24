// A constant matrix of literals is never reordered: each position always names the same cell.
const cells = ["101", "010", "101"];

export function Pattern() {
  return (
    <svg viewBox="0 0 3 3">
      {cells.map((row, y) =>
        [...row].map((cell, x) => (cell === "1" ? <rect key={`${x}-${y}`} x={x} y={y} width="1" height="1" /> : null)),
      )}
    </svg>
  );
}
