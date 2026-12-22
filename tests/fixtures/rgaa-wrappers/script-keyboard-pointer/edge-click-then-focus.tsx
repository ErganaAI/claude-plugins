export default function Case({ save }: { save: () => void }) {
  return (
    <div
      onClick={() => {
        save();
        document.getElementById("next")?.focus();
      }}>
      Save
    </div>
  );
}
