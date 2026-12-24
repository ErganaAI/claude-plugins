// The index of a constant outer list, alone as the key of an inner list: every inner row gets the same key.
const columns = [{ label: "Name" }, { label: "Role" }];

export function Table({ users }: { users: { id: string; name: string }[] }) {
  return columns.map((column, i) => (
    <ul key={i}>
      {users.map((user) => <li key={i}>{column.label} {user.name}</li>)}
    </ul>
  ));
}
