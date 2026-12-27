// The checked folder and the guards every pattern engine reads files through: a file is read only by its real path
// inside the folder (the run's current folder), never through a dot segment, never past its size cap, and the run's
// files and bytes read count against its limits; past a limit the run is an error (Limit), never a pass.
import fs from "node:fs";
import path from "node:path";

export class Limit extends Error {}

// The engine's error exit: a fixed line on stderr, exit code 2.
export const fail = (line) => {
  process.stderr.write(line + "\n");
  process.exit(2);
};

// The engine's answer: the text on stdout, then the exit code once stdout has taken all of it (a pipe takes 64 KB at a
// time: process.exit right after write would cut the JSON).
export const finish = (text, code) => {
  process.stdout.write(text, () => process.exit(code));
};

// The line pack-checks.py reads the judged files from (its CHECKED): their places in the file arguments. A file the
// engine could not read whole is left out.
export const checkedLine = (indexes) => "checked: " + JSON.stringify(indexes) + "\n";

// Folders a folder walk never enters.
export const SKIP = new Set(["node_modules", ".next", ".git", "dist", "build", "out", "coverage", ".vercel", ".turbo"]);
// The node budget; ERGANA_PATTERN_LIMITS may only lower it (the tests do: pack-checks.py passes no ERGANA_* variable).
export const MAX_NODES = Math.min(20000000, Number(process.env.ERGANA_PATTERN_LIMITS) > 0 ? Number(process.env.ERGANA_PATTERN_LIMITS) : Infinity);

export let folder = fs.realpathSync(process.cwd());
// Makes `dir` the checked folder and the current one: sql-engine.mjs runs the checks of several folders in one process.
export const enter = (dir) => {
  process.chdir(dir);
  folder = fs.realpathSync(process.cwd());
};
export const within = (p) => p === folder || p.startsWith(folder + path.sep);
export const dotted = (p) => path.relative(folder, p).split(path.sep).some((part) => part.startsWith("."));
// Whether a file has one of the extensions, whatever their case (INIT.SQL), as pack-checks.py selects a push's files.
export const hasExtension = (file, extensions) => extensions.some((e) => file.toLowerCase().endsWith(e));
export const realOrNull = (file) => {
  try {
    const real = fs.realpathSync(file);
    return within(real) ? real : null;
  } catch {
    return null;
  }
};

// A file's text as TypeScript reads it: UTF-8, or UTF-16 when it starts with that byte order mark.
export function decode(bytes) {
  if (bytes[0] === 0xff && bytes[1] === 0xfe) return bytes.toString("utf16le", 2);
  if (bytes[0] === 0xfe && bytes[1] === 0xff) {
    const swapped = Buffer.from(bytes.subarray(2));
    swapped.swap16();
    return swapped.toString("utf16le");
  }
  return bytes.toString("utf8").replace(/^﻿/, "");
}

// A reader of the folder's files within the run's limits: `read` gives a file's text, or null when it is outside the
// folder, under a dot segment, refused by `accept` (its real path) or over `fileBytes`; `count` adds bytes read
// otherwise (text parsed again) to the same budget.
export function reader({ fileBytes, files, bytes }) {
  let readFiles = 0;
  let readBytes = 0;
  const count = (n) => {
    readBytes += n;
    if (readFiles > files || readBytes > bytes) throw new Limit("read limit");
  };
  const read = (file, accept) => {
    let real;
    try {
      real = fs.realpathSync(file);
    } catch {
      return null;
    }
    if (!within(real) || dotted(real) || !accept(real)) return null;
    const stat = fs.statSync(real);
    if (!stat.isFile() || stat.size > fileBytes) return null;
    readFiles += 1;
    count(stat.size);
    return decode(fs.readFileSync(real));
  };
  return { read, count };
}
