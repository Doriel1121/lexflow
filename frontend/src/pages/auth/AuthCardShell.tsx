import type { ReactNode } from "react";
import { Scale } from "lucide-react";
import { LegalFooterLinks } from "../../components/LegalFooterLinks";

/** Centered card layout shared by the small public auth pages. */
export function AuthCardShell({ title, description, children }: { title: string; description?: string; children: ReactNode }) {
  return (
    <div className="min-h-screen bg-slate-50 flex flex-col items-center justify-center p-4">
      <div className="mb-6 flex items-center gap-2">
        <div className="bg-primary p-2 rounded-lg">
          <Scale className="h-6 w-6 text-primary-foreground" aria-hidden="true" />
        </div>
        <span className="text-2xl font-serif font-bold text-slate-900">LexFlow</span>
      </div>
      <main className="w-full max-w-md bg-white rounded-2xl shadow-xl border border-slate-100 p-8">
        <h1 className="text-2xl font-bold text-slate-800 mb-2">{title}</h1>
        {description && <p className="text-sm text-slate-600 mb-6">{description}</p>}
        {children}
      </main>
      <LegalFooterLinks className="mt-6" />
    </div>
  );
}
