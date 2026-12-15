export function Banner({ open }: { open: boolean }) {
  return (
    <div
      hidden
      className={open ? "flex items-center gap-2 rounded bg-amber-100 p-3" : "hidden"}
    >
      <span>Maintenance tonight at 22:00</span>
      <button className="ml-auto underline">Details</button>
    </div>
  );
}
