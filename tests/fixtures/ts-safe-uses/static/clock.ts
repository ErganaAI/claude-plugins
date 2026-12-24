export class Clock {
  static ticks = 0;
  static reset(): void {
    Clock.ticks = 0;
  }
  static tick(): void {
    this.ticks += 1;
  }
}
