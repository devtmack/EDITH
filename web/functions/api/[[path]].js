// Pages Function: forwards /api/* from the website to the EDITH engine.
//
// The browser only ever talks to osint.mackdesk.com. This function checks that the
// request came through Cloudflare Access (the user's Access JWT for the website),
// then calls the engine's own hostname with a Cloudflare Access service token that
// only this function holds. The engine checks Access again and then EDITH's login.
//
// Settings on the Pages project (Settings > Variables and Secrets):
//   EDITH_API_ORIGIN       https://edith-api.mackdesk.com   (plain variable)
//   ACCESS_TEAM_DOMAIN     <team>.cloudflareaccess.com      (plain variable)
//   ACCESS_AUD             AUD tag of the website's Access app (plain variable)
//   CF_ACCESS_CLIENT_ID     service token id                (secret)
//   CF_ACCESS_CLIENT_SECRET service token secret            (secret)

const certCache = { url: "", keys: null, at: 0 };

function b64urlDecode(s) {
  s = s.replace(/-/g, "+").replace(/_/g, "/");
  while (s.length % 4) s += "=";
  return Uint8Array.from(atob(s), (c) => c.charCodeAt(0));
}

async function accessKeys(team, refresh) {
  const url = `https://${team}/cdn-cgi/access/certs`;
  if (!refresh && certCache.url === url && certCache.keys && Date.now() - certCache.at < 3600_000) {
    return certCache.keys;
  }
  const r = await fetch(url);
  if (!r.ok) throw new Error("certs " + r.status);
  certCache.keys = (await r.json()).keys || [];
  certCache.url = url;
  certCache.at = Date.now();
  return certCache.keys;
}

// Verifies a Cloudflare Access JWT (RS256): signature, issuer, audience and expiry.
export async function verifyAccessJwt(token, team, aud, now = Date.now() / 1000) {
  if (!token || !team || !aud) return null;
  const parts = token.split(".");
  if (parts.length !== 3) return null;
  let header, payload;
  try {
    header = JSON.parse(new TextDecoder().decode(b64urlDecode(parts[0])));
    payload = JSON.parse(new TextDecoder().decode(b64urlDecode(parts[1])));
  } catch {
    return null;
  }
  if (header.alg !== "RS256") return null;
  let jwk = (await accessKeys(team, false)).find((k) => k.kid === header.kid);
  if (!jwk) jwk = (await accessKeys(team, true)).find((k) => k.kid === header.kid);
  if (!jwk) return null;
  const key = await crypto.subtle.importKey(
    "jwk", { kty: jwk.kty, n: jwk.n, e: jwk.e, alg: "RS256", ext: true },
    { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" }, false, ["verify"],
  );
  const ok = await crypto.subtle.verify(
    "RSASSA-PKCS1-v1_5", key, b64urlDecode(parts[2]),
    new TextEncoder().encode(parts[0] + "." + parts[1]),
  );
  if (!ok) return null;
  const auds = Array.isArray(payload.aud) ? payload.aud : [payload.aud];
  if (payload.iss !== `https://${team}`) return null;
  if (!auds.includes(aud)) return null;
  if (typeof payload.exp !== "number" || payload.exp < now - 30) return null;
  return payload;
}

function json(status, body) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", "cache-control": "no-store" },
  });
}

// Drops the website's Access cookie; keeps EDITH's own session cookie.
function engineCookies(cookie) {
  return (cookie || "")
    .split(";")
    .map((c) => c.trim())
    .filter((c) => c && !/^CF_Authorization=/i.test(c))
    .join("; ");
}

const SETTINGS = ["EDITH_API_ORIGIN", "ACCESS_TEAM_DOMAIN", "ACCESS_AUD", "CF_ACCESS_CLIENT_ID", "CF_ACCESS_CLIENT_SECRET"];

export async function onRequest({ request, env }) {
  const missing = SETTINGS.filter((name) => !env[name]);
  if (missing.length) {
    return json(500, { error: "The website isn't set up to reach the engine yet. Missing: " + missing.join(", ") });
  }
  const team = env.ACCESS_TEAM_DOMAIN.replace(/^https:\/\//, "").replace(/\/$/, "");
  const user = await verifyAccessJwt(request.headers.get("cf-access-jwt-assertion"), team, env.ACCESS_AUD);
  if (!user) return json(403, { error: "Sign in through Cloudflare Access first" });

  const url = new URL(request.url);
  const target = new URL(url.pathname + url.search, env.EDITH_API_ORIGIN);
  const headers = new Headers();
  for (const name of ["accept", "content-type", "x-csrf-token"]) {
    const v = request.headers.get(name);
    if (v) headers.set(name, v);
  }
  const cookie = engineCookies(request.headers.get("cookie"));
  if (cookie) headers.set("cookie", cookie);
  headers.set("cf-access-client-id", env.CF_ACCESS_CLIENT_ID);
  headers.set("cf-access-client-secret", env.CF_ACCESS_CLIENT_SECRET);

  let upstream;
  try {
    upstream = await fetch(target, {
      method: request.method,
      headers,
      body: ["GET", "HEAD"].includes(request.method) ? undefined : request.body,
      redirect: "manual",
    });
  } catch {
    return json(502, { error: "The engine server didn't answer" });
  }
  // Access answers a bad service token with a redirect to its login page.
  if (upstream.status >= 300 && upstream.status < 400) {
    return json(502, { error: "Cloudflare Access refused the website's service token" });
  }

  const out = new Headers();
  for (const name of ["content-type", "content-disposition", "cache-control"]) {
    const v = upstream.headers.get(name);
    if (v) out.set(name, v);
  }
  for (const c of upstream.headers.getSetCookie ? upstream.headers.getSetCookie() : []) {
    if (/^edith_session=/i.test(c)) out.append("set-cookie", c);
  }
  out.set("x-content-type-options", "nosniff");
  out.set("referrer-policy", "no-referrer");
  return new Response(upstream.body, { status: upstream.status, headers: out });
}
