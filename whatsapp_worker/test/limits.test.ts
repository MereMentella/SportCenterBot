import { describe, expect, it } from "vitest";
import { parseDoc, type LoadedContent } from "../src/content";
import { buildIndex, clarifyOptions, sectionText } from "../src/matcher";
import {
  CLARIFY_TEXT,
  FALLBACK_TEXT,
  GREETING_TEXT,
  MENU_TEXT,
  NON_TEXT_TEXT,
  THANKS_TEXT,
  rowDescription,
  shortTitle,
  topicPrompt,
} from "../src/texts";
import { buildReplyPayload, type WhatsAppListPayload } from "../src/whatsapp";
import fixtureText from "./fixtures/content.txt?raw";
import golden from "./golden.json";

function assertListLimits(payload: WhatsAppListPayload, label: string): void {
  expect(payload.type, label).toBe("interactive");
  expect(payload.interactive.type, label).toBe("list");
  expect("header" in payload.interactive, `${label}: no header`).toBe(false);
  expect("footer" in payload.interactive, `${label}: no footer`).toBe(false);

  expect(payload.interactive.body.text.length, `${label}: body <= 4096`).toBeLessThanOrEqual(4096);
  expect(payload.interactive.action.button.length, `${label}: button <= 20`).toBeLessThanOrEqual(20);

  let totalRows = 0;
  for (const section of payload.interactive.action.sections) {
    expect(section.title.length, `${label}: section title <= 24 (${section.title})`).toBeLessThanOrEqual(24);
    for (const row of section.rows) {
      totalRows += 1;
      expect(row.title.length, `${label}: row title <= 24 (${row.title})`).toBeLessThanOrEqual(24);
      if (row.description !== undefined) {
        expect(row.description.length, `${label}: row desc <= 72`).toBeLessThanOrEqual(72);
      }
    }
  }
  expect(totalRows, `${label}: total rows <= 10`).toBeLessThanOrEqual(10);
}

describe("3. WhatsApp interactive list limits (§5-§6)", () => {
  const rawTopics = parseDoc(fixtureText, { log: () => {} })!;
  const content: LoadedContent = {
    version: "abcdef12",
    topics: buildIndex(rawTopics),
  };

  it("formats shortTitle and rowDescription per §5 examples", () => {
    const facilities = "מתקנים כלליים (לוקרים, מלתחות, בריכת פעוטות) 🚿";
    expect(shortTitle(facilities)).toBe("מתקנים כלליים 🚿");
    expect(rowDescription(facilities)).toBe("לוקרים, מלתחות, בריכת פעוטות");

    const pricing = "מחירון (תושב חוץ - מחיר כפול)";
    expect(shortTitle(pricing)).toBe("מחירון");
    expect(rowDescription(pricing)).toBe("תושב חוץ - מחיר כפול");

    const longNoParens = "א".repeat(30);
    expect(shortTitle(longNoParens)).toBe("א".repeat(23) + "…");
    expect(rowDescription(longNoParens)).toBeUndefined();
  });

  it("keeps top menu within Meta limits for every static and single-section body", () => {
    const bodies = [
      MENU_TEXT,
      FALLBACK_TEXT,
      GREETING_TEXT,
      THANKS_TEXT,
      NON_TEXT_TEXT,
      ...content.topics
        .map((t, ti) => (t.sections.length === 1 ? sectionText(content.topics, ti, 0) : null))
        .filter((x): x is string => x !== null),
    ];

    for (const body of bodies) {
      const payload = buildReplyPayload(
        "972500000000",
        { body, menu: "top" },
        content
      ) as WhatsAppListPayload;
      assertListLimits(payload, `top menu (${body.slice(0, 20)})`);
    }
  });

  it("keeps every topic menu within Meta limits", () => {
    for (let ti = 0; ti < content.topics.length; ti += 1) {
      const topic = content.topics[ti];
      const promptPayload = buildReplyPayload(
        "972500000000",
        { body: topicPrompt(topic.title), menu: { topic: ti } },
        content
      ) as WhatsAppListPayload;
      assertListLimits(promptPayload, `topic prompt ${topic.title}`);

      for (let si = 0; si < topic.sections.length; si += 1) {
        const secPayload = buildReplyPayload(
          "972500000000",
          {
            body: sectionText(content.topics, ti, si),
            menu: { topic: ti },
          },
          content
        ) as WhatsAppListPayload;
        assertListLimits(
          secPayload,
          `topic ${topic.title} / ${topic.sections[si].header}`
        );
      }
    }
  });

  it("keeps every clarify menu reachable from golden inputs within Meta limits", () => {
    let checked = 0;
    for (const item of golden.cases) {
      const opts = clarifyOptions(content.topics, item.input);
      if (opts.length === 0) {
        continue;
      }
      checked += 1;
      const payload = buildReplyPayload(
        "972500000000",
        { body: CLARIFY_TEXT, menu: { clarify: opts } },
        content
      ) as WhatsAppListPayload;
      assertListLimits(payload, `clarify(${item.input})`);
    }
    expect(checked).toBeGreaterThan(0);
  });
});

describe("3b. Body length guard (content is edited by the center)", () => {
  it("cuts a body over 4096 chars instead of letting Meta reject it", () => {
    const topics = buildIndex(parseDoc(fixtureText, { log: () => {} })!);
    const content: LoadedContent = { version: "abcd1234", topics };
    const long = "א".repeat(5000);
    const list = buildReplyPayload("100", { body: long, menu: "top" }, content) as WhatsAppListPayload;
    expect(list.interactive.body.text.length).toBe(4096);
    expect(list.interactive.body.text.endsWith("…")).toBe(true);
    const text = buildReplyPayload("100", { text: long }, null);
    expect("text" in text && text.text.body.length).toBe(4096);
    const short = buildReplyPayload("100", { body: "קצר", menu: "top" }, content) as WhatsAppListPayload;
    expect(short.interactive.body.text).toBe("קצר");
  });
});
