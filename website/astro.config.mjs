// @ts-check
import { defineConfig } from 'astro/config'
import starlight from '@astrojs/starlight'
import sitemap from '@astrojs/sitemap'
import tailwindcss from '@tailwindcss/vite'

// The public URL comes from the build environment (Cloudflare Pages: SITE_URL), never from git.
const SITE_URL = process.env.SITE_URL || undefined

export default defineConfig({
  site: SITE_URL,
  trailingSlash: 'ignore',
  build: { format: 'directory' },
  integrations: [
    starlight({
      title: 'Chamfer',
      description: 'Van tekening tot eerste spaan — gemeten, gefreesd, gecontroleerd.',
      logo: { light: './src/assets/chamfer-lockup.svg', dark: './src/assets/chamfer-lockup-inverse.svg', replacesTitle: true },
      favicon: '/favicon.svg',
      defaultLocale: 'root',
      locales: {
        root: { label: 'Nederlands', lang: 'nl' },
        en: { label: 'English', lang: 'en' },
      },
      customCss: [
        '@fontsource-variable/inter',
        '@fontsource-variable/jetbrains-mono',
        './src/styles/starlight.css',
      ],
      head: [
        { tag: 'link', attrs: { rel: 'apple-touch-icon', href: '/apple-touch-icon.png' } },
        { tag: 'meta', attrs: { name: 'theme-color', content: '#f5f4f1' } },
      ],
      sidebar: [
        {
          label: 'Aan de slag',
          translations: { en: 'Getting started' },
          items: [
            { slug: 'docs' },
            { slug: 'docs/installatie' },
            { slug: 'docs/handleiding' },
          ],
        },
        {
          label: 'Van tekening tot model',
          translations: { en: 'Drawing to model' },
          items: [
            { slug: 'docs/tekening-en-partspec' },
            { slug: 'docs/step-en-dual-input' },
            { slug: 'docs/draaiwerk' },
            { slug: 'docs/productfamilies-en-fem' },
          ],
        },
        {
          label: 'CAM & NC',
          items: [
            { slug: 'docs/cam-overzicht' },
            { slug: 'docs/7-staps-sop' },
            { slug: 'docs/fusion-add-in' },
            { slug: 'docs/nc-controle' },
            { slug: 'docs/3plus2-en-5-assig' },
          ],
        },
        {
          label: 'Werkplaats',
          translations: { en: 'Shop floor' },
          items: [
            { slug: 'docs/offerte-en-materialen' },
            { slug: 'docs/qc-en-kiosk' },
            { slug: 'docs/integraties' },
          ],
        },
        {
          label: 'Referentie',
          translations: { en: 'Reference' },
          items: [
            { slug: 'docs/configuratie' },
            { slug: 'docs/veiligheid' },
          ],
        },
      ],
      lastUpdated: false,
      pagination: true,
      tableOfContents: { minHeadingLevel: 2, maxHeadingLevel: 3 },
    }),
    ...(SITE_URL ? [sitemap({ i18n: { defaultLocale: 'nl', locales: { nl: 'nl-BE', en: 'en' } } })] : []),
  ],
  vite: {
    plugins: [tailwindcss()],
  },
})
