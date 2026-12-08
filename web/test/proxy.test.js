import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";

import { onRequest, verifyAccessJwt } from "../functions/api/[[path]].js";

const TEAM = "edith-test.cloudflareaccess.com";
const AUD = "website-aud";
const b64url = (buf) => Buffer.from(buf).toString("base64url");

const { publicKey, privateKey } = await crypto.subtle.generateKey(
  { name: "RSASSA-PKCS1-v1_5", modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: "SHA-256" },
  true, ["sign", "verify"],
);
const jwk = { ...(await crypto.subtle.exportKey("jwk", publicKey)), kid: "k1" };

async function token(claims, kid = "k1") {
  const head = b64url(JSON.stringify({ alg: "RS256", kid, typ: "JWT" }));
  const now = Math.floor(Date.now() / 1000);
  const body = b64url(JSON.stringify({ iss: `https://${TEAM}`, aud: [AUD], iat: now, exp: now + 600, email: "me@example.com", ...claims }));
  const sig = await crypto.subtle.sign("RSASSA-PKCS1-v1_5", privateKey, new TextEncoder().encode(`${head}.${body}`));
  return `${head}.${body}.${b64url(sig)}`;
}

const ENV = {
  ACCESS_TEAM_DOMAIN: TEAM, ACCESS_AUD: AUD, EDITH_API_ORIGIN: "https://edith-api.example",
  CF_ACCESS_CLIENT_ID: "id.access", CF_ACCESS_CLIENT_SECRET: "secret",
};
let calls;
const realFetch = globalThis.fetch;
beforeEach(() => {
  calls = [];
  globalThis.fetch = async (url, init = {}) => {
    url = String(url);
    if (url === `https://${TEAM}/cdn-cgi/access/certs`) return Response.json({ keys: [jwk] });
    calls.push({ url, init });
    const headers = new Headers({ "content-type": "application/json" });
    headers.append("set-cookie", "edith_session=abc; Path=/; HttpOnly; SameSite=strict");
    headers.append("set-cookie", "CF_Authorization=engine; Path=/");
    return new Response('{"ok":true}', { status: 200, headers });
  };
});
afterEach(() => { globalThis.fetch = realFetch; });

test("accepts a good Access token and rejects bad ones", async () => {
  assert.ok(await verifyAccessJwt(await token({}), TEAM, AUD));
  assert.equal(await verifyAccessJwt(await token({ aud: ["other-app"] }), TEAM, AUD), null);
  assert.equal(await verifyAccessJwt(await token({ iss: "https://evil.cloudflareaccess.com" }), TEAM, AUD), null);
  assert.equal(await verifyAccessJwt(await token({ exp: 1000 }), TEAM, AUD), null);
  assert.equal(await verifyAccessJwt(await token({}, "unknown"), TEAM, AUD), null);
  const good = await token({});
  const forged = good.split(".").slice(0, 2).join(".") + "." + b64url(new Uint8Array(256));
  assert.equal(await verifyAccessJwt(forged, TEAM, AUD), null);
  assert.equal(await verifyAccessJwt("", TEAM, AUD), null);
  assert.equal(await verifyAccessJwt("a.b.c", TEAM, AUD), null);
});

test("no Access token: refused, engine never called", async () => {
  const r = await onRequest({ request: new Request("https://site.pages.dev/api/cases"), env: ENV });
  assert.equal(r.status, 403);
  assert.equal(calls.length, 0);
});

test("forwards to the engine with the service token, not the browser's Access cookie", async () => {
  const request = new Request("https://osint.example/api/cases/3?x=1", {
    method: "POST",
    headers: {
      "cf-access-jwt-assertion": await token({}),
      cookie: "CF_Authorization=user-jwt; edith_session=abc",
      "x-csrf-token": "tok", "content-type": "application/json", "x-forwarded-for": "1.2.3.4",
    },
    body: "{}",
  });
  const r = await onRequest({ request, env: ENV });
  assert.equal(r.status, 200);
  assert.equal(calls.length, 1);
  const { url, init } = calls[0];
  assert.equal(url, "https://edith-api.example/api/cases/3?x=1");
  const sent = new Headers(init.headers);
  assert.equal(sent.get("cf-access-client-id"), "id.access");
  assert.equal(sent.get("cf-access-client-secret"), "secret");
  assert.equal(sent.get("cookie"), "edith_session=abc");
  assert.equal(sent.get("x-csrf-token"), "tok");
  assert.equal(sent.get("cf-access-jwt-assertion"), null);
  assert.equal(sent.get("x-forwarded-for"), null);
  assert.equal(init.redirect, "manual");
  assert.deepEqual(r.headers.getSetCookie(), ["edith_session=abc; Path=/; HttpOnly; SameSite=strict"]);
});

test("a redirect from Access (bad service token) is reported, not followed", async () => {
  globalThis.fetch = async (url) => (String(url).includes("/cdn-cgi/access/certs")
    ? Response.json({ keys: [jwk] })
    : new Response(null, { status: 302, headers: { location: "https://x.cloudflareaccess.com/login" } }));
  const request = new Request("https://osint.example/api/cases", { headers: { "cf-access-jwt-assertion": await token({}) } });
  const r = await onRequest({ request, env: ENV });
  assert.equal(r.status, 502);
});

test("missing settings fail closed", async () => {
  const request = new Request("https://osint.example/api/cases", { headers: { "cf-access-jwt-assertion": await token({}) } });
  const r = await onRequest({ request, env: { ...ENV, CF_ACCESS_CLIENT_SECRET: "" } });
  assert.equal(r.status, 500);
  assert.match((await r.json()).error, /CF_ACCESS_CLIENT_SECRET/);
  const noAud = await onRequest({ request, env: { ...ENV, ACCESS_AUD: "" } });
  assert.equal(noAud.status, 500);
  assert.doesNotMatch(JSON.stringify(await noAud.json()), /\bsecret\b|id\.access/);
});
