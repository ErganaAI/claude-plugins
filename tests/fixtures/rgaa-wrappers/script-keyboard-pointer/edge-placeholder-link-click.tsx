export default function Case({ onEdit }: { onEdit: () => void }) {
  return (
    <a href="#" onClick={(e) => { e.preventDefault(); onEdit(); }}>
      Edit webhook
    </a>
  );
}
