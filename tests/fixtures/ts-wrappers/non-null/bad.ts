export interface Shape {
  kind: "circle" | "square";
  radius?: number;
  sideLength?: number;
}

export function area(shape: Shape): number {
  if (shape.kind === "circle") {
    return Math.PI * shape.radius! ** 2;
  }
  return shape.sideLength! ** 2;
}
