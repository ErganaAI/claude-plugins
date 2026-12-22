// A method assigned as another object's property is called on that object, not detached: outside the item.
class Label {
  constructor(private readonly text: string) {}
  toString(): string {
    return this.text;
  }
}

export function relabel(target: { text: string; toString(): string }, label: Label): void {
  target.toString = label.toString;
}
