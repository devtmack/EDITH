// EDITH website. Static files on Cloudflare Pages; every /api/* call goes through the
// Pages Function in functions/api to the engine. Third-party data (profiles, breach
// names, photo text) is only ever put on the page through h``, which escapes it.

import { ICONS } from "./icons.js";

// ---- HTML building -------------------------------------------------------------

class Raw { constructor(s) { this.s = s; } toString() { return this.s; } }
const raw = (s) => new Raw(s);
const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ESC[c]);
function fmt(v) {
  if (v === null || v === undefined || v === false) return "";
  if (v instanceof Raw) return v.s;
  if (Array.isArray(v)) return v.map(fmt).join("");
  return esc(v);
}
export function h(strings, ...vals) {
  let out = "";
  strings.forEach((s, i) => { out += s; if (i < vals.length) out += fmt(vals[i]); });
  return raw(out);
}
const paths = (name) => raw((ICONS[name] || []).map((d) => `<path fill-rule="evenodd" d="${esc(d)}"/>`).join(""));
const icon = (name, cls = "") => h`<svg class="${"i" + (cls ? " " + cls : "")}" viewBox="0 0 16 16" aria-hidden="true">${paths(name)}</svg>`;
// Links come from third-party data: only ever render http(s) ones as links.
export const weblink = (u) => typeof u === "string" && /^https?:\/\//i.test(u);
const ext = (url, text, cls = "") => weblink(url)
  ? h`<a class="${cls}" href="${url}" rel="noopener noreferrer" target="_blank">${text}</a>`
  : h`${text}`;
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
const fixed = (x, d) => (typeof x === "number" ? x.toFixed(d) : String(x ?? ""));

// ---- API ------------------------------------------------------------------------

const state = { csrf: "", user: null, version: "", meta: null, timer: null, selected: "n0" };

class Redirected extends Error {}
class ApiError extends Error { constructor(status, msg) { super(msg); this.status = status; } }

async function api(path, { method = "GET", json, form } = {}) {
  const opts = { method, headers: { accept: "application/json" }, credentials: "same-origin" };
  if (method !== "GET") opts.headers["x-csrf-token"] = state.csrf;
  if (json !== undefined) { opts.headers["content-type"] = "application/json"; opts.body = JSON.stringify(json); }
  if (form) opts.body = form;
  const r = await fetch("/api" + path, opts);
  let body = null;
  try { body = await r.json(); } catch { /* not JSON */ }
  if (r.status === 401 && path !== "/login") { state.user = null; go("/login", true); throw new Redirected(); }
  if (!r.ok) throw new ApiError(r.status, (body && (body.error || body.detail)) || `Error ${r.status}`);
  return body;
}

async function loadSession() {
  const s = await api("/session");
  Object.assign(state, { csrf: s.csrf, user: s.user, version: s.version });
}

async function loadMeta(force = false) {
  if (!state.meta || force) state.meta = await api("/meta");
  return state.meta;
}

// ---- routing --------------------------------------------------------------------

const app = () => document.getElementById("app");

function go(path, replace = false) {
  if (replace) history.replaceState(null, "", path); else history.pushState(null, "", path);
  route();
}

async function route() {
  clearTimeout(state.timer);
  const path = location.pathname;
  try {
    if (!state.csrf) await loadSession();
    if (path === "/login") return state.user ? go("/", true) : showLogin();
    if (!state.user) return go("/login", true);
    if (path === "/profiles" || path === "/profiles/") return await showProfiles();
    const pm = path.match(PROFILE_PATH);
    if (pm) return await showProfile(pm[1]);
    const m = path.match(/^\/cases\/(\d+)\/?$/);
    if (m) return await showCase(Number(m[1]), { pane: location.hash.slice(1) });
    if (path !== "/") return go("/", true);
    return await showHome();
  } catch (e) {
    if (e instanceof Redirected) return;
    showError(e);
  }
}

function paint(title, body, page = false) {
  document.title = title;
  document.body.className = page ? "page" : "";
  app().innerHTML = body.toString();
}

function nav({ crumbs = "", tabs = "" } = {}) {
  const user = state.user || "";
  return h`<header class="nav">
    <a class="brand" href="/" title="Every Digital Identity, Traced Here">${icon("layout-auto")}<span>EDITH</span></a>
    ${crumbs}
    <nav class="tabs" aria-label="Views">${tabs}</nav>
    <span class="sp"></span>
    ${user ? h`<span class="avatar" title="Signed in as ${user}">${user.slice(0, 2).toUpperCase()}</span>
    <button class="btn min" data-action="logout" aria-label="Log out" title="Log out">${icon("log-out")}<span class="hide-s">Log out</span></button>` : ""}
  </header>`;
}

function showError(e) {
  const msg = e instanceof ApiError ? e.message : "Couldn't reach EDITH. Check your connection and reload.";
  paint("EDITH", h`${nav()}<main class="login"><p class="callout danger">${icon("error")}<span>${msg}</span></p>
    <p class="foot"><a href="/">Back to investigations</a></p></main>`, true);
}

// ---- login ----------------------------------------------------------------------

function showLogin(error = "") {
  paint("Log in · EDITH", h`<main class="login">
  <section class="card">
    <div class="ph"><h1>Sign in to EDITH</h1></div>
    <div class="sec">
      <p class="muted small">Every Digital Identity, Traced Here</p>
      ${error ? h`<p class="callout danger">${icon("error")}<span>${error}</span></p>` : ""}
      <form data-action="login">
        <label class="fg">Username <span class="igroup">${icon("person")}<input class="input" name="username" autocomplete="username" required autofocus></span></label>
        <label class="fg">Password <span class="igroup">${icon("key")}<input class="input" name="password" type="password" autocomplete="current-password" required></span></label>
        <button class="btn primary wide">${icon("log-out")}Log in</button>
      </form>
    </div>
  </section>
  <p class="foot">EDITH v${state.version}</p>
</main>`, true);
}

// ---- home -----------------------------------------------------------------------

