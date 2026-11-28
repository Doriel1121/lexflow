import { useState, useRef, useEffect } from 'react';
import { Bell, Check } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { useNotifications, Notification } from '../../context/NotificationContext';
import { useNavigate } from 'react-router-dom';
import { formatRelativeIL } from '../../lib/datetime';

export function NotificationDropdown() {
  const [isOpen, setIsOpen] = useState(false);
  const dropdownRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const { notifications, unreadCount, markAsRead, markAllAsRead } = useNotifications();
  const navigate = useNavigate();
  const { t, i18n } = useTranslation();

  // Close on outside click / Escape
  useEffect(() => {
    if (!isOpen) return;
    const handleClickOutside = (event: MouseEvent) => {
      if (dropdownRef.current && !dropdownRef.current.contains(event.target as Node)) {
        setIsOpen(false);
      }
    };
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setIsOpen(false);
        buttonRef.current?.focus();
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    document.addEventListener('keydown', handleKey);
    return () => {
      document.removeEventListener('mousedown', handleClickOutside);
      document.removeEventListener('keydown', handleKey);
    };
  }, [isOpen]);

  const handleNotificationClick = (notification: Notification) => {
    if (!notification.read) {
      markAsRead(notification.id);
    }
    setIsOpen(false);
    // Only follow in-app links.
    if (notification.link && notification.link.startsWith('/') && !notification.link.startsWith('//')) {
      navigate(notification.link);
    } else if (notification.source_type === 'case' && notification.source_id) {
      navigate(`/cases/${notification.source_id}`);
    } else if (notification.source_type === 'document' && notification.source_id) {
      navigate(`/documents/${notification.source_id}`);
    }
  };

  const badge = unreadCount > 99 ? '99+' : String(unreadCount);

  return (
    <div className="relative" ref={dropdownRef}>
      <button
        ref={buttonRef}
        type="button"
        onClick={() => setIsOpen(!isOpen)}
        aria-haspopup="true"
        aria-expanded={isOpen}
        aria-controls="notifications-panel"
        aria-label={
          unreadCount > 0
            ? t('notifications.bellLabelUnread', { count: unreadCount })
            : t('notifications.title')
        }
        className="relative p-2 text-slate-600 hover:bg-muted rounded-full transition-colors flex items-center justify-center"
      >
        <Bell className="h-5 w-5" aria-hidden="true" />
        {unreadCount > 0 && (
          <span
            aria-hidden="true"
            className="absolute top-0 end-0 flex min-w-[18px] h-[18px] items-center justify-center rounded-full bg-red-600 px-1 text-xs font-bold text-white border-2 border-white shadow-sm"
          >
            {badge}
          </span>
        )}
      </button>

      {isOpen && (
        <div
          id="notifications-panel"
          role="region"
          aria-label={t('notifications.title')}
          className="absolute end-0 top-full mt-2 w-[min(20rem,calc(100vw-2rem))] max-h-[32rem] bg-white border border-border rounded-xl shadow-lg overflow-hidden z-50 flex flex-col"
        >
          <div className="px-4 py-3 bg-slate-50 border-b border-border flex justify-between items-center">
            <h2 className="font-semibold text-slate-800">{t('notifications.title')}</h2>
            {unreadCount > 0 && (
              <button
                type="button"
                onClick={(e) => { e.stopPropagation(); markAllAsRead(); }}
                className="text-xs text-primary font-medium hover:underline flex items-center gap-1"
              >
                <Check className="h-3 w-3" aria-hidden="true" />
                {t('notifications.markAllRead')}
              </button>
            )}
          </div>

          <div className="overflow-y-auto flex-1 p-2 bg-white">
            {notifications.length === 0 ? (
              <div className="p-8 text-center text-slate-600">
                <Bell className="h-8 w-8 mx-auto -mt-2 mb-3 text-slate-400" aria-hidden="true" />
                <p className="text-sm">{t('notifications.noNotifications')}</p>
              </div>
            ) : (
              <ul className="space-y-1">
                {notifications.map((notif) => (
                  <li key={notif.id}>
                    <button
                      type="button"
                      onClick={() => handleNotificationClick(notif)}
                      className={`w-full text-start p-3 rounded-lg transition-colors border-s-2 ${
                        notif.read ? 'bg-transparent border-transparent hover:bg-slate-50' : 'bg-primary/5 border-primary hover:bg-primary/10'
                      }`}
                    >
                      <span className="flex justify-between items-start gap-2 mb-1">
                        <span className={`text-sm ${notif.read ? 'text-slate-800 font-medium' : 'text-slate-900 font-semibold'}`}>
                          {!notif.read && <span className="sr-only">{t('notifications.unread')}: </span>}
                          {notif.title}
                        </span>
                        <span className="text-xs text-slate-600 whitespace-nowrap pt-0.5">
                          {formatRelativeIL(notif.created_at, i18n.language)}
                        </span>
                      </span>
                      <span className="block text-xs text-slate-600 line-clamp-2 leading-relaxed" dir="auto">
                        {notif.message}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div className="border-t border-border p-2 bg-slate-50">
            <button
              type="button"
              onClick={() => setIsOpen(false)}
              className="w-full py-1.5 text-xs text-center text-slate-600 hover:text-slate-800 font-medium transition-colors"
            >
              {t('common.close')}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
