import * as UI from "./ui";

export function Odd(props: Record<string, unknown>) {
  const go = () => {};
  return (
    <>
      <UI.Panel onClick={go} />
      <svg:a xlink:href="#a" />
      <div {...props} onClick={go} onKeyDown={go} tabIndex={-1} />
      <div onClick={undefined} />
      <div onClick={go}>{[1, 2].map((n) => { return <UI.Item key={n} />; })}</div>
      <label htmlFor="x" />
      <h2 {...props} />
      <img {...props} />
    </>
  );
}
