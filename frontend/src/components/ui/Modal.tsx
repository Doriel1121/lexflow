import { useId, type ReactNode } from "react";
import { X } from "lucide-react";
import { useTranslation } from "react-i18next";
import { useDialogA11y } from "../../hooks/useDialogA11y";
import { cn } from "../../lib/utils";

export interface ModalProps {
  open: boolean;
  onClose: () => void;
  /** Visible dialog title; also used as the accessible name (aria-labelledby). */
  title: ReactNode;
  /** Optional description under the title (aria-describedby). */
  description?: ReactNode;
  children?: ReactNode;
  /** Footer row (buttons). Rendered below the body. */
  footer?: ReactNode;
  /** Tailwind max-width class for the panel. */
  size?: "sm" | "md" | "lg" | "xl" | "2xl";
  /** "alertdialog" for destructive confirmations. */
  role?: "dialog" | "alertdialog";
  /** Close when the backdrop is clicked (default true). */
  closeOnBackdrop?: boolean;
  /** Hide the X button in the header (default false). */
  hideCloseButton?: boolean;
  /** Extra classes for the panel. */
  className?: string;
  /** Extra classes for the body wrapper. */
  bodyClassName?: string;
}

const SIZE: Record<NonNullable<ModalProps["size"]>, string> = {
  sm: "max-w-sm",
  md: "max-w-md",
  lg: "max-w-lg",
  xl: "max-w-xl",
  "2xl": "max-w-2xl",
};

/**
 * Accessible modal dialog: role="dialog" + aria-modal, labelled by its title,
 * focus moved inside and trapped (Tab / Shift+Tab), Escape closes, focus is
 * restored to the opener on close. Renders nothing when `open` is false.
 */
export function Modal({
  open,
  onClose,
  title,
  description,
  children,
  footer,
  size = "md",
  role = "dialog",
  closeOnBackdrop = true,
  hideCloseButton = false,
  className,
  bodyClassName,
}: ModalProps) {
  const { t } = useTranslation();
  const titleId = useId();
  const descId = useId();
  const panelRef = useDialogA11y<HTMLDivElement>(open, onClose);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 backdrop-blur-sm p-4"
      onMouseDown={(e) => {
        if (closeOnBackdrop && e.target === e.currentTarget) onClose();
      }}
    >
      <div
        ref={panelRef}
        role={role}
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={description ? descId : undefined}
        tabIndex={-1}
        className={cn(
          "w-full max-h-[90vh] overflow-y-auto rounded-2xl bg-white shadow-xl focus:outline-none",
          SIZE[size],
          className,
        )}
      >
        <div className="flex items-start justify-between gap-4 border-b border-slate-100 px-6 py-4">
          <div className="min-w-0">
            <h2 id={titleId} className="text-lg font-bold text-slate-800">
              {title}
            </h2>
            {description && (
              <p id={descId} className="mt-1 text-sm text-slate-600">
                {description}
              </p>
            )}
          </div>
          {!hideCloseButton && (
            <button
              type="button"
              onClick={onClose}
              aria-label={t("common.close")}
              className="shrink-0 rounded-lg p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-700"
            >
              <X className="h-5 w-5" aria-hidden="true" />
            </button>
          )}
        </div>
        <div className={cn("px-6 py-4", bodyClassName)}>{children}</div>
        {footer && (
          <div className="flex flex-wrap items-center justify-end gap-2 border-t border-slate-100 px-6 py-4">
            {footer}
          </div>
        )}
      </div>
    </div>
  );
}

export default Modal;
