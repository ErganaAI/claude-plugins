export default function Case({ onClose, count }: { onClose: () => void; count: number }) {
  return (
    <aside>
      <header>
        <h2>Basket ({count})</h2>
        <button type="button" className="icon-close" onClick={onClose}>Close basket</button>
      </header>
    </aside>
  );
}
