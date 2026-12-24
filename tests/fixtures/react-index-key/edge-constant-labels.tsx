// Constant lists of objects with no id to take: a repeated url or a label is none.
import { Bell, Star } from "./icons";

const alerts = [
  { icon: Bell, titleKey: "paid" as const },
  { icon: Star, titleKey: "new" as const },
] as const;
const menu = [
  { title: "Start", url: "#", items: [{ title: "Install" }, { title: "Layout" }] },
  { title: "Build", url: "#", items: [{ title: "Route" }, { title: "Fetch" }] },
];
const groups = [[{ label: "Copy", icon: Bell }], [{ label: "Move", icon: Star }]];

export function Labels() {
  const rings = [60, 95, 130];
  const steps = [{ label: "One", icon: Bell }, { label: "Two", icon: Star }];
  return (
    <>
      {alerts.map((alert, i) => <p key={i}>{alert.titleKey}</p>)}
      {menu.length > 0 && menu.map((item, i) => (
        <ul key={i}>{item.items.map((sub, j) => <li key={j}>{sub.title}</li>)}</ul>
      ))}
      {groups.map((group, i) => <ul key={i}>{group.map((item, j) => <li key={j}>{item.label}</li>)}</ul>)}
      {rings.map((ring, i) => <i key={i} style={{ width: ring }} />)}
      {steps.map((step, i) => <b key={i}>{step.label}</b>)}
      {["a", "b"].map((letter, i) => <u key={i}>{letter}</u>)}
    </>
  );
}
