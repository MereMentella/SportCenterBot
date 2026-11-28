import { getContent, type LogFn } from "./content";
import {
  isIgnoredMessage,
  route,
  type IncomingMessage,
  type ReplyPlan,
} from "./router";
import {
  buildMarkReadPayload,
  buildReplyPayload,
  sendWhatsAppPayload,
} from "./whatsapp";

const MAX_BODY_BYTES = 1024 * 1024;
const TYPING_DELAY_MIN_MS = 1500;
const TYPING_DELAY_MAX_MS = 2800;

export interface HandlerDeps {
  fetch?: typeof fetch;
  wait?: (ms: number) => Promise<void>;
  now?: () => number;
  log?: LogFn;
}

interface WebhookPayload {
  entry?: Array<{
    changes?: Array<{
      value?: {
        messages?: IncomingMessage[];
      };
    }>;
  }>;
}

function defaultLog(entry: Record<string, unknown>): void {
  console.log(JSON.stringify(entry));
}

function defaultWait(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function randomTypingDelayMs(): number {
  return (
    TYPING_DELAY_MIN_MS +
    Math.random() * (TYPING_DELAY_MAX_MS - TYPING_DELAY_MIN_MS)
  );
}

async function timingSafeEqualStrings(a: string, b: string): Promise<boolean> {
  const enc = new TextEncoder();
  const [da, db] = await Promise.all([
    crypto.subtle.digest("SHA-256", enc.encode(a)),
    crypto.subtle.digest("SHA-256", enc.encode(b)),
  ]);
  return crypto.subtle.timingSafeEqual(da, db);
}

async function verifySignature(
  rawBytes: Uint8Array,
  signatureHeader: string | null,
  appSecret: string
): Promise<boolean> {
  if (!signatureHeader || !appSecret) {
    return false;
  }
  const key = await crypto.subtle.importKey(
    "raw",
    new TextEncoder().encode(appSecret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"]
  );
  const mac = await crypto.subtle.sign("HMAC", key, rawBytes);
  const expected =
    "sha256=" +
    Array.from(new Uint8Array(mac))
      .map((b) => b.toString(16).padStart(2, "0"))
      .join("");
  return timingSafeEqualStrings(signatureHeader, expected);
}

function extractMessages(payload: WebhookPayload): IncomingMessage[] {
  const messages: IncomingMessage[] = [];
  if (!Array.isArray(payload.entry)) {
    return messages;
  }
  for (const entry of payload.entry) {
    if (!Array.isArray(entry?.changes)) {
      continue;
    }
    for (const change of entry.changes) {
      const list = change?.value?.messages;
      if (Array.isArray(list)) {
        messages.push(...list);
      }
    }
  }
  return messages;
}

function describeRoute(plan: ReplyPlan): string {
  if ("text" in plan) {
    return "content_down";
  }
  if (plan.menu === "top") {
    return "top";
  }
  if ("topic" in plan.menu) {
    return "topic";
  }
  return "clarify";
}

async function processWebhook(
  payload: WebhookPayload,
  env: Env,
  deps: Required<HandlerDeps>
): Promise<void> {
  const messages = extractMessages(payload);
  for (const message of messages) {
    if (isIgnoredMessage(message)) {
      deps.log({
        event: "message_ignored",
        type: message.type ?? "unknown",
      });
      continue;
    }

    const content = await getContent(env, {
      fetch: deps.fetch,
      now: deps.now,
      log: deps.log,
    });
    const plan = route(message, content);
    if (!plan) {
      continue;
    }

    deps.log({
      event: "message_routed",
      type: message.type ?? "unknown",
      route: describeRoute(plan),
      version: content?.version ?? null,
    });

    if (message.id) {
      await sendWhatsAppPayload(env, buildMarkReadPayload(message.id), {
        fetch: deps.fetch,
        log: deps.log,
      });
    }

    await deps.wait(randomTypingDelayMs());

    if (message.from) {
      await sendWhatsAppPayload(
        env,
        buildReplyPayload(message.from, plan, content),
        {
          fetch: deps.fetch,
          log: deps.log,
        }
      );
    }
  }
}

export function createHandler(
  deps?: HandlerDeps
): ExportedHandlerFetchHandler<Env> {
  const resolvedDeps: Required<HandlerDeps> = {
    fetch: deps?.fetch ?? fetch,
    wait: deps?.wait ?? defaultWait,
    now: deps?.now ?? Date.now,
    log: deps?.log ?? defaultLog,
  };

  return async (request, env, ctx): Promise<Response> => {
    const url = new URL(request.url);
    if (url.pathname !== "/webhook") {
      return new Response("Not Found", { status: 404 });
    }

    if (request.method === "GET") {
      const mode = url.searchParams.get("hub.mode");
      const token = url.searchParams.get("hub.verify_token");
      const challenge = url.searchParams.get("hub.challenge");
      if (
        mode === "subscribe" &&
        token !== null &&
        challenge !== null &&
        env.VERIFY_TOKEN &&
        (await timingSafeEqualStrings(token, env.VERIFY_TOKEN))
      ) {
        return new Response(challenge, {
          status: 200,
          headers: { "content-type": "text/plain; charset=utf-8" },
        });
      }
      return new Response("Forbidden", { status: 403 });
    }

    if (request.method === "POST") {
      const contentLength = request.headers.get("content-length");
      if (contentLength !== null && Number(contentLength) > MAX_BODY_BYTES) {
        return new Response("Payload Too Large", { status: 413 });
      }

      const rawBytes = new Uint8Array(await request.arrayBuffer());
      if (rawBytes.byteLength > MAX_BODY_BYTES) {
        return new Response("Payload Too Large", { status: 413 });
      }

      const valid = await verifySignature(
        rawBytes,
        request.headers.get("x-hub-signature-256"),
        env.APP_SECRET
      );
      if (!valid) {
        return new Response("Unauthorized", { status: 401 });
      }

      let payload: WebhookPayload;
      try {
        const parsed = JSON.parse(new TextDecoder().decode(rawBytes));
        if (!parsed || typeof parsed !== "object") {
          throw new Error("Expected object");
        }
        payload = parsed as WebhookPayload;
      } catch {
        resolvedDeps.log({ event: "bad_json" });
        return new Response("OK", { status: 200 });
      }

      ctx.waitUntil(processWebhook(payload, env, resolvedDeps));
      return new Response("OK", { status: 200 });
    }

    return new Response("Method Not Allowed", { status: 405 });
  };
}

export default {
  fetch: createHandler(),
} satisfies ExportedHandler<Env>;
