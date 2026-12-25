import { useMemo, useRef } from "react";

const debounce = <T,>(fn: () => T, _wait: number) => fn();

export function OwnDebounce() {
  const last = useRef(0);
  const value = useMemo(() => debounce(() => last.current, 50), []);
  return <p>{value}</p>;
}
