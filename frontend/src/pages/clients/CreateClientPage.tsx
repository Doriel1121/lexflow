import React, { useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate, Link } from "react-router-dom";
import { ArrowLeft, ShieldAlert, ShieldCheck, ShieldQuestion } from "lucide-react";
import { EntityVerification, type EntityCheck } from "../../components/cases/EntityVerification";
import { clientsService, ClientCreate } from "../../services/clients";
import { getApiErrorMessage } from "../../lib/apiError";

/** A new client. The risk check is shown honestly: not checked, no risk found, or high risk. */
export const CreateClientPage: React.FC = () => {
  const navigate = useNavigate();
  const { t } = useTranslation();
  const [formData, setFormData] = useState<ClientCreate>({
    name: "",
    contact_person: "",
    contact_email: "",
    phone_number: "",
    address: "",
    is_high_risk: false,
    risk_notes: "",
  });
  const [checked, setChecked] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const { name, value } = e.target;
    setFormData((prev) => ({ ...prev, [name]: value }));
  };

  const handleEntityVerified = (check: EntityCheck) => {
    setChecked(true);
    setFormData((prev) => ({
      ...prev,
      name: check.name || prev.name,
      address: check.address || prev.address,
      is_high_risk: check.isHighRisk,
      risk_notes: check.riskNotes,
    }));
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!formData.name.trim()) {
      setError(t("clients.form.nameRequired"));
      return;
    }
    setLoading(true);
    setError(null);
    try {
      await clientsService.createClient(formData);
      navigate("/clients");
    } catch (err) {
      setError(getApiErrorMessage(err, t("clients.form.failed")));
      setLoading(false);
    }
  };

  const field = (name: keyof ClientCreate, label: string, props: React.InputHTMLAttributes<HTMLInputElement> = {}) => (
    <div>
      <label htmlFor={`client-${name}`} className="block text-slate-700 text-sm font-semibold mb-1.5">
        {label}
      </label>
      <input
        id={`client-${name}`}
        name={name}
        value={String(formData[name] ?? "")}
        onChange={handleChange}
        className="w-full px-3 py-2 border border-slate-200 rounded-lg focus:outline-none focus:border-primary text-sm"
        dir="auto"
        {...props}
      />
    </div>
  );

  return (
    <div className="p-4 max-w-2xl mx-auto py-8">
      <div className="mb-6">
        <Link to="/clients" className="text-primary hover:underline text-sm font-medium inline-flex items-center gap-1">
          <ArrowLeft className="h-4 w-4 rtl:rotate-180" aria-hidden="true" />
          {t("clients.form.back")}
        </Link>
      </div>

      <div className="mb-8">
        <h1 className="text-3xl font-serif font-bold text-slate-800 tracking-tight">{t("clients.form.title")}</h1>
        <p className="text-slate-500 mt-2">{t("clients.form.subtitle")}</p>
      </div>

      {error && (
        <div className="bg-red-50 border border-red-200 text-red-700 px-4 py-3 rounded-xl mb-6 text-sm flex items-center gap-2" role="alert">
          <ShieldAlert className="h-4 w-4 shrink-0" aria-hidden="true" />
          {error}
        </div>
      )}

      <EntityVerification onVerified={handleEntityVerified} />

      <form onSubmit={handleSubmit} className="bg-white border border-slate-200 rounded-xl shadow-sm p-6 mt-6 space-y-5">
        <div className="flex flex-wrap items-center gap-3 p-3 rounded-lg bg-slate-50 border border-slate-100">
          <span className="text-sm font-medium text-slate-700">{t("clients.form.riskLabel")}</span>
          {!checked ? (
            <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold bg-slate-100 text-slate-700">
              <ShieldQuestion className="h-3.5 w-3.5" aria-hidden="true" /> {t("clients.form.notChecked")}
            </span>
          ) : formData.is_high_risk ? (
            <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold bg-red-100 text-red-700">
              <ShieldAlert className="h-3.5 w-3.5" aria-hidden="true" /> {t("clients.form.highRisk")}
            </span>
          ) : (
            <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold bg-emerald-100 text-emerald-700">
              <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" /> {t("clients.form.cleared")}
            </span>
          )}
        </div>

        {formData.risk_notes && (
          <div className="text-xs text-slate-600 bg-slate-50 p-3 rounded-lg border border-slate-200" dir="auto">
            <strong>{t("clients.form.notes")}:</strong> {formData.risk_notes}
          </div>
        )}

        {field("name", `${t("clients.officialEntityName")} *`, { required: true, placeholder: t("clients.entityNamePlaceholder") })}

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
          {field("contact_person", t("clients.primaryContact"), { placeholder: t("clients.contactNamePlaceholder") })}
          {field("contact_email", t("clients.contactEmail"), { type: "email", placeholder: t("clients.emailPlaceholder") })}
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
          {field("phone_number", t("clients.phoneNumber"), { type: "tel", placeholder: t("clients.phonePlaceholder") })}
          {field("address", t("clients.registeredAddress"), { placeholder: t("clients.addressPlaceholder") })}
        </div>

        <div className="pt-4 flex items-center justify-end gap-3 border-t border-slate-100">
          <Link to="/clients" className="px-4 py-2 text-sm font-medium text-slate-600 hover:text-slate-900 transition-colors">
            {t("common.cancel")}
          </Link>
          <button
            type="submit"
            disabled={loading}
            className="bg-primary hover:bg-primary/90 text-white font-semibold py-2 px-5 rounded-lg transition-colors disabled:opacity-50"
          >
            {loading ? t("clients.form.saving") : t("clients.form.save")}
          </button>
        </div>
      </form>
    </div>
  );
};
