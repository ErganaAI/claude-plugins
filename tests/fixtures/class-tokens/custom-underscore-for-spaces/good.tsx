export function Gallery({ children }: { children: React.ReactNode }) {
  return (
    <div className="grid grid-cols-[1fr_500px_2fr] gap-4 p-6">
      {children}
    </div>
  );
}
