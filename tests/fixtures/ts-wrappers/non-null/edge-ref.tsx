// A React ref's .current is null until the element mounts, not a field of a variant type: outside the item.
interface RefObject<T> {
  current: T | null;
}
declare function useRef<T>(initial: null): RefObject<T>;

export function Preview() {
  const previewRef = useRef<HTMLDivElement>(null);
  const show = () => previewRef.current!.replaceChildren();
  return <div ref={previewRef} onClick={show} />;
}
