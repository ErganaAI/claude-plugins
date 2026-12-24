// A matcher that compares its argument reads the method and never calls it: outside the item.
interface Matchers {
  not: Matchers;
  toBe<E>(expected: E): void;
  toEqual: <E>(expected: E) => void;
}
declare function expect(value: unknown): Matchers;

export class Counter {
  count = 0;
  increment(): void {
    this.count += 1;
  }
}

const saved: unknown = null;
expect(saved).toBe(Counter.prototype.increment);
expect(saved).not.toEqual(Counter.prototype.increment);
