import assert from "node:assert/strict";
import { test } from "node:test";
import { handle } from "../src/index.js";

const KEY = "k".repeat(64);
const TARGET = "https://connectors.api.openai.com/hook/abc?x=1";
const SIGNED = {
  "content-type": "application/json",
  "webhook-id": "evt_1",
  "webhook-timestamp": "1790000000",
  "webhook-signature": "v1,abc=",
  "x-mcp-subscription-id": "sub_1",
};

function call({ key = KEY, to = TARGET, path = "/", method = "POST", body = '{"n":"发票"}', headers = {}, env, answer } = {}) {
  const sent = [];
  const send = async (url, options) => {
    sent.push({ url, ...options });
    if (answer instanceof Error) throw answer;
    return answer ?? new Response('{"challenge":"c"}', { status: 202, headers: { "set-cookie": "a=b" } });
  };
  const all = { ...SIGNED, authorization: `Bearer ${key}`, "x-forwarded-for": "192.0.2.1", cookie: "c=d", ...headers };
  if (to !== null) all["x-relay-to"] = to;
  const request = new Request(`https://relay.example${path}`, { method, headers: all, body: method === "GET" ? undefined : body });
  return handle(request, env ?? { RELAY_KEY: KEY }, send).then((response) => ({ response, sent }));
}

test("passes the exact body, the signature headers and the answer on, and nothing else", async () => {
  const { response, sent } = await call();
  assert.equal(sent.length, 1);
  assert.equal(sent[0].url, TARGET);
  assert.equal(sent[0].redirect, "manual");
  assert.deepEqual(Object.fromEntries(sent[0].headers), SIGNED);
  assert.equal(new TextDecoder().decode(sent[0].body), '{"n":"发票"}');
  assert.equal(response.status, 202);
  assert.equal(await response.text(), '{"challenge":"c"}');
  assert.equal(response.headers.get("x-relay"), "forwarded");
  assert.equal(response.headers.get("set-cookie"), null);
});

test("passes a refusal by ChatGPT on without calling it its own", async () => {
  const { response } = await call({ answer: new Response("gone", { status: 410 }) });
  assert.equal(response.status, 410);
  assert.equal(response.headers.get("x-relay-error"), null);
});

const refusals = [
  ["a wrong key", { key: "x".repeat(64) }, 401, "wrong_key"],
  ["no key", { headers: { authorization: "" } }, 401, "wrong_key"],
  ["a missing key setting", { env: {} }, 500, "key_not_set"],
  ["a short key setting", { env: { RELAY_KEY: "short" }, key: "short" }, 500, "key_not_set"],
  ["another path", { path: "/other" }, 404, "not_found"],
  ["GET", { method: "GET" }, 404, "not_found"],
  ["no target", { to: null }, 403, "target_not_allowed"],
  ["a large body", { body: "x".repeat(256 * 1024 + 1) }, 413, "too_large"],
  ...[
    "http://connectors.api.openai.com/x",
    "https://connectors.api.openai.com:8443/x",
    "https://user@connectors.api.openai.com/x",
    "https://connectors.api.openai.com.evil.example/x",
    "https://evil.example/?connectors.api.openai.com",
    "https://api.openai.com/v1/responses",
    "not a url",
  ].map((to) => [`the target ${to}`, { to }, 403, "target_not_allowed"]),
];
for (const [name, options, status, reason] of refusals) {
  test(`refuses ${name}`, async () => {
    const { response, sent } = await call(options);
    assert.equal(response.status, status);
    assert.equal(response.headers.get("x-relay-error"), reason);
    assert.equal(sent.length, 0);
  });
}

test("reports that ChatGPT cannot be reached", async () => {
  const { response } = await call({ answer: new Error("boom") });
  assert.equal(response.status, 502);
  assert.equal(response.headers.get("x-relay-error"), "chatgpt_unreachable");
});

test("the check needs the key and tells acceptance from a regional block", async () => {
  assert.equal((await call({ path: "/check", method: "GET", key: "bad" })).response.status, 401);
  const headers = { "cf-ray": "abc-IAD" };
  const fine = new Response('{"error":{"message":"Invalid URL","code":null}}', { status: 404, headers });
  const good = await call({ path: "/check", method: "GET", answer: fine });
  assert.deepEqual(await good.response.json(), { ok: true, chatgpt_status: 404, chatgpt_error: null, sent_from: "IAD" });
  assert.deepEqual(Object.keys(Object.fromEntries(good.sent[0].headers)), ["content-type"]);
  const code = "unsupported_country_region_territory";
  const blocked = new Response(JSON.stringify({ error: { code } }), { status: 403, headers: { "cf-ray": "abc-HKG" } });
  const bad = await (await call({ path: "/check", method: "GET", answer: blocked })).response.json();
  assert.deepEqual(bad, { ok: false, chatgpt_status: 403, chatgpt_error: code, sent_from: "HKG" });
  const page = await call({ path: "/check", method: "GET", answer: new Response("<html>", { status: 404 }) });
  assert.equal((await page.response.json()).ok, false);
});
