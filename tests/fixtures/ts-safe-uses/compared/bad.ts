// A matcher that calls its argument, or a toBe() of something else than expect(), is no comparison.
declare function expect(value: unknown): {
  toSatisfy(check: () => void): void;
  toBe(check: () => void): void;
};
declare const queue: { toBe(value: unknown): void };

export class Counter {
  count = 0;
  increment(): void {
    this.count += 1;
  }
}

const counter = new Counter();
expect(1).toSatisfy(counter.increment);
expect(1).toBe(counter.increment);
queue.toBe(counter.increment);
