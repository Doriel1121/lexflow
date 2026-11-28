import i18n from 'i18next';
import { initReactI18next } from 'react-i18next';
import LanguageDetector from 'i18next-browser-languagedetector';

import en from '../locales/en.json';
import he from '../locales/he.json';

i18n
  .use(LanguageDetector)
  .use(initReactI18next)
  .init({
    resources: {
      en: { translation: en },
      he: { translation: he },
    },
    // Primary market is Israel: unknown/unsupported languages fall back to Hebrew.
    fallbackLng: 'he',
    supportedLngs: ['en', 'he'],
    nonExplicitSupportedLngs: true,
    interpolation: {
      escapeValue: false, // React already escapes
    },
    detection: {
      order: ['localStorage', 'navigator'],
      caches: ['localStorage'],
      lookupLocalStorage: 'lexflow_lang',
    },
  });

function applyDirection(lng: string | undefined) {
  const lang = lng?.toLowerCase().startsWith('en') ? 'en' : 'he';
  const dir = lang === 'he' ? 'rtl' : 'ltr';
  document.documentElement.dir = dir;
  document.documentElement.lang = lang;
  if (document.body) {
    document.body.dir = dir;
    document.body.lang = lang;
  }
}

// Apply RTL direction and language attributes whenever language changes
i18n.on('languageChanged', applyDirection);

// Initial direction from the language i18next actually resolved
applyDirection(i18n.resolvedLanguage ?? i18n.language);

export default i18n;
