import debounce from "lodash/debounce";
import { useMemo, useRef } from "react";

// flush() runs the waiting call at once, here while rendering.
export function Flushed({ size }: { size: number }) {
  const last = useRef(0);
  const save = useMemo(() => debounce((next: number) => next + last.current, 50), []);
  save(size);
  return <p>{save.flush()}</p>;
}
