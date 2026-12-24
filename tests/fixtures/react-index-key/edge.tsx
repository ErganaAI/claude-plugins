// A placeholder list made from a length holds no data: no id to take, nothing to reorder.
export function LoadingRows() {
  return (
    <ul>
      {Array.from({ length: 5 }).map((_, index) => (
        <li key={index} className="skeleton">
          Row {index + 1}
        </li>
      ))}
    </ul>
  );
}
