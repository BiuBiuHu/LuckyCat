import assert from "node:assert/strict";
import { test } from "node:test";
import worker from "./landing.mjs";

const base = "https://luckycat.peak-lake.com";

test("the homepage is public, with a link to the separate login page", async () => {
  const result = await worker.fetch(new Request(base + "/?utm_source=github"));
  const html = await result.text();
  assert.equal(result.status, 200);
  assert.match(html, /持仓怎么变/);
  assert.equal((html.match(/href="\/login"/g) || []).length, 2);
  assert.doesNotMatch(html, /<form|\/api\/auth/);
  assert.equal(await (await worker.fetch(new Request(base, { method: "HEAD" }))).text(), "");
});

test("login, APIs, assets, health and WebSocket paths go straight to the origin", async (t) => {
  const passthrough = t.mock.method(globalThis, "fetch", async () => new Response("origin"));
  for (const path of ["/login", "/api/auth/me", "/assets/app.js", "/healthz", "/ws"]) {
    const request = new Request(base + path);
    assert.equal(await (await worker.fetch(request)).text(), "origin");
    assert.equal(passthrough.mock.calls.at(-1).arguments[0], request);
  }
});
