import { useState } from "react";

function FilterItem({ item }: { item: { path: string; title: string } }) {
  return <a href={item.path}>{item.title}</a>;
}

export default function Case({ list }: { list: { path: string; title: string }[] }) {
  const [open, setOpen] = useState(false);
  return (
    <div>
      <button type="button" onClick={() => setOpen(!open)}>Sort</button>
      {open && (
        <div onClick={() => setOpen(false)}>
          {list.map((item) => (
            <FilterItem key={item.path} item={item} />
          ))}
        </div>
      )}
    </div>
  );
}
