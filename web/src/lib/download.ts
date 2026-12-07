/**
 * Save text through the browser's own download path (no server hop).
 *
 * Shared by the skill detail view and the document→skill draft: both hand the user a
 * file the API already served, so the bytes never need a second request.
 */
export function saveTextFile(content: string, filename: string): void {
  const blob = new Blob([content], { type: 'text/markdown;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}
