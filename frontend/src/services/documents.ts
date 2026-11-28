import api from "./api";

export type DownloadDisposition = "inline" | "attachment";

export interface DocumentDownloadUrl {
  url: string;
  filename: string;
  expires_in: number;
}

/**
 * Allowed upload types — must match the backend upload contract
 * (legacy .doc is rejected server-side; .eml/.msg arrive via email intake only).
 */
export const ALLOWED_UPLOAD_EXTENSIONS = [".pdf", ".docx", ".txt", ".jpg", ".jpeg", ".png", ".tif", ".tiff"] as const;
/** Must match backend MAX_FILE_SIZE (20 MB; larger uploads get 413). */
export const MAX_UPLOAD_BYTES = 20 * 1024 * 1024;
export const UPLOAD_ACCEPT_ATTR = ALLOWED_UPLOAD_EXTENSIONS.join(",");

export type UploadValidationError = "type" | "size" | "empty";

export function validateUploadFile(file: File): UploadValidationError | null {
  const dot = file.name.lastIndexOf(".");
  const ext = dot >= 0 ? file.name.slice(dot).toLowerCase() : "";
  if (!(ALLOWED_UPLOAD_EXTENSIONS as readonly string[]).includes(ext)) return "type";
  if (file.size === 0) return "empty";
  if (file.size > MAX_UPLOAD_BYTES) return "size";
  return null;
}

/**
 * Fetches a fresh short-lived (~5 min) URL for a document. Never cache the
 * result — call this each time a document is opened or downloaded.
 */
export async function getDocumentDownloadUrl(
  documentId: number | string,
  disposition: DownloadDisposition = "inline",
): Promise<DocumentDownloadUrl> {
  const res = await api.get<DocumentDownloadUrl>(
    `/v1/documents/${documentId}/download-url`,
    { params: { disposition } },
  );
  return res.data;
}

/** Triggers a browser download through a fresh attachment URL. */
export async function downloadDocument(documentId: number | string): Promise<void> {
  const { url, filename } = await getDocumentDownloadUrl(documentId, "attachment");
  const anchor = window.document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.rel = "noopener";
  window.document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
}

/**
 * Opens a document in a new tab. The tab is opened synchronously (inside the
 * click handler) to avoid popup blockers, then pointed at the fresh URL.
 */
export async function openDocumentInNewTab(documentId: number | string): Promise<void> {
  const win = window.open("about:blank", "_blank");
  try {
    const { url } = await getDocumentDownloadUrl(documentId, "inline");
    if (win) {
      win.opener = null;
      win.location.href = url;
    } else {
      window.location.href = url;
    }
  } catch (err) {
    win?.close();
    throw err;
  }
}

export interface UploadProgressHandler {
  (percent: number): void;
}

/** Uploads one file; `caseId` 0 means "no case". Reports progress 0–100. */
export async function uploadDocument<T = unknown>(
  file: File,
  caseId: number | string,
  onProgress?: UploadProgressHandler,
): Promise<T> {
  const formData = new FormData();
  formData.append("file", file);
  const res = await api.post<T>(`/v1/documents/`, formData, {
    params: { case_id: caseId },
    headers: { "Content-Type": "multipart/form-data" },
    onUploadProgress: (event) => {
      if (!onProgress) return;
      const total = event.total ?? file.size;
      if (total > 0) onProgress(Math.min(100, Math.round((event.loaded / total) * 100)));
    },
  });
  return res.data;
}
