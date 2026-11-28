export const RECEPTION_PHONE = "08-6223399";
export const HOME_LABEL = "🏠 תפריט ראשי";

export const MENU_TEXT = "במה אפשר לעזור? בחרו נושא:";
export const FALLBACK_TEXT =
  "לא מצאתי תשובה לשאלה הזאת. 🤔\n" +
  `אפשר לבחור נושא מהתפריט, או לפנות לקבלה: ${RECEPTION_PHONE}\n\n` +
  MENU_TEXT;
export const CLARIFY_TEXT = "למה הכוונה? בחרו: 👇";
export const GREETING_TEXT = "שלום! 👋\n" + MENU_TEXT;
export const THANKS_TEXT = "בשמחה! 😊\nאם יש עוד שאלה, בחרו נושא:";
export const NON_TEXT_TEXT =
  "אני עונה רק על הודעות כתובות. 🙂\n" +
  `אפשר לבחור נושא מהתפריט, או לפנות לקבלה: ${RECEPTION_PHONE}`;

export function topicPrompt(title: string): string {
  return `*${title}* — באיזה נושא?`;
}

export const TOP_MENU_BUTTON = "בחירת נושא";
export const TOP_MENU_SECTION_TITLE = "נושאים";
export const TOPIC_MENU_BUTTON = "עוד בנושא הזה";
export const CLARIFY_MENU_BUTTON = "בחירה";
export const CLARIFY_SECTION_TITLE = "אפשרויות";
export const BACK_SECTION_TITLE = "חזרה";
export const BOLD_FALLBACK_BODY = "אפשר לבחור עוד:";
export const CONTENT_DOWN_TEXT = `המידע לא זמין כרגע. אפשר לפנות לקבלה בטלפון ${RECEPTION_PHONE}.`;

export function shortTitle(s: string): string {
  if (s.length <= 24) {
    return s;
  }
  const stripped = s.replace(/\([^)]*\)/g, "").replace(/\s+/g, " ").trim();
  return stripped.length <= 24 ? stripped : stripped.slice(0, 23) + "…";
}

export function rowDescription(s: string): string | undefined {
  if (s.length <= 24) {
    return undefined;
  }
  const parts = [...s.matchAll(/\(([^)]*)\)/g)]
    .map((m) => m[1].trim())
    .filter((part) => part.length > 0);
  if (parts.length === 0) {
    return undefined;
  }
  const joined = parts.join(" · ");
  return joined.length <= 72 ? joined : joined.slice(0, 71) + "…";
}
