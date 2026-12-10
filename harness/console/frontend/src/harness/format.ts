/* Display formatting of the Harness page, mirroring harness/console/kernel/maintenance.py
   `format_size`; the sizes themselves are the server's. */

export function formatSize(size: number): string {
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KiB`;
  return `${(size / (1024 * 1024)).toFixed(1)} MiB`;
}

/** The last path segment of a worktree path. */
export const baseName = (path: string): string => path.replace(/\/+$/, "").split("/").pop() || path;
