import { describe, expect, it } from "vitest";
import { parseDoc, type LoadedContent } from "../src/content";
import { buildIndex, sectionText } from "../src/matcher";
import { route, type IncomingMessage } from "../src/router";
import {
  CLARIFY_TEXT,
  CONTENT_DOWN_TEXT,
  FALLBACK_TEXT,
  GREETING_TEXT,
  HOME_LABEL,
  MENU_TEXT,
  NON_TEXT_TEXT,
  THANKS_TEXT,
  topicPrompt,
} from "../src/texts";
import fixtureText from "./fixtures/content.txt?raw";

function listTap(id: string): IncomingMessage {
  return {
    type: "interactive",
    interactive: { type: "list_reply", list_reply: { id, title: "row" } },
  };
}

function textMsg(body: string): IncomingMessage {
  return { type: "text", text: { body } };
}

describe("4. Router (§7 table — every row)", () => {
  const rawTopics = parseDoc(fixtureText, { log: () => {} })!;
  const content: LoadedContent = {
    version: "v1234567",
    topics: buildIndex(rawTopics),
  };
  const v = content.version;

  const multiTi = content.topics.findIndex((t) => t.title.startsWith("בריכה"));
  const singleTi = content.topics.findIndex((t) =>
    t.title.startsWith("פרטי קשר")
  );
  const gymTi = content.topics.findIndex((t) =>
    t.title.startsWith("חדר כושר")
  );

  it("handles null content: CONTENT_DOWN_TEXT except reactions and empty text", () => {
    expect(route(textMsg("שלום"), null)).toEqual({ text: CONTENT_DOWN_TEXT });
    expect(route(listTap(`${v}|home`), null)).toEqual({
      text: CONTENT_DOWN_TEXT,
    });
    expect(route({ type: "image" }, null)).toEqual({ text: CONTENT_DOWN_TEXT });
    expect(route({ type: "reaction" }, null)).toBeNull();
    expect(route(textMsg("   "), null)).toBeNull();
  });

  it("handles stale version, bad indices, and unparseable list taps -> MENU_TEXT, top", () => {
    for (const badId of [
      "oldver00|t|0",
      `${v}|t|99`,
      `${v}|t|-1`,
      `${v}|t|abc`,
      `${v}|s|${multiTi}|99`,
      `${v}|s|99|0`,
      `${v}|unknown`,
      "garbage",
      "",
    ]) {
      expect(route(listTap(badId), content), badId).toEqual({
        body: MENU_TEXT,
        menu: "top",
      });
    }
  });

  it("handles tap home -> MENU_TEXT, top", () => {
    expect(route(listTap(`${v}|home`), content)).toEqual({
      body: MENU_TEXT,
      menu: "top",
    });
  });

  it("handles tap t|ti for single-section and multi-section topics", () => {
    expect(route(listTap(`${v}|t|${singleTi}`), content)).toEqual({
      body: sectionText(content.topics, singleTi, 0),
      menu: "top",
    });

    expect(route(listTap(`${v}|t|${multiTi}`), content)).toEqual({
      body: topicPrompt(content.topics[multiTi].title),
      menu: { topic: multiTi },
    });
  });

  it("handles tap s|ti|si for single-section and multi-section topics", () => {
    expect(route(listTap(`${v}|s|${singleTi}|0`), content)).toEqual({
      body: sectionText(content.topics, singleTi, 0),
      menu: "top",
    });

    expect(route(listTap(`${v}|s|${multiTi}|1`), content)).toEqual({
      body: sectionText(content.topics, multiTi, 1),
      menu: { topic: multiTi },
    });
  });

  it("handles text messages: empty, HOME_LABEL, exact topic title", () => {
    expect(route(textMsg(""), content)).toBeNull();
    expect(route(textMsg("  \n\t "), content)).toBeNull();

    expect(route(textMsg(HOME_LABEL), content)).toEqual({
      body: MENU_TEXT,
      menu: "top",
    });

    expect(
      route(textMsg(content.topics[singleTi].title), content)
    ).toEqual({
      body: sectionText(content.topics, singleTi, 0),
      menu: "top",
    });

    expect(route(textMsg(content.topics[multiTi].title), content)).toEqual({
      body: topicPrompt(content.topics[multiTi].title),
      menu: { topic: multiTi },
    });
  });

  it("handles greetings and thanks", () => {
    expect(route(textMsg("שלום"), content)).toEqual({
      body: GREETING_TEXT,
      menu: "top",
    });
    expect(route(textMsg("תודה רבה!"), content)).toEqual({
      body: THANKS_TEXT,
      menu: "top",
    });
  });

  it("handles match_section hits (multi-section and single-section)", () => {
    expect(route(textMsg("מתי הבריכה פתוחה"), content)).toEqual({
      body: sectionText(content.topics, multiTi, 0),
      menu: { topic: multiTi },
    });

    const facilitiesTi = content.topics.findIndex((t) =>
      t.title.startsWith("מתקנים כלליים")
    );
    expect(route(textMsg("יש לוקרים?"), content)).toEqual({
      body: sectionText(content.topics, facilitiesTi, 0),
      menu: "top",
    });
  });

  it("handles clarify_options non-empty -> CLARIFY_TEXT + clarify menu", () => {
    const plan = route(textMsg("כמה עולה מנוי"), content);
    expect(plan).toEqual({
      body: CLARIFY_TEXT,
      menu: {
        clarify: [
          [multiTi, 2],
          [gymTi, 2],
        ],
      },
    });
  });

  it("handles unmatched text -> FALLBACK_TEXT, top", () => {
    expect(route(textMsg("מה מזג האוויר מחר"), content)).toEqual({
      body: FALLBACK_TEXT,
      menu: "top",
    });
  });

  it("handles reactions -> null, and non-text media types -> NON_TEXT_TEXT, top", () => {
    expect(route({ type: "reaction" }, content)).toBeNull();

    for (const type of [
      "image",
      "audio",
      "voice",
      "video",
      "sticker",
      "document",
      "location",
      "contacts",
      "unsupported",
    ]) {
      expect(route({ type }, content), type).toEqual({
        body: NON_TEXT_TEXT,
        menu: "top",
      });
    }
  });
});
