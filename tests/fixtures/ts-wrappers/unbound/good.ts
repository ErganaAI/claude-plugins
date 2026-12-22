export class Counter {
  count = 0;

  increment = (): void => {
    this.count += 1;
  };
}

const counter = new Counter();
const onClick = counter.increment;
export { onClick };
