import type { ComponentProps } from "react";

export function PageTitle({ className, ...props }: ComponentProps<"h1">) {
  return <h1 className={className} {...props} />;
}

export default function Case() {
  return <PageTitle>Billing</PageTitle>;
}
