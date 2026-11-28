import {
  buildIndex,
  parseSections,
  type IndexedTopic,
  type RawTopic,
} from "./matcher";

export const CONTENT_KV_KEY = "content";
export const CACHE_TTL_MS = 5 * 60 * 1000;
export const FETCH_TIMEOUT_MS = 8_000;
export const MAX_TOPICS = 10;
export const MAX_SECTIONS = 9;

export interface LoadedContent {
  version: string;
  topics: IndexedTopic[];
}

export interface CachedContent {
  text: string;
  version: string;
  fetchedAt: number;
}

export type LogFn = (entry: Record<string, unknown>) => void;

export interface ContentDeps {
  fetch?: typeof fetch;
  now?: () => number;
  log?: LogFn;
}

function defaultLog(entry: Record<string, unknown>): void {
  console.log(JSON.stringify(entry));
}

export function normalizeDocText(raw: string): string {
  return raw
    .replace(/^\uFEFF/, "")
    .replace(/\r\n/g, "\n")
    .replace(/\u00A0/g, " ")
    .split("\n")
    .map((line) => line.replace(/^[ \t]*[●•○◦■▪] /, "* "))
    .join("\n");
}

export function parseDoc(
  raw: string,
  opts?: { log?: LogFn }
): RawTopic[] | null {
  const log = opts?.log ?? defaultLog;
  const normalized = normalizeDocText(raw);
  const lines = normalized.split("\n");

  const blocks: string[][] = [];
  let current: string[] | null = null;
  for (const line of lines) {
    if (line.trimStart().startsWith("# ")) {
      if (current !== null) {
        blocks.push(current);
      }
      current = [line.trimStart()];
    } else if (current !== null) {
      current.push(line);
    }
  }
  if (current !== null) {
    blocks.push(current);
  }

  if (blocks.length === 0) {
    return null;
  }

  const parsed: RawTopic[] = [];
  for (const block of blocks) {
    const [title, sections] = parseSections(block.join("\n"));
    if (!title || sections.length === 0) {
      return null;
    }
    parsed.push({ title, sections });
  }

  let topics = parsed;
  if (topics.length > MAX_TOPICS) {
    log({
      event: "content_truncated",
      topicCount: topics.length,
      keptTopics: MAX_TOPICS,
    });
    topics = topics.slice(0, MAX_TOPICS);
  }

  const bounded: RawTopic[] = topics.map((topic) => {
    if (topic.sections.length > MAX_SECTIONS) {
      log({
        event: "content_truncated",
        sectionCount: topic.sections.length,
        keptSections: MAX_SECTIONS,
      });
      return {
        title: topic.title,
        sections: topic.sections.slice(0, MAX_SECTIONS),
      };
    }
    return topic;
  });

  return bounded;
}

export async function computeVersion(text: string): Promise<string> {
  const bytes = new TextEncoder().encode(text);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("")
    .slice(0, 8);
}

function parseCached(raw: string | null): CachedContent | null {
  if (!raw) {
    return null;
  }
  try {
    const data = JSON.parse(raw) as Partial<CachedContent>;
    if (
      typeof data.text === "string" &&
      typeof data.version === "string" &&
      typeof data.fetchedAt === "number"
    ) {
      return {
        text: data.text,
        version: data.version,
        fetchedAt: data.fetchedAt,
      };
    }
    return null;
  } catch {
    return null;
  }
}

function buildFromCached(
  cached: CachedContent | null,
  log: LogFn
): LoadedContent | null {
  if (!cached) {
    return null;
  }
  const parsed = parseDoc(cached.text, { log });
  if (!parsed) {
    return null;
  }
  return { version: cached.version, topics: buildIndex(parsed) };
}

export async function getContent(
  env: Pick<Env, "CONTENT_KV" | "CONTENT_DOC_ID">,
  deps?: ContentDeps
): Promise<LoadedContent | null> {
  const fetchImpl = deps?.fetch ?? fetch;
  const now = deps?.now ?? Date.now;
  const log = deps?.log ?? defaultLog;

  const cached = parseCached(await env.CONTENT_KV.get(CONTENT_KV_KEY));
  if (cached && now() - cached.fetchedAt < CACHE_TTL_MS) {
    const built = buildFromCached(cached, log);
    if (built) {
      return built;
    }
  }

  const url = `https://docs.google.com/document/d/${env.CONTENT_DOC_ID}/export?format=txt`;
  let res: Response;
  try {
    res = await fetchImpl(url, {
      redirect: "follow",
      signal: AbortSignal.timeout(FETCH_TIMEOUT_MS),
    });
  } catch {
    log({ event: "content_stale", version: cached?.version ?? null });
    return buildFromCached(cached, log);
  }

  const contentType = (res.headers.get("content-type") ?? "").toLowerCase();
  if (res.status !== 200 || !contentType.startsWith("text/plain")) {
    log({
      event: "content_stale",
      status: res.status,
      version: cached?.version ?? null,
    });
    return buildFromCached(cached, log);
  }

  const normalized = normalizeDocText(await res.text());
  const parsed = parseDoc(normalized, { log });
  if (!parsed) {
    log({ event: "content_invalid", version: cached?.version ?? null });
    return buildFromCached(cached, log);
  }

  const version = await computeVersion(normalized);
  const nextCache: CachedContent = {
    text: normalized,
    version,
    fetchedAt: now(),
  };
  await env.CONTENT_KV.put(CONTENT_KV_KEY, JSON.stringify(nextCache));

  if (!cached || cached.version !== version) {
    log({
      event: "content_refreshed",
      version,
      topicCount: parsed.length,
      sectionCount: parsed.reduce((sum, t) => sum + t.sections.length, 0),
    });
  }

  return { version, topics: buildIndex(parsed) };
}
