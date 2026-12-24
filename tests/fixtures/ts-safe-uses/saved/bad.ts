// A saved method that is called alone, passed on, or put on another object under another name is still detached.
export class Reader {
  text = "";
  read(): string {
    return this.text;
  }
}

declare function listen(run: () => string): void;
declare const page: { onclick: (() => string) | null };
const reader = new Reader();

export function calls(): string {
  const read = reader.read;
  return read.call(reader) + read();
}
export function passes(): void {
  const { read } = reader;
  read.call(reader);
  listen(read);
}
export function movesIt(): void {
  const read = reader.read;
  page.onclick = read;
}
export function noReceiver(): string {
  const read = reader.read;
  return read.call(undefined as never) + read.bind(null as never)();
}
listen(reader.read);
export const exported = reader.read;
exported.call(reader);
export function castTwice(): string {
  const read = reader.read;
  return read.call(undefined as unknown as Reader);
}
