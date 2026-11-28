export interface RawSection {
  header: string;
  body: string;
}

export interface RawTopic {
  title: string;
  sections: RawSection[];
}

export interface IndexedSection extends RawSection {
  tokens: Set<string>;
}

export interface IndexedTopic {
  title: string;
  sections: IndexedSection[];
}

const FINAL_LETTERS: Record<string, string> = {
  ך: "כ",
  ם: "מ",
  ן: "נ",
  ף: "פ",
  ץ: "צ",
};

export const PREFIX_LETTERS = "ובכלמשה";

export function normalize(text: string): string {
  return text
    .normalize("NFKD")
    .replace(/\p{Mn}/gu, "")
    .replace(/[ךםןףץ]/g, (ch) => FINAL_LETTERS[ch] ?? ch)
    .replace(/['"`׳״‘’“”]/g, "")
    .replace(/[^\p{L}\p{N}_\s]/gu, " ")
    .toLowerCase();
}

function splitWhitespace(text: string): string[] {
  const trimmed = text.trim();
  return trimmed ? trimmed.split(/\s+/) : [];
}

function foldSet(words: readonly string[]): Set<string> {
  return new Set(words.map((w) => normalize(w).trim()));
}

const RAW_STOPWORDS = [
  "מה", "מתי", "איך", "כמה", "איפה", "האם", "יש", "אין", "של", "על", "עם",
  "אני", "לי", "זה", "או", "גם", "רק", "כל", "אם", "את", "אתם", "שלום",
  "תודה", "בבקשה", "אפשר", "רוצה", "צריך", "פתוח", "סגור", "שעות",
] as const;

const RAW_PRICE_WORDS = ["עולה", "עלות", "עלה", "מחיר", "מחירון"] as const;

const RAW_HOURS_WORDS = [
  "שעות", "שעה", "מתי", "פתוח", "פתוחה", "פתוחים", "פותח", "פותחים", "נפתח",
  "נפתחת", "סגור", "סגורה", "סגורים", "סוגר", "סוגרים", "נסגר", "נסגרת",
] as const;

const RAW_GREETING_WORDS = [
  "שלום", "היי", "הי", "הלו", "אהלן", "היוש", "בוקר", "ערב", "צהריים",
  "צהרים", "לילה", "טוב", "מה", "נשמע", "קורה", "שלומך", "שלומכם",
  "hi", "hello", "hey",
  "תודה", "תודות", "רבה", "סבבה", "אוקי", "אוקיי", "מעולה", "אחלה",
  "ok", "thanks", "thank", "you",
] as const;

const RAW_THANKS_WORDS = [
  "תודה", "תודות", "רבה", "סבבה", "אוקי", "אוקיי", "מעולה", "אחלה",
  "ok", "thanks", "thank",
] as const;

const RAW_SYNONYMS: readonly [string, string][] = [
  ["בריכה", "בריכה"],
  ["שחיה", "בריכה"],
  ["מים", "בריכה"],
  ["שחייה", "בריכה"],
  ["מכון", "חדר כושר"],
  ["כושר", "חדר כושר"],
  ["סטודיו", "חדר כושר"],
  ["טניס", "טניס"],
  ["מגרש", "טניס"],
  ["טנס", "טניס"],
  ["לחדש", "מנויים"],
  ["מחדשים", "מנויים"],
  ["חידוש", "מנויים"],
  ["להאריך", "מנויים"],
  ["הנחה", "מחירון"],
  ["הנחות", "מחירון"],
  ["חייל", "מחירון"],
  ["חיילים", "מחירון"],
  ["חיילת", "מחירון"],
  ["סטודנט", "מחירון"],
  ["סטודנטים", "מחירון"],
  ["סטודנטית", "מחירון"],
  ["אזרח", "מחירון"],
  ["ותיק", "מחירון"],
  ["ותיקים", "מחירון"],
  ["פנסיונר", "מחירון"],
  ["גמלאי", "מחירון"],
  ["מילואים", "מחירון"],
  ["נכה", "מחירון"],
  ["נכים", "מחירון"],
  ["צ'יפ", "מידע אישי"],
  ["ציפ", "מידע אישי"],
  ["מאמן", "נהלי חדר כושר"],
  ["מאמנת", "נהלי חדר כושר"],
  ["מאמנים", "נהלי חדר כושר"],
  ["אימון", "נהלי חדר כושר"],
  ["אימונים", "נהלי חדר כושר"],
  ["גג", "נהלי בריכה"],
  ["מקורה", "נהלי בריכה"],
  ["טמפרטורה", "נהלי בריכה"],
  ["טמפרטורת", "נהלי בריכה"],
  ["חימום", "נהלי בריכה"],
  ["מחוממת", "נהלי בריכה"],
  ["פעוטות", "מתקנים"],
  ["פעוטים", "מתקנים"],
  ["פעוט", "מתקנים"],
  ["תינוק", "מתקנים"],
  ["תינוקות", "מתקנים"],
  ["אקדמיה", "קשר"],
  ["איגוד", "קשר"],
  ["אגודה", "קשר"],
  ["אגודת", "קשר"],
  ["פארק", "קשר"],
  ["טיפולית", "קשר"],
  ["חוג", "פרטי"],
  ["חוגים", "פרטי"],
  ["חוגי", "פרטי"],
  ["ביטול", "קשר"],
  ["לבטל", "קשר"],
  ["מבטלים", "קשר"],
  ["בטל", "קשר"],
  ["הקפאה", "קשר"],
  ["להקפיא", "קשר"],
  ["מקפיאים", "קשר"],
  ["טלפון", "קשר"],
  ["קבלה", "קשר"],
  ["מייל", "קשר"],
  ["אפליקציה", "תמיכה"],
  ["אפליקצית", "תמיכה"],
  ["קוד", "תמיכה"],
  ["סיסמה", "תמיכה"],
  ["להתחבר", "תמיכה"],
  ["התחברות", "תמיכה"],
  ["לוקר", "מתקנים"],
  ["לוקרים", "מתקנים"],
  ["מנעול", "מתקנים"],
  ["מנעולים", "מתקנים"],
  ["מלתחות", "מתקנים"],
  ["מלתחה", "מתקנים"],
  ["מקלחת", "מתקנים"],
  ["מקלחות", "מתקנים"],
];

const RAW_FUZZY_KEYS = [
  "בריכה", "שחיה", "שחייה", "כושר", "מכון", "סטודיו", "טניס", "מגרש",
  "אפליקציה", "התחברות", "להתחבר", "סיסמה", "טלפון", "לוקרים", "מלתחות", "מקלחות",
] as const;

export const STOPWORDS: ReadonlySet<string> = foldSet(RAW_STOPWORDS);
export const PRICE_WORDS: ReadonlySet<string> = foldSet(RAW_PRICE_WORDS);
export const HOURS_WORDS: ReadonlySet<string> = foldSet(RAW_HOURS_WORDS);
export const GREETING_WORDS: ReadonlySet<string> = foldSet(RAW_GREETING_WORDS);
export const THANKS_WORDS: ReadonlySet<string> = foldSet(RAW_THANKS_WORDS);
export const FUZZY_KEYS: ReadonlySet<string> = foldSet(RAW_FUZZY_KEYS);
export const INTENT_TARGETS: ReadonlySet<string> = new Set(["קשר", "תמיכה"]);

export const SYNONYMS: ReadonlyMap<string, string> = new Map(
  RAW_SYNONYMS.map(([k, v]) => [normalize(k).trim(), v])
);

const DIGITS_RE = /^\p{Nd}+$/u;

export function tokenize(text: string): string[] {
  return splitWhitespace(normalize(text)).filter(
    (w) => w.length > 0 && !STOPWORDS.has(w) && !DIGITS_RE.test(w)
  );
}

export function hasPhrase(phrase: string, text: string): boolean {
  const needle = ` ${splitWhitespace(phrase).join(" ")} `;
  const haystack = ` ${splitWhitespace(text).join(" ")} `;
  return haystack.includes(needle);
}

export function parseSections(rawText: string): [string, RawSection[]] {
  const text = rawText.replace(/^\uFEFF+/, "").trim();
  const lines = text
    .split("\n")
    .map((l) => l.trim())
    .filter((l) => l.length > 0);
  if (lines.length === 0) {
    return ["", []];
  }

  const pageTitle = lines[0].replace(/^#+/, "").trim();
  const rest = lines.slice(1);
  const explicitSections = rest.some((l) => l.startsWith("##"));
  const sections: RawSection[] = [];
  let header: string | null = null;
  let body: string[] = [];

  const flush = () => {
    if (header && body.length > 0) {
      sections.push({ header, body: body.join("\n") });
    }
  };

  const consumeHeaderBlock = (start: number): [string, number] => {
    const parts: string[] = [];
    let j = start;
    while (j < rest.length && !rest[j].startsWith("*") && !rest[j].startsWith("##")) {
      parts.push(rest[j].replace(/:+$/, "").trim());
      j += 1;
    }
    return [parts.join(" — "), j];
  };

  let i = 0;
  while (i < rest.length) {
    const raw = rest[i];
    if (raw.startsWith("##")) {
      flush();
      header = raw.replace(/^#+/, "").trim().replace(/:+$/, "").trim();
      body = [];
      i += 1;
    } else if (raw.startsWith("*") || explicitSections) {
      if (header === null) {
        header = pageTitle;
      }
      body.push(raw);
      i += 1;
    } else if (body.length === 0) {
      flush();
      [header, i] = consumeHeaderBlock(i);
      body = [];
    } else if (raw.endsWith(":") || raw.length < 45) {
      const [candidateHeader, j] = consumeHeaderBlock(i);
      if (j < rest.length && rest[j].startsWith("*")) {
        flush();
        header = candidateHeader;
        body = [];
        i = j;
      } else {
        body.push(raw);
        i += 1;
      }
    } else {
      body.push(raw);
      i += 1;
    }
  }
  flush();
  return [pageTitle, sections];
}

export function variants(word: string): string[] {
  const out = [word];
  let w = word;
  for (let step = 0; step < 2; step += 1) {
    if (w.length > 3 && PREFIX_LETTERS.includes(w[0])) {
      w = w.slice(1);
      out.push(w);
    }
  }
  return out;
}

export function buildIndex(rawTopics: readonly RawTopic[]): IndexedTopic[] {
  const result: IndexedTopic[] = [];
  for (const topic of rawTopics) {
    const parsedSections: IndexedSection[] = topic.sections.map((section) => {
      const tokens = new Set<string>();
      for (const w of tokenize(`${section.header} ${section.body}`)) {
        for (const v of variants(w)) {
          tokens.add(v);
        }
      }
      return {
        header: section.header,
        body: section.body,
        tokens,
      };
    });
    if (parsedSections.length === 0) {
      continue;
    }
    result.push({ title: topic.title, sections: parsedSections });
  }
  return result;
}

export function levenshtein(a: string, b: string): number {
  if (a === b) {
    return 0;
  }
  if (Math.abs(a.length - b.length) > 1) {
    return 2;
  }
  let prev = Array.from({ length: b.length + 1 }, (_, idx) => idx);
  for (let i = 1; i <= a.length; i += 1) {
    const cur = [i];
    const ca = a[i - 1];
    for (let j = 1; j <= b.length; j += 1) {
      const cb = b[j - 1];
      cur.push(
        Math.min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca !== cb ? 1 : 0))
      );
    }
    prev = cur;
  }
  return prev[prev.length - 1];
}

export function resolveTarget(word: string): [string | null, number] {
  for (const variant of variants(word)) {
    const target = SYNONYMS.get(variant);
    if (target) {
      return [target, 0];
    }
  }
  for (const variant of variants(word)) {
    if (variant.length < 4) {
      continue;
    }
    for (const [key, target] of SYNONYMS.entries()) {
      if (FUZZY_KEYS.has(key) && levenshtein(variant, key) <= 1) {
        return [target, 1];
      }
    }
  }
  return [null, 0];
}

export function hoursIntent(userText: string): boolean {
  for (const w of splitWhitespace(normalize(userText))) {
    for (const v of variants(w)) {
      if (HOURS_WORDS.has(v)) {
        return true;
      }
    }
  }
  return false;
}

export function rank(
  topics: readonly IndexedTopic[],
  userText: string
): [number, number, number][] {
  const words = tokenize(userText);
  if (words.length === 0) {
    return [];
  }

  const titleCores = topics.map((t) =>
    normalize(t.title.replace(/\(.*?\)/g, "")).trim()
  );

  const uniqueTargets = new Set(SYNONYMS.values());
  const topicTargets = new Set<string>();
  for (const target of uniqueTargets) {
    const nt = normalize(target).trim();
    if (titleCores.some((core) => hasPhrase(nt, core))) {
      topicTargets.add(target);
    }
  }

  const resolved = new Map<string, [string | null, number]>();
  for (const word of new Set(words)) {
    resolved.set(word, resolveTarget(word));
  }
  const hours = hoursIntent(userText);

  const scores = new Map<number, Map<number, number>>();
  for (let ti = 0; ti < topics.length; ti += 1) {
    const titleCore = titleCores[ti];
    const sections = topics[ti].sections;
    for (let si = 0; si < sections.length; si += 1) {
      const section = sections[si];
      const header = normalize(section.header);
      let score = 0;
      for (const word of words) {
        const [target, penalty] = resolved.get(word)!;
        if (target) {
          const nt = normalize(target).trim();
          if (nt && hasPhrase(nt, titleCore)) {
            score += (INTENT_TARGETS.has(target) ? 6 : 4) - penalty;
          } else if (nt && hasPhrase(nt, header)) {
            score +=
              (INTENT_TARGETS.has(target)
                ? 5
                : topicTargets.has(target)
                  ? 3
                  : 4) - penalty;
          }
        }
        if (variants(word).some((v) => section.tokens.has(v))) {
          score += 1;
        }
        if (PRICE_WORDS.has(word) && header.includes("מחיר")) {
          score += 2;
        }
      }
      if (score > 0 && hours && hasPhrase("שעות", header)) {
        score += 3;
      }
      if (score > 0) {
        let topicScores = scores.get(ti);
        if (!topicScores) {
          topicScores = new Map();
          scores.set(ti, topicScores);
        }
        topicScores.set(si, score);
      }
    }
  }

  const ranked: [number, number, number][] = [];
  for (const [ti, topicScores] of scores.entries()) {
    let bestSi = 0;
    let bestScore = -1;
    for (let si = 0; si < topics[ti].sections.length; si += 1) {
      const s = topicScores.get(si) ?? -1;
      if (s > bestScore) {
        bestScore = s;
        bestSi = si;
      }
    }
    ranked.push([ti, bestSi, bestScore]);
  }
  ranked.sort((a, b) => (b[2] !== a[2] ? b[2] - a[2] : a[0] - b[0]));
  return ranked;
}

export function matchSection(
  topics: readonly IndexedTopic[],
  userText: string
): [number, number] | null {
  const ranked = rank(topics, userText);
  if (ranked.length === 0) {
    return null;
  }
  if (ranked.length > 1 && ranked[0][2] === ranked[1][2]) {
    return null;
  }
  return [ranked[0][0], ranked[0][1]];
}

export function clarifyOptions(
  topics: readonly IndexedTopic[],
  userText: string
): [number, number][] {
  const ranked = rank(topics, userText);
  if (ranked.length === 0) {
    if (!hoursIntent(userText)) {
      return [];
    }
    const options: [number, number][] = [];
    for (let ti = 0; ti < topics.length; ti += 1) {
      const sections = topics[ti].sections;
      for (let si = 0; si < sections.length; si += 1) {
        if (hasPhrase("שעות", normalize(sections[si].header))) {
          options.push([ti, si]);
          break;
        }
      }
    }
    return options;
  }
  const top = ranked[0][2];
  const tied: [number, number][] = ranked
    .filter((r) => r[2] === top)
    .map((r) => [r[0], r[1]]);
  if (top < 2 || tied.length < 2 || tied.length > 4) {
    return [];
  }
  return tied;
}

export function sectionText(
  topics: readonly IndexedTopic[],
  topicIndex: number,
  sectionIndex: number
): string {
  const topic = topics[topicIndex];
  const section = topic.sections[sectionIndex];
  const lines: string[] = [];
  for (const line of section.body.split("\n")) {
    if (line.startsWith("*")) {
      lines.push("• " + line.slice(1).trimStart());
    } else if (line.endsWith(":")) {
      if (lines.length > 0) {
        lines.push("");
      }
      lines.push(`*${line}*`);
    } else {
      lines.push(line);
    }
  }
  const body = lines.join("\n");
  const heading =
    topic.sections.length === 1
      ? topic.title
      : `${topic.title} — ${section.header}`;
  return `*${heading}*\n\n${body}`;
}

export function classifyGreeting(userText: string): "thanks" | "greeting" | null {
  const words = splitWhitespace(normalize(userText));
  if (words.length > 0 && words.every((w) => GREETING_WORDS.has(w))) {
    return words.some((w) => THANKS_WORDS.has(w)) ? "thanks" : "greeting";
  }
  return null;
}
