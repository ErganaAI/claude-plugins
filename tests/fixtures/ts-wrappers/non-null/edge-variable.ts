// A variable holding a call's nullable result is not a field of a variant type: outside the item.
const headers = new Map<string, string>([["location", "/home"]]);
const location = headers.get("location");
export const path: string = location!;
