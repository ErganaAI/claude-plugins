import * as React from "react";

// The state holds a DOM element: an Effect is where a component changes the DOM.
export function Choice({ checked }: { checked: boolean }) {
  const [input, setInput] = React.useState<HTMLInputElement | null>(null);
  React.useLayoutEffect(() => {
    if (!input) return;
    input.defaultChecked = checked;
  }, [checked, input]);
  return <input ref={setInput} type="checkbox" />;
}

export function Icon({ size }: { size: number }) {
  const [icon, setIcon] = React.useState<SVGSVGElement | null>(null);
  React.useEffect(() => {
    const resize = () => {
      if (icon) icon.style.width = `${size}px`;
    };
    resize();
    window.addEventListener("resize", resize);
    return () => window.removeEventListener("resize", resize);
  }, [icon, size]);
  return <svg ref={setIcon} />;
}
