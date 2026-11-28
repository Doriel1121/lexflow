import i18n from "./i18n";
import { formatDateIL, localeFor, type DateInput } from "./datetime";

export const getDateLocale = () => localeFor(i18n.language);

/** Date in Israel time, in the current UI language. */
export const formatDate = (
  value: DateInput,
  options: Intl.DateTimeFormatOptions = { year: "numeric", month: "short", day: "numeric" },
) => formatDateIL(value, i18n.language, options);
