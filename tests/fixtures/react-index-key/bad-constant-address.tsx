// Constant lists whose items carry an address or a value of their own: it is there to take.
const DOCS = "/docs";
const options = [{ label: "One", value: "1" }, { label: "Two", value: "2" }];

export function Links({ extra }: { extra: object }) {
  const links = [{ title: "Docs", href: DOCS }, { title: "Blog", href: "/blog" }];
  return (
    <>
      {links.map((link, i) => <a key={i} href={link.href}>{link.title}</a>)}
      {options.map((option, i) => <option key={i}>{option.label}</option>)}
      {[{ ...extra, title: "Any" }].map((item, i) => <p key={i}>{item.title}</p>)}
    </>
  );
}
