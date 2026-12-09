/// <reference types="astro/client" />

interface ImportMetaEnv {
  /** public site URL, e.g. https://chamfer.<your-domain> (Cloudflare Pages env var) */
  readonly SITE_URL?: string
  /** contact address for the call-to-action (Cloudflare Pages env var; never committed) */
  readonly CONTACT_EMAIL?: string
}
interface ImportMeta {
  readonly env: ImportMetaEnv
}
