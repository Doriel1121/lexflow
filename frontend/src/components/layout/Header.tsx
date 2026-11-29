import React, { useState, useRef, useEffect } from "react";
import { Search, Plus, LogOut, Settings, ChevronDown, Menu } from "lucide-react";
import { NotificationDropdown } from "../Notifications/NotificationDropdown";
import { useAuth } from "../../context/AuthContext";
import { usePermissions } from "../../hooks/usePermissions";
import { useNavigate } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { LanguageSwitcher } from "../LanguageSwitcher";

export function Header({ onMenuClick }: { onMenuClick?: () => void }) {
  const { user, logout } = useAuth();
  const { canWrite } = usePermissions();
  const navigate = useNavigate();
  const { t } = useTranslation();
  const [showUserMenu, setShowUserMenu] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const handleClickOutside = (event: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(event.target as Node)) {
        setShowUserMenu(false);
      }
    };
    document.addEventListener("mousedown", handleClickOutside);
    return () => document.removeEventListener("mousedown", handleClickOutside);
  }, []);

  const getInitials = (name: string) =>
    name
      .split(" ")
      .map((n) => n[0])
      .join("")
      .toUpperCase()
      .slice(0, 2);

  const handleSearch = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter" && searchQuery.trim()) {
      navigate(`/search?q=${encodeURIComponent(searchQuery.trim())}`);
    }
  };

  const roleLabel = user?.role
    ? t(`roles.${user.role}`, {
        defaultValue: user.role.charAt(0).toUpperCase() + user.role.slice(1).replace("_", " "),
      })
    : "";

  const roleColor: Record<string, string> = {
    admin: "text-purple-600",
    ADMIN: "text-purple-600",
    org_admin: "text-indigo-600",
    ORG_ADMIN: "text-indigo-600",
    lawyer: "text-blue-600",
    LAWYER: "text-blue-600",
    assistant: "text-green-600",
    ASSISTANT: "text-green-600",
  };

  return (
    <header className="h-14 bg-white border-b border-slate-100 sticky top-0 z-30 flex items-center justify-between gap-2 px-3 sm:px-6 shadow-sm">
      {onMenuClick && (
        <button
          type="button"
          onClick={onMenuClick}
          aria-label={t("nav.openMenu")}
          aria-controls="app-sidebar"
          className="lg:hidden p-2 -ms-1 rounded-lg text-slate-700 hover:bg-slate-100"
        >
          <Menu className="h-5 w-5" aria-hidden="true" />
        </button>
      )}
      {/* Search */}
      <div className="flex items-center flex-1 max-w-xs sm:max-w-sm md:w-80 md:flex-none">
        <div className="relative w-full" role="search">
          <label htmlFor="header-search" className="sr-only">
            {t("header.searchPlaceholder")}
          </label>
          <Search className="absolute start-3 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-slate-500" aria-hidden="true" />
          <input
            id="header-search"
            type="search"
            placeholder={t("header.searchPlaceholder")}
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            onKeyDown={handleSearch}
            className="w-full ps-9 pe-4 py-1.5 bg-slate-50 border border-slate-200 focus:bg-white focus:border-slate-300 rounded-lg text-sm outline-none transition-all duration-200 placeholder:text-slate-500"
          />
        </div>
      </div>

      {/* Right actions */}
      <div className="flex items-center gap-2">
        {canWrite && (
          <button
            type="button"
            onClick={() => navigate("/cases?newCase=true")}
            aria-label={t("header.newCase")}
            className="flex shrink-0 items-center gap-1.5 whitespace-nowrap bg-slate-900 text-white px-2.5 sm:px-3.5 py-1.5 rounded-lg text-sm font-medium hover:bg-slate-800 transition-colors"
          >
            <Plus className="h-3.5 w-3.5" aria-hidden="true" />
            <span className="hidden sm:inline">{t("header.newCase")}</span>
          </button>
        )}

        <NotificationDropdown />
        <LanguageSwitcher />

        <div className="hidden sm:block w-px h-5 bg-slate-200 mx-1" aria-hidden="true" />

        {/* User Menu */}
        <div className="relative" ref={menuRef}>
          <button
            type="button"
            onClick={() => setShowUserMenu(!showUserMenu)}
            aria-haspopup="menu"
            aria-expanded={showUserMenu}
            aria-label={t("header.userMenu")}
            className="flex items-center gap-2 hover:bg-slate-50 px-2 py-1.5 rounded-lg transition-colors"
          >
            <div className="h-7 w-7 bg-slate-800 rounded-full flex items-center justify-center text-white font-bold text-xs">
              {user ? getInitials(user.name) : "U"}
            </div>
            <div className="hidden md:flex flex-col items-start leading-none">
              <span className="text-sm font-semibold text-slate-800 whitespace-nowrap">
                {user?.name ?? ""}
              </span>
              <span
                className={`text-xs font-medium mt-0.5 ${roleColor[user?.role ?? ""] ?? "text-slate-500"}`}
              >
                {roleLabel}
              </span>
            </div>
            <ChevronDown
              aria-hidden="true"
              className={`h-3.5 w-3.5 text-slate-500 transition-transform ${showUserMenu ? "rotate-180" : ""}`}
            />
          </button>

          {showUserMenu && (
            <div className="absolute end-0 top-full mt-1.5 w-56 bg-white border border-slate-200 rounded-xl shadow-lg overflow-hidden z-50">
              <div className="px-4 py-3 border-b border-slate-100">
                <p className="text-sm font-semibold text-slate-800">
                  {user?.name}
                </p>
                <p className="text-xs text-slate-500 mt-0.5 truncate">
                  {user?.email}
                </p>
              </div>
              <div className="py-1">
                <button
                  onClick={() => {
                    navigate("/settings");
                    setShowUserMenu(false);
                  }}
                  className="w-full flex items-center gap-3 px-4 py-2 text-sm text-slate-700 hover:bg-slate-50 transition-colors"
                >
                  <Settings className="h-4 w-4 text-slate-500" aria-hidden="true" />
                  {t("settings.title")}
                </button>
              </div>
              <div className="border-t border-slate-100 py-1">
                <button
                  onClick={() => {
                    setShowUserMenu(false);
                    void logout();
                  }}
                  className="w-full flex items-center gap-3 px-4 py-2 text-sm text-red-600 hover:bg-red-50 transition-colors"
                >
                  <LogOut className="h-4 w-4" aria-hidden="true" />
                  {t("nav.signOut")}
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
    </header>
  );
}
