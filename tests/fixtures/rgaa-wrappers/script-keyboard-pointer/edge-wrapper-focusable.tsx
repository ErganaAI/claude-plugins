export default function Case({ onPick }: { onPick: () => void }) {
  return (
    <div className="card" onClick={onPick}>
      <input type="checkbox" id="event-30" onChange={onPick} />
      <label htmlFor="event-30">30 minute meeting</label>
    </div>
  );
}
