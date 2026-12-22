export default function Case({ onEdit }: { onEdit: () => void }) {
  return <a onClick={onEdit}>Edit webhook</a>;
}
