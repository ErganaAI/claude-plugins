// A nested list of a constant list, changed through its item: only the outer list keeps its order.
const menu = [{ title: "Start", items: [{ title: "Install" }, { title: "Layout" }] }];
const board = [[{ label: "a" }, { label: "b" }]];
menu.forEach((item) => item.items.reverse());
board[0].pop();

export function Menu() {
  return (
    <>
      {menu.map((item, i) => (
        <ul key={i}>
          {item.items.map((sub, j) => <li key={j}>{sub.title}</li>)}
        </ul>
      ))}
      {board.map((row, i) => (
        <ul key={i}>
          {row.map((cell, j) => <li key={j}>{cell.label}</li>)}
        </ul>
      ))}
    </>
  );
}
