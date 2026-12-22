export class Counter {
  count = 0;

  increment(): void {
    this.count += 1;
  }
}

const counter = new Counter();
export const button = <button onClick={counter.increment}>+</button>;
