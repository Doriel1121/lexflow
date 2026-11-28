import React, { useState, useRef, useEffect, useId, useCallback } from "react";
import { Link } from "react-router-dom";
import {
  AlertTriangle,
  Bot,
  CheckCircle2,
  FileText,
  Loader2,
  Send,
  Sparkles,
  Square,
  User as UserIcon,
  X,
} from "lucide-react";
import { useTranslation } from "react-i18next";
import { askAIStream, AskStreamError, isAbortError } from "../../services/aiStream";
import type { Citation, LegalCitation } from "../../types";
import { getApiErrorDetail } from "../../lib/apiError";
import { FormattedAnswer } from "./FormattedAnswer";

interface Message {
  id: string;
  role: "user" | "assistant";
  content: string;
  citations?: Citation[];
  legalCitations?: LegalCitation[];
  error?: boolean;
  /** Deltas are still arriving. */
  streaming?: boolean;
  /** The user pressed Stop; content is partial. */
  stopped?: boolean;
}

interface AskAIProps {
  caseId?: number;
  documentIds?: number[];
  title?: string;
}

let messageSeq = 0;
const nextId = () => `${Date.now()}-${++messageSeq}`;

/** Link target that opens the document viewer at the cited page. */
export function citationHref(citation: Pick<Citation, "document_id" | "page">): string {
  const page = citation.page && citation.page > 0 ? `?page=${citation.page}` : "";
  return `/documents/${citation.document_id}${page}`;
}

function CitationChip({ citation }: { citation: Citation }) {
  const { t } = useTranslation();
  const label = (
    <>
      {t("askAI.citationDoc", { id: citation.document_id })}
      {citation.page ? (
        <span className="font-normal">| {t("askAI.citationPage", { page: citation.page })}</span>
      ) : null}
    </>
  );
  const hasQuote = !!citation.quote;
  const verifiedQuote = hasQuote && citation.verified === true;
  const title = hasQuote
    ? `${verifiedQuote ? t("askAI.quoteVerified") : t("askAI.quoteUnverified")}: “${citation.quote}”`
    : t("askAI.openAtPage");

  return (
    <Link
      to={citationHref(citation)}
      title={title}
      className={`inline-flex max-w-full items-center gap-1 rounded border px-2 py-0.5 text-xs font-bold shadow-xs transition-colors ${
        verifiedQuote
          ? "border-emerald-200 bg-emerald-50 text-emerald-800 hover:bg-emerald-100"
          : hasQuote
            ? "border-amber-200 bg-amber-50 text-amber-900 hover:bg-amber-100"
            : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
      }`}
    >
      {verifiedQuote ? (
        <CheckCircle2 className="h-3 w-3 shrink-0" aria-hidden="true" />
      ) : hasQuote ? (
        <AlertTriangle className="h-3 w-3 shrink-0" aria-hidden="true" />
      ) : (
        <FileText className="h-3 w-3 shrink-0" aria-hidden="true" />
      )}
      {label}
      {hasQuote && (
        <span className="sr-only">
          {verifiedQuote ? t("askAI.quoteVerified") : t("askAI.quoteUnverified")}: {citation.quote}
        </span>
      )}
    </Link>
  );
}

