import type { ComponentProps } from "react";

export const Label = (props: ComponentProps<"label">) => <label className="field-label" {...props} />;

export default function Case() {
  return (
    <form>
      <Label htmlFor="email">Email</Label>
      <input type="email" id="email" />
    </form>
  );
}
