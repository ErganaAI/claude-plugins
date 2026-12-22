// Methods declared in props or in an object type, passed on or destructured, are no class method detached: outside the item.
interface Provider {
  getPreviewText(): string;
}
type Props = { onTextSubmit(text: string): void; focusContainer(): void };

export const getMethod = (provider: Provider) => provider.getPreviewText;

declare function Dialog(props: { onSubmit: (text: string) => void }): null;
export const Wrapper = (props: Props) => <Dialog onSubmit={props.onTextSubmit} />;

export const perform = ({ focusContainer }: Props) => focusContainer();

const handlers = { run() { return 1; } };
export const run = handlers.run;
