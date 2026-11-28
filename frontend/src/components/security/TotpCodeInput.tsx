import { useId } from "react";
import { normalizeMfaCode } from "../../lib/mfaLogin";

interface TotpCodeInputProps {
  label: string;
  value: string;
  onChange: (value: string) => void;
  hint?: string;
  autoFocus?: boolean;
  invalid?: boolean;
}

/** 6-digit authenticator code field (digits only, LTR, one-time-code autofill). */
export function TotpCodeInput({ label, value, onChange, hint, autoFocus, invalid }: TotpCodeInputProps) {
  const id = useId();
  const hintId = useId();
  return (
    <div>
      <label htmlFor={id} className="block text-xs font-medium text-slate-700 mb-1">
        {label}
      </label>
      <input
        id={id}
        type="text"
        dir="ltr"
        inputMode="numeric"
        autoComplete="one-time-code"
        maxLength={6}
        placeholder="123456"
        required
        autoFocus={autoFocus}
        aria-invalid={invalid ? true : undefined}
        aria-describedby={hint ? hintId : undefined}
        value={value}
        onChange={(e) => onChange(normalizeMfaCode(e.target.value, "totp"))}
        className="w-40 px-3 py-2 border border-slate-300 rounded-lg text-center font-mono tracking-[0.3em] focus:outline-none focus:ring-2 focus:ring-primary/30 focus:border-primary"
      />
      {hint && (
        <p id={hintId} className="mt-1 text-xs text-slate-500">
          {hint}
        </p>
      )}
    </div>
  );
}
