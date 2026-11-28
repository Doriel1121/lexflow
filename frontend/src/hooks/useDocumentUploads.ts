import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useSnackbar } from "../context/SnackbarContext";
import { getApiErrorMessage } from "../lib/apiError";
import {
  ALLOWED_UPLOAD_EXTENSIONS,
  MAX_UPLOAD_BYTES,
  uploadDocument,
  validateUploadFile,
} from "../services/documents";

export interface UploadItem {
  key: string;
  name: string;
  progress: number;
  status: "uploading" | "done" | "error";
  error?: string;
}

interface Options<T> {
  /** Case to attach to; 0 = no case. */
  caseId: number | string;
  onUploaded?: (doc: T) => void;
}

const DONE_ITEM_TTL_MS = 4000;
let uploadKeySeq = 0;

/**
 * Multi-file upload with client-side type/size checks (mirroring the backend
 * contract) and per-file progress. Files are uploaded one after another; the
 * server's `detail` is shown for rejections (413, content mismatch, malware…).
 */
export function useDocumentUploads<T = unknown>({ caseId, onUploaded }: Options<T>) {
  const { t } = useTranslation();
  const { showSnackbar } = useSnackbar();
  const [items, setItems] = useState<UploadItem[]>([]);
  const onUploadedRef = useRef(onUploaded);
  onUploadedRef.current = onUploaded;
  const timersRef = useRef<number[]>([]);

  useEffect(() => () => timersRef.current.forEach((id) => window.clearTimeout(id)), []);

  const patch = useCallback((key: string, update: Partial<UploadItem>) => {
    setItems((prev) => prev.map((it) => (it.key === key ? { ...it, ...update } : it)));
  }, []);

  const dismiss = useCallback((key: string) => {
    setItems((prev) => prev.filter((it) => it.key !== key));
  }, []);

  const uploadFiles = useCallback(
    async (fileList: FileList | File[]) => {
      const files = Array.from(fileList);
      if (files.length === 0) return;

      const queue: { key: string; file: File }[] = [];
      const initial: UploadItem[] = files.map((file) => {
        const key = `upload-${++uploadKeySeq}`;
        const problem = validateUploadFile(file);
        if (problem) {
          return {
            key,
            name: file.name,
            progress: 0,
            status: "error",
            error: t(`upload.errors.${problem}`, {
              types: ALLOWED_UPLOAD_EXTENSIONS.join(", "),
              maxMb: Math.round(MAX_UPLOAD_BYTES / (1024 * 1024)),
            }),
          };
        }
        queue.push({ key, file });
        return { key, name: file.name, progress: 0, status: "uploading" };
      });
      setItems((prev) => [...prev, ...initial]);

      let succeeded = 0;
      let failed = files.length - queue.length;
      for (const { key, file } of queue) {
        try {
          const doc = await uploadDocument<T>(file, caseId, (progress) => patch(key, { progress }));
          patch(key, { status: "done", progress: 100 });
          succeeded += 1;
          onUploadedRef.current?.(doc);
          timersRef.current.push(window.setTimeout(() => dismiss(key), DONE_ITEM_TTL_MS));
        } catch (err) {
          failed += 1;
          patch(key, { status: "error", error: getApiErrorMessage(err, t("documentList.uploadFailed")) });
        }
      }

      if (succeeded > 0) {
        showSnackbar(t("upload.successCount", { count: succeeded }), { type: "success" });
      }
      if (failed > 0) {
        showSnackbar(t("upload.failedCount", { count: failed }), { type: "error" });
      }
    },
    [caseId, patch, dismiss, showSnackbar, t],
  );

  return {
    items,
    uploadFiles,
    dismiss,
    isUploading: items.some((it) => it.status === "uploading"),
  };
}
