// Lists that look constant and may change: from props or state, or changed, sorted, filtered, handed over.
import { useState } from "react";
import { shuffle } from "./shuffle";

const pushed = [{ label: "a" }];
pushed.push({ label: "b" });
const sorted = [{ label: "a" }, { label: "b" }];
const replaced = [{ label: "a" }, { label: "b" }];
const handed = [{ label: "a" }, { label: "b" }];
shuffle(handed);
const aliased = [{ label: "a" }, { label: "b" }];
const alias = aliased;
alias.reverse();
export const exported = [{ label: "a" }, { label: "b" }];
const filtered = [{ label: "a" }, { label: "b" }];
let reassigned = [{ label: "a" }];

export function Lists({ first, second, search }: { first: string; second: string; search: string }) {
  const [state] = useState([{ label: "a" }]);
  const [head] = [["a", "b"]];
  const props = [{ label: first }, { label: second }];
  const maybe = [search && { label: "a" }, { label: "b" }];
  replaced[0] = replaced[1];
  reassigned = [{ label: search }];
  return (
    <>
      {pushed.map((item, i) => <p key={i}>{item.label}</p>)}
      {sorted.sort().map((item, i) => <p key={i}>{item.label}</p>)}
      {sorted.map((item, i) => <p key={i}>{item.label}</p>)}
      {replaced.map((item, i) => <p key={i}>{item.label}</p>)}
      {handed.map((item, i) => <p key={i}>{item.label}</p>)}
      {aliased.map((item, i) => <p key={i}>{item.label}</p>)}
      {exported.map((item, i) => <p key={i}>{item.label}</p>)}
      {filtered.filter((item) => item.label.includes(search)).map((item, i) => <p key={i}>{item.label}</p>)}
      {reassigned.map((item, i) => <p key={i}>{item.label}</p>)}
      {state.map((item, i) => <p key={i}>{item.label}</p>)}
      {head.map((item, i) => <p key={i}>{item}</p>)}
      {props.map((item, i) => <p key={i}>{item.label}</p>)}
      {maybe.map((item, i) => <p key={i}>{item && item.label}</p>)}
    </>
  );
}
