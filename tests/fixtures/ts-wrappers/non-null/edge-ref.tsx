// A React ref's .current is null until the element mounts, declared by React's types, not a field of a variant type the project could model: outside the item.
import { useRef } from "react";

export function Preview() {
  const previewRef = useRef<HTMLDivElement>(null);
  const show = () => previewRef.current!.replaceChildren();
  return <div ref={previewRef} onClick={show} />;
}
