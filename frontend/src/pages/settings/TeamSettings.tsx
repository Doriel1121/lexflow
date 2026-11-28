import { useEffect, useState } from "react";
import { Users, Mail, UserPlus, Loader2, Copy, Check } from "lucide-react";
import { useTranslation } from "react-i18next";
import api from "../../services/api";
import { getApiErrorMessage } from "../../lib/apiError";

interface InviteResponse {
  message?: string;
  invite_link?: string;
  email_sent?: boolean;
}

interface TeamMember {
  id: number;
  email: string;
  full_name: string;
  role: string;
  is_active: boolean;
}

export default function TeamSettings() {
  const { t } = useTranslation();
  const [members, setMembers] = useState<TeamMember[]>([]);
  const [loading, setLoading] = useState(true);
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState("lawyer");
  const [isInviting, setIsInviting] = useState(false);
  const [inviteMessage, setInviteMessage] = useState<{
    type: "success" | "error" | "warning";
    text: string;
  } | null>(null);
  /** Shown when the backend could not email the invite (email_sent === false). */
  const [manualInviteLink, setManualInviteLink] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    fetchTeamMembers();
  }, []);

  const fetchTeamMembers = async () => {
    try {
      setLoading(true);
      // First get current user to retrieve organization ID
      const meRes = await api.get("/v1/users/me");
      const orgId = meRes.data.organization_id;

      if (!orgId) {
        console.error("Current user has no organization");
        setMembers([]);
        return;
      }

      // Fetch members of the current organization only
      const res = await api.get(`/v1/organizations/${orgId}/members`);
      setMembers(res.data);
    } catch (err) {
      console.error("Failed to load team", err);
      setMembers([]);
    } finally {
      setLoading(false);
    }
  };

  const handleInvite = async (e: React.FormEvent) => {
    e.preventDefault();
    setIsInviting(true);
    setInviteMessage(null);
    setManualInviteLink(null);
    setCopied(false);
    try {
      const res = await api.post<InviteResponse>("/v1/invitations", {
        email: inviteEmail,
        role: inviteRole,
      });
      if (res.data?.email_sent === false && res.data.invite_link) {
        setManualInviteLink(res.data.invite_link);
        setInviteMessage({
          type: "warning",
          text: t("team.inviteEmailNotSent", { email: inviteEmail }),
        });
      } else {
        setInviteMessage({
          type: "success",
          text: t("team.inviteSent", { email: inviteEmail }),
        });
      }
      setInviteEmail("");
    } catch (err) {
      setInviteMessage({
        type: "error",
        text: getApiErrorMessage(err, t("team.inviteFailed")),
      });
    } finally {
      setIsInviting(false);
    }
  };

  const copyInviteLink = async () => {
    if (!manualInviteLink) return;
    try {
      await navigator.clipboard.writeText(manualInviteLink);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      // Clipboard blocked: the link stays selectable in the input.
    }
  };

  return (
    <div className="max-w-4xl mx-auto space-y-8">
      <div>
        <h1 className="text-3xl font-serif font-bold text-slate-800 tracking-tight">
          {t("team.title")}
        </h1>
        <p className="text-muted-foreground mt-1">{t("team.subtitle")}</p>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-3 gap-8">
        {/* INVITE FORM */}
        <div className="md:col-span-1 space-y-6">
          <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm">
            <h2 className="text-lg font-semibold text-slate-800 mb-4 flex items-center gap-2">
              <UserPlus className="h-5 w-5 text-purple-600" aria-hidden="true" />
              {t("team.inviteTeammate")}
            </h2>

            <form onSubmit={handleInvite} className="space-y-4">
              <div>
                <label htmlFor="invite-email" className="block text-sm font-medium text-slate-700 mb-1">
                  {t("team.emailAddress")}
                </label>
                <div className="relative">
                  <Mail className="absolute start-3 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-500" aria-hidden="true" />
                  <input
                    id="invite-email"
                    type="email"
                    dir="ltr"
                    required
                    value={inviteEmail}
                    onChange={(e) => setInviteEmail(e.target.value)}
                    className="w-full ps-9 pe-3 py-2 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-purple-500/20 focus:border-purple-500"
                    placeholder={t("team.emailPlaceholder")}
                  />
                </div>
              </div>

              <div>
                <label htmlFor="invite-role" className="block text-sm font-medium text-slate-700 mb-1">
                  {t("team.role")}
                </label>
                <select
                  id="invite-role"
                  value={inviteRole}
                  onChange={(e) => setInviteRole(e.target.value)}
                  className="w-full px-3 py-2 border border-slate-200 rounded-lg text-sm bg-white focus:outline-none focus:ring-2 focus:ring-purple-500/20 focus:border-purple-500"
                >
                  <option value="lawyer">{t("team.roles.lawyer")}</option>
                  <option value="assistant">{t("team.roles.assistant")}</option>
                  <option value="viewer">{t("team.roles.viewer")}</option>
                  <option value="org_admin">{t("team.roles.orgAdmin")}</option>
                </select>
              </div>

              {inviteMessage && (
                <div
                  role={inviteMessage.type === "error" ? "alert" : "status"}
                  className={`p-3 rounded-lg text-sm ${
                    inviteMessage.type === "success"
                      ? "bg-emerald-50 text-emerald-800 border border-emerald-200"
                      : inviteMessage.type === "warning"
                        ? "bg-amber-50 text-amber-900 border border-amber-200"
                        : "bg-red-50 text-red-700 border border-red-200"
                  }`}
                >
                  {inviteMessage.text}
                </div>
              )}

              {manualInviteLink && (
                <div className="space-y-1">
                  <label htmlFor="manual-invite-link" className="block text-xs font-medium text-slate-700">
                    {t("team.inviteLinkLabel")}
                  </label>
                  <div className="flex gap-2">
                    <input
                      id="manual-invite-link"
                      readOnly
                      dir="ltr"
                      value={manualInviteLink}
                      onFocus={(e) => e.currentTarget.select()}
                      className="min-w-0 flex-1 px-2 py-1.5 border border-slate-300 rounded-lg text-xs bg-slate-50 font-mono"
                    />
                    <button
                      type="button"
                      onClick={copyInviteLink}
                      className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-slate-300 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                    >
                      {copied ? <Check className="h-3.5 w-3.5" aria-hidden="true" /> : <Copy className="h-3.5 w-3.5" aria-hidden="true" />}
                      {copied ? t("team.copied") : t("team.copyLink")}
                    </button>
                  </div>
                </div>
              )}

              <button
                type="submit"
                disabled={isInviting || !inviteEmail}
                className="w-full flex items-center justify-center gap-2 py-2 bg-purple-600 hover:bg-purple-700 text-white rounded-lg font-medium transition-colors disabled:opacity-50"
              >
                {isInviting ? (
                  <Loader2 className="h-4 w-4 animate-spin" aria-label={t("common.loading")} />
                ) : (
                  t("team.sendInvitation")
                )}
              </button>
            </form>
          </div>
        </div>

        {/* TEAM DIRECTORY */}
        <div className="md:col-span-2 space-y-6">
          <div className="bg-white border border-slate-200 rounded-xl shadow-sm overflow-hidden">
            <div className="p-4 border-b border-slate-200 bg-slate-50 flex items-center justify-between">
              <h2 className="text-sm font-semibold text-slate-700 uppercase tracking-wider flex items-center gap-2">
                <Users className="h-4 w-4" aria-hidden="true" />
                {t("team.activeMembers")}
              </h2>
              <span className="bg-white px-2.5 py-1 rounded-full text-xs font-medium text-slate-600 border border-slate-200 shadow-sm">
                {t("team.usersCount", { count: members.length })}
              </span>
            </div>

            <div className="divide-y divide-slate-100">
              {loading ? (
                <div className="p-12 text-center text-slate-600 flex flex-col items-center justify-center" role="status">
                  <Loader2 className="h-8 w-8 animate-spin mb-4 text-purple-600" aria-hidden="true" />
                  {t("team.loading")}
                </div>
              ) : members.length === 0 ? (
                <div className="p-12 text-center text-slate-600">
                  {t("team.noMembers")}
                </div>
              ) : (
                members.map((member) => (
                  <div
                    key={member.id}
                    className="p-4 flex items-center justify-between hover:bg-slate-50 transition-colors"
                  >
                    <div className="flex items-center gap-4">
                      <div className="h-10 w-10 rounded-full bg-gradient-to-br from-purple-100 to-blue-100 flex items-center justify-center font-bold text-purple-700 border border-purple-200">
                        {member.full_name
                          ? member.full_name.charAt(0).toUpperCase()
                          : member.email.charAt(0).toUpperCase()}
                      </div>
                      <div>
                        <p className="font-semibold text-slate-800">
                          {member.full_name || t("team.pendingUser")}
                        </p>
                        <p className="text-sm text-slate-600" dir="ltr">{member.email}</p>
                      </div>
                    </div>

                    <div className="flex items-center gap-3">
                      <span className="inline-flex items-center px-2.5 py-1 rounded-full text-xs font-medium bg-slate-100 text-slate-600 border border-slate-200">
                        {t(`roles.${member.role.toLowerCase()}`, { defaultValue: member.role.replace("_", " ") })}
                      </span>
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
