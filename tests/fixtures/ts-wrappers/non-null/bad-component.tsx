export interface Shape {
  kind: "circle" | "square";
  radius?: number;
}

export function Radius({ shape }: { shape: Shape }) {
  return <p>{shape.radius!}</p>;
}
