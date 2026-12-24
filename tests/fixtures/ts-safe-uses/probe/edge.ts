// A method handed to a helper that only reads its type or identity is never called detached: outside the item.
import { isFunction, isKnown } from "./probe-helpers";

export class Counter {
  count = 0;
  increment(): void {
    this.count += 1;
  }
}

function present(value: unknown): boolean {
  return value ? true : false;
}

const counter = new Counter();
export const probes = [isFunction(counter.increment), isKnown(counter.increment), present(counter.increment as unknown)];
