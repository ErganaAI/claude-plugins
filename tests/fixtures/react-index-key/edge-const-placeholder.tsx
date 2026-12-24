// A placeholder list made from a length and kept in a const: its items hold no data.
const skeletonItems = Array(3).fill(undefined);

export function ClientsSkeleton() {
  return (
    <ul>
      {skeletonItems.map((_, index) => (
        <li key={`skeleton-${index}`} className={index === skeletonItems.length - 1 ? "" : "border-b"} />
      ))}
    </ul>
  );
}
