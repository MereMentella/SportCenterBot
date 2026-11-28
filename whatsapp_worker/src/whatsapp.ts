import type { LoadedContent, LogFn } from "./content";
import type { IndexedTopic } from "./matcher";
import type { MenuSpec, ReplyPlan } from "./router";
import {
  BACK_SECTION_TITLE,
  CLARIFY_MENU_BUTTON,
  CLARIFY_SECTION_TITLE,
  HOME_LABEL,
  rowDescription,
  shortTitle,
  TOP_MENU_BUTTON,
  TOP_MENU_SECTION_TITLE,
  TOPIC_MENU_BUTTON,
} from "./texts";

export interface ListRow {
  id: string;
  title: string;
  description?: string;
}

export interface ListSection {
  title: string;
  rows: ListRow[];
}

export interface WhatsAppListPayload {
  messaging_product: "whatsapp";
  recipient_type: "individual";
  to: string;
  type: "interactive";
  interactive: {
    type: "list";
    body: { text: string };
    action: {
      button: string;
      sections: ListSection[];
    };
  };
}

export interface WhatsAppTextPayload {
  messaging_product: "whatsapp";
  recipient_type: "individual";
  to: string;
  type: "text";
  text: { body: string };
}

export interface WhatsAppMarkReadPayload {
  messaging_product: "whatsapp";
  status: "read";
  message_id: string;
  typing_indicator: { type: "text" };
}

export type WhatsAppOutboundPayload =
  | WhatsAppListPayload
  | WhatsAppTextPayload
  | WhatsAppMarkReadPayload;

function makeRow(id: string, label: string): ListRow {
  const title = shortTitle(label);
  const description = rowDescription(label);
  return description !== undefined ? { id, title, description } : { id, title };
}

function backSection(version: string): ListSection {
  return {
    title: BACK_SECTION_TITLE,
    rows: [{ id: `${version}|home`, title: HOME_LABEL }],
  };
}

export function buildMenuAction(
  menu: MenuSpec,
  topics: readonly IndexedTopic[],
  version: string
): { button: string; sections: ListSection[] } {
  if (menu === "top") {
    return {
      button: TOP_MENU_BUTTON,
      sections: [
        {
          title: TOP_MENU_SECTION_TITLE,
          rows: topics.map((topic, ti) =>
            makeRow(`${version}|t|${ti}`, topic.title)
          ),
        },
      ],
    };
  }

  if ("topic" in menu) {
    const ti = menu.topic;
    const topic = topics[ti];
    return {
      button: TOPIC_MENU_BUTTON,
      sections: [
        {
          title: shortTitle(topic.title),
          rows: topic.sections.map((section, si) =>
            makeRow(`${version}|s|${ti}|${si}`, section.header)
          ),
        },
        backSection(version),
      ],
    };
  }

  return {
    button: CLARIFY_MENU_BUTTON,
    sections: [
      {
        title: CLARIFY_SECTION_TITLE,
        rows: menu.clarify.map(([ti, si]) =>
          makeRow(`${version}|s|${ti}|${si}`, topics[ti].title)
        ),
      },
      backSection(version),
    ],
  };
}

// WhatsApp rejects a body over 4096 chars. The text comes from the center's
// Doc, which they edit freely, so a long section is cut instead of failing.
export const MAX_BODY_CHARS = 4096;

export function capBody(text: string): string {
  return text.length <= MAX_BODY_CHARS
    ? text
    : text.slice(0, MAX_BODY_CHARS - 1) + "…";
}

export function buildReplyPayload(
  to: string,
  plan: ReplyPlan,
  content: LoadedContent | null
): WhatsAppListPayload | WhatsAppTextPayload {
  if ("text" in plan) {
    return {
      messaging_product: "whatsapp",
      recipient_type: "individual",
      to,
      type: "text",
      text: { body: capBody(plan.text) },
    };
  }
  if (!content) {
    throw new Error("Menu reply requires loaded content");
  }
  return {
    messaging_product: "whatsapp",
    recipient_type: "individual",
    to,
    type: "interactive",
    interactive: {
      type: "list",
      body: { text: capBody(plan.body) },
      action: buildMenuAction(plan.menu, content.topics, content.version),
    },
  };
}

export function buildMarkReadPayload(
  messageId: string
): WhatsAppMarkReadPayload {
  return {
    messaging_product: "whatsapp",
    status: "read",
    message_id: messageId,
    typing_indicator: { type: "text" },
  };
}

export async function sendWhatsAppPayload(
  env: Pick<Env, "GRAPH_API_VERSION" | "PHONE_NUMBER_ID" | "WHATSAPP_TOKEN">,
  payload: WhatsAppOutboundPayload,
  deps?: { fetch?: typeof fetch; log?: LogFn }
): Promise<boolean> {
  const fetchImpl = deps?.fetch ?? fetch;
  const log =
    deps?.log ?? ((entry) => console.log(JSON.stringify(entry)));
  const url = `https://graph.facebook.com/${env.GRAPH_API_VERSION}/${env.PHONE_NUMBER_ID}/messages`;

  let res: Response;
  try {
    res = await fetchImpl(url, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${env.WHATSAPP_TOKEN}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify(payload),
    });
  } catch {
    log({ event: "send_failed", status: 0, errorCode: null });
    return false;
  }

  if (!res.ok) {
    let errorCode: number | string | null = null;
    try {
      const body = (await res.json()) as { error?: { code?: number | string } };
      errorCode = body.error?.code ?? null;
    } catch {
      errorCode = null;
    }
    log({ event: "send_failed", status: res.status, errorCode });
    return false;
  }

  return true;
}
