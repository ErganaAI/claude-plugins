// An environment lookup is a lookup, not a field of a variant type: outside the item.
declare const process: { env: Record<string, string | undefined> };
export const token: string = process.env.API_TOKEN!;
