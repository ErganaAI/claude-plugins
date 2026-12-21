export function Heading({ children }: { children: React.ReactNode }) {
  return (
    <h2 className="text-(length:--heading-size) font-semibold tracking-tight">
      {children}
    </h2>
  );
}
