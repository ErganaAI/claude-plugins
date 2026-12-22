// A class expression's method, detached, is still the item's fault.
const Counter = class {
  count = 0;
  next(): number {
    return ++this.count;
  }
};
export const next = new Counter().next;
