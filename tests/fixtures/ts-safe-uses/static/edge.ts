// A static method that never reads this, taken from its class by name, has no this to lose: outside the item.
import { Clock } from "./static-clock";

let taps = 0;
class Taps {
  static clear(): void {
    taps = 0;
  }
  static later(): { run(): unknown } {
    return { run() { return this; } };
  }
}

setTimeout(Taps.clear, taps);
setTimeout(Taps.later, taps);
setTimeout(Clock.reset, taps);
