import { EmptyScreen } from "./empty-screen";

export default function Case() {
  return (
    <EmptyScreen
      customIcon={<img className="mb-6" src="/slash-icon-cards.svg" />}
      headline="No blocked entries"
      description="Entries you block appear here."
    />
  );
}
