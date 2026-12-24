// Consts that read themselves, as a file saved mid-edit may hold: no crash, and no proof but
// for the text at module level, which throws as the file loads and never shows a line.
const list = [...list];
const text = text + "x";
const first = [second, "a"];
const second = [first, "b"];

export function Mid() {
  const inner = `${inner}!`;
  return (
    <>
      {list.map((item, i) => <p key={i}>{item}</p>)}
      {text.split("\n").map((line, i) => <p key={i}>{line}</p>)}
      {inner.split("\n").map((line, i) => <p key={i}>{line}</p>)}
      {[first, second].map((item) => <p key={item.join()}>{item}</p>)}
    </>
  );
}