async function showHome({ error = "", imageError = "" } = {}) {
  const [meta, { cases }] = await Promise.all([loadMeta(), api("/cases")]);
  const { kinds, text_kinds: textKinds, modules } = meta;
  const on = modules.filter((m) => m.on).length;
  paint("EDITH", h`${nav({
    crumbs: h`<span class="div crumb"></span><span class="muted crumb">Investigations</span>`,
    tabs: h`<a class="tab sel" href="#search">${icon("search")}Search</a><a class="tab" href="#cases">${icon("th")}Cases</a><a class="tab" href="#modules">${icon("layers")}Modules</a><a class="tab" href="/profiles">${icon("people")}People</a>`,
  })}
<main class="ws">
  <aside class="panel left" id="search">
    <div class="ph"><h2>New search</h2></div>
    <div class="sec">
      ${error ? h`<p class="callout danger">${icon("error")}<span>${error}</span></p>` : ""}
      <form data-action="search" class="stack">
        <label class="fg">Search type
          <span class="select"><select name="kind" aria-label="Search type">
            <option value="auto">Auto-detect</option>
            ${textKinds.map((k) => h`<option value="${k}">${kinds[k]}</option>`)}
          </select></span></label>
        <label class="igroup">${icon("search")}<input class="input mono" name="query" placeholder="username, email, phone or full name" required autofocus spellcheck="false" aria-label="Query"></label>
        <button class="btn primary wide">${icon("graph")}Trace</button>
      </form>
    </div>
    <div class="ph"><h2>Locate a photo</h2></div>
    <div class="sec">
      ${imageError ? h`<p class="callout danger">${icon("error")}<span>${imageError}</span></p>` : ""}
      <form data-action="locate" class="stack">
        <label class="file">${icon("media")}<input type="file" name="file" accept="image/*,.heic,.heif" required aria-label="Photo"></label>
        <input class="input" name="note" placeholder="Optional context, e.g. 'posted from a holiday in 2023'" maxlength="2000" aria-label="Context">
        <button class="btn wide">${icon("map-marker")}Locate</button>
      </form>
      <p class="note">${meta.photo_note}</p>
    </div>
  </aside>

  <section class="center" id="cases">
    <div class="tool">
      <span class="tool-title">${icon("folder-close")}Cases</span>
      <span class="sp"></span>
      <span class="small muted">${plural(cases.length, "case")}</span>
    </div>
    <div class="scroll pad">
      ${!cases.length ? h`<div class="empty">${icon("search")}<h3>No searches yet</h3><p class="muted">Run a trace on the left to start a case.</p></div>` : h`
      <table class="table">
        <thead><tr><th>#</th><th>Type</th><th>Query</th><th>Findings</th><th class="hide-s">Started (UTC)</th></tr></thead>
        <tbody>${cases.map((c) => h`
          <tr>
            <td class="muted">${c.id}</td>
            <td><span class="tag min">${kinds[c.kind] || c.kind}</span></td>
            <td class="q"><a href="/cases/${c.id}">${c.title}</a>${c.parent_id ? h` <span class="muted small">from #${c.parent_id}</span>` : ""}</td>
            <td>${c.finding_count}${c.active ? h` <span class="tag warn">running</span>` : ""}</td>
            <td class="muted hide-s">${c.created_at}</td>
          </tr>`)}
        </tbody>
      </table>`}
    </div>
  </section>

  <aside class="panel right" id="modules">
    <div class="ph"><h2>Modules</h2><span class="small muted">${on} of ${modules.length} on</span></div>
    <ul class="list scroll">${modules.map((m) => h`
      <li class="row${m.on ? "" : " off"}">${icon(m.on ? "tick-circle" : "disable")}<div class="t"><b>${m.label}</b><span>${m.kinds.join(", ")}${m.on ? "" : " · " + m.reason}</span></div><span class="tag ${m.on ? "ok" : "min"}">${m.on ? "On" : "Off"}</span></li>`)}
    </ul>
  </aside>
</main>`);
  if (cases.some((c) => c.active)) state.timer = setTimeout(refreshIfIdle, 5000);
}

// ---- case page ------------------------------------------------------------------

const KIND_ICON = { username: "person", email: "envelope", phone: "phone", name: "id-number", image: "media" };
const JOB_TAG = { done: "ok", failed: "bad", running: "warn", queued: "warn" };
const JOB_ICON = { done: "tick-circle", failed: "error", running: "refresh", queued: "time" };

function pivotButton(caseId, kind, value, inner, cls) {
  return h`<form data-action="search">
    <input type="hidden" name="kind" value="${kind}"><input type="hidden" name="query" value="${value}">
    <input type="hidden" name="parent_id" value="${caseId}">
    <button class="${cls}">${inner}</button></form>`;
}

function geoFindings(items) {
  return items.map((f) => {
    const d = f.data || {};
    if (d.kind === "geo_candidate") {
      const gmaps = `https://www.google.com/maps/search/?api=1&query=${fixed(d.lat, 6)},${fixed(d.lon, 6)}`;
      return h`<div class="geo-cand">
  <div class="row"><span class="conf ${f.effective}">${f.effective}</span><strong>${f.site}</strong><span class="muted">${f.summary}</span></div>
  <div class="links">
    ${weblink(f.url) ? h`<a href="${f.url}" rel="noopener noreferrer" target="_blank">OpenStreetMap</a>` : ""}
    · <a href="${gmaps}" rel="noopener noreferrer" target="_blank">Google Maps</a>
    ${d.tier ? h`· <span class="tag min">${d.tier}</span>` : ""}
  </div>
  ${d.reasoning ? h`<p>${d.reasoning}</p>` : ""}
  ${d.evidence && d.evidence.length ? h`<ul class="evidence">${d.evidence.map((e) => h`<li>${e}</li>`)}</ul>` : ""}
  <p class="muted small">
    ${d.verified_by && d.verified_by.length ? `Checked against: ${d.verified_by.join("; ")}.` : "Not confirmed by any map search, so confidence is capped at 0.55."}
    ${d.stated_confidence && d.stated_confidence > d.confidence + 0.001 ? ` The model said ${fixed(d.stated_confidence, 2)}; capped to ${fixed(d.confidence, 2)} by the checks above.` : ""}
    ${d.visual_match && d.visual_match !== "none" ? ` Street-level comparison: ${d.visual_match} match.` : ""}
  </p>
</div>`;
    }
    if (d.kind === "geo_text") {
      return h`<div class="geo-cand"><strong>${f.site}</strong> <span class="muted">${f.summary}</span>
  <p class="muted small">Typed into the file by a person or an app. Easy to edit, so treat as a lead.</p></div>`;
    }
    if (d.kind === "geo_metadata") {
      const m = d.metadata || {};
      const tags = Object.entries(m.tags || {});
      const gps = Object.entries(m.gps || {}).filter(([, v]) => v !== null && v !== undefined);
      const drone = Object.entries(m.drone || {});
      return h`<div class="geo-cand">
  <strong>${f.site}</strong> <span class="muted">${f.summary}</span>
  ${m.clues && m.clues.length ? h`<ul class="evidence">${m.clues.map((c) => h`<li>${c}</li>`)}</ul>` : ""}
  ${(m.warnings || []).map((w) => h`<p class="warn small">${w}</p>`)}
  ${tags.length ? h`<details><summary>All readable tags</summary>
    <table class="kv">${tags.map(([k, v]) => h`<tr><th>${k}</th><td>${v}</td></tr>`)}
    ${gps.map(([k, v]) => h`<tr><th>gps.${k}</th><td>${v}</td></tr>`)}
    ${drone.map(([k, v]) => h`<tr><th>drone.${k}</th><td>${v}</td></tr>`)}</table>
  </details>` : ""}
</div>`;
    }
    if (d.kind === "geo_agent") {
      const a = d.agent || {};
      const v = d.vision;
      const u = a.usage;
      return h`<div class="geo-cand">
  <strong>${f.site}</strong>
  <p>${f.summary}</p>
  ${d.used && d.used.length ? h`<p class="muted small">Used: ${d.used.join(", ")}</p>` : ""}
  ${a.backend === "gemini" ? h`<p class="warn small">This photo was sent to Google Gemini. On a free-tier key, Google says content is used to improve its products.</p>` : ""}
  ${(d.skipped || []).map((s) => h`<p class="muted small">${s}</p>`)}
  ${a.clues && a.clues.length ? h`<h3>Clues</h3><table class="kv">${a.clues.map((c) => h`<tr><th>${c.clue}</th><td>${c.points_to}</td></tr>`)}</table>` : ""}
  ${v && !v.error ? h`<details><summary>Google Vision</summary>
    ${(v.landmarks || []).map((lm) => h`<div>Landmark: ${lm.name} (${lm.score})</div>`)}
    ${(v.logos || []).map((lg) => h`<div>Logo: ${lg.name} (${lg.score})</div>`)}
    ${v.text ? h`<pre>${v.text}</pre>` : ""}
    ${v.web && v.web.pages && v.web.pages.length ? h`<div>Pages with this image:</div><ul>${v.web.pages.map((p) => h`<li>${ext(p.url, p.title || p.url)}</li>`)}</ul>` : ""}
  </details>` : v && v.error ? h`<p class="muted small">${v.error}</p>` : ""}
  ${d.geoclip && d.geoclip.length ? h`<details><summary>GeoCLIP's top points</summary>
    <table class="kv">${d.geoclip.map((pt) => h`<tr><th>${pt.lat}, ${pt.lon}</th><td>${pt.p}</td></tr>`)}</table></details>` : ""}
  ${a.trace && a.trace.length ? h`<details><summary>Every search the agent ran (${a.trace.length})</summary>
    <ol class="trace">${a.trace.map((t) => h`<li><code>${t.tool}</code> ${JSON.stringify(t.input)}<pre>${String(t.result || "").slice(0, 1500)}</pre></li>`)}</ol></details>` : ""}
  ${u ? h`<p class="muted small">${a.turns} steps · ${u.input_tokens} input tokens${u.cache_read_input_tokens ? ` (${u.cache_read_input_tokens} from cache)` : ""} · ${u.output_tokens} output tokens${a.stopped ? ` · ended: ${a.stopped}` : ""}</p>` : ""}
</div>`;
    }
    return "";
  });
}

