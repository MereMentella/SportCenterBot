#!/usr/bin/env node
/**
 * Fetches the live Google Doc export once and compares its normalized parse
 * against test/fixtures/content.txt. Prints MATCH on parity, or the first diff.
 */

import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = dirname(fileURLToPath(import.meta.url));
const WORKER_DIR = resolve(__dirname, "..");
const FIXTURE_PATH = resolve(WORKER_DIR, "test/fixtures/content.txt");
const WRANGLER_PATH = resolve(WORKER_DIR, "wrangler.jsonc");

function readDocIdFromWrangler() {
  const raw = readFileSync(WRANGLER_PATH, "utf8");
  const stripped = raw
    .replace(/^\s*\/\/.*$/gm, "")
    .replace(/\/\*[\s\S]*?\*\//g, "");
  const config = JSON.parse(stripped);
  const id = config?.vars?.CONTENT_DOC_ID;
  if (!id || typeof id !== "string") {
    throw new Error("CONTENT_DOC_ID not found in wrangler.jsonc");
  }
  return id;
}

function normalizeDocText(raw) {
  return raw
    .replace(/^\uFEFF/, "")
    .replace(/\r\n/g, "\n")
    .replace(/\u00A0/g, " ")
    .split("\n")
    .map((line) => line.replace(/^[ \t]*[●•○◦■▪] /, "* "))
    .join("\n");
}

function parseSections(rawText) {
  const text = rawText.replace(/^\uFEFF+/, "").trim();
  const lines = text
    .split("\n")
    .map((l) => l.trim())
    .filter((l) => l.length > 0);
  if (lines.length === 0) {
    return ["", []];
  }

  const pageTitle = lines[0].replace(/^#+/, "").trim();
  const rest = lines.slice(1);
  const explicitSections = rest.some((l) => l.startsWith("##"));
  const sections = [];
  let header = null;
  let body = [];

  const flush = () => {
    if (header && body.length > 0) {
      sections.push({ header, body: body.join("\n") });
    }
  };

  const consumeHeaderBlock = (start) => {
    const parts = [];
    let j = start;
    while (j < rest.length && !rest[j].startsWith("*") && !rest[j].startsWith("##")) {
      parts.push(rest[j].replace(/:+$/, "").trim());
      j += 1;
    }
    return [parts.join(" — "), j];
  };

  let i = 0;
  while (i < rest.length) {
    const raw = rest[i];
    if (raw.startsWith("##")) {
      flush();
      header = raw.replace(/^#+/, "").trim().replace(/:+$/, "").trim();
      body = [];
      i += 1;
    } else if (raw.startsWith("*") || explicitSections) {
      if (header === null) {
        header = pageTitle;
      }
      body.push(raw);
      i += 1;
    } else if (body.length === 0) {
      flush();
      [header, i] = consumeHeaderBlock(i);
      body = [];
    } else if (raw.endsWith(":") || raw.length < 45) {
      const [candidateHeader, j] = consumeHeaderBlock(i);
      if (j < rest.length && rest[j].startsWith("*")) {
        flush();
        header = candidateHeader;
        body = [];
        i = j;
      } else {
        body.push(raw);
        i += 1;
      }
    } else {
      body.push(raw);
      i += 1;
    }
  }
  flush();
  return [pageTitle, sections];
}

function parseDoc(raw) {
  const normalized = normalizeDocText(raw);
  const lines = normalized.split("\n");
  const blocks = [];
  let current = null;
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
  const topics = [];
  for (const block of blocks) {
    const [title, sections] = parseSections(block.join("\n"));
    if (!title || sections.length === 0) {
      return null;
    }
    topics.push({ title, sections });
  }
  return topics;
}

function firstDiff(expected, actual) {
  if (!actual) {
    return "Live Doc failed to parse into valid topics/sections";
  }
  if (expected.length !== actual.length) {
    return `Topic count differs: fixture=${expected.length}, live=${actual.length}`;
  }
  for (let ti = 0; ti < expected.length; ti += 1) {
    const et = expected[ti];
    const at = actual[ti];
    if (et.title !== at.title) {
      return `Topic[${ti}] title differs:\n  fixture: ${JSON.stringify(et.title)}\n  live:    ${JSON.stringify(at.title)}`;
    }
    if (et.sections.length !== at.sections.length) {
      return `Topic[${ti}] (${et.title}) section count differs: fixture=${et.sections.length}, live=${at.sections.length}`;
    }
    for (let si = 0; si < et.sections.length; si += 1) {
      const es = et.sections[si];
      const as = at.sections[si];
      if (es.header !== as.header) {
        return `Topic[${ti}].section[${si}] header differs:\n  fixture: ${JSON.stringify(es.header)}\n  live:    ${JSON.stringify(as.header)}`;
      }
      if (es.body !== as.body) {
        return `Topic[${ti}].section[${si}] (${es.header}) body differs:\n  fixture: ${JSON.stringify(es.body)}\n  live:    ${JSON.stringify(as.body)}`;
      }
    }
  }
  return null;
}

async function main() {
  const docId = process.env.CONTENT_DOC_ID || readDocIdFromWrangler();
  const url = `https://docs.google.com/document/d/${docId}/export?format=txt`;
  const res = await fetch(url, {
    redirect: "follow",
    signal: AbortSignal.timeout(8000),
  });
  const contentType = (res.headers.get("content-type") || "").toLowerCase();
  if (res.status !== 200 || !contentType.startsWith("text/plain")) {
    console.error(
      `Fetch failed: status=${res.status}, content-type=${contentType || "(none)"}`
    );
    process.exit(1);
  }

  const liveTopics = parseDoc(await res.text());
  const fixtureTopics = parseDoc(readFileSync(FIXTURE_PATH, "utf8"));
  const diff = firstDiff(fixtureTopics, liveTopics);
  if (diff) {
    console.error(`MISMATCH: ${diff}`);
    process.exit(1);
  }
  console.log("MATCH");
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
