import { env } from "cloudflare:test";
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  CACHE_TTL_MS,
  CONTENT_KV_KEY,
  computeVersion,
  getContent,
  normalizeDocText,
  parseDoc,
} from "../src/content";
import { route } from "../src/router";
import { CONTENT_DOWN_TEXT, MENU_TEXT } from "../src/texts";
import fixtureText from "./fixtures/content.txt?raw";
import golden from "./golden.json";

describe("0. Content (Google Doc fetch, normalize, parse, KV cache)", () => {
  beforeEach(async () => {
    await env.CONTENT_KV.delete(CONTENT_KV_KEY);
  });

  it("parses test/fixtures/content.txt into exact golden topics and sections", () => {
    const parsed = parseDoc(fixtureText, { log: () => {} });
    expect(parsed).toEqual(golden.topics);
  });

  it("normalizes BOM, CRLF, NBSP, and Google Docs bullet characters to identical parse", () => {
    const bulletChars = ["●", "•", "○", "◦", "■", "▪"];
    let idx = 0;
    const mangled =
      "\uFEFF" +
      fixtureText
        .split("\n")
        .map((line) => {
          if (line.startsWith("* ")) {
            const b = bulletChars[idx % bulletChars.length];
            idx += 1;
            return `  ${b} ${line.slice(2).replace(/ /g, "\u00A0")}`;
          }
          return line.replace(/ /g, "\u00A0");
        })
        .join("\r\n");

    const parsed = parseDoc(mangled, { log: () => {} });
    expect(parsed).toEqual(golden.topics);
  });

  it("ignores text before the first # topic heading", () => {
    const withPreamble =
      "הוראות עריכה לצוות\nשורה נוספת\n## כותרת לפני הנושא הראשון\n* בולט\n\n" +
      fixtureText;
    const parsed = parseDoc(withPreamble, { log: () => {} });
    expect(parsed).toEqual(golden.topics);
  });

  it("uses fresh KV copy (< 5 min old) without calling fetch", async () => {
    const normalized = normalizeDocText(fixtureText);
    const version = await computeVersion(normalized);
    const now = 1_700_000_000_000;
    await env.CONTENT_KV.put(
      CONTENT_KV_KEY,
      JSON.stringify({
        text: normalized,
        version,
        fetchedAt: now - (CACHE_TTL_MS - 1_000),
      })
    );

    const fetchMock = vi.fn<typeof fetch>();
    const content = await getContent(env, {
      fetch: fetchMock,
      now: () => now,
      log: () => {},
    });

    expect(fetchMock).not.toHaveBeenCalled();
    expect(content).not.toBeNull();
    expect(content!.version).toBe(version);
    expect(content!.topics.length).toBe(golden.topics.length);
  });

  it("fetches Doc and updates KV when copy is older than 5 minutes", async () => {
    const oldText = "# נושא ישן 🏊\n* שורה ישנה\n";
    const oldVersion = await computeVersion(oldText);
    const now = 1_700_000_000_000;
    await env.CONTENT_KV.put(
      CONTENT_KV_KEY,
      JSON.stringify({
        text: oldText,
        version: oldVersion,
        fetchedAt: now - (CACHE_TTL_MS + 1_000),
      })
    );

    const logs: Record<string, unknown>[] = [];
    const fetchMock = vi.fn<typeof fetch>(async () => {
      return new Response(fixtureText, {
        status: 200,
        headers: { "content-type": "text/plain; charset=utf-8" },
      });
    });

    const content = await getContent(env, {
      fetch: fetchMock,
      now: () => now,
      log: (e) => logs.push(e),
    });

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [calledUrl] = fetchMock.mock.calls[0];
    expect(calledUrl).toBe(
      `https://docs.google.com/document/d/${env.CONTENT_DOC_ID}/export?format=txt`
    );

    const expectedVersion = await computeVersion(normalizeDocText(fixtureText));
    expect(content!.version).toBe(expectedVersion);

    const stored = JSON.parse((await env.CONTENT_KV.get(CONTENT_KV_KEY))!);
    expect(stored.version).toBe(expectedVersion);
    expect(stored.fetchedAt).toBe(now);
    expect(
      logs.some(
        (l) => l.event === "content_refreshed" && l.version === expectedVersion
      )
    ).toBe(true);
  });

  it("falls back to stale KV copy without updating fetchedAt on fetch error, text/html, or 0 topics", async () => {
    const normalized = normalizeDocText(fixtureText);
    const version = await computeVersion(normalized);
    const oldFetchedAt = 1_700_000_000_000 - CACHE_TTL_MS - 60_000;
    const now = 1_700_000_000_000;

    const failureCases: Array<{
      name: string;
      fetchImpl: typeof fetch;
      expectedEvent: string;
    }> = [
      {
        name: "network failure",
        fetchImpl: vi.fn(async () => {
          throw new Error("network down");
        }),
        expectedEvent: "content_stale",
      },
      {
        name: "non-200 status",
        fetchImpl: vi.fn(async () => new Response("error", { status: 503 })),
        expectedEvent: "content_stale",
      },
      {
        name: "text/html response (unshared doc)",
        fetchImpl: vi.fn(
          async () =>
            new Response("<html>Sign in</html>", {
              status: 200,
              headers: { "content-type": "text/html; charset=utf-8" },
            })
        ),
        expectedEvent: "content_stale",
      },
      {
        name: "0 topics",
        fetchImpl: vi.fn(
          async () =>
            new Response("just some instructions without headings", {
              status: 200,
              headers: { "content-type": "text/plain" },
            })
        ),
        expectedEvent: "content_invalid",
      },
    ];

    for (const tc of failureCases) {
      await env.CONTENT_KV.put(
        CONTENT_KV_KEY,
        JSON.stringify({ text: normalized, version, fetchedAt: oldFetchedAt })
      );
      const logs: Record<string, unknown>[] = [];
      const content = await getContent(env, {
        fetch: tc.fetchImpl,
        now: () => now,
        log: (e) => logs.push(e),
      });

      expect(content, tc.name).not.toBeNull();
      expect(content!.version, tc.name).toBe(version);
      const stored = JSON.parse((await env.CONTENT_KV.get(CONTENT_KV_KEY))!);
      expect(stored.fetchedAt, tc.name).toBe(oldFetchedAt);
      expect(
        logs.some((l) => l.event === tc.expectedEvent),
        tc.name
      ).toBe(true);
    }
  });

  it("returns null when no KV copy exists and Doc fetch fails, and router sends CONTENT_DOWN_TEXT", async () => {
    const fetchMock = vi.fn<typeof fetch>(async () => {
      throw new Error("offline");
    });

    const content = await getContent(env, {
      fetch: fetchMock,
      log: () => {},
    });
    expect(content).toBeNull();

    const plan = route({ type: "text", text: { body: "שלום" } }, content);
    expect(plan).toEqual({ text: CONTENT_DOWN_TEXT });
  });

  it("truncates to 10 topics and 9 sections per topic and logs content_truncated", () => {
    const elevenTopics = Array.from(
      { length: 11 },
      (_, i) => `# נושא ${i + 1} 🏊\n* תוכן ${i + 1}`
    ).join("\n\n");
    const topicLogs: Record<string, unknown>[] = [];
    const parsedTopics = parseDoc(elevenTopics, {
      log: (e) => topicLogs.push(e),
    });
    expect(parsedTopics).not.toBeNull();
    expect(parsedTopics!.length).toBe(10);
    expect(
      topicLogs.some(
        (l) => l.event === "content_truncated" && l.topicCount === 11
      )
    ).toBe(true);

    const tenSections =
      "# נושא אחד 🏊\n" +
      Array.from(
        { length: 10 },
        (_, i) => `## סעיף ${i + 1}\n* פרט ${i + 1}`
      ).join("\n");
    const sectionLogs: Record<string, unknown>[] = [];
    const parsedSections = parseDoc(tenSections, {
      log: (e) => sectionLogs.push(e),
    });
    expect(parsedSections).not.toBeNull();
    expect(parsedSections![0].sections.length).toBe(9);
    expect(
      sectionLogs.some(
        (l) => l.event === "content_truncated" && l.sectionCount === 10
      )
    ).toBe(true);
  });

  it("produces a new version when Doc changes so old-version taps get the top menu", async () => {
    const now = 1_700_000_000_000;
    const v1Content = await getContent(env, {
      fetch: vi.fn(
        async () =>
          new Response(fixtureText, {
            status: 200,
            headers: { "content-type": "text/plain" },
          })
      ),
      now: () => now,
      log: () => {},
    });
    expect(v1Content).not.toBeNull();

    const editedText = fixtureText.replace("40 ש\"ח", "45 ש\"ח");
    const v2Content = await getContent(env, {
      fetch: vi.fn(
        async () =>
          new Response(editedText, {
            status: 200,
            headers: { "content-type": "text/plain" },
          })
      ),
      now: () => now + CACHE_TTL_MS + 1_000,
      log: () => {},
    });
    expect(v2Content).not.toBeNull();
    expect(v2Content!.version).not.toBe(v1Content!.version);

    const staleTap = route(
      {
        type: "interactive",
        interactive: {
          type: "list_reply",
          list_reply: { id: `${v1Content!.version}|t|0`, title: "בריכה 🏊" },
        },
      },
      v2Content
    );
    expect(staleTap).toEqual({ body: MENU_TEXT, menu: "top" });
  });
});
