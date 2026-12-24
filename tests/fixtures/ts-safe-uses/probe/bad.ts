// A helper that calls, keeps or may be replaced, or whose code is not known, is no probe: still the item's fault.
import { callsIt, keepsIt, readsArguments, replaceable } from "./probe-helpers";

export class Counter {
  count = 0;
  increment(): void {
    this.count += 1;
  }
}

declare function isFunction(value: unknown): boolean;

const counter = new Counter();
callsIt(counter.increment);
keepsIt(counter.increment);
readsArguments(counter.increment);
replaceable(counter.increment);
isFunction(counter.increment);
