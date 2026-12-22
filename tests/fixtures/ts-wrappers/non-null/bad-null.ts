// A field the project declares `| null` (a state a variant may lack) is the item's fault too: excalidraw's appState.editingGroupId!.
export interface AppState {
  editingGroupId: string | null;
}
export const groupId = (state: AppState): string => state.editingGroupId!;

export class Socket {
  conn: WebSocket | null = null;
  send(): void {
    this.conn!.send("x");
  }
}
export const value = <T extends string | undefined>(box: { v: T }): string => box.v!;
