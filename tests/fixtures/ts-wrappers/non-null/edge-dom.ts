// DOM values (an element's dataset, an event's currentTarget, an input's form) are not fields of a variant type: outside the item.
export function regionIds(container: HTMLElement): string[] {
  return [...container.querySelectorAll<HTMLElement>("[data-region-item]")].map((e) => e.dataset.regionItem!);
}

export function submit(ev: MouseEvent): void {
  (ev.currentTarget! as HTMLInputElement).form!.requestSubmit();
}
