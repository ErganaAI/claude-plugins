export default function Case({ pick }: { pick: (n: number) => void }) {
  return (
    <ul role="listbox" aria-label="Variables" aria-activedescendant="var-0" tabIndex={0}>
      <li id="var-0" role="option" aria-selected tabIndex={-1} onClick={() => pick(0)}>
        {"{ATTENDEE_NAME}"}
      </li>
    </ul>
  );
}
