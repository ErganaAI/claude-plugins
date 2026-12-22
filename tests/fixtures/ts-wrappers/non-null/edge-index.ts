// An index access under noUncheckedIndexedAccess is a lookup, not a field of a variant type: outside the item.
export function firstPair(pairs: [string, number][]): number {
  return pairs[0]![1];
}
