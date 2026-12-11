# LuckyCat public homepage

`landing.mjs` is the Cloudflare Worker entry point for the public introduction at `https://luckycat.peak-lake.com/`. It is a standalone page with inline styles and artwork. It does not call the application API or display a live portfolio.

Attach it with a **Workers Route**, not a Workers Custom Domain. Keep the existing Tunnel DNS and application origin. The route is limited to `https://luckycat.peak-lake.com/*`: only GET/HEAD on `/` are handled by the Worker; the login at `/login` and every other path continue to the existing origin unchanged. Leave the original `ecardaily.top` route outside of this Worker. Detach the Workers Route to restore the original direct-to-app behavior.

Run `node --test cloudflare/landing.test.mjs` before deploying. After activation check both hostnames, the new `/login`, and `/healthz`; an anonymous visit should not reveal portfolio data.