// Profile pictures are fetched and shrunk by the engine (edith/avatars.py); the browser
// never contacts the site the picture came from.
const avatarSrc = (findingId, n) => `/api/avatars/${Number(findingId)}/${Number(n)}.jpg`;
const number = (n) => (typeof n === "number" ? n.toLocaleString("en-US") : String(n));

function profileChips(d) {
  const events = (d.events || []).filter((e) => e && e.date && e.what).slice(0, 4);
  const stats = Object.entries(d.stats || {}).filter(([, v]) => typeof v === "number").slice(0, 5);
  const work = (d.work || []).slice(0, 3);
  if (!events.length && !stats.length && !work.length) return "";
  return h`<div class="chips">
    ${events.map((e) => h`<span class="tag min">${e.what}: ${e.date}</span>`)}
    ${stats.map(([k, v]) => h`<span class="tag min">${number(v)} ${k.replace(/_/g, " ")}</span>`)}
    ${work.map((w) => h`<span class="tag min">${w}</span>`)}
  </div>`;
}

export function picturesCard(avatars) {
  if (!avatars || !avatars.length) return "";
  return h`<section class="card" id="pictures">
    <div class="ph"><h2>${icon("media")}Profile pictures</h2><span class="tag min">${avatars.length}</span></div>
    <p class="note">From the accounts found. Fetched by the EDITH server, not your browser. The same person often reuses a picture: matching ones are a strong link, different ones prove nothing.</p>
    <div class="pics">${avatars.map((a) => h`<figure class="pic">
      ${ext(a.url, h`<img src="${avatarSrc(a.finding_id, a.n)}" alt="Picture from ${a.site}" loading="lazy">`)}
      <figcaption title="${a.site}">${a.site}</figcaption></figure>`)}</div>
  </section>`;
}

export function timelineCard(events, labels) {
  if (!events || !events.length) return "";
  const years = [...new Set(events.map((e) => e.date.slice(0, 4)))];
  return h`<section class="card" id="timeline">
    <div class="ph"><h2>${icon("time")}Activity timeline</h2><span class="tag min">${events.length}</span></div>
    <p class="note">Dated activity from every source in this case and its linked cases: sign-ups, last seen, profile edits, keys, commits and breaches. Oldest first. Dates are as each site reports them; commit dates are set by the author's computer.</p>
    <table class="table tl">
      <thead><tr><th>Date</th><th>What</th><th>Where</th></tr></thead>
      <tbody>${years.map((y) => events.filter((e) => e.date.startsWith(y)).map((e, i) => h`<tr${i === 0 ? raw(' class="ystart"') : ""}>
        <td class="date">${e.date}</td>
        <td>${e.what}${e.confidence === "low" ? h` <span class="conf low">low</span>` : ""}</td>
        <td>${ext(e.url, e.site)} <span class="muted small">${(labels && labels[e.module]) || e.module}</span></td>
      </tr>`))}</tbody>
    </table>
  </section>`;
}

function findingsTable(module, items) {
  const breach = module === "hibp" || module === "xposedornot";
  return h`<table class="table">
    <thead><tr><th>Confidence</th><th>Site</th><th>Details</th></tr></thead>
    <tbody>${items.map((f) => {
      const d = f.data || {};
      let details;
      if (module === "phoneinfo") {
        details = h`${f.summary}
          <div class="muted">Time zones: ${(d.time_zones || []).join(", ") || "unknown"}</div>
          <div class="chips">${Object.values(d.formats || {}).map((v) => h`<span class="tag min">${v}</span>`)}</div>`;
      } else if (breach) {
        details = h`${d.breach_date || ""}${d.pwn_count ? ` · ${Number(d.pwn_count).toLocaleString("en-US")} accounts` : ""}
          ${(d.flags || []).map((fl) => h` <span class="tag min">${fl}</span>`)}
          <div class="chips">Exposed: ${(d.data_classes || []).map((c) => h`<span class="tag min">${c}</span>`)}</div>`;
      } else {
        details = h`${f.summary}
          ${d.bio ? h`<div class="bio">${d.bio}</div>` : ""}
          ${profileChips(d)}
          ${d.usernames && d.usernames.length ? h`<div class="muted">Linked usernames: ${d.usernames.join(", ")}</div>` : ""}
          ${d.emails && d.emails.length ? h`<div class="muted">Emails: ${d.emails.join(", ")}</div>` : ""}
          ${d.check_type && f.effective === "low" && !f.corroborated ? h`<div class="muted">Weak check (${d.check_type}); verify by opening it.</div>` : ""}`;
      }
      const pic = d.avatars && d.avatars.length && f.id ? h`<img class="thumb" src="${avatarSrc(f.id, 0)}" alt="" loading="lazy">` : "";
      return h`<tr>
        <td><span class="conf ${f.effective}">${f.effective}</span>${f.corroborated ? h` <span class="tag ok" title="Also found by another tool">confirmed</span>` : ""}</td>
        <td><span class="site">${pic}${ext(f.url, f.site)}</span></td>
        <td>${details}</td>
      </tr>`;
    })}</tbody>
  </table>`;
}

function groupCard(caseId, g) {
  const { module, label, items } = g;
  if (module === "leads") {
    return h`<section class="card">
      <div class="ph"><h2>${icon("link")}${label}</h2></div>
      <p class="note">Not checked by EDITH. Open them yourself; they don't count as evidence.</p>
      ${items.filter((f) => f.data && f.data.candidates).map((f) => h`<p class="pad-x"><strong>${f.site}:</strong> ${f.summary} <span class="muted">(pivot buttons on the left)</span></p>`)}
      <div class="chips pad-x">${items.filter((f) => weblink(f.url)).map((f) => h`<a class="tag min" href="${f.url}" rel="noopener noreferrer" target="_blank">${f.site}</a>`)}</div>
    </section>`;
  }
  const breach = module === "hibp" || module === "xposedornot";
  const geo = module === "image_metadata" || module === "image_geolocate";
  return h`<section class="card">
    <div class="ph"><h2>${icon(breach ? "warning-sign" : "layers")}${label}</h2><span class="tag min">${items.length}</span></div>
    ${breach ? h`<p class="note">Breach names and the types of data each one exposed. EDITH never fetches or shows the leaked data itself.</p>` : ""}
    ${geo ? h`<div class="pad-x">${geoFindings(items)}</div>` : findingsTable(module, items)}
  </section>`;
}

