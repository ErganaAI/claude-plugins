export function Toolbar() {
  return (
    <div className="flex gap-2 *:rounded *:bg-gray-100 *:px-3 *:py-1">
      <button>Copy</button>
      <button>Paste</button>
      <button className="bg-red-600 text-white">Delete</button>
    </div>
  );
}
