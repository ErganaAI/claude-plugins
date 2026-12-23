// A field a variant may lack, declared `| undefined` rather than optional, is still the item's fault.
export interface Shape {
  kind: "circle" | "square";
  radius: number | undefined;
}

export function radius(shape: Shape): number {
  return shape.radius!;
}
