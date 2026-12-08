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