function LegalCitationList({ items }: { items: LegalCitation[] }) {
  const { t } = useTranslation();
  if (items.length === 0) return null;
  return (
    <div className="space-y-1 px-1">
      <p className="text-xs font-semibold text-slate-600">{t("askAI.legalReferences")}</p>
      <ul className="flex flex-wrap gap-1.5">
        {items.map((item, idx) => (
          <li
            key={`${item.text}-${idx}`}
            className={`inline-flex max-w-full items-start gap-1 rounded border px-2 py-1 text-xs ${
              item.verified
                ? "border-slate-200 bg-white text-slate-700"
                : "border-amber-300 bg-amber-50 text-amber-900"
            }`}
          >
            {item.verified ? (
              <CheckCircle2 className="mt-0.5 h-3 w-3 shrink-0 text-emerald-600" aria-hidden="true" />
            ) : (
              <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" aria-hidden="true" />
            )}
            <span>
              <span className="text-slate-500">
                {item.kind === "case" ? t("askAI.kindCase") : t("askAI.kindStatute")}:{" "}
              </span>
              <span dir="auto" className="font-medium">
                {item.text}
              </span>
              {!item.verified && <span className="ms-1 font-semibold">— {t("askAI.unverifiedReference")}</span>}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

const AskAI: React.FC<AskAIProps> = ({ caseId, documentIds, title }) => {
  const { t } = useTranslation();
  const heading = title ?? t("askAI.title");
  const [question, setQuestion] = useState("");
  const [messages, setMessages] = useState<Message[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const [isFocused, setIsFocused] = useState(false);
  const scrollRef = useRef<HTMLDivElement>(null);
  const abortRef = useRef<AbortController | null>(null);
  const pendingDeltaRef = useRef<{ id: string; text: string } | null>(null);
  const frameRef = useRef<number | null>(null);
  const inputId = useId();

  const updateMessage = useCallback((id: string, patch: (m: Message) => Partial<Message>) => {
    setMessages((prev) => prev.map((m) => (m.id === id ? { ...m, ...patch(m) } : m)));
  }, []);

  /** Apply buffered deltas at most once per animation frame. */
  const flushDeltas = useCallback(() => {
    frameRef.current = null;
    const pending = pendingDeltaRef.current;
    if (!pending || !pending.text) return;
    pendingDeltaRef.current = { id: pending.id, text: "" };
    updateMessage(pending.id, (m) => ({ content: m.content + pending.text }));
  }, [updateMessage]);

  // Abort an in-flight answer when the panel unmounts.
  useEffect(
    () => () => {
      abortRef.current?.abort();
      if (frameRef.current !== null) cancelAnimationFrame(frameRef.current);
    },
    [],
  );

  // Auto-scroll to bottom when messages change
  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [messages, isLoading]);

  const handleAsk = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!question.trim() || isLoading) return;

    const userQuestion = question.trim();
    const assistantId = nextId();
    const controller = new AbortController();
    abortRef.current = controller;

    setMessages((prev) => [
      ...prev,
      { id: nextId(), role: "user", content: userQuestion },
      { id: assistantId, role: "assistant", content: "", streaming: true },
    ]);
    setQuestion("");
    setIsLoading(true);
    pendingDeltaRef.current = { id: assistantId, text: "" };

    try {
      const res = await askAIStream(
        { question: userQuestion, case_id: caseId, document_ids: documentIds, top_k: 8 },
        {
          signal: controller.signal,
          onDelta: (text) => {
            const pending = pendingDeltaRef.current;
            if (!pending || pending.id !== assistantId) return;
            pending.text += text;
            if (frameRef.current === null) frameRef.current = requestAnimationFrame(flushDeltas);
          },
          onFallback: () => {
            // The non-streaming answer replaces any partial text.
            pendingDeltaRef.current = { id: assistantId, text: "" };
            updateMessage(assistantId, () => ({ content: "" }));
          },
        },
      );
      if (frameRef.current !== null) cancelAnimationFrame(frameRef.current);
      frameRef.current = null;
      pendingDeltaRef.current = null;
      // The final `done` answer is authoritative.
      updateMessage(assistantId, () => ({
        content: res.answer,
        citations: res.citations,
        legalCitations: res.legal_citations ?? [],
        streaming: false,
      }));
    } catch (err) {
      if (frameRef.current !== null) cancelAnimationFrame(frameRef.current);
      frameRef.current = null;
      const pending = pendingDeltaRef.current;
      pendingDeltaRef.current = null;

      if (isAbortError(err)) {
        updateMessage(assistantId, (m) => ({
          content: m.content + (pending?.id === assistantId ? pending.text : ""),
          streaming: false,
          stopped: true,
        }));
      } else {
        console.error("Ask AI failed:", err);
        let message: string;
        if (err instanceof AskStreamError) {
          message =
            err.status === 429
              ? err.retryAfter
                ? t("askAI.rateLimited", { seconds: err.retryAfter })
                : t("askAI.rateLimitedGeneric")
              : err.status === 401 || err.status === 403
                ? t("askAI.error")
                : err.message || t("askAI.error");
        } else if ((err as { code?: string })?.code === "ECONNABORTED") {
          message = t("askAI.timeout");
        } else {
          message = getApiErrorDetail(err) || t("askAI.error");
        }
        updateMessage(assistantId, () => ({ content: message, error: true, streaming: false }));
      }
    } finally {
      if (abortRef.current === controller) abortRef.current = null;
      setIsLoading(false);
    }
  };

  const stop = () => abortRef.current?.abort();

  const clearHistory = () => {
    abortRef.current?.abort();
    setMessages([]);
    setIsFocused(false);
  };

  const hasHistory = messages.length > 0;

  return (
    <div
      className={`bg-white border border-primary-100 rounded-2xl shadow-sm transition-all duration-300 overflow-hidden flex flex-col ${isFocused || hasHistory ? "ring-2 ring-primary-500/10" : "hover:border-primary-200"}`}
    >
      {/* Header */}
      {(hasHistory || isFocused) && (
        <div className="px-4 py-3 border-b border-slate-50 flex items-center justify-between bg-slate-50/50 shrink-0">
          <div className="flex items-center gap-2">
            <Bot className="h-4 w-4 text-primary-600" aria-hidden="true" />
            <h2 className="text-xs font-bold text-slate-600 uppercase tracking-widest">{heading}</h2>
          </div>
          {hasHistory && (
            <button
              type="button"
              onClick={clearHistory}
              className="text-xs font-bold text-slate-600 hover:text-red-700 uppercase tracking-tight transition-colors flex items-center gap-1"
            >
              <X className="h-3 w-3" aria-hidden="true" /> {t("askAI.clear")}
            </button>
          )}
        </div>
      )}

      {/* Chat Messages */}
      {hasHistory && (
        <div
          ref={scrollRef}
          className="flex-1 p-4 overflow-y-auto max-h-[500px] space-y-6 bg-white scroll-smooth"
          aria-live="polite"
          aria-busy={isLoading}
        >
          {messages.map((msg) => {
            const waiting = msg.role === "assistant" && msg.streaming && !msg.content;
            const completedAnswer = msg.role === "assistant" && !msg.error && !msg.streaming && !!msg.content;
            return (
              <div key={msg.id} className={`flex gap-3 ${msg.role === "user" ? "justify-end" : "justify-start"}`}>
                {msg.role === "assistant" && (
                  <div className="h-8 w-8 rounded-full bg-primary-50 flex items-center justify-center shrink-0 border border-primary-100">
                    <Bot className="h-4 w-4 text-primary-600" aria-hidden="true" />
                  </div>
                )}

                <div className="max-w-[85%] min-w-0 space-y-2">
                  {waiting ? (
                    <div
                      className="bg-slate-50 border border-slate-100 rounded-2xl rounded-ss-none px-4 py-3 flex items-center gap-2 animate-pulse"
                      role="status"
                    >
                      <Loader2 className="h-3 w-3 animate-spin text-primary-500" aria-hidden="true" />
                      <span className="text-xs font-medium text-slate-600 italic">{t("askAI.thinking")}</span>
                    </div>
                  ) : (
                    <div
                      dir="auto"
                      className={`rounded-2xl px-4 py-3 text-sm leading-relaxed break-words ${
                        msg.role === "user"
                          ? "bg-primary-600 text-white rounded-se-none shadow-md shadow-primary-100 font-medium whitespace-pre-wrap"
                          : msg.error
                            ? "bg-red-50 text-red-700 border border-red-100 rounded-ss-none whitespace-pre-wrap"
                            : "bg-slate-50 text-slate-800 border border-slate-100 rounded-ss-none text-base"
                      }`}
                    >
                      <span className="sr-only">{msg.role === "user" ? t("askAI.you") : t("askAI.assistant")}: </span>
                      {msg.role === "assistant" && !msg.error ? (
                        <FormattedAnswer
                          text={msg.content}
                          trailing={
                            msg.streaming ? (
                              <span
                                className="ms-0.5 inline-block h-4 w-1.5 animate-pulse bg-slate-400 align-middle"
                                aria-hidden="true"
                              />
                            ) : undefined
                          }
                        />
                      ) : (
                        msg.content
                      )}
                    </div>
                  )}

                  {msg.stopped && (
                    <p className="px-1 text-xs italic text-slate-500">{t("askAI.stopped")}</p>
                  )}

                  {msg.citations && msg.citations.length > 0 && (
                    <div className="flex flex-wrap gap-1.5 px-1">
                      {msg.citations.map((cit, idx) => (
                        <CitationChip key={`${cit.document_id}-${cit.page ?? 0}-${idx}`} citation={cit} />
                      ))}
                    </div>
                  )}

                  {msg.legalCitations && <LegalCitationList items={msg.legalCitations} />}

                  {(completedAnswer || msg.stopped) && (
                    <p className="flex items-center gap-1 px-1 text-xs text-slate-500">
                      <Sparkles className="h-3 w-3 shrink-0" aria-hidden="true" />
                      {t("askAI.aiGeneratedNotice")}
                    </p>
                  )}
                </div>

                {msg.role === "user" && (
                  <div className="h-8 w-8 rounded-full bg-slate-100 flex items-center justify-center shrink-0 border border-slate-200">
                    <UserIcon className="h-4 w-4 text-slate-600" aria-hidden="true" />
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      {/* Input Area */}
      <div className={`p-2 shrink-0 ${hasHistory ? "border-t border-slate-50 bg-slate-50/30" : ""}`}>
        <form onSubmit={handleAsk} className="relative flex items-end gap-2">
          {!isFocused && !question && !hasHistory && (
            <div
              className="absolute start-4 end-14 top-1/2 -translate-y-1/2 pointer-events-none flex items-center gap-2 text-slate-500 overflow-hidden"
              aria-hidden="true"
            >
              <Sparkles className="h-4 w-4 text-primary-500 shrink-0" />
              <span className="text-sm font-medium truncate">{t("askAI.placeholder")}</span>
            </div>
          )}

          <label htmlFor={inputId} className="sr-only">
            {t("askAI.placeholder")}
          </label>
          <textarea
            id={inputId}
            dir="auto"
            value={question}
            onFocus={() => setIsFocused(true)}
            onBlur={() => !question && !hasHistory && setIsFocused(false)}
            onChange={(e) => setQuestion(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                handleAsk(e);
              }
            }}
            className={`w-full ps-4 pe-12 py-3 bg-slate-50/50 border-none rounded-xl focus:bg-white focus:ring-0 outline-none resize-none transition-all text-sm font-medium ${isFocused || hasHistory ? "min-h-[60px]" : "min-h-[48px]"}`}
            disabled={isLoading}
          />

          {isLoading ? (
            <button
              type="button"
              onClick={stop}
              aria-label={t("askAI.stop")}
              title={t("askAI.stop")}
              className="absolute end-2 bottom-2 p-2 rounded-lg transition-all shadow-sm bg-slate-800 text-white hover:bg-slate-900"
            >
              <Square className="h-4 w-4 fill-current" aria-hidden="true" />
            </button>
          ) : (
            <button
              type="submit"
              disabled={!question.trim()}
              aria-label={t("askAI.send")}
              className={`absolute end-2 bottom-2 p-2 rounded-lg transition-all shadow-sm ${question.trim() ? "bg-primary-600 text-white hover:bg-primary-700" : "bg-slate-100 text-slate-500"}`}
            >
              <Send className="h-4 w-4 rtl:-scale-x-100" aria-hidden="true" />
            </button>
          )}
        </form>
      </div>
    </div>
  );
};

export default AskAI;
