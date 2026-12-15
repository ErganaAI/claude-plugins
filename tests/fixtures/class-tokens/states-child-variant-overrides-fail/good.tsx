export function Toolbar() {
  return (
    <div className="flex gap-2">
      <button className="rounded bg-gray-100 px-3 py-1">Copy</button>
      <button className="rounded bg-gray-100 px-3 py-1">Paste</button>
      <button className="rounded bg-red-600 px-3 py-1 text-white">Delete</button>
    </div>
  );
}
