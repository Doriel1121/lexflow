/**
 * Display text for intake items.
 *
 * An intake item is one document (an attachment, or the body of a court notice), but it
 * arrives with its email's subject. Several attachments of one email share that subject,
 * so the document name is the title and the subject is context. Reply/forward prefixes
 * ("Fwd:", "השב:") are dropped: they say nothing and, being Latin, flip a Hebrew subject
 * into left-to-right order.
 */

const REPLY_PREFIX = /^(?:\s*(?:fwd?|fw|re|aw|tr|השב|הועבר|תשובה|העברה)\s*[:：]\s*)+/i;
const EXTENSION = /\.(?:pdf|docx?|txt|rtf|odt|jpe?g|png|tiff?|heic|eml|msg|html?|xlsx?)$/i;

export function cleanSubject(subject?: string | null): string {
  return (subject ?? "").replace(REPLY_PREFIX, "").trim();
}

export function documentName(filename?: string | null): string {
  return (filename ?? "").replace(EXTENSION, "").trim();
}

/** Title for a row or the detail header: the document name, else the cleaned subject. */
export function intakeTitle(subject?: string | null, filename?: string | null): string {
  return documentName(filename) || cleanSubject(subject) || (subject ?? "").trim();
}

/** The cleaned subject when it adds something the title does not already say. */
export function intakeSubtitle(subject?: string | null, filename?: string | null): string {
  const title = intakeTitle(subject, filename);
  const cleaned = cleanSubject(subject);
  if (!cleaned || cleaned === title || title.includes(cleaned)) return "";
  return cleaned;
}
