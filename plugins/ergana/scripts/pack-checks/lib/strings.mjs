// The string matcher of the pattern rules (S in pattern-engine.mjs's grammar), shared by every engine: a fixed operation
// on a name of the code, never a regular expression from the rule.
const lowercase = (c) => c >= "a" && c <= "z";
export const capitalized = (name) => /^[A-Z]/.test(name);

// `word` is the string followed by the end or a character that is not a lowercase letter (Nav in NavLink, not in
// Navy); `word_prefix` the same at the start (useState, use; not user).
export function str(m) {
  const fold = m.ignore_case ? (s) => s.toLowerCase() : (s) => s;
  if ("any" in m) {
    const parts = m.any.map(str);
    return (s) => parts.some((p) => p(s));
  }
  if ("all" in m) {
    const parts = m.all.map(str);
    return (s) => parts.every((p) => p(s));
  }
  if ("not" in m) {
    const inner = str(m.not);
    return (s) => !inner(s);
  }
  if ("capitalized" in m) return (s) => capitalized(s);
  if ("in" in m) {
    const set = new Set(m.in.map(fold));
    return (s) => set.has(fold(s));
  }
  if ("equals" in m) return (s) => fold(s) === fold(m.equals);
  if ("prefix" in m) return (s) => fold(s).startsWith(fold(m.prefix));
  if ("suffix" in m) return (s) => fold(s).endsWith(fold(m.suffix));
  if ("contains" in m) return (s) => fold(s).includes(fold(m.contains));
  if ("word_prefix" in m) {
    const w = fold(m.word_prefix);
    return (s) => fold(s).startsWith(w) && !lowercase(s.charAt(w.length));
  }
  if ("word" in m) {
    const w = fold(m.word);
    return (s) => {
      const t = fold(s);
      for (let at = t.indexOf(w); at !== -1; at = t.indexOf(w, at + 1)) if (!lowercase(s.charAt(at + w.length))) return true;
      return false;
    };
  }
  throw new Error("unknown string matcher");
}
