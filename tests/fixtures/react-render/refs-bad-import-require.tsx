import debounce = require("lodash/debounce");
import { useMemo, useRef } from "react";

export function Required() {
  const last = useRef(0);
  const save = useMemo(() => debounce(() => last.current, 50), []);
  return <button onClick={save} />;
}
