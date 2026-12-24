// Padding cells (day === null) hold no data: only they are keyed by index; real days use their date.
type Day = { day: { iso: string } | null };

export function Month({ days }: { days: Day[] }) {
  return (
    <div>
      {days.map(({ day }, idx) => (
        <div key={day === null ? `pad-${idx}` : `day-${day.iso}`}>
          {day === null ? <span key={`pad-${idx}`} /> : <button type="button">{day.iso}</button>}
        </div>
      ))}
    </div>
  );
}
