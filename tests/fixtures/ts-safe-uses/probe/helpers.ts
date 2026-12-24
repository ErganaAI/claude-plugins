// Helpers of another file: a probe reads its argument and never calls or keeps it, the others do.
const known = (): boolean => true;

export const isFunction = (value: unknown): value is () => void => typeof value === "function";

export function isKnown(value: unknown): boolean {
  return value === known || (value instanceof Function && !value);
}

export const callsIt = (value: () => void): void => value();

const kept: unknown[] = [];
export function keepsIt(value: unknown): boolean {
  kept.push(value);
  return typeof value === "function";
}

export function readsArguments(value: unknown): boolean {
  (arguments[0] as () => void)();
  return typeof value === "function";
}

export let replaceable = (value: unknown): boolean => typeof value === "function";
export const replace = (next: (value: unknown) => boolean): void => {
  replaceable = next;
};
