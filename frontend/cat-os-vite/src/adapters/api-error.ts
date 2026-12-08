/**
 * 輕量共用 HTTP API 錯誤型別（獨立於巨型 adapter 之外，避免首屏靜態拉入整包研究模組）。
 */
export class ResearchApiError extends Error {
  constructor(
    public status: number,
    public detail: string,
    message?: string,
  ) {
    super(message || `[HTTP ${status}] ${detail}`);
    this.name = 'ResearchApiError';
  }
}
