export const DROP_CONFIRM_EVENT = "obyg:drop-confirm";
export const DROP_END_EVENT = "obyg:drop-end";

interface DropBridgeWindow {
  __obygLeftDropActive?: boolean;
}

export function hasDraggedFiles(dataTransfer: DataTransfer | null | undefined): boolean {
  return Array.from(dataTransfer?.types ?? []).includes("Files");
}

export function setLeftDropActive(active: boolean): void {
  (window as unknown as DropBridgeWindow).__obygLeftDropActive = active;
}
