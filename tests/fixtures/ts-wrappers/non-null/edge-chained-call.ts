// A field read from a call's nullable result (a cookie lookup) is a lookup, not a field of a variant type: outside the item.
const cookies = new Map<string, { value: string }>([["cartId", { value: "c1" }]]);
export const cartId: string = cookies.get("cartId")?.value!;
