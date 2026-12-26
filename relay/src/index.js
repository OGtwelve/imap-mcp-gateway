// Forwards event notifications to ChatGPT for a gateway that cannot reach it, for example from mainland China.
// The gateway signs every notification itself. This program never sees the signing secret, and it stores and logs nothing.

const HOSTS = new Set(["connectors.api.openai.com"]);
const FORWARDED = ["content-type", "webhook-id", "webhook-timestamp", "webhook-signature", "x-mcp-subscription-id"];
const MAX_BODY = 256 * 1024;
const TIMEOUT = 8000;
const AGENT = "mail-mcp-relay/1.0";

export async function handle(request, env, send = fetch) {
  if (!env.RELAY_KEY || env.RELAY_KEY.length < 32) return refuse(500, "key_not_set");
  const given = request.headers.get("authorization") ?? "";
  if (!(await same(given, `Bearer ${env.RELAY_KEY}`))) return refuse(401, "wrong_key");

  const path = new URL(request.url).pathname;
  if (path === "/check") return check(send);
  if (path !== "/" || request.method !== "POST") return refuse(404, "not_found");

  const target = allowed(request.headers.get("x-relay-to"));
  if (!target) return refuse(403, "target_not_allowed");
  const body = await request.arrayBuffer();
  if (body.byteLength > MAX_BODY) return refuse(413, "too_large");

  // Built from a list, so that the relay key and the caller's address are not passed on.
  const headers = new Headers({ "user-agent": AGENT });
  for (const name of FORWARDED) {
    const value = request.headers.get(name);
    if (value !== null) headers.set(name, value);
  }
  const answer = await post(send, target, headers, body);
  if (!answer) return refuse(502, "chatgpt_unreachable");
  const type = answer.headers.get("content-type") ?? "application/octet-stream";
  return new Response(answer.body, { status: answer.status, headers: { "content-type": type, "x-relay": "forwarded" } });
}

// Sends requests that ChatGPT must turn down, to see whether its firewall lets this relay through. An answer in JSON
// comes from ChatGPT itself. A web page comes from the firewall in front of it.
async function check(send) {
  const signed = { "webhook-id": "evt_check", "webhook-timestamp": "0", "webhook-signature": "v1,AAAA" };
  const callback = `https://${[...HOSTS][0]}/webhook/mcp-events/check`;
  const probes = {
    callback: [callback, { ...signed, "user-agent": AGENT }],
    callback_without_agent: [callback, signed],
    root: [`https://${[...HOSTS][0]}/`, {}],
    api: ["https://api.openai.com/v1/responses", { "user-agent": AGENT }],
  };
  const results = await Promise.all(
    Object.entries(probes).map(async ([name, [url, headers]]) => {
      const answer = await post(send, url, new Headers({ "content-type": "application/json", ...headers }), "{}");
      return [name, answer ? await describe(answer) : { from: "nobody" }];
    }),
  );
  const answers = Object.fromEntries(results);
  answers.seen_as = await seenAs(send);
  const ok = answers.callback.from === "chatgpt" && answers.callback.error !== "unsupported_country_region_territory";
  return Response.json({ ok, ...answers });
}

// The country that other sites on Cloudflare, such as ChatGPT, see for requests from this relay.
async function seenAs(send) {
  try {
    const answer = await send("https://www.cloudflare.com/cdn-cgi/trace", { signal: AbortSignal.timeout(TIMEOUT) });
    const lines = (await answer.text()).split("\n").map((line) => line.split("="));
    const { loc = null, colo = null, ip = null } = Object.fromEntries(lines);
    return { country: loc, location: colo, ip };
  } catch {
    return null;
  }
}

async function describe(answer) {
  const text = (await answer.text()).slice(0, 20_000);
  const seen = { status: answer.status, location: answer.headers.get("cf-ray")?.split("-")[1] ?? null };
  try {
    return { from: "chatgpt", ...seen, error: JSON.parse(text).error?.code ?? null };
  } catch {
    const page = text.replace(/<(script|style)[^]*?<\/\1>/gi, " ").replace(/<[^>]*>/g, " ").replace(/\s+/g, " ").trim();
    return { from: "firewall", ...seen, action: answer.headers.get("cf-mitigated"), page: page.slice(0, 160) };
  }
}

async function post(send, target, headers, body) {
  try {
    return await send(target, { method: "POST", headers, body, redirect: "manual", signal: AbortSignal.timeout(TIMEOUT) });
  } catch {
    return null;
  }
}

function allowed(value) {
  try {
    const url = new URL(value);
    const plain = url.protocol === "https:" && !url.port && !url.username && !url.password && !url.hash;
    return plain && HOSTS.has(url.hostname) ? url.href : null;
  } catch {
    return null;
  }
}

async function same(a, b) {
  const digest = async (text) => new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text)));
  const [x, y] = await Promise.all([digest(a), digest(b)]);
  return x.reduce((difference, byte, i) => difference | (byte ^ y[i]), 0) === 0;
}

// The header tells the gateway that the relay refused, and not ChatGPT.
function refuse(status, reason) {
  return Response.json({ relay_error: reason }, { status, headers: { "x-relay-error": reason } });
}

export default { fetch: (request, env) => handle(request, env) };
