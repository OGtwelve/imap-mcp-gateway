// Forwards event notifications to ChatGPT for a gateway that cannot reach it, for example from mainland China.
// The gateway signs every notification itself. This program never sees the signing secret, and it stores and logs nothing.

const HOSTS = new Set(["connectors.api.openai.com"]);
const FORWARDED = ["content-type", "webhook-id", "webhook-timestamp", "webhook-signature", "x-mcp-subscription-id"];
const MAX_BODY = 256 * 1024;
const TIMEOUT = 8000;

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
  const headers = new Headers();
  for (const name of FORWARDED) {
    const value = request.headers.get(name);
    if (value !== null) headers.set(name, value);
  }
  const answer = await post(send, target, headers, body);
  if (!answer) return refuse(502, "chatgpt_unreachable");
  const type = answer.headers.get("content-type") ?? "application/octet-stream";
  return new Response(answer.body, { status: answer.status, headers: { "content-type": type, "x-relay": "forwarded" } });
}

// Sends an empty request to ChatGPT's callback host. It answers 404 when it accepts requests from here.
async function check(send) {
  const headers = new Headers({ "content-type": "application/json" });
  const answer = await post(send, `https://${[...HOSTS][0]}/`, headers, "{}");
  if (!answer) return refuse(502, "chatgpt_unreachable");
  const text = await answer.text();
  let error = null;
  try {
    error = JSON.parse(text).error?.code ?? null;
  } catch {
    error = "not_json";
  }
  const location = answer.headers.get("cf-ray")?.split("-")[1] ?? null;
  const ok = answer.status === 404 && error === null;
  return Response.json({ ok, chatgpt_status: answer.status, chatgpt_error: error, sent_from: location });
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