function graphView(graph) {
  return h`<div class="tool" id="graph">
      <span class="tool-title">${icon("graph")}Link graph</span>
      <span class="sp"></span>
      <span class="small muted">${graph.nodes.length} objects · ${graph.edges.length} links</span>
    </div>
    <div class="canvas">
      <svg class="g" viewBox="0 0 900 520" preserveAspectRatio="xMidYMid meet" role="group" aria-label="Link graph">
        ${graph.edges.map((e) => h`<line class="edge" data-a="${e.a}" data-b="${e.b}" x1="${e.x1}" y1="${e.y1}" x2="${e.x2}" y2="${e.y2}"/>`)}
        ${graph.nodes.map((n) => {
          const r = n.root ? 24 : 18;
          return h`<g class="node ${n.cls}${n.root ? " sel" : ""}" data-obj="${n.id}" tabindex="0" role="button" aria-label="${n.name}" transform="translate(${n.x},${n.y})">
          <title>${n.name}</title>
          <circle class="ring" r="${r + 4}"/>
          <circle class="bg" r="${r}"/>
          <g class="ic" transform="scale(${n.root ? 1.25 : 1}) translate(-8,-8)">${paths(n.icon)}</g>
          <text class="nl" y="${r + 16}" text-anchor="middle">${n.label}</text>
          <text class="ns" y="${r + 30}" text-anchor="middle">${n.sublabel}</text>
        </g>`;
        })}
      </svg>
      <div class="legend"><span><i class="lg-root"></i>Subject</span><span><i class="lg-acct"></i>Account</span><span><i class="lg-ident"></i>Identifier</span>${graph.breaches ? h`<span><i class="lg-warn"></i>Breach (name only)</span>` : ""}</div>
    </div>`;
}

function timeline(years, breaches) {
  return h`<div class="hist" id="breach-years">
      <div class="ph"><h2 class="small">Breaches by year</h2><span class="small muted">${breaches || ""} breach names, no leaked data</span></div>
      <svg class="bars" viewBox="0 0 ${years.length * 40} 80" preserveAspectRatio="none" aria-hidden="true">
        ${years.map(([y, n, ht], i) => h`<rect class="bar${n ? " on" : ""}" x="${i * 40 + 6}" y="${62 - ht}" width="28" height="${ht > 0 ? ht : 1}"><title>${y}: ${n}</title></rect>
        <text class="yr" x="${i * 40 + 20}" y="76" text-anchor="middle">${String(y % 100).padStart(2, "0")}</text>`)}
      </svg>
    </div>`;
}

function inspector(data, kinds, textKinds) {
  const { case: c, graph, profile } = data;
  if (!graph.nodes.length) {
    return h`<p class="note">${c.kind === "image" ? "The photo and what EDITH worked out from it are in the middle." : "Nothing to inspect yet."}</p>`;
  }
  const idents = profile.identifiers || {};
  const rows = [["names", "Names"], ["usernames", "Usernames"], ["emails", "Emails"], ["phones", "Phones"], ["locations", "Locations"], ["links", "Linked pages"]];
  return graph.nodes.map((n) => h`<div class="obj" id="obj-${n.id}"${n.id === state.selected ? "" : raw(" hidden")}>
    <div class="ihead"><span class="ibadge ${n.cls}">${icon(n.icon)}</span><div><h3 class="mono">${n.name}</h3><span class="small muted">${n.sub}</span></div></div>
    ${n.avatar ? h`<img class="ipic" src="${avatarSrc(n.avatar[0], n.avatar[1])}" alt="Profile picture" loading="lazy">` : ""}
    ${n.root ? h`<table class="props">
      <tr><td>Type</td><td>${kinds[c.kind] || c.kind}</td></tr>
      <tr><td>Accounts</td><td>${graph.accounts}</td></tr>
      ${graph.breaches ? h`<tr><td>Breaches</td><td>${graph.breaches} (names only)</td></tr>` : ""}
      ${(profile.avatars || []).length ? h`<tr><td>Pictures</td><td><a href="#findings" data-pane="findings">${profile.avatars.length}</a></td></tr>` : ""}
      ${(profile.timeline || []).length ? h`<tr><td>Dated events</td><td><a href="#timeline" data-pane="timeline">${profile.timeline[0].date} to ${profile.timeline[profile.timeline.length - 1].date}</a></td></tr>` : ""}
      ${profile.cases.length > 1 ? h`<tr><td>Linked cases</td><td>${profile.cases.map((lc, i) => h`<a href="/cases/${lc.id}">${lc.query}</a>${i < profile.cases.length - 1 ? ", " : ""}`)}</td></tr>` : ""}
      ${rows.filter(([k]) => idents[k] && idents[k].length).map(([k, label]) => h`<tr><td>${label}</td><td>${idents[k].slice(0, 25).map(([v, cnt]) => h`<span class="tag min">${k === "links" ? ext(v, v) : v}${cnt > 1 ? ` ×${cnt}` : ""}</span> `)}</td></tr>`)}
      ${Object.keys(profile.corroborated || {}).length ? h`<tr><td>Confirmed by 2+ tools</td><td>${Object.entries(profile.corroborated).map(([d, mods]) => h`<span class="tag ok">${d} (${mods.join(", ")})</span> `)}</td></tr>` : ""}
    </table>` : h`<table class="props">
      ${(n.props || []).map(([k, v]) => h`<tr><td>${k}</td><td>${v}</td></tr>`)}
      ${weblink(n.url) ? h`<tr><td>Link</td><td><a href="${n.url}" rel="noopener noreferrer" target="_blank">Open profile</a></td></tr>` : ""}
    </table>
    ${n.breach ? h`<p class="note">EDITH keeps the breach name, date and exposed data types only. No leaked passwords or records are fetched or stored.</p>` : ""}
    ${n.pivot && textKinds.includes(n.pivot[0]) ? h`<div class="pad">${pivotButton(c.id, n.pivot[0], n.pivot[1], h`${icon("graph")}Trace this ${(kinds[n.pivot[0]] || n.pivot[0]).toLowerCase()}`, "btn wide")}</div>` : ""}`}
  </div>`);
}

const PANE_ICON = { graph: "graph", findings: "th", timeline: "time", notes: "edit" };
const PANE_LABEL = { graph: "Graph", findings: "Findings", timeline: "Timeline", notes: "Notes" };

function paneBody(name, active, inner, cls = "", id = "") {
  return h`<div class="${cls}"${id ? h` id="${id}"` : ""} data-pane-body="${name}"${active === name ? "" : raw(" hidden")}>${inner}</div>`;
}

function caseTabs(pane, names) {
  return h`${names.map((n) => h`<a class="tab${pane === n ? " sel" : ""}" href="#${n}" data-pane="${n}">${icon(PANE_ICON[n])}${PANE_LABEL[n]}</a>`)}`;
}

// Switch the center pane without re-rendering: tabs are views, not scroll anchors.
function showPane(name) {
  state.pane = name;
  document.querySelectorAll("[data-pane-body]").forEach((el) => { el.hidden = el.dataset.paneBody !== name; });
  document.querySelectorAll("a[data-pane]").forEach((a) => a.classList.toggle("sel", a.dataset.pane === name));
}

