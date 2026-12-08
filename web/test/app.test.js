import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { h, picturesCard, timelineCard, weblink } from "../public/app.js";
import { ICONS } from "../public/icons.js";

test("h escapes third-party text", () => {
  const site = `<img src=x onerror=alert(1)>"'&`;
  assert.equal(String(h`<td title="${site}">${site}</td>`),
    '<td title="&lt;img src=x onerror=alert(1)&gt;&quot;&#39;&amp;">&lt;img src=x onerror=alert(1)&gt;&quot;&#39;&amp;</td>');
  assert.equal(String(h`${["<a>", h`<b>`]}`), "&lt;a&gt;<b>");
  assert.equal(String(h`${null}${undefined}${false}${0}`), "0");
});

test("only http(s) links are links", () => {
  assert.ok(weblink("https://github.com/x"));
  assert.ok(weblink("HTTP://a.example"));
  for (const bad of ["javascript:alert(1)", " javascript:x", "data:text/html,x", "//evil", "", null, 3]) {
    assert.ok(!weblink(bad), String(bad));
  }
});

test("every icon the engine names is in icons.js", () => {
  const graph = readFileSync(new URL("../../edith/graph.py", import.meta.url), "utf8");
  for (const [, name] of graph.matchAll(/"icon": "([a-z-]+)"/g)) assert.ok(ICONS[name], name);
  for (const [, names] of graph.matchAll(/KIND_ICON = \{([^}]+)\}/g)) {
    for (const [, name] of names.matchAll(/: "([a-z-]+)"/g)) assert.ok(ICONS[name], name);
  }
  const app = readFileSync(new URL("../public/app.js", import.meta.url), "utf8");
  for (const [, name] of app.matchAll(/icon\("([a-z-]+)"/g)) assert.ok(ICONS[name], name);
});

test("candidates panel: confirmed first, ruled out folded away, text escaped", async () => {
  const { candidatesPanel } = await import("../public/app.js");
  assert.equal(candidatesPanel(null), "");
  assert.equal(candidatesPanel({ confirmed: [], possible: [], ruled_out: [] }), "");
  const one = (id, label, confirm, extra = {}) => ({ id, label, confirm, shared: 1, shared_yes: 0, against: 0, sources: 1, ...extra });
  const html = String(candidatesPanel({
    confirmed: [one("a".repeat(32), "Pinned", "yes", { shared_yes: 1 })],
    possible: [one("b".repeat(32), "<script>x</script>", "maybe"), one("c".repeat(32), "Side", "")],
    ruled_out: [one("d".repeat(32), "Gone", "no", { shared: 0, against: 1 })],
  }));
  assert.ok(!html.includes("<script>"));
  assert.ok(html.includes("&lt;script&gt;"));
  assert.ok(html.indexOf("Pinned") < html.indexOf("Side"));
  assert.ok(html.indexOf("<details") < html.indexOf("Gone"), "ruled out sits inside the fold");
  assert.match(html, /Ruled out \(1\)/);
  assert.match(html, /through what this case found/);
  assert.match(html, /<span>WHO THIS COULD BE<\/span><span>3<\/span>/);
});

test("profile pictures come from the engine and captions are escaped", () => {
  const html = String(picturesCard([
    { finding_id: 7, n: 1, site: "<b>evil</b>", url: "javascript:alert(1)", confidence: "high" },
    { finding_id: "1/../../x", n: 0, site: "GitHub", url: "https://github.com/jane", confidence: "high" },
  ]));
  assert.ok(html.includes('src="/api/avatars/7/1.jpg"'));
  assert.ok(html.includes('src="/api/avatars/NaN/0.jpg"'), "ids are forced to numbers");
  assert.ok(!html.includes("<b>evil</b>") && html.includes("&lt;b&gt;evil&lt;/b&gt;"));
  assert.ok(!html.includes("javascript:"));
  assert.ok(html.includes('href="https://github.com/jane"'));
  assert.equal(String(picturesCard([])), "");
});

test("timeline groups by year and escapes third-party text", () => {
  const html = String(timelineCard([
    { date: "2013-10-04", what: "Email in a data breach", site: "Adobe", url: "", module: "xposedornot", confidence: "high" },
    { date: "2019", what: "<img src=x onerror=alert(1)>", site: "Site", url: "https://s.example", module: "maigret", confidence: "low" },
    { date: "2019-04-02", what: "Duolingo account created", site: "Duolingo", url: "https://www.duolingo.com/profile/j", module: "duolingo", confidence: "high" },
  ], { maigret: "Accounts by username" }));
  assert.equal((html.match(/class="ystart"/g) || []).length, 2);
  assert.ok(!html.includes("<img src=x") && html.includes("&lt;img src=x"));
  assert.ok(html.includes("Accounts by username"));
  assert.ok(html.includes('<span class="conf low">low</span>'));
  assert.equal(String(timelineCard([], {})), "");
});
