import debounce from "lodash/debounce";
import { debounce as later } from "lodash-es";
import { useMemo, useRef } from "react";
import { createStore } from "./store";

type Props = { size: number };

// The empty check fills the ref, then sets up the value it has just made: once, on the first render.
export function FilledAndSetUp(props: Props) {
  const store = useRef<ReturnType<typeof createStore> | null>(null);
  if (!store.current) {
    store.current = createStore();
    store.current.getState().init(props);
    store.current.start();
  }
  return <p />;
}

export function FilledWhenNull(props: Props) {
  const store = useRef<ReturnType<typeof createStore> | null>(null);
  if (store.current === null) {
    store.current = createStore();
    store.current.getState().init(props);
  }
  return <p />;
}

// lodash's debounce with no options calls its function from a timer, never while rendering.
export function Debounced({ size }: Props) {
  const last = useRef(0);
  const save = useMemo(
    () =>
      debounce((next: number) => {
        if (last.current !== next) last.current = next;
      }, 50),
    [],
  );
  const log = useMemo(() => later(next => { last.current = next; }, 50), []);
  return <button onClick={() => save(size)} onBlur={() => log(size)} />;
}
