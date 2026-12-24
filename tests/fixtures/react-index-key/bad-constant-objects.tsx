// A module list of objects that carry an id, keyed by index: the id is there to take.
const links = [
  { id: "home", label: "Home" },
  { id: "docs", label: "Docs" },
];

export function Nav() {
  return (
    <nav>
      {links.map((link, i) => (
        <a key={i} href={`/${link.id}`}>
          {link.label}
        </a>
      ))}
    </nav>
  );
}
