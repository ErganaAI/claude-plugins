// A method saved to wrap it, then called with an explicit this or put back in its place, never loses this.
export class Reader {
  text = "";
  read(): string {
    return this.text;
  }
  clear(): void {
    this.text = "";
  }
}

export function countReads(run: () => void): number {
  const original = Reader.prototype.read;
  let count = 0;
  Reader.prototype.read = function (this: Reader) {
    count++;
    return original.call(this);
  };
  run();
  Reader.prototype.read = original;
  return count;
}

export function wrap(reader: Reader): () => void {
  const proto = Reader.prototype;
  const { read, clear: saved } = proto;
  proto.read = function (...args) {
    return read.apply(this, args);
  };
  proto.read = read;
  return saved.bind(reader);
}

let later: () => string;
export function save(): void {
  later = Reader.prototype.read;
}
export const readLater = (reader: Reader): string => (typeof later === "function" ? later.call(reader) : "");
