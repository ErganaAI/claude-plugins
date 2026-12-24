// Constant literals reordered without a plain sort() or assignment.
const swapped = [{ label: "a" }, { label: "b" }];
const computed = [{ label: "a" }, { label: "b" }];
const method = "reverse";

export function Reordered() {
  [swapped[0], swapped[1]] = [swapped[1], swapped[0]];
  computed[method]();
  return (
    <>
      {swapped.map((item, i) => <p key={i}>{item.label}</p>)}
      {computed.map((item, i) => <p key={i}>{item.label}</p>)}
    </>
  );
}
