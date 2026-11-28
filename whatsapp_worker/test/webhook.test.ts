import {
  createExecutionContext,
  env,
  waitOnExecutionContext,
} from "cloudflare:test";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { CONTENT_KV_KEY, computeVersion, normalizeDocText } from "../src/content";
import { createHandler } from "../src/index";
import { route } from "../src/router";
import { GREETING_TEXT, THANKS_TEXT } from "../src/texts";
import fixtureText from "./fixtures/content.txt?raw";

const TEST_PHONE = "972501234567";
const TEST_NAME = "ישראל ישראלי";

async function signBody(body: string, secret: string): Promise<string> {
  const key = await crypto.subtle.importKey(
    "raw",
    new TextEncoder().encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"]
  );
  const mac = await crypto.subtle.sign(
    "HMAC",
    key,
    new TextEncoder().encode(body)
  );
  return (
    "sha256=" +
    Array.from(new Uint8Array(mac))
      .map((b) => b.toString(16).padStart(2, "0"))
      .join("")
  );
}

function makeWebhookPayload(messages: unknown[], statuses?: unknown[]) {
  return {
    object: "whatsapp_business_account",
    entry: [
      {
        id: "1794087135418651",
        changes: [
          {
            field: "messages",
            value: {
              messaging_product: "whatsapp",
              contacts: [
                {
                  profile: { name: TEST_NAME },
                  wa_id: TEST_PHONE,
                },
              ],
              ...(messages.length > 0 ? { messages } : {}),
              ...(statuses ? { statuses } : {}),
            },
          },
        ],
      },
    ],
  };
}

async function seedFreshContent(): Promise<string> {
  const normalized = normalizeDocText(fixtureText);
  const version = await computeVersion(normalized);
  await env.CONTENT_KV.put(
    CONTENT_KV_KEY,
    JSON.stringify({ text: normalized, version, fetchedAt: Date.now() })
  );
  return version;
}

