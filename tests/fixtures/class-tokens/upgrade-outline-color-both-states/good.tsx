export function Tile({ children }: { children: React.ReactNode }) {
  return (
    <a
      href="#"
      className="rounded p-3 outline outline-2 outline-transparent transition-colors hover:outline-blue-500"
    >
      {children}
    </a>
  );
}
