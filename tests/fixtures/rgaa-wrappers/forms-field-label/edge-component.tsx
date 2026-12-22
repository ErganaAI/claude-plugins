import { CheckboxField } from "./checkbox-field";

export default function Case({ layouts }: { layouts: string[] }) {
  return (
    <fieldset>
      <legend>Booker layouts</legend>
      {layouts.map((layout) => (
        <label key={layout}>
          <img src={`/layout_${layout}.svg`} alt="" />
          <CheckboxField value={layout} description={layout} />
        </label>
      ))}
    </fieldset>
  );
}
