function ChevronIcon() {
  return <svg aria-hidden="true" width={16} height={16} />;
}

export default function Case({ toggle }: { toggle: () => void }) {
  return (
    <div onClick={toggle}>
      <span>Sort by price</span>
      <ChevronIcon />
    </div>
  );
}
