export function Gallery({ children }: { children: React.ReactNode }) {
  return (
    <div className="grid grid-cols-[1fr 500px 2fr] gap-4 p-6">
      {children}
    </div>
  );
}
