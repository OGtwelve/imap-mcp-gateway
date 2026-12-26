# Relay for servers that cannot reach ChatGPT

> **Does not work from mainland China yet.** ChatGPT refused the relay when a server there called it, although the
> relay ran in the United States. The gateway cannot use the relay yet either.

ChatGPT asks the gateway to post notifications to `connectors.api.openai.com`. A server in mainland China cannot reach
that address. This small Cloudflare Worker is meant to forward the notifications from the United States.

- It forwards only to ChatGPT's callback host, and only with your key.
- The gateway signs each notification. The signing secret stays on your server.
- It stores and logs nothing. Cloudflare can technically see the notifications, which contain senders and subjects.
- OpenAI can see which domain the Worker belongs to, because Cloudflare adds it to every request.

## Set up

You need a Cloudflare account with a domain. The default `workers.dev` address often does not work from mainland China.

1. On your server, create a key and show it:

   ```bash
   sudo sh -c 'umask 077; [ -s /root/mail-mcp-relay-key ] || openssl rand -hex 32 > /root/mail-mcp-relay-key'
   sudo cat /root/mail-mcp-relay-key
   ```

2. Open [Deploy to Cloudflare](https://deploy.workers.cloudflare.com/?url=https://github.com/OGtwelve/imap-mcp-gateway/tree/main/relay).
   Paste the key as `RELAY_KEY`. Cloudflare copies this folder to a repository in your GitHub account, which can be
   private. With Node.js installed you can run `npx wrangler deploy` and `npx wrangler secret put RELAY_KEY` here instead.
3. In the Worker, open **Settings > Domains & Routes > Add > Custom Domain** and enter a new subdomain of yours.
4. Check it from your server:

   ```bash
   curl -sS -m 20 -w '\nhttp=%{http_code} time=%{time_total}s ran_in=%header{cf-placement}\n' \
     -H "Authorization: Bearer $(sudo cat /root/mail-mcp-relay-key)" https://relay.example.com/check
   ```

   `"ok":true` means that ChatGPT accepts requests from the relay. `"from":"firewall"` under `callback` means that
   ChatGPT's firewall blocks it. `unsupported_country_region_territory` means that OpenAI assigns the relay to a country
   it does not support. `ran_in` shows where the relay ran, and `seen_as` shows the country that other sites on
   Cloudflare see for it.
