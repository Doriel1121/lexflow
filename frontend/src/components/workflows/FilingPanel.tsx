/**
 * FilingPanel — the last mile of a court filing (נט המשפט):
 *   1. Exhibits: choose from the case's documents, order them (נספח 1, 2, ...), describe them.
 *   2. Checklist: what to fix before uploading; download each volume.
 *   3. Mark as filed: Net HaMishpat reference, the deadlines this filing satisfies.
 */
import { useCallback, useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { useSnackbar } from "../../context/SnackbarContext";
import { getApiErrorMessage } from "../../lib/apiError";
import workflowsApi, {
  ChecklistStatus,
  ExhibitSpec,
  ExhibitsView,
  FilingChecklist,
  Workflow,
} from "../../services/workflows";

interface Props {
  workflow: Workflow;
  onChanged: () => void;
}

const EXHIBIT_STATES = new Set(["APPROVED_FOR_ASSEMBLY", "ASSEMBLY_FAILED", "READY_FOR_COURT_SUBMISSION"]);
const CHECKLIST_STATES = new Set(["READY_FOR_COURT_SUBMISSION", "SUBMITTED"]);

type Row = ExhibitSpec & { filename: string | null };

const STATUS_STYLE: Record<ChecklistStatus, string> = {
  ok: "text-emerald-700",
  warning: "text-amber-700",
  error: "text-red-700",
  info: "text-slate-600",
};
const STATUS_MARK: Record<ChecklistStatus, string> = { ok: "✓", warning: "!", error: "✕", info: "i" };

function joinParams(params: Record<string, any>) {
  const out: Record<string, any> = {};
  for (const [key, value] of Object.entries(params || {})) {
    out[key] = Array.isArray(value) ? value.join(", ") : value ?? "";
  }
  return out;
}

export function FilingPanel({ workflow, onChanged }: Props) {
  const showExhibits = EXHIBIT_STATES.has(workflow.status);
  const showChecklist = CHECKLIST_STATES.has(workflow.status);
  if (!showExhibits && !showChecklist) return null;
  return (
    <div className="space-y-5">
      {showExhibits && <ExhibitsSection workflow={workflow} onChanged={onChanged} />}
      {showChecklist && <ChecklistSection workflow={workflow} onChanged={onChanged} />}
    </div>
  );
}

function ExhibitsSection({ workflow, onChanged }: Props) {
  const { t } = useTranslation();
  const { showSnackbar } = useSnackbar();
  const [view, setView] = useState<ExhibitsView | null>(null);
  const [rows, setRows] = useState<Row[]>([]);
  const [saving, setSaving] = useState(false);
  const [dirty, setDirty] = useState(false);

  const load = useCallback(async () => {
    try {
      const data = await workflowsApi.getExhibits(workflow.id);
      setView(data);
      setRows(data.exhibits.map((e) => ({ document_id: e.document_id, label: e.label, filename: e.filename })));
      setDirty(false);
    } catch (err) {
      showSnackbar(getApiErrorMessage(err, t("workflows.filing.loadFailed")), { type: "error" });
    }
  }, [workflow.id, showSnackbar, t]);

  useEffect(() => {
    load();
  }, [load]);

  const filenameOf = useCallback(
    (id: number) => view?.candidates.find((c) => c.id === id)?.filename ?? null,
    [view],
  );
  const available = useMemo(
    () => (view?.candidates ?? []).filter((c) => !rows.some((r) => r.document_id === c.id)),
    [view, rows],
  );

  const update = (next: Row[]) => {
    setRows(next);
    setDirty(true);
  };
  const move = (index: number, delta: number) => {
    const next = [...rows];
    const target = index + delta;
    if (target < 0 || target >= next.length) return;
    [next[index], next[target]] = [next[target], next[index]];
    update(next);
  };
  const applySuggestions = () => {
    const picked = (view?.suggestions ?? []).filter((s) => s.document_id);
    update(
      picked.map((s) => ({ document_id: s.document_id as number, label: s.description, filename: s.filename })),
    );
  };

  const save = async () => {
    setSaving(true);
    try {
      const data = await workflowsApi.updateExhibits(
        workflow.id,
        rows.map((r) => ({ document_id: r.document_id, label: r.label || "" })),
      );
      setView(data);
      setDirty(false);
      showSnackbar(t("workflows.filing.exhibitsSaved"), { type: "success" });
      onChanged();
    } catch (err) {
      showSnackbar(getApiErrorMessage(err, t("workflows.filing.saveFailed")), { type: "error" });
    } finally {
      setSaving(false);
    }
  };

  const references = view?.references ?? [];
  return (
    <section className="bg-white rounded-xl border border-slate-200 p-5" aria-labelledby="exhibits-title">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 id="exhibits-title" className="text-base font-semibold text-slate-900">
            {t("workflows.filing.exhibitsTitle")}
          </h2>
          <p className="text-sm text-slate-600">{t("workflows.filing.exhibitsHelp")}</p>
        </div>
        {(view?.suggestions ?? []).some((s) => s.document_id) && (
          <button type="button" onClick={applySuggestions}
            className="text-sm rounded-lg border border-blue-200 bg-blue-50 px-3 py-1.5 text-blue-800 hover:bg-blue-100">
            {t("workflows.filing.useSuggestions")}
          </button>
        )}
      </div>

      {references.length > 0 && (
        <div className="mt-3 rounded-lg bg-slate-50 border border-slate-200 px-3 py-2 text-sm text-slate-700" dir="auto">
          <span className="font-medium">{t("workflows.filing.draftCites")}</span>{" "}
          {references.map((r) => `${t("workflows.filing.exhibitN", { n: r.number })}${r.description ? ` — ${r.description}` : ""}`).join(" · ")}
        </div>
      )}

      <ol className="mt-4 space-y-2">
        {rows.map((row, index) => (
          <li key={row.document_id} className="flex flex-wrap items-center gap-2 rounded-lg border border-slate-200 px-3 py-2">
            <span className="w-16 shrink-0 text-sm font-semibold text-slate-900">
              {t("workflows.filing.exhibitN", { n: index + 1 })}
            </span>
            <input
              value={row.label || ""}
              onChange={(e) => update(rows.map((r, i) => (i === index ? { ...r, label: e.target.value } : r)))}
              placeholder={t("workflows.filing.labelPlaceholder")}
              aria-label={t("workflows.filing.labelFor", { n: index + 1 })}
              className="min-w-[12rem] flex-1 rounded-md border border-slate-300 px-2 py-1 text-sm"
              dir="auto"
            />
            <span className="text-xs text-slate-500 truncate max-w-[16rem]" dir="auto" title={row.filename || ""}>
              {row.filename || filenameOf(row.document_id)}
            </span>
            <div className="flex gap-1">
              <button type="button" onClick={() => move(index, -1)} disabled={index === 0}
                aria-label={t("workflows.filing.moveUp")} className="rounded border px-2 text-sm disabled:opacity-40">↑</button>
              <button type="button" onClick={() => move(index, 1)} disabled={index === rows.length - 1}
                aria-label={t("workflows.filing.moveDown")} className="rounded border px-2 text-sm disabled:opacity-40">↓</button>
              <button type="button" onClick={() => update(rows.filter((_, i) => i !== index))}
                aria-label={t("workflows.filing.remove")} className="rounded border px-2 text-sm text-red-700">✕</button>
            </div>
          </li>
        ))}
        {rows.length === 0 && <li className="text-sm text-slate-500">{t("workflows.filing.noExhibits")}</li>}
      </ol>

      <div className="mt-3 flex flex-wrap items-center gap-2">
        <select
          value=""
          onChange={(e) => {
            const id = Number(e.target.value);
            if (id) update([...rows, { document_id: id, label: "", filename: filenameOf(id) }]);
          }}
          aria-label={t("workflows.filing.addExhibit")}
          className="rounded-md border border-slate-300 px-2 py-1.5 text-sm"
        >
          <option value="">{t("workflows.filing.addExhibit")}</option>
          {available.map((c) => (
            <option key={c.id} value={c.id}>
              {c.filename}
              {c.is_source ? ` (${t("workflows.filing.sourceDocument")})` : ""}
            </option>
          ))}
        </select>
        <button type="button" onClick={save} disabled={!dirty || saving}
          className="rounded-lg bg-blue-700 px-4 py-1.5 text-sm font-medium text-white disabled:opacity-50">
          {saving ? t("common.saving") : t("workflows.filing.saveExhibits")}
        </button>
        {workflow.status === "READY_FOR_COURT_SUBMISSION" && dirty && (
          <span className="text-xs text-amber-700">{t("workflows.filing.reassembleHint")}</span>
        )}
      </div>
    </section>
  );
}

function ChecklistSection({ workflow, onChanged }: Props) {
  const { t, i18n } = useTranslation();
  const { showSnackbar } = useSnackbar();
  const [checklist, setChecklist] = useState<FilingChecklist | null>(null);
  const [volumes, setVolumes] = useState<{ id: number; label: string }[]>([]);
  const [reference, setReference] = useState("");
  const [closeIds, setCloseIds] = useState<number[]>([]);
  const [busy, setBusy] = useState(false);
  const bundle = workflow.bundle;

  const load = useCallback(async () => {
    try {
      const data = await workflowsApi.getFilingChecklist(workflow.id);
      setChecklist(data);
      setCloseIds(data.deadlines.length ? [data.deadlines[0].id] : []);
      if (bundle?.id) {
        const items = await workflowsApi.getBundleChunks(bundle.id);
        setVolumes(items.map((item: any) => ({ id: item.id, label: item.label })));
      }
    } catch (err) {
      showSnackbar(getApiErrorMessage(err, t("workflows.filing.loadFailed")), { type: "error" });
    }
  }, [workflow.id, bundle?.id, showSnackbar, t]);

  useEffect(() => {
    load();
  }, [load, workflow.updated_at]);

  const download = async (itemId: number) => {
    if (!bundle) return;
    try {
      const { download_url, filename } = await workflowsApi.downloadVolume(bundle.id, itemId);
      const anchor = document.createElement("a");
      anchor.href = download_url;
      anchor.download = filename;
      anchor.rel = "noopener";
      anchor.click();
    } catch (err) {
      showSnackbar(getApiErrorMessage(err, t("workflows.filing.downloadFailed")), { type: "error" });
    }
  };

  const markFiled = async () => {
    setBusy(true);
    try {
      await workflowsApi.markFiled(workflow.id, { reference: reference.trim(), deadline_ids: closeIds });
      showSnackbar(t("workflows.filing.filedToast"), { type: "success" });
      onChanged();
    } catch (err) {
      showSnackbar(getApiErrorMessage(err, t("workflows.filing.fileFailed")), { type: "error" });
    } finally {
      setBusy(false);
    }
  };

  if (!checklist) return null;
  const filed = workflow.status === "SUBMITTED" ? checklist.filing : null;
  const dateText = (value: string) =>
    new Date(value).toLocaleDateString(i18n.language?.startsWith("he") ? "he-IL" : "en-GB");

  return (
    <section className="bg-white rounded-xl border border-slate-200 p-5" aria-labelledby="checklist-title">
      <h2 id="checklist-title" className="text-base font-semibold text-slate-900">
        {filed ? t("workflows.filing.filedTitle") : t("workflows.filing.checklistTitle")}
      </h2>

      {filed ? (
        <div className="mt-3 space-y-1 text-sm text-slate-700">
          <p>{t("workflows.filing.filedOn", { date: dateText(filed.filed_at) })}</p>
          {filed.reference && <p>{t("workflows.filing.filedReference", { reference: filed.reference })}</p>}
          {filed.deadline_ids.length > 0 && (
            <p>{t("workflows.filing.deadlinesClosed", { count: filed.deadline_ids.length })}</p>
          )}
        </div>
      ) : (
        <>
          <ul className="mt-3 space-y-1.5">
            {checklist.items.map((item) => (
              <li key={item.key} className={`flex gap-2 text-sm ${STATUS_STYLE[item.status]}`}>
                <span aria-hidden="true" className="w-4 shrink-0 font-bold">{STATUS_MARK[item.status]}</span>
                <span dir="auto">
                  <span className="sr-only">{t(`workflows.filing.status.${item.status}`)}: </span>
                  {String(t(`workflows.filing.check.${item.key}.${item.status}`, joinParams(item.params)))}
                </span>
              </li>
            ))}
          </ul>

          {volumes.length > 0 && (
            <div className="mt-4">
              <h3 className="text-sm font-medium text-slate-900">{t("workflows.filing.volumesTitle")}</h3>
              <ul className="mt-1 space-y-1">
                {volumes.map((v) => (
                  <li key={v.id} className="flex items-center justify-between gap-2 text-sm">
                    <span dir="auto" className="truncate">{v.label}</span>
                    <button type="button" onClick={() => download(v.id)} className="text-blue-700 hover:underline">
                      {t("workflows.filing.download")}
                    </button>
                  </li>
                ))}
              </ul>
              <p className="mt-1 text-xs text-slate-500">{t("workflows.filing.uploadHint")}</p>
            </div>
          )}

          {checklist.deadlines.length > 0 && (
            <fieldset className="mt-4">
              <legend className="text-sm font-medium text-slate-900">{t("workflows.filing.closeDeadlines")}</legend>
              {checklist.deadlines.map((d) => (
                <label key={d.id} className="mt-1 flex items-center gap-2 text-sm text-slate-700">
                  <input
                    type="checkbox"
                    checked={closeIds.includes(d.id)}
                    onChange={(e) =>
                      setCloseIds(e.target.checked ? [...closeIds, d.id] : closeIds.filter((id) => id !== d.id))
                    }
                  />
                  <span dir="auto">{dateText(d.date)} — {d.description}</span>
                </label>
              ))}
            </fieldset>
          )}

          <div className="mt-4 flex flex-wrap items-end gap-2">
            <label className="text-sm text-slate-700">
              {t("workflows.filing.reference")}
              <input
                value={reference}
                onChange={(e) => setReference(e.target.value)}
                placeholder={t("workflows.filing.referencePlaceholder")}
                className="mt-1 block w-56 rounded-md border border-slate-300 px-2 py-1.5 text-sm"
                dir="ltr"
              />
            </label>
            <button type="button" onClick={markFiled} disabled={!checklist.ready || busy}
              className="rounded-lg bg-emerald-700 px-4 py-2 text-sm font-medium text-white disabled:opacity-50">
              {busy ? t("common.saving") : t("workflows.filing.markFiled")}
            </button>
          </div>
          {!checklist.ready && <p className="mt-2 text-xs text-red-700">{t("workflows.filing.fixErrorsFirst")}</p>}
        </>
      )}
    </section>
  );
}

export default FilingPanel;
