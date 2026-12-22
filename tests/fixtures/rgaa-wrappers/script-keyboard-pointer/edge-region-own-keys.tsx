import type { KeyboardEvent, ReactNode } from "react";

export default function Case({ children, tabIndex }: { children: ReactNode; tabIndex?: number }) {
  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key === "End") event.currentTarget.scrollTo({ top: event.currentTarget.scrollHeight });
  };
  return (
    <div role="region" aria-label="Messages" tabIndex={tabIndex ?? 0} onKeyDown={onKeyDown} onScroll={() => {}}>
      {children}
    </div>
  );
}
