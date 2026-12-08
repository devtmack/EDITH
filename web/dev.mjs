// Local development only: serves web/public and passes /api/* to an engine on this
// machine, the way the Pages Function does in production (minus Cloudflare Access).
//   python -m edith serve            (engine on 127.0.0.1:8000)
//   node web/dev.mjs                 (site on http://127.0.0.1:8787)
// Listens on 127.0.0.1 only. Never deploy this.
import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { extname, join, normalize } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("./public/", import.meta.url));
const ENGINE = process.env.EDITH_API_ORIGIN || "http://127.0.0.1:8000";
const PORT = Number(process.env.PORT || 8787);
const TYPES = { ".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml" };

async function proxy(req, res) {
  const chunks = [];
  for await (const c of req) chunks.push(c);
  const headers = {};
  for (const k of ["accept", "content-type", "x-csrf-token", "cookie"]) if (req.headers[k]) headers[k] = req.headers[k];
  const up = await fetch(ENGINE + req.url, {
    method: req.method, headers, redirect: "manual",
    body: ["GET", "HEAD"].includes(req.method) ? undefined : Buffer.concat(chunks),
  });
  const out = { "content-type": up.headers.get("content-type") || "application/octet-stream", "cache-control": "no-store" };
  const cookie = up.headers.getSetCookie().filter((c) => c.startsWith("edith_session="));
  if (cookie.length) out["set-cookie"] = cookie;
  res.writeHead(up.status, out).end(Buffer.from(await up.arrayBuffer()));
}

async function file(req, res) {
  const path = normalize(decodeURIComponent(new URL(req.url, "http://x").pathname)).replace(/^(\.\.[/\\])+/, "");
  let name = join(ROOT, path);
  if (!name.startsWith(ROOT) || !extname(name)) name = join(ROOT, "index.html");
  try {
    res.writeHead(200, { "content-type": TYPES[extname(name)] || "application/octet-stream" }).end(await readFile(name));
  } catch {
    res.writeHead(200, { "content-type": TYPES[".html"] }).end(await readFile(join(ROOT, "index.html")));
  }
}

createServer((req, res) => {
  (req.url.startsWith("/api/") ? proxy : file)(req, res).catch((e) => {
    res.writeHead(502, { "content-type": "application/json" }).end(JSON.stringify({ error: String(e.message || e) }));
  });
}).listen(PORT, "127.0.0.1", () => console.log(`EDITH site on http://127.0.0.1:${PORT}, engine at ${ENGINE}`));
