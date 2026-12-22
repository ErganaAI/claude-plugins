export interface Circle {
  kind: "circle";
  radius: number;
}

export interface Square {
  kind: "square";
  sideLength: number;
}

export function area(shape: Circle | Square): number {
  if (shape.kind === "circle") {
    return Math.PI * shape.radius ** 2;
  }
  return shape.sideLength ** 2;
}
