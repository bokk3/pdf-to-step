# Handoff — Chamfer (formerly PDF-to-STEP), 2026-12-11

Hostnames, domain and tunnel names are deliberately not written here: they live in the untracked
`cloudflare-gateway/wrangler.local.toml` and the local `.env`. Placeholders below: `<public-host>` (the public
site + sign-in, today `chamfer.<domain>`) and `<private-host>` (the old tool host, `cad.<domain>`).

## State

| Item | State |
|---|---|
| `main` | `27a4672` (v6.1 work + Chamfer rebrand). Pushed. |
| `feat/chamfer-public-routing` | `d6272d2`, pushed, **not merged** (needs an explicit ask). |
| Public site | Built from `website/` (Astro 7 + Starlight + Tailwind 4), NL `/`, EN `/en/`, docs `/docs/`, `/en/docs/`. |
| Gateway Worker | Serves the public site from its static assets and gates the private tool. Deployed (version `cae7f536`). |
| `<public-host>` | Live. Anonymous `/` shows the home page, `/login` shows sign-in, tool paths redirect to `/login?next=…`. |
| `<private-host>` | Still live. Its anonymous `/` now also shows the public home. |
| Tunnel | Forwards all traffic to the local origin. A DNS route for `<public-host>` was created with `cloudflared tunnel route dns`. |

**Not verified:** the authenticated path (sign in on `<public-host>` and load the tool). No login was done, so this
still needs a manual check.

## How the gateway routes (`cloudflare-gateway/src/routing.ts`, `src/index.ts`)

- `root` (`/`): anonymous → public home; with session → tool. Cached `private, no-cache`, `Vary: Cookie`.
- `public`: `/en`, `/features`, `/brand`, `/docs`, `/_astro`, `/shots`, `/pagefind`, `robots.txt`, `sitemap*.xml`,
  `favicon.svg`, `apple-touch-icon.png`. No auth. Unknown public paths → `404.html`.
- `login`: `/login` (alias of `/auth/login`).
- `auth`: `/auth/health`, `/auth/login`, `/auth/logout`.
- `tool`: everything else. Needs a session; unauthenticated → `/login?next=…` (or 401 JSON for `/api/*`).
- Tests: `cd cloudflare-gateway && npx vitest run` (14 tests, passing).

## Deploy runbook

```powershell
cd website
$env:SITE_URL="https://<public-host>"; npm run build
cd ..\cloudflare-gateway
npx vitest run
npm run deploy        # wrangler deploy -c wrangler.local.toml
```

The site must be built before deploying: `[assets] directory` points at `website/dist`. `SITE_URL` is set in the
build shell only, never in git.

## Move to a different domain later

1. Change the two `pattern` hostnames and the `[assets]` config in `wrangler.local.toml` (the old `cad` route can be
   dropped once the tool is reached through the new host).
2. `cloudflared tunnel route dns <tunnel-name> <new-public-host>`.
3. `SITE_URL` in the site build.
4. Re-sign-in once (the session cookie is host-bound).

## CAM / NC work this session (on `main`)

- Blind holes now drill to the modelled point (`hole_depth_mode` in the Fusion payload); reamers stop at the
  cylinder bottom.
- The modelled-chamfer selector no longer matches the 118° drill-point cones; operations without a valid toolpath
  are suppressed before posting.
- NC check measures gouge depth against the same neighbourhood minimum as its mask (no more whole-hole-depth false
  positives on hole walls).
- Demo job (synthetic, template-based): `1b54c067b9f5` on the local service. Its latest NC check is clean.
- Fusion tool library is now `Chamfer shop`; the old library is left in place.

## Open items

- Regression runs not done since the CAM changes: the 7 reference exercises through Fusion, and the full pytest
  suite (~20 min; do not run `npm run build` at the same time, it empties `frontend/dist`).
- Decide: merge `feat/chamfer-public-routing` to `main`, and whether to retire `<private-host>`.
- Domain: `chamfer.<domain>` is a placeholder until a domain is bought; the move steps are above.
- The sitemap is only emitted when `SITE_URL` is set at build time.
- The Fusion add-in folder, manifest id, `pts.*` localStorage keys, cookie name and service/task names keep their
  old names on purpose.

## Standing rules (from memory)

- Commit and push every finished change on the working branch; PR or merge to `main` only on an explicit ask.
- Never commit `docs/Examples/` or personal deploy values (domain, tailnet name, e-mail).
- Never run `npm run build` during pytest.
- Do not ask for or use the STEP solutions of the reference exercises.