describe("5 & 6. Webhook and Privacy", () => {
  beforeEach(async () => {
    await env.CONTENT_KV.delete(CONTENT_KV_KEY);
  });

  it("GET /webhook verifies token and returns challenge; rejects wrong token; 404 on other paths", async () => {
    const handler = createHandler({ wait: async () => {} });

    const okCtx = createExecutionContext();
    const okRes = await handler(
      new Request(
        `https://example.com/webhook?hub.mode=subscribe&hub.verify_token=${env.VERIFY_TOKEN}&hub.challenge=chal_123`
      ),
      env,
      okCtx
    );
    await waitOnExecutionContext(okCtx);
    expect(okRes.status).toBe(200);
    expect(await okRes.text()).toBe("chal_123");

    const badCtx = createExecutionContext();
    const badRes = await handler(
      new Request(
        "https://example.com/webhook?hub.mode=subscribe&hub.verify_token=wrong&hub.challenge=chal_123"
      ),
      env,
      badCtx
    );
    await waitOnExecutionContext(badCtx);
    expect(badRes.status).toBe(403);

    const notFoundCtx = createExecutionContext();
    const notFoundRes = await handler(
      new Request("https://example.com/health"),
      env,
      notFoundCtx
    );
    await waitOnExecutionContext(notFoundCtx);
    expect(notFoundRes.status).toBe(404);
  });

  it("POST /webhook rejects bad or missing signature with 401 and makes no fetch", async () => {
    const fetchMock = vi.fn<typeof fetch>();
    const handler = createHandler({ fetch: fetchMock, wait: async () => {} });
    const body = JSON.stringify(
      makeWebhookPayload([
        { from: TEST_PHONE, id: "wamid.1", type: "text", text: { body: "היי" } },
      ])
    );

    const ctx = createExecutionContext();
    const res = await handler(
      new Request("https://example.com/webhook", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          "x-hub-signature-256": "sha256=deadbeef",
        },
        body,
      }),
      env,
      ctx
    );
    await waitOnExecutionContext(ctx);
    expect(res.status).toBe(401);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("POST /webhook with good signature returns 200, marks read before sending reply to right URL with Bearer token", async () => {
    await seedFreshContent();
    const calls: Array<{ url: string; auth: string | null; body: unknown }> = [];
    const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const headers = new Headers(init?.headers);
      calls.push({
        url,
        auth: headers.get("authorization"),
        body: JSON.parse(String(init?.body ?? "{}")),
      });
      return new Response(JSON.stringify({ messages: [{ id: "wamid.out" }] }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    });

    const waitMock = vi.fn<(ms: number) => Promise<void>>(async () => {});
    const handler = createHandler({
      fetch: fetchMock,
      wait: waitMock,
      log: () => {},
    });

    const rawBody = JSON.stringify(
      makeWebhookPayload([
        { from: TEST_PHONE, id: "wamid.1", type: "text", text: { body: "היי" } },
      ])
    );
    const sig = await signBody(rawBody, env.APP_SECRET);

    const ctx = createExecutionContext();
    const res = await handler(
      new Request("https://example.com/webhook", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          "x-hub-signature-256": sig,
        },
        body: rawBody,
      }),
      env,
      ctx
    );
    expect(res.status).toBe(200);
    await waitOnExecutionContext(ctx);

    const expectedUrl = `https://graph.facebook.com/${env.GRAPH_API_VERSION}/${env.PHONE_NUMBER_ID}/messages`;
    expect(calls).toHaveLength(2);
    expect(calls[0].url).toBe(expectedUrl);
    expect(calls[0].auth).toBe(`Bearer ${env.WHATSAPP_TOKEN}`);
    expect(calls[0].body).toEqual({
      messaging_product: "whatsapp",
      status: "read",
      message_id: "wamid.1",
      typing_indicator: { type: "text" },
    });

    expect(waitMock).toHaveBeenCalledTimes(1);
    expect(waitMock.mock.calls[0][0]).toBeGreaterThanOrEqual(1500);
    expect(waitMock.mock.calls[0][0]).toBeLessThanOrEqual(2800);

    expect(calls[1].url).toBe(expectedUrl);
    expect(calls[1].auth).toBe(`Bearer ${env.WHATSAPP_TOKEN}`);
    expect((calls[1].body as { to: string; type: string; interactive: { body: { text: string } } }).to).toBe(TEST_PHONE);
    expect((calls[1].body as { type: string }).type).toBe("interactive");
    expect(
      (calls[1].body as { interactive: { body: { text: string } } }).interactive.body.text
    ).toBe(GREETING_TEXT);
  });

  it("POST /webhook rejects payloads over 1 MB with 413", async () => {
    const fetchMock = vi.fn<typeof fetch>();
    const handler = createHandler({ fetch: fetchMock, wait: async () => {} });
    const huge = "a".repeat(1024 * 1024 + 1);

    const ctx = createExecutionContext();
    const res = await handler(
      new Request("https://example.com/webhook", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          "content-length": String(huge.length),
        },
        body: huge,
      }),
      env,
      ctx
    );
    await waitOnExecutionContext(ctx);
    expect(res.status).toBe(413);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("POST /webhook returns 200 and makes no fetch on invalid JSON", async () => {
    const fetchMock = vi.fn<typeof fetch>();
    const logs: Record<string, unknown>[] = [];
    const handler = createHandler({
      fetch: fetchMock,
      wait: async () => {},
      log: (e) => logs.push(e),
    });

    const badJson = "{not valid json";
    const sig = await signBody(badJson, env.APP_SECRET);

    const ctx = createExecutionContext();
    const res = await handler(
      new Request("https://example.com/webhook", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          "x-hub-signature-256": sig,
        },
        body: badJson,
      }),
      env,
      ctx
    );
    await waitOnExecutionContext(ctx);
    expect(res.status).toBe(200);
    expect(fetchMock).not.toHaveBeenCalled();
    expect(logs.some((l) => l.event === "bad_json")).toBe(true);
  });

  it("POST /webhook processes 2 messages in one payload sequentially and in order", async () => {
    await seedFreshContent();
    const events: string[] = [];
    const fetchMock = vi.fn<typeof fetch>(async (_input, init) => {
      const parsed = JSON.parse(String(init?.body ?? "{}"));
      if (parsed.status === "read") {
        events.push(`read:${parsed.message_id}`);
      } else {
        events.push(`send:${parsed.interactive.body.text}`);
      }
      return new Response(JSON.stringify({ ok: true }), { status: 200 });
    });

    const handler = createHandler({
      fetch: fetchMock,
      wait: async () => {},
      log: () => {},
    });

    const rawBody = JSON.stringify(
      makeWebhookPayload([
        { from: TEST_PHONE, id: "wamid.first", type: "text", text: { body: "שלום" } },
        { from: TEST_PHONE, id: "wamid.second", type: "text", text: { body: "תודה" } },
      ])
    );
    const sig = await signBody(rawBody, env.APP_SECRET);

    const ctx = createExecutionContext();
    const res = await handler(
      new Request("https://example.com/webhook", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          "x-hub-signature-256": sig,
        },
        body: rawBody,
      }),
      env,
      ctx
    );
    expect(res.status).toBe(200);
    await waitOnExecutionContext(ctx);

    expect(events).toEqual([
      "read:wamid.first",
      `send:${GREETING_TEXT}`,
      "read:wamid.second",
      `send:${THANKS_TEXT}`,
    ]);
  });

  it("POST /webhook ignores status-only payloads with no fetch", async () => {
    const fetchMock = vi.fn<typeof fetch>();
    const handler = createHandler({ fetch: fetchMock, wait: async () => {} });
    const rawBody = JSON.stringify(
      makeWebhookPayload([], [
        { id: "wamid.out", status: "delivered", recipient_id: TEST_PHONE },
      ])
    );
    const sig = await signBody(rawBody, env.APP_SECRET);

    const ctx = createExecutionContext();
    const res = await handler(
      new Request("https://example.com/webhook", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          "x-hub-signature-256": sig,
        },
        body: rawBody,
      }),
      env,
      ctx
    );
    expect(res.status).toBe(200);
    await waitOnExecutionContext(ctx);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("logs send_failed with status and Meta error code on non-2xx without retrying", async () => {
    await seedFreshContent();
    const logs: Record<string, unknown>[] = [];
    const fetchMock = vi.fn<typeof fetch>(async () => {
      return new Response(
        JSON.stringify({ error: { code: 131030, message: "not allowed" } }),
        { status: 400, headers: { "content-type": "application/json" } }
      );
    });

    const handler = createHandler({
      fetch: fetchMock,
      wait: async () => {},
      log: (e) => logs.push(e),
    });
    const rawBody = JSON.stringify(
      makeWebhookPayload([
        { from: TEST_PHONE, id: "wamid.fail", type: "text", text: { body: "היי" } },
      ])
    );
    const sig = await signBody(rawBody, env.APP_SECRET);

    const ctx = createExecutionContext();
    const res = await handler(
      new Request("https://example.com/webhook", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          "x-hub-signature-256": sig,
        },
        body: rawBody,
      }),
      env,
      ctx
    );
    expect(res.status).toBe(200);
    await waitOnExecutionContext(ctx);

    // Exactly 2 calls: mark-read + reply (no retries)
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(
      logs.filter(
        (l) =>
          l.event === "send_failed" &&
          l.status === 400 &&
          l.errorCode === 131030
      )
    ).toHaveLength(2);
  });

  it("6. Privacy: no console.log line contains phone number, wa_id, name, or message text", async () => {
    const version = await seedFreshContent();
    const captured: string[] = [];
    const logSpy = vi.spyOn(console, "log").mockImplementation((...args) => {
      captured.push(args.map((a) => String(a)).join(" "));
    });

    try {
      const fetchMock = vi.fn<typeof fetch>(async () => {
        return new Response(JSON.stringify({ ok: true }), { status: 200 });
      });
      const handler = createHandler({
        fetch: fetchMock,
        wait: async () => {},
      });

      const sensitiveTexts = [
        "מתי הבריכה פתוחה",
        "SECRET_UNMATCHED_QUERY_999",
        "כמה עולה מנוי",
        "תודה רבה",
      ];

      // Exercise router directly too (in case anything ever logged there)
      route({ type: "text", text: { body: sensitiveTexts[0] } }, null);

      const messages = [
        ...sensitiveTexts.map((body, idx) => ({
          from: TEST_PHONE,
          id: `wamid.p${idx}`,
          type: "text",
          text: { body },
        })),
        {
          from: TEST_PHONE,
          id: "wamid.tap",
          type: "interactive",
          interactive: {
            type: "list_reply",
            list_reply: { id: `${version}|t|0`, title: "בריכה 🏊" },
          },
        },
        { from: TEST_PHONE, id: "wamid.react", type: "reaction" },
        { from: TEST_PHONE, id: "wamid.img", type: "image" },
      ];

      const rawBody = JSON.stringify(makeWebhookPayload(messages));
      const sig = await signBody(rawBody, env.APP_SECRET);

      const ctx = createExecutionContext();
      await handler(
        new Request("https://example.com/webhook", {
          method: "POST",
          headers: {
            "content-type": "application/json",
            "x-hub-signature-256": sig,
          },
          body: rawBody,
        }),
        env,
        ctx
      );
      await waitOnExecutionContext(ctx);

      expect(captured.length).toBeGreaterThan(0);
      for (const line of captured) {
        expect(() => JSON.parse(line)).not.toThrow();
        expect(line).not.toContain(TEST_PHONE);
        expect(line).not.toContain(TEST_NAME);
        for (const text of sensitiveTexts) {
          expect(line).not.toContain(text);
        }
      }
    } finally {
      logSpy.mockRestore();
    }
  });
});
