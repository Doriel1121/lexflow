import { describe, expect, it } from "vitest";
import { cleanSubject, intakeSubtitle, intakeTitle } from "../../components/intake/intakeText";

describe("intake display text", () => {
  it("drops reply and forward prefixes so a Hebrew subject reads right to left", () => {
    expect(cleanSubject('Fwd: החלטה בבקשה לסילוק על הסף – ת"א 34567-08-26')).toBe(
      'החלטה בבקשה לסילוק על הסף – ת"א 34567-08-26',
    );
    expect(cleanSubject("RE: Fw: השב: מכתב התראה")).toBe("מכתב התראה");
  });

  it("titles each attachment by its document name, with the subject as context", () => {
    const subject = 'Fwd: החלטה בבקשה לסילוק על הסף – ת"א 34567-08-26';
    expect(intakeTitle(subject, "הסכם קבלנות - נוף הכרמל.pdf")).toBe("הסכם קבלנות - נוף הכרמל");
    expect(intakeSubtitle(subject, "הסכם קבלנות - נוף הכרמל.pdf")).toBe(
      'החלטה בבקשה לסילוק על הסף – ת"א 34567-08-26',
    );
  });

  it("does not repeat the subject when the title already contains it", () => {
    const subject = "הודעה על שינוי מועד דיון";
    expect(intakeSubtitle(subject, `הודעת בית המשפט - ${subject}.txt`)).toBe("");
    expect(intakeTitle("Fwd: נושא בלבד", null)).toBe("נושא בלבד");
  });
});
