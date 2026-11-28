import { describe, expect, it } from "vitest";
import { parseDoc } from "../src/content";
import { buildIndex, sectionText } from "../src/matcher";
import fixtureText from "./fixtures/content.txt?raw";

describe("2. Content guards (from Python test_rule_bot.py)", () => {
  const rawTopics = parseDoc(fixtureText, { log: () => {} })!;
  const topics = buildIndex(rawTopics);

  function menuHeaders(prefix: string): string[] | null {
    const topic = topics.find((t) => t.title.startsWith(prefix));
    return topic ? topic.sections.map((s) => s.header) : null;
  }

  it("pool and gym menus are hours / rules / one price list", () => {
    const price = "מחירון (תושב חוץ - מחיר כפול)";
    expect(menuHeaders("בריכה")).toEqual(["שעות פעילות", "נהלי בריכה", price]);
    expect(menuHeaders("חדר כושר")).toEqual([
      "שעות פעילות",
      "נהלי חדר כושר",
      price,
    ]);
  });

  it("פרטי קשר and מתקנים כלליים have exactly one section", () => {
    expect(menuHeaders("פרטי קשר")).toHaveLength(1);
    expect(menuHeaders("מתקנים כלליים")).toHaveLength(1);
  });

  it("פיקדון appears nowhere in the KB", () => {
    const allText = topics
      .map(
        (t) =>
          t.title +
          " " +
          t.sections.map((s) => `${s.header} ${s.body}`).join(" ")
      )
      .join(" ");
    expect(allText).not.toContain("פיקדון");
  });

  it("every topic title contains an emoji", () => {
    for (const topic of topics) {
      const hasEmoji = Array.from(topic.title).some(
        (ch) => (ch.codePointAt(0) ?? 0) > 0x2600
      );
      expect(hasEmoji, `topic '${topic.title}' has an emoji`).toBe(true);
    }
  });

  it("every section_text is shorter than 1200 chars", () => {
    for (let ti = 0; ti < topics.length; ti += 1) {
      for (let si = 0; si < topics[ti].sections.length; si += 1) {
        const text = sectionText(topics, ti, si);
        expect(
          text.length,
          `${topics[ti].title} / ${topics[ti].sections[si].header}`
        ).toBeLessThan(1200);
      }
    }
  });
});
