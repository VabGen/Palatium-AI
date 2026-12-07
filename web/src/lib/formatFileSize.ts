import { formatNumber } from '../i18n';

/**
 * Human size for an intake limit or a chosen file (`50 MB`, `1,5 MB` in RU).
 *
 * Lives on its own so a surface that only needs the label (the skill draft dialog) does
 * not pull the attachment API client with it; the chat's `formatAttachmentSize` delegates
 * here, so both places keep one set of units and one decimal style.
 */
export function formatFileSize(sizeBytes: number): string {
  if (sizeBytes < 1024) return `${formatNumber(sizeBytes)} B`;
  if (sizeBytes < 1024 * 1024) return `${formatNumber(Math.round(sizeBytes / 1024))} KB`;
  return `${formatNumber(sizeBytes / (1024 * 1024), {
    minimumFractionDigits: 1,
    maximumFractionDigits: 1,
  })} MB`;
}
