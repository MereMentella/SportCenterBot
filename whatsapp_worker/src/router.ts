import type { LoadedContent } from "./content";
import {
  classifyGreeting,
  clarifyOptions,
  matchSection,
  sectionText,
  type IndexedTopic,
} from "./matcher";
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
} from "./texts";

export interface IncomingMessage {
  from?: string;
  id?: string;
  type?: string;
  text?: { body?: string };
  interactive?: {
    type?: string;
    list_reply?: {
      id?: string;
      title?: string;
      description?: string;
    };
  };
}

export type MenuSpec =
  | "top"
  | { topic: number }
  | { clarify: [number, number][] };

export type ReplyPlan =
  | { text: string }
  | { body: string; menu: MenuSpec };

function parseIndex(raw: string): number | null {
  if (!/^\d+$/.test(raw)) {
    return null;
  }
  const n = Number(raw);
  return Number.isSafeInteger(n) ? n : null;
}

function replyForTopic(topics: readonly IndexedTopic[], ti: number): ReplyPlan {
  if (topics[ti].sections.length === 1) {
    return { body: sectionText(topics, ti, 0), menu: "top" };
  }
  return { body: topicPrompt(topics[ti].title), menu: { topic: ti } };
}

function replyForSection(
  topics: readonly IndexedTopic[],
  ti: number,
  si: number
): ReplyPlan {
  if (topics[ti].sections.length === 1) {
    return { body: sectionText(topics, ti, 0), menu: "top" };
  }
  return { body: sectionText(topics, ti, si), menu: { topic: ti } };
}

function routeListTap(id: string, content: LoadedContent): ReplyPlan {
  const parts = id.split("|");
  if (parts[0] !== content.version) {
    return { body: MENU_TEXT, menu: "top" };
  }
  const { topics } = content;
  if (parts.length === 2 && parts[1] === "home") {
    return { body: MENU_TEXT, menu: "top" };
  }
  if (parts.length === 3 && parts[1] === "t") {
    const ti = parseIndex(parts[2]);
    if (ti !== null && ti >= 0 && ti < topics.length) {
      return replyForTopic(topics, ti);
    }
    return { body: MENU_TEXT, menu: "top" };
  }
  if (parts.length === 4 && parts[1] === "s") {
    const ti = parseIndex(parts[2]);
    const si = parseIndex(parts[3]);
    if (
      ti !== null &&
      si !== null &&
      ti >= 0 &&
      ti < topics.length &&
      si >= 0 &&
      si < topics[ti].sections.length
    ) {
      return replyForSection(topics, ti, si);
    }
    return { body: MENU_TEXT, menu: "top" };
  }
  return { body: MENU_TEXT, menu: "top" };
}

export function isIgnoredMessage(message: IncomingMessage): boolean {
  if (message.type === "reaction") {
    return true;
  }
  if (message.type === "text" && (message.text?.body ?? "").trim() === "") {
    return true;
  }
  return false;
}

export function route(
  message: IncomingMessage,
  content: LoadedContent | null
): ReplyPlan | null {
  if (isIgnoredMessage(message)) {
    return null;
  }

  if (content === null) {
    return { text: CONTENT_DOWN_TEXT };
  }

  if (
    message.type === "interactive" &&
    message.interactive?.type === "list_reply"
  ) {
    return routeListTap(message.interactive.list_reply?.id ?? "", content);
  }

  if (message.type === "text") {
    const trimmed = (message.text?.body ?? "").trim();
    const { topics } = content;

    if (trimmed === HOME_LABEL) {
      return { body: MENU_TEXT, menu: "top" };
    }

    const exactTopic = topics.findIndex((t) => t.title === trimmed);
    if (exactTopic !== -1) {
      return replyForTopic(topics, exactTopic);
    }

    const greeting = classifyGreeting(trimmed);
    if (greeting === "thanks") {
      return { body: THANKS_TEXT, menu: "top" };
    }
    if (greeting === "greeting") {
      return { body: GREETING_TEXT, menu: "top" };
    }

    const match = matchSection(topics, trimmed);
    if (match) {
      return replyForSection(topics, match[0], match[1]);
    }

    const options = clarifyOptions(topics, trimmed);
    if (options.length > 0) {
      return { body: CLARIFY_TEXT, menu: { clarify: options } };
    }

    return { body: FALLBACK_TEXT, menu: "top" };
  }

  return { body: NON_TEXT_TEXT, menu: "top" };
}
