// A generic class's method, detached by a read or by destructuring, is still the item's fault.
export class Box<T> {
  constructor(private value: T) {}
  get(): T {
    return this.value;
  }
}

const box = new Box(1);
export const read = box.get;
export const { get } = box;