async function showCase(caseId, { keepSelection = false, pane: wanted = "" } = {}) {
  const meta = await loadMeta();
  const [data, people] = await Promise.all([
    api(`/cases/${caseId}`),
    meta.profiles && meta.profiles.on ? api("/profiles") : Promise.resolve({ profiles: [] }),
  ]);
  if (!keepSelection) state.selected = "n0";
  const { kinds, text_kinds: textKinds } = meta;
  const { case: c, jobs, groups, profile, active, graph, years, photo } = data;
  const title = c.title;
  const events = c.kind !== "image" ? profile.timeline || [] : [];
  const names = [...(graph.nodes.length ? ["graph"] : []), "findings", ...(years.length || events.length ? ["timeline"] : []), "notes"];
  const pane = names.includes(wanted) ? wanted : names[0];
  state.pane = pane;
  const injection = groups.flatMap((g) => g.items).map((f) => f.data && f.data.agent && f.data.agent.injection_warning).filter(Boolean);

  paint(`${title} · EDITH`, h`${nav({
    crumbs: h`<span class="div crumb"></span><a class="muted crumb" href="/">Investigations</a>${icon("chevron-right", "crumb muted")}<span class="crumb crumb-q">${kinds[c.kind] || c.kind}: ${title}</span>`,
    tabs: caseTabs(pane, names),
  })}
<main class="ws">
  <aside class="panel left">
    <div class="ph"><h2>Case #${c.id}</h2>${active ? h`<span class="tag warn">running, page refreshes</span>` : h`<span class="tag ok">done</span>`}</div>
    <div class="sec">
      <div class="subject">
        <span class="ibadge">${icon(KIND_ICON[c.kind] || "search")}</span>
        <div><h1 class="mono">${title}</h1><span class="small muted">${kinds[c.kind] || c.kind} · started ${c.created_at} UTC</span>
        ${c.parent_id ? h`<div class="small">Pivoted from <a href="/cases/${c.parent_id}">#${c.parent_id}</a></div>` : ""}</div>
      </div>
      <div class="btnrow">
        <a class="btn" href="/api/cases/${c.id}/export.json" download>${icon("export")}Export JSON</a>
        <button class="btn" data-action="rerun" data-case="${c.id}">${icon("refresh")}Run again</button>
        <button class="btn danger" data-action="delete" data-case="${c.id}">${icon("trash")}Delete</button>
      </div>
    </div>
    ${candidatesPanel(data.candidates)}
    ${meta.profiles && meta.profiles.on && ["username", "email", "phone", "name"].includes(c.kind) ? h`
    <div class="gh"><span>SAVE TO A PERSON</span></div>
    <form data-action="save-case" data-case="${c.id}" class="stack sec">
      <label class="fg">Person
        <span class="select"><select name="profile_id" aria-label="Person">
          <option value="">New person: ${title}</option>
          ${people.profiles.map((pp) => h`<option value="${pp.id}">${pp.label}</option>`)}
        </select></span></label>
      <button class="btn">${icon("people")}Save findings</button>
      <p class="note">Saves this case and its linked cases. Everything arrives unset; marks already on the person are kept.</p>
    </form>` : ""}
    <div class="gh"><span>MODULES</span><span>${jobs.length}</span></div>
    <ul class="list jobs">${jobs.map((j) => h`
      <li class="row tall">${icon(JOB_ICON[j.status] || "disable")}<div class="t"><b>${data.labels[j.module] || j.module}</b>${j.message ? h`<span class="wrap">${j.message}</span>` : ""}</div><span class="tag ${JOB_TAG[j.status] || "min"}">${j.status}</span></li>`)}
    </ul>
    ${profile.pivots.length ? h`<div class="gh"><span>PIVOT</span><span>${profile.pivots.length}</span></div>
    <p class="note">Identifiers found but not searched yet. Each opens a linked case.</p>
    <ul class="list">${profile.pivots.map(([k, v]) => h`<li>${pivotButton(c.id, k, v,
      h`${icon(KIND_ICON[k] || "search")}<div class="t"><b class="mono">${v}</b><span>${kinds[k] || k}</span></div>${icon("add")}`, "row rowbtn")}</li>`)}
    </ul>` : ""}
  </aside>

  <section class="center">
    ${graph.nodes.length ? paneBody("graph", pane, graphView(graph)) : ""}
    ${paneBody("findings", pane, h`${c.kind === "image" ? h`<section class="card photo">
      <div class="ph"><h2>${icon("media")}Photo</h2></div>
      <img src="/api/images/${c.query}.jpg" alt="Uploaded photo">
      <p class="note mono">SHA-256 ${c.query}${photo && photo.uploaded ? ` · uploaded ${photo.uploaded} UTC` : ""}</p>
      ${injection.map((w) => h`<p class="callout warn">${icon("warning-sign")}<span><strong>Possible prompt injection in the photo:</strong> ${w}. The agent was told to ignore it; check the result with extra care.</span></p>`)}
    </section>` : ""}
    ${!groups.length ? h`<div class="empty">${icon(active ? "time" : "search")}<h3>${active ? "Waiting for results" : "Nothing found"}</h3><p class="muted">${active ? "Modules are still running." : "No module found anything for this search."}</p></div>` : ""}
    ${c.kind !== "image" ? picturesCard(profile.avatars) : ""}
    ${groups.map((g) => groupCard(c.id, g))}`, "scroll pad", "findings")}
    ${years.length || events.length ? paneBody("timeline", pane, h`${years.length ? timeline(years, graph.breaches) : ""}
      ${events.length ? h`<div class="pad">${timelineCard(events, data.labels)}</div>` : ""}`) : ""}
    ${paneBody("notes", pane, h`<div class="ph"><h2>${icon("edit")}Notes</h2></div>
      <form data-action="note" data-case="${c.id}" class="stack sec">
        <textarea class="input" name="note" rows="8" aria-label="Case notes">${c.note}</textarea>
        <button class="btn">${icon("document")}Save note</button>
      </form>
      <p class="note">Notes stay on this case. They are not evidence and don't change confidence.</p>`, "scroll pad", "notes")}
  </section>

  <aside class="panel right">
    <div class="ph"><h2>Object</h2></div>
    <div class="scroll">${inspector(data, kinds, textKinds)}</div>
  </aside>
</main>`);
  if (graph.nodes.length) pick(state.selected);
  if (active) state.timer = setTimeout(refreshIfIdle, 5000);
}

// Which saved people a case could be about. Your marks narrow it: a yes on the search
// term pins a person, a no moves them to "ruled out" (kept, so a mis-tap is easy to undo).
const WHY_MARK = { yes: "search term marked yes", maybe: "search term marked maybe", unset: "holds the search term",
  no: "search term marked no", "": "through what this case found" };

export function candidatesPanel(cands) {
  if (!cands) return "";
  const { confirmed = [], possible = [], ruled_out: out = [] } = cands;
  if (!confirmed.length && !possible.length && !out.length) return "";
  const why = (c) => [WHY_MARK[c.confirm] ?? "", plural(c.shared, "shared identifier"),
    c.shared_yes ? `${c.shared_yes} marked yes` : "", c.against ? `${c.against} marked no` : ""].filter(Boolean).join(" · ");
  const item = (c, tag, cls, off = "") => h`<li><a class="row tall${off}" href="/profiles/${c.id}">${icon("people")}<div class="t"><b>${c.label}</b><span class="wrap">${why(c)}</span></div><span class="tag ${cls}">${tag}</span></a></li>`;
  return h`<div class="gh"><span>WHO THIS COULD BE</span><span>${confirmed.length + possible.length}</span></div>
    <p class="note">Saved people who hold this search term or what the case found. Mark identifiers yes or no on a person to narrow this list.</p>
    <ul class="list cands">${confirmed.map((c) => item(c, "confirmed", "ok"))}${possible.map((c) => item(c, c.confirm === "maybe" ? "maybe" : "possible", c.confirm === "maybe" ? "warn" : "min"))}</ul>
    ${out.length ? h`<details class="ruled"><summary>Ruled out (${out.length})</summary>
      <ul class="list cands">${out.map((c) => item(c, "ruled out", "bad", " off"))}</ul></details>` : ""}`;
}

// While a case runs, reload it every 5 seconds, but not while you're typing a note.
function refreshIfIdle() {
  const el = document.activeElement;
  if (el && (el.tagName === "TEXTAREA" || el.tagName === "INPUT")) {
    state.timer = setTimeout(refreshIfIdle, 5000);
    return;
  }
  const m = location.pathname.match(/^\/cases\/(\d+)\/?$/);
  const pane = state.pane;
  const center = document.querySelector(".center");
  const top = center ? center.scrollTop : 0;
  const p = m ? showCase(Number(m[1]), { keepSelection: true, pane }) : showHome();
  p.then(() => {
    const el = document.querySelector(".center");  // re-render resets scroll; put it back
    if (el) el.scrollTop = top;
  }).catch((e) => { if (!(e instanceof Redirected)) state.timer = setTimeout(refreshIfIdle, 5000); });
}

// Click or press Enter on a graph node to show it in the inspector.
function pick(id) {
  if (!document.getElementById("obj-" + id)) id = "n0";
  state.selected = id;
  document.querySelectorAll(".obj").forEach((o) => { o.hidden = o.id !== "obj-" + id; });
  document.querySelectorAll("[data-obj]").forEach((n) => n.classList.toggle("sel", n.dataset.obj === id));
  document.querySelectorAll(".edge").forEach((e) => e.classList.toggle("sel", e.dataset.a === id || e.dataset.b === id));
}


// ---- people ---------------------------------------------------------------------

const PROFILE_PATH = /^\/profiles\/([0-9a-f]{32})\/?$/;
const MARK_LABEL = { yes: "Yes", maybe: "Maybe", no: "No", unset: "Unset" };
const MARK_ICON = { yes: "tick-circle", maybe: "info-sign", no: "cross", unset: "dot" };
const PKIND_ICON = { username: "person", email: "envelope", phone: "phone", ip: "globe-network",
  name: "id-number", account: "social-media", url: "link" };

function profileKindLabel(meta, kind) {
  return (meta.profile_kinds && meta.profile_kinds[kind]) || kind;
}

function markBar(kind, pid, id, state) {
  return h`<span class="marks" role="group" aria-label="Mark as">${["yes", "maybe", "no", "unset"].map((s) => h`
    <button class="btn min mark${state === s ? " on " + s : ""}" data-action="mark" data-kind="${kind}"
      data-profile="${pid}" data-id="${id}" data-state="${s}" aria-pressed="${state === s}"
      title="Mark ${MARK_LABEL[s]}">${icon(MARK_ICON[s])}<span class="hide-s">${MARK_LABEL[s]}</span></button>`)}</span>`;
}

function sourceChips(sources) {
  if (!sources || !sources.length) return h`<span class="muted small">no source recorded</span>`;
  return h`<span class="chips">${sources.slice(0, 8).map((s) => h`<span class="tag min" title="${s.confidence ? "confidence " + s.confidence : ""}">${s.site || s.module}${s.case_id ? " #" + s.case_id : ""}</span>`)}${sources.length > 8 ? h`<span class="muted small">+${sources.length - 8} more</span>` : ""}</span>`;
}

function cardTable(card) {
  const row = (label, f) => h`<tr><td>${label}</td><td>${f.value
    ? h`<span class="mono">${f.value}</span><div class="small muted">${f.state} · ${f.why}</div>`
    : h`<span class="muted small">${f.why || "not known"}</span>`}</td></tr>`;
  return h`<table class="props">
    ${row("Name", card.name)}${row("Picture", card.picture)}${row("Primary IP", card.primary_ip)}
    ${row("Home address", card.home_address)}${row("Most frequent address", card.frequent_address)}
    ${row("Pin", card.pin)}
  </table>`;
}

function peopleNav(active, meta) {
  const tabs = h`<a class="tab" href="/">${icon("search")}Search</a><a class="tab${active === "people" ? " sel" : ""}" href="/profiles">${icon("people")}People</a>`;
  return nav({
    crumbs: h`<span class="div crumb"></span><a class="muted crumb" href="/">Investigations</a>${icon("chevron-right", "crumb muted")}<span class="crumb">${active === "people" ? "People" : "Person"}</span>`,
    tabs: meta && meta.profiles && meta.profiles.on === false ? "" : tabs,
  });
}

async function showProfiles({ error = "" } = {}) {
  const meta = await loadMeta();
  if (!meta.profiles.on) {
    paint("People · EDITH", h`${peopleNav("people", meta)}<main class="ws single"><section class="center">
      <div class="empty">${icon("shield")}<h3>Saved people are off</h3><p class="muted">${meta.profiles.reason}</p></div>
    </section></main>`);
    return;
  }
  const { profiles } = await api("/profiles");
  paint("People · EDITH", h`${peopleNav("people", meta)}
<main class="ws">
  <aside class="panel left">
    <div class="ph"><h2>New person</h2></div>
    <div class="sec">
      ${error ? h`<p class="callout danger">${icon("error")}<span>${error}</span></p>` : ""}
      <form data-action="profile-new" class="stack">
        <label class="fg">Name <input class="input" name="label" required maxlength="200" placeholder="Who this is" aria-label="Name"></label>
        <label class="fg">Notes <textarea class="input" name="notes" rows="4" placeholder="Optional" aria-label="Notes"></textarea></label>
        <button class="btn primary wide">${icon("add")}Create person</button>
      </form>
    </div>
    <div class="ph"><h2>How it works</h2></div>
    <p class="note">Every saved person keeps their identifiers, the links between them and their facts, in a store encrypted with EDITH_PROFILE_KEY. Marks are yes / no / maybe: a "no" is kept, so the same thing found again doesn't come back as new.</p>
    <p class="note">A search whose identifier is already on a person shows that person on the case page, and you can save the case's findings onto them.</p>
  </aside>
  <section class="center">
    <div class="tool"><span class="tool-title">${icon("people")}People</span><span class="sp"></span>
      <span class="small muted">${plural(profiles.length, "person")}</span></div>
    <div class="scroll pad">
      ${!profiles.length ? h`<div class="empty">${icon("people")}<h3>No saved people yet</h3><p class="muted">Create one on the left, or save a case to a new person from its page.</p></div>` : h`
      <table class="table">
        <thead><tr><th></th><th>Name</th><th>Identifiers</th><th>Facts</th><th class="hide-s">Pin</th><th class="hide-s">Updated (UTC)</th></tr></thead>
        <tbody>${profiles.map((p) => h`<tr>
          <td>${p.picture ? h`<a href="${p.picture}" rel="noopener noreferrer" target="_blank">${icon("media")}</a>` : h`<span class="muted">${icon("person")}</span>`}</td>
          <td class="q"><a href="/profiles/${p.id}">${p.label}</a></td>
          <td>${p.identifiers}</td>
          <td>${p.facts}</td>
          <td class="hide-s">${p.pin || h`<span class="muted">—</span>`}</td>
          <td class="muted hide-s">${p.updated_at}</td>
        </tr>`)}</tbody>
      </table>`}
    </div>
  </section>
  <aside class="panel right">
    <div class="ph"><h2>Totals</h2></div>
    <div class="scroll pad">
      <table class="kv">
        <tr><th>People</th><td>${profiles.length}</td></tr>
        <tr><th>Identifiers</th><td>${profiles.reduce((n, p) => n + p.identifiers, 0)}</td></tr>
        <tr><th>Facts</th><td>${profiles.reduce((n, p) => n + p.facts, 0)}</td></tr>
        <tr><th>With a pin</th><td>${profiles.filter((p) => p.pin).length}</td></tr>
      </table>
      <p class="note">Pictures and pins come from what the lookups found and what you marked. Nothing is guessed into a fact.</p>
    </div>
  </aside>
</main>`);
}

async function showProfile(id, { error = "" } = {}) {
  const [meta, data, list] = await Promise.all([loadMeta(), api(`/profiles/${id}`), api("/profiles")]);
  const { profile: p, card, links, outside } = data;
  const others = list.profiles.filter((x) => x.id !== id);
  const ids = p.identifiers;
  const kindOptions = Object.keys(meta.profile_kinds || { username: 1, email: 1, phone: 1, ip: 1, name: 1, account: 1, url: 1 });
  paint(`${p.label} · EDITH`, h`${peopleNav("person", meta)}
<main class="ws">
  <aside class="panel left">
    <div class="ph"><h2>Person</h2></div>
    <div class="sec">
      <div class="subject">
        <span class="ibadge">${icon("people")}</span>
        <div><h1 class="mono">${p.label}</h1><span class="small muted">saved ${p.created_at} UTC · updated ${p.updated_at} UTC</span></div>
      </div>
      <div class="btnrow">
        <button class="btn danger" data-action="profile-delete" data-profile="${p.id}">${icon("trash")}Delete</button>
      </div>
    </div>
    <div class="gh"><span>THE CARD</span><span>${card.name.state === "unknown" ? "0" : "5"} fields</span></div>
    ${cardTable(card)}
    ${error ? h`<p class="callout danger pad-x">${icon("error")}<span>${error}</span></p>` : ""}
    <div class="gh"><span>LABEL AND NOTES</span></div>
    <form data-action="profile-edit" data-profile="${p.id}" class="stack sec">
      <label class="fg">Name <input class="input" name="label" value="${p.label}" maxlength="200" aria-label="Name"></label>
      <label class="fg">Notes <textarea class="input" name="notes" rows="5" aria-label="Notes">${p.notes}</textarea></label>
      <button class="btn">${icon("document")}Save</button>
    </form>
    <div class="gh"><span>MERGE INTO THIS PERSON</span></div>
    <form data-action="merge" data-profile="${p.id}" class="stack sec">
      <label class="fg">Another person
        <span class="select"><select name="drop" aria-label="Person to merge in" required>
          <option value="">Choose…</option>
          ${others.map((o) => h`<option value="${o.id}">${o.label}</option>`)}
        </select></span></label>
      <button class="btn"${others.length ? "" : raw(" disabled")}>${icon("git-branch")}Merge, keeping this one</button>
      <p class="note">Sources are combined and the stronger mark wins. The other person is deleted.</p>
    </form>
  </aside>

  <section class="center">
    <div class="tool"><span class="tool-title">${icon("person")}Identifiers</span><span class="sp"></span>
      <span class="small muted">${plural(ids.length, "identifier")}</span></div>
    <div class="scroll pad">
      ${!ids.length ? h`<div class="empty">${icon("person")}<h3>Nothing identified yet</h3><p class="muted">Add a username, email, phone, IP, name, account or link below.</p></div>` : h`
      <table class="table">
        <thead><tr><th>Type</th><th>Value</th><th>Mark</th><th class="hide-s">Sources</th><th></th></tr></thead>
        <tbody>${ids.map((i) => h`<tr>
          <td><span class="tag min">${icon(PKIND_ICON[i.kind] || "tag")}${profileKindLabel(meta, i.kind)}</span></td>
          <td class="mono">${i.value}${i.shared_with.length ? h`<div class="small muted">also on ${plural(i.shared_with.length, "other profile")}</div>` : ""}</td>
          <td>${markBar("ident", p.id, i.id, i.confirm)}</td>
          <td class="hide-s">${sourceChips(i.sources)}</td>
          <td><button class="btn min" data-action="ident-remove" data-profile="${p.id}" data-id="${i.id}" title="Remove from this person">${icon("trash")}</button></td>
        </tr>`)}</tbody>
      </table>`}
      <section class="card"><div class="ph"><h2>${icon("add")}Add an identifier</h2></div>
        <form data-action="ident-add" data-profile="${p.id}" class="stack sec">
          <label class="fg">Type
            <span class="select"><select name="kind" aria-label="Identifier type">${kindOptions.map((k) => h`<option value="${k}">${profileKindLabel(meta, k)}</option>`)}</select></span></label>
          <label class="fg">Value <input class="input" name="value" required placeholder="e.g. johndoe, name@example.com, +1 757 555 0100" aria-label="Identifier value"></label>
          <button class="btn">${icon("add")}Add to ${p.label}</button>
        </form>
      </section>
    </div>

    <div class="tool"><span class="tool-title">${icon("document")}Facts</span><span class="sp"></span>
      <span class="small muted">${plural(p.facts.length, "fact")}</span></div>
    <div class="scroll pad">
      ${!p.facts.length ? h`<div class="empty">${icon("document")}<h3>No facts yet</h3><p class="muted">A fact is anything else you know: a location, an employer, an address, a picture.</p></div>` : h`
      <table class="table">
        <thead><tr><th>Attribute</th><th>Value</th><th>Mark</th><th class="hide-s">Sources</th><th></th></tr></thead>
        <tbody>${p.facts.map((f) => h`<tr>
          <td><span class="tag min">${f.attribute}</span></td>
          <td>${f.value}</td>
          <td>${markBar("fact", p.id, f.id, f.confirm)}</td>
          <td class="hide-s">${sourceChips(f.sources)}</td>
          <td><button class="btn min" data-action="fact-delete" data-profile="${p.id}" data-id="${f.id}" title="Delete">${icon("trash")}</button></td>
        </tr>`)}</tbody>
      </table>`}
      <section class="card"><div class="ph"><h2>${icon("add")}Add a fact</h2></div>
        <form data-action="fact-add" data-profile="${p.id}" class="stack sec">
          <label class="fg">Attribute <input class="input" name="attribute" required placeholder="location, address, employer, picture" pattern="[a-z][a-z0-9_]*" aria-label="Attribute"></label>
          <label class="fg">Value <input class="input" name="value" required placeholder="Richmond, VA" aria-label="Value"></label>
          <button class="btn">${icon("add")}Add fact</button>
        </form>
      </section>
    </div>
  </section>

  <aside class="panel right">
    <div class="ph"><h2>Links</h2><span class="small muted">${links.length}</span></div>
    <div class="scroll">
      ${!links.length ? h`<p class="note">No links yet. A link connects two identifiers: this email registered this username, this username logged in from this IP.</p>` : h`
      <ul class="list">${links.map((l) => h`<li class="row tall">
        ${icon(l.confirm === "no" ? "disable" : "link")}
        <div class="t"><b class="mono">${l.a.value} ↔ ${l.b.value}</b><span>${l.relation} · ${l.sources.length ? l.sources.map((s) => s.site || s.module).slice(0, 3).join(", ") : "no source"}</span>
          <div>${markBar("link", p.id, l.id, l.confirm)}</div></div>
        <button class="btn min" data-action="link-delete" data-id="${l.id}" title="Delete link">${icon("trash")}</button>
      </li>`)}</ul>`}
      <div class="gh"><span>ADD A LINK</span></div>
      <form data-action="link-add" data-profile="${p.id}" class="stack sec">
        <label class="fg">First <span class="select"><select name="a" required aria-label="First identifier">${ids.map((i) => h`<option value="${i.id}">${i.kind}: ${i.value}</option>`)}</select></span></label>
        <label class="fg">Second <span class="select"><select name="b" required aria-label="Second identifier">${ids.map((i) => h`<option value="${i.id}">${i.kind}: ${i.value}</option>`)}</select></span></label>
        <label class="fg">Relation <input class="input" name="relation" value="seen_with" pattern="[a-z][a-z0-9_]*" aria-label="Relation"></label>
        <button class="btn"${ids.length > 1 ? "" : raw(" disabled")}>${icon("link")}Link them</button>
      </form>
      <div class="gh"><span>LINKED, NOT ON THIS PERSON</span><span>${outside.length}</span></div>
      ${!outside.length ? h`<p class="note">Nothing reached by a link is missing from this person.</p>` : h`
      <ul class="list">${outside.map((o) => h`<li class="row">
        ${icon(PKIND_ICON[o.kind] || "tag")}
        <div class="t"><b class="mono">${o.value}</b><span>${profileKindLabel(meta, o.kind)}</span></div>
        <button class="btn min" data-action="outside-add" data-profile="${p.id}" data-kind="${o.kind}" data-value="${o.value}" title="Add to this person">${icon("add")}</button>
      </li>`)}</ul>`}
    </div>
  </aside>
</main>`);
}

async function reloadPeople() {
  const m = location.pathname.match(PROFILE_PATH);
  if (m) return showProfile(m[1]);
  return showProfiles();
}

// Turns a form submission into an api() call, then redraws the people page.
async function peopleAction(form, call) {
  try {
    await call();
    await reloadPeople();
  } catch (e) {
    if (!(e instanceof ApiError)) throw e;
    if (e.status === 400 || e.status === 404) return alert(e.message);
    throw e;
  }
}

// ---- events ---------------------------------------------------------------------

async function busy(el, fn) {
  const btns = el.querySelectorAll ? el.querySelectorAll("button") : [];
  btns.forEach((b) => { b.disabled = true; });
  if (el.tagName === "BUTTON") el.disabled = true;
  try { await fn(); } catch (e) {
    if (e instanceof Redirected) return;
    if (e instanceof ApiError && e.status === 403 && /expired/i.test(e.message)) { await loadSession(); }
    throw e;
  } finally {
    btns.forEach((b) => { b.disabled = false; });
    if (el.tagName === "BUTTON") el.disabled = false;
  }
}

function init() {
document.addEventListener("submit", (ev) => {
  const form = ev.target.closest("form[data-action]");
  if (!form) return;
  ev.preventDefault();
  const fd = new FormData(form);
  const action = form.dataset.action;
  busy(form, async () => {
    if (action === "login") {
      try {
        const r = await api("/login", { method: "POST", json: { username: fd.get("username"), password: fd.get("password") } });
        Object.assign(state, { user: r.user, csrf: r.csrf, meta: null });
        go("/", true);
      } catch (e) {
        if (e instanceof ApiError) return showLogin(e.message);
        throw e;
      }
    } else if (action === "search") {
      const parent = fd.get("parent_id");
      try {
        const r = await api("/search", { method: "POST", json: { query: fd.get("query"), kind: fd.get("kind") || "auto", parent_id: parent ? Number(parent) : null } });
        go(`/cases/${r.case_id}`);
      } catch (e) {
        if (e instanceof ApiError && e.status === 400) return location.pathname === "/" ? showHome({ error: e.message }) : alert(e.message);
        throw e;
      }
    } else if (action === "locate") {
      try {
        const r = await api("/locate", { method: "POST", form: fd });
        go(`/cases/${r.case_id}`);
      } catch (e) {
        if (e instanceof ApiError && e.status === 400) return showHome({ imageError: e.message });
        throw e;
      }
    } else if (action === "profile-new") {
      const r = await api("/profiles", { method: "POST", json: { label: fd.get("label") || "", notes: fd.get("notes") || "" } });
      go(`/profiles/${r.profile_id}`);
    } else if (action === "profile-edit") {
      await peopleAction(form, () => api(`/profiles/${form.dataset.profile}`, { method: "POST",
        json: { label: fd.get("label") || "", notes: fd.get("notes") || "" } }));
    } else if (action === "ident-add") {
      await peopleAction(form, () => api(`/profiles/${form.dataset.profile}/identifiers`, { method: "POST",
        json: { kind: fd.get("kind"), value: fd.get("value") || "" } }));
    } else if (action === "fact-add") {
      await peopleAction(form, () => api(`/profiles/${form.dataset.profile}/facts`, { method: "POST",
        json: { attribute: fd.get("attribute") || "", value: fd.get("value") || "" } }));
    } else if (action === "link-add") {
      await peopleAction(form, () => api(`/profiles/${form.dataset.profile}/links`, { method: "POST",
        json: { a: fd.get("a") || "", b: fd.get("b") || "", relation: fd.get("relation") || "seen_with" } }));
    } else if (action === "merge") {
      const drop = fd.get("drop");
      if (!drop) return;
      await peopleAction(form, () => api("/profiles/merge", { method: "POST",
        json: { keep: form.dataset.profile, drop } }));
    } else if (action === "save-case") {
      const r = await api(`/cases/${form.dataset.case}/save`, { method: "POST",
        json: { profile_id: fd.get("profile_id") || null } });
      go(`/profiles/${r.profile_id}`);
    } else if (action === "note") {
      await api(`/cases/${form.dataset.case}/note`, { method: "POST", json: { note: fd.get("note") || "" } });
      await showCase(Number(form.dataset.case), { keepSelection: true, pane: state.pane });
    }
  }).catch(showError);
});

document.addEventListener("click", (ev) => {
  const btn = ev.target.closest("button[data-action]");
  if (btn) {
    const action = btn.dataset.action;
    busy(btn, async () => {
      if (action === "logout") {
        await api("/logout", { method: "POST" });
        Object.assign(state, { user: null, csrf: "", meta: null });
        go("/login", true);
      } else if (action === "rerun") {
        const r = await api(`/cases/${btn.dataset.case}/rerun`, { method: "POST" });
        go(`/cases/${r.case_id}`);
      } else if (action === "delete") {
        await api(`/cases/${btn.dataset.case}/delete`, { method: "POST" });
        go("/");
      } else if (action === "mark") {
        const pid = btn.dataset.profile || "", link = btn.dataset.id, kind = btn.dataset.kind;
        const path = kind === "ident" ? `/profiles/${pid}/identifiers/${link}/confirm`
          : kind === "fact" ? `/profiles/${pid}/facts/${link}/confirm`
          : `/profiles/links/${link}/confirm`;
        await peopleAction(btn, () => api(path, { method: "POST", json: { state: btn.dataset.state } }));
      } else if (action === "ident-remove") {
        await peopleAction(btn, () => api(`/profiles/${btn.dataset.profile}/identifiers/${btn.dataset.id}/remove`,
          { method: "POST" }));
      } else if (action === "fact-delete") {
        await peopleAction(btn, () => api(`/profiles/${btn.dataset.profile}/facts/${btn.dataset.id}/delete`,
          { method: "POST" }));
      } else if (action === "link-delete") {
        await peopleAction(btn, () => api(`/profiles/links/${btn.dataset.id}/delete`, { method: "POST" }));
      } else if (action === "outside-add") {
        await peopleAction(btn, () => api(`/profiles/${btn.dataset.profile}/identifiers`, { method: "POST",
          json: { kind: btn.dataset.kind, value: btn.dataset.value } }));
      } else if (action === "profile-delete") {
        if (!window.confirm("Delete this person? Identifiers no other person holds go with them.")) return;
        await api(`/profiles/${btn.dataset.profile}/delete`, { method: "POST" });
        go("/profiles");
      }
    }).catch(showError);
    return;
  }
  const node = ev.target.closest("[data-obj]");
  if (node) {
    pick(node.dataset.obj);
    if (window.matchMedia("(max-width: 760px)").matches) {
      const o = document.getElementById("obj-" + node.dataset.obj);
      if (o) o.scrollIntoView({ behavior: "smooth", block: "start" });
    }
    return;
  }
  const paneLink = ev.target.closest("a[data-pane]");
  if (paneLink) {
    ev.preventDefault();
    showPane(paneLink.dataset.pane);
    history.replaceState(null, "", "#" + paneLink.dataset.pane);
    return;
  }
  const a = ev.target.closest("a[href]");
  if (!a || a.target || a.hasAttribute("download") || ev.metaKey || ev.ctrlKey || ev.shiftKey) return;
  const href = a.getAttribute("href");
  if (href.startsWith("/") && !href.startsWith("//") && !href.startsWith("/api/")) {
    ev.preventDefault();
    if (href !== location.pathname) go(href);
  }
});

document.addEventListener("keydown", (ev) => {
  const node = ev.target.closest && ev.target.closest("[data-obj]");
  if (node && (ev.key === "Enter" || ev.key === " ")) { ev.preventDefault(); pick(node.dataset.obj); }
});

window.addEventListener("popstate", route);
route();
}

if (typeof document !== "undefined" && document.getElementById("app")) init();
