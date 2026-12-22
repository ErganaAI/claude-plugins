// A call's nullable result (a built-in API's lookup) is not a field of a variant type: outside the item.
const headers = new Map<string, string>([["location", "/home"]]);
export const location: string = headers.get("location")!;
