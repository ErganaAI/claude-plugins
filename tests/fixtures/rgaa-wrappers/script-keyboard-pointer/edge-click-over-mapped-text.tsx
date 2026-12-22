import { useState } from "react";

export default function Case({ sizes }: { sizes: string[] }) {
  const [size, setSize] = useState(sizes[0]);
  return (
    <div onClick={() => setSize(sizes[(sizes.indexOf(size) + 1) % sizes.length])}>
      {sizes.map((s) => (
        <span key={s} className={s === size ? "font-bold" : ""}>
          {s}
        </span>
      ))}
    </div>
  );
}
