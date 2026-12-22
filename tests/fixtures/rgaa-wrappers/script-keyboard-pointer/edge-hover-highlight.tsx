import { useState } from "react";

export default function Case({ events }: { events: { id: string; title: string }[] }) {
  const [hovered, setHovered] = useState<string | null>(null);
  return (
    <ul>
      {events.map((event) => (
        <li key={event.id}>
          <div
            className={hovered === event.id ? "scale-105" : ""}
            onMouseEnter={() => setHovered(event.id)}
            onMouseLeave={() => setHovered(null)}>
            <a href={`/events/${event.id}`}>{event.title}</a>
          </div>
        </li>
      ))}
    </ul>
  );
}
