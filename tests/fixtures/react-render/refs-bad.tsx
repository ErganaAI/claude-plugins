import debounce from "lodash/debounce";
import throttle from "lodash/throttle";
import { useMemo, useRef } from "react";
import { compute, createStore } from "./store";

type Props = { size: number; items: number[] };

export function ReadAfterTheFill(props: Props) {
  const store = useRef<ReturnType<typeof createStore> | null>(null);
  if (!store.current) {
    store.current = createStore();
    store.current.init(props);
  }
  return <p title={store.current.title} />;
}

export function ReadIntoTheRender() {
  const store = useRef<ReturnType<typeof createStore> | null>(null);
  let title = "";
  if (!store.current) {
    store.current = createStore();
    title = store.current.title;
  }
  return <p title={title} />;
}

export function OtherRefInTheFill() {
  const store = useRef<ReturnType<typeof createStore> | null>(null);
  const box = useRef<HTMLDivElement>(null);
  if (!store.current) {
    store.current = createStore();
    store.current.init(box.current);
  }
  return <div ref={box} />;
}

export function UsedBeforeTheFill() {
  const store = useRef<ReturnType<typeof createStore> | null>(null);
  if (!store.current) {
    store.current?.init();
    store.current = createStore();
  }
  return <p />;
}

export function UsedWhenFull({ size }: Props) {
  const store = useRef<ReturnType<typeof createStore> | null>(null);
  if (store.current !== null) {
    store.current.init(size);
  }
  return <p />;
}

export function CalledWhileRendering({ items }: Props) {
  const last = useRef(0);
  const total = useMemo(() => compute(() => last.current), []);
  const rows = items.map((item) => item + last.current);
  return <p title={rows.join()}>{total}</p>;
}

export function MayCallAtOnce() {
  const last = useRef(0);
  const leading = useMemo(() => debounce(() => last.current, 50, { leading: true }), []);
  const first = useMemo(() => throttle(() => last.current, 50), []);
  return <p title={leading()}>{first()}</p>;
}

export function NotTheCallback() {
  const last = useRef(() => 0);
  const save = debounce(last.current, 50);
  return <button onClick={save} />;
}

export function KeptInARefReadAtOnce() {
  const last = useRef(0);
  const save = useRef(debounce(() => last.current, 50)).current;
  return <button onClick={save} />;
}

export function SpreadOptions({ args }: { args: [number, { leading: true }] }) {
  const last = useRef(0);
  const save = useMemo(() => debounce(() => last.current, ...args), [args]);
  return <p>{save()}</p>;
}
