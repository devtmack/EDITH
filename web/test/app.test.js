import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { h, weblink } from "../public/app.js";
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
