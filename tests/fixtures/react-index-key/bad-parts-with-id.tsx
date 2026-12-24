// Parts of a constant text turned into objects: the items may hold an id to take.
const CSV = "1,Ann\n2,Bob";
const rows = CSV.split("\n").map((line) => {
  const [id, name] = line.split(",");
  return { id, name };
});
const people = [{ ID: "a", name: "Ann" }, { ID: "b", name: "Bob" }];

export function Rows() {
  return (
    <>
      {rows.map((row, i) => <p key={i}>{row.name}</p>)}
      {CSV.split(",").map((id) => ({ id })).map((row, i) => <p key={i}>{row.id}</p>)}
      {people.map((person, i) => <p key={i}>{person.name}</p>)}
    </>
  );
}
