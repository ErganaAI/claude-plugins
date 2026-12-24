// A composite key of a label and the index: a label is no id, so rows still shift on insert.
type Tag = { label: string };

export function Tags({ tags }: { tags: Tag[] }) {
  return (
    <ul>
      {tags.map((tag, i) => (
        <li key={`${tag.label}-${i}`}>{tag.label}</li>
      ))}
    </ul>
  );
}
