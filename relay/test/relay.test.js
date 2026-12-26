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
  assert.deepEqual(Object.fromEntries(sent[0].headers), { ...SIGNED, "user-agent": "mail-mcp-relay/1.0" });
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

test("the check needs the key and tells ChatGPT from the firewall in front of it", async () => {
  const check = (answers) => {
    const sent = [];
    const send = async (url, options) => {
      if (url === "https://www.cloudflare.com/cdn-cgi/trace") {
        assert.equal(options.headers, undefined);
        return new Response("fl=1\nip=192.0.2.1\ncolo=IAD\nloc=CN\n");
      }
      sent.push({ url, ...options });
      return answers(url)?.clone();
    };
    const request = new Request("https://relay.example/check", { headers: { authorization: `Bearer ${KEY}`, cookie: "a" } });
    return handle(request, { RELAY_KEY: KEY }, send).then(async (r) => ({ result: await r.json(), sent }));
  };
  assert.equal((await call({ path: "/check", method: "GET", key: "bad" })).response.status, 401);

  const json = (code, status, place) =>
    new Response(JSON.stringify({ error: { message: "x", code } }), { status, headers: { "cf-ray": `abc-${place}` } });
  const page = "<html><title>Blocked</title><style>a{}</style><script>var b</script><h1>Sorry</h1></html>";
  const blocked = new Response(page, { status: 403, headers: { "cf-ray": "abc-IAD", "cf-mitigated": "challenge" } });

  const good = await check((url) => (url.includes("/webhook/") ? json(null, 404, "IAD") : blocked));
  assert.equal(good.result.ok, true);
  assert.deepEqual(good.result.callback, { from: "chatgpt", status: 404, location: "IAD", error: null });
  const firewall = { from: "firewall", status: 403, location: "IAD", action: "challenge", page: "Blocked Sorry" };
  assert.deepEqual(good.result.root, firewall);
  assert.deepEqual(good.result.seen_as, { country: "CN", location: "IAD", ip: "192.0.2.1" });
  assert.equal(good.sent.length, 4);
  assert.ok(good.sent.every(({ headers }) => !headers.has("authorization") && !headers.has("cookie")));

  assert.equal((await check(() => blocked)).result.ok, false);
  assert.equal((await check(() => json("unsupported_country_region_territory", 403, "HKG"))).result.ok, false);
  assert.deepEqual((await check(() => undefined)).result.callback, { from: "nobody" });
});
