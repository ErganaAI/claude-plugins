// The index of a constant outer list as the key of an inner list: every inner row gets the same key,
// unless the key also reads the inner item.
const columns = [{ label: "Name" }, { label: "Role" }];

export function Table({ users }: { users: { id: string; name: string }[] }) {
  return columns.map((column, i) => (
    <ul key={i}>
      {users.map((user) => <li key={i}>{column.label} {user.name}</li>)}
      {users.map((user) => <li key={`row-${i}`}>{user.name}</li>)}
      {users.map((user) => <li key={"row-" + i}>{user.name}</li>)}
      {users.map((user) => <li key={`${i}-${user.name}`}>{user.name}</li>)}
    </ul>
  ));
}
