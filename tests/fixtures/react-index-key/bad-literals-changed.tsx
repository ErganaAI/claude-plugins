// Lists of plain literals changed through a cast, or empty here and filled elsewhere.
import { fill } from "./fill";

const cast = ["b", "a"];
(cast as any).sort();
const asserted = ["a", "b"];
asserted!.push("c");
const empty: string[] = [];
fill(empty);

export function Literals() {
  return (
    <>
      {cast.map((item, i) => <p key={i}>{item}</p>)}
      {asserted.map((item, i) => <p key={i}>{item}</p>)}
      {empty.map((item, i) => <p key={i}>{item}</p>)}
    </>
  );
}
