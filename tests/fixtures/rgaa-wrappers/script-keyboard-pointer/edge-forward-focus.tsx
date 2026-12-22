export default function Case() {
  return (
    <div>
      <span
        id="notes-label"
        onClick={() => {
          document.getElementById("notes")?.focus();
        }}>
        Notes
      </span>
      <div id="notes" contentEditable role="textbox" aria-multiline="true" aria-labelledby="notes-label" tabIndex={0} />
    </div>
  );
}
