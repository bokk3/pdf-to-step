# Chamfer website & documentation

Static site for Chamfer: the product pages (NL at `/`, EN at `/en/`) and the documentation (Starlight, `/docs/` and
`/en/docs/`). Astro 7 + Starlight + Tailwind 4, no client framework, search via Pagefind.

```powershell
cd website
npm install
npm run dev       # http://localhost:4321
npm run build     # astro check + static build to dist/
npm run preview
npm run brand     # regenerate the brand kit (see ../brand/README.md)
```

## Structure

| Path | Content |
|---|---|
| `src/i18n/ui.ts` | all product-page copy, Dutch and English |
| `src/components/Landing.astro`, `Features.astro`, `Brand.astro` | the pages, one component per page with a `lang` prop |
| `src/pages/` and `src/pages/en/` | thin route files |
| `src/content/docs/docs/` | Dutch documentation (complete) |
| `src/content/docs/en/docs/` | English translations (same file names; missing pages fall back to Dutch) |
| `public/brand/` | generated logo files and social images |
| `public/shots/` | app screenshots (synthetic demo parts only) |
| `public/_headers` | security headers for Cloudflare Pages |

Documentation rules: only public, product-level content. Never publish remote-access setups, host names, domains,
e-mail addresses, specs/handoffs or anything derived from customer or school drawings. Screenshots come from
synthetic demo parts (templates, product families).

## Deploy on Cloudflare Pages

1. **Workers & Pages → Create → Pages → Connect to Git**, pick this repository.
2. Build settings:
   - **Root directory:** `website`
   - **Build command:** `npm run build`
   - **Build output directory:** `dist`
   - **Environment variables** (Production and Preview):
     - `NODE_VERSION` = `22`
     - `SITE_URL` = the public URL, e.g. `https://chamfer.<your-domain>` (canonical links, hreflang, sitemap)
     - `CONTACT_EMAIL` = optional; shows the "email a drawing" buttons
3. **Custom domains → Set up a custom domain:** add the subdomain. When the parent domain is on Cloudflare the CNAME
   is created for you.
4. Every push to the production branch deploys; other branches get a preview URL.

`SITE_URL` and `CONTACT_EMAIL` live only in Cloudflare, never in git. Without `SITE_URL` the build still works
(relative links, no sitemap).
