// Lists of plain literals stay silent when exported, handed over or only read.
import { Legend } from "./legend";

export const sizes = ["sm", "lg"];
const tones = ["warm", "cold"];
const known = new Set(tones);
const grid = [["a", "b"], ["c", "d"]];

export function Literals() {
  return (
    <>
      <Legend items={tones} columns={grid[0].length} count={known.size} />
      {sizes.map((size, i) => <p key={i}>{size}</p>)}
      {tones.map((tone, i) => <p key={i}>{tone}</p>)}
      {grid.map((row, i) => <ul key={i}>{row.map((cell, j) => <li key={j}>{cell}</li>)}</ul>)}
      {[...grid].map((row, i) => <ol key={i}>{row.map((cell, j) => <li key={j}>{cell}</li>)}</ol>)}
    </>
  );
}
