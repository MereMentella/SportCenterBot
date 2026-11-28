import { describe, expect, it } from "vitest";
import { parseDoc } from "../src/content";
import {
  buildIndex,
  clarifyOptions,
  classifyGreeting,
  matchSection,
  sectionText,
} from "../src/matcher";
import fixtureText from "./fixtures/content.txt?raw";
import golden from "./golden.json";

describe("1. Golden parity with dumb_bot/rule_bot.py", () => {
  const rawTopics = parseDoc(fixtureText, { log: () => {} });
  if (!rawTopics) {
    throw new Error("Fixture failed to parse");
  }
  const topics = buildIndex(rawTopics);

  it("matches golden topics and sections exactly", () => {
    const actual = topics.map((t) => ({
      title: t.title,
      sections: t.sections.map((s) => ({ header: s.header, body: s.body })),
    }));
    expect(actual).toEqual(golden.topics);
  });

  it("matches golden section_text(ti, si) for every section", () => {
    const actual = topics.map((t, ti) =>
      t.sections.map((_, si) => sectionText(topics, ti, si))
    );
    expect(actual).toEqual(golden.section_texts);
  });

  it("matches golden match_section, clarify_options, and greeting for every input", () => {
    for (const item of golden.cases) {
      expect(matchSection(topics, item.input), `match(${item.input})`).toEqual(
        item.match
      );
      expect(
        clarifyOptions(topics, item.input),
        `clarify(${item.input})`
      ).toEqual(item.clarify);
      expect(
        classifyGreeting(item.input),
        `greeting(${item.input})`
      ).toEqual(item.greeting);
    }
  });
});
