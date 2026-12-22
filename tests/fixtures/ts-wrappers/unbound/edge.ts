declare function expect(value: unknown): { toBeDefined(): void };

export class Counter {
  count = 0;

  increment(): void {
    this.count += 1;
  }
}

// A test's expect() reads the method to compare it, never calls it detached: outside the item.
const counter = new Counter();
expect(counter.increment).toBeDefined();
