// A static method that reads this or super, or one a subclass may replace, still loses it.
import { Clock } from "./static-clock";

class Base {
  static delay = 1;
  static wait(): number {
    return (() => this.delay)();
  }
  static plain(): number {
    return 1;
  }
}
class Sub extends Base {
  static wait(): number {
    return super.wait();
  }
}

setTimeout(Base.wait, 1);
setTimeout(Sub.wait, 1);
setTimeout(Clock.tick, 1);
export const start = (kind: typeof Base): unknown => setTimeout(kind.plain, 1);
class Plain {
  run(): number {
    return 1;
  }
}
setTimeout(new Plain().run, 1);
