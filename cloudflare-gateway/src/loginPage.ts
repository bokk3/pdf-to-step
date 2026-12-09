/**
 * Self-contained Dutch login & offline HTML pages served directly at the Cloudflare edge.
 */

function escapeHtml(value: string): string {
  return value
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

const BASE_STYLES = `
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    min-height: 100vh;
    display: grid;
    place-items: center;
    padding: 24px;
    background: #f5f4f1;
    color: #1d2024;
    font-family: Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  }
  .card {
    width: 100%;
    max-width: 400px;
    background: #ffffff;
    border: 1px solid #e4e3df;
    border-radius: 14px;
    padding: 28px;
    box-shadow: 0 18px 50px rgba(29, 32, 36, 0.10);
  }
  .badge {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    font-size: 12px;
    font-weight: 600;
    letter-spacing: 0.04em;
    text-transform: uppercase;
    color: #13767c;
    margin-bottom: 10px;
  }
  .dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: #13767c;
    box-shadow: 0 0 0 3px rgba(19,118,124,.15);
  }
  .dot.warn { background: #f59e0b; box-shadow: 0 0 0 3px rgba(245,158,11,.18); }
  h1 {
    margin: 0 0 6px;
    font-size: 20px;
    font-weight: 700;
    color: #15171a;
  }
  p.sub {
    margin: 0 0 22px;
    font-size: 13.5px;
    line-height: 1.5;
    color: #5a6068;
  }
  label {
    display: block;
    font-size: 12.5px;
    font-weight: 600;
    color: #3e434a;
    margin-bottom: 6px;
  }
  input {
    width: 100%;
    padding: 10px 12px;
    margin-bottom: 16px;
    border-radius: 8px;
    border: 1px solid #d3d6da;
    background: #ffffff;
    color: #15171a;
    font-size: 15px;
    outline: none;
    transition: border-color 0.15s;
  }
  input:focus { border-color: #13767c; }
  input.totp { letter-spacing: 0.28em; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; text-align: center; }
  button, a.btn {
    display: inline-block;
    width: 100%;
    text-align: center;
    text-decoration: none;
    padding: 11px 16px;
    border: 0;
    border-radius: 8px;
    background: #13767c;
    color: #ffffff;
    font-size: 14.5px;
    font-weight: 600;
    cursor: pointer;
    transition: background 0.15s;
  }
  button:hover, a.btn:hover { background: #135f65; }
  .error {
    margin-bottom: 16px;
    padding: 10px 12px;
    border-radius: 8px;
    background: rgba(239, 68, 68, 0.12);
    border: 1px solid rgba(239, 68, 68, 0.35);
    color: #be123c;
    font-size: 13px;
    line-height: 1.4;
  }
  .foot {
    margin-top: 18px;
    font-size: 12px;
    color: #7a8089;
    text-align: center;
  }
`

export function renderLoginPage(opts: {
  next: string
  totpRequired: boolean
  error?: string
}): string {
  const errHtml = opts.error ? `<div class="error" role="alert">${escapeHtml(opts.error)}</div>` : ''
  const totpHtml = opts.totpRequired
    ? `
      <label for="totp">Authenticator-code (6 cijfers)</label>
      <input
        id="totp"
        name="totp"
        type="text"
        inputmode="numeric"
        pattern="[0-9]{6}"
        maxlength="6"
        autocomplete="one-time-code"
        placeholder="000000"
        class="totp"
        required
      />`
    : ''

  return `<!doctype html>
<html lang="nl">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <meta name="robots" content="noindex, nofollow" />
  <title>Inloggen · Chamfer</title>
  <style>${BASE_STYLES}</style>
</head>
<body>
  <main class="card">
    <div class="badge"><span class="dot"></span>Chamfer · Beveiligde toegang</div>
    <h1>Inloggen</h1>
    <p class="sub">Verbinding met de CAD/CAM-werkstationserver thuis via Cloudflare Gateway.</p>
    ${errHtml}
    <form method="post" action="/auth/login" autocomplete="on">
      <input type="hidden" name="next" value="${escapeHtml(opts.next)}" />
      <label for="password">Wachtwoord</label>
      <input
        id="password"
        name="password"
        type="password"
        autocomplete="current-password"
        autofocus
        required
      />
      ${totpHtml}
      <button type="submit">Inloggen</button>
    </form>
    <div class="foot">Vergeet op een gedeelde computer niet uit te loggen na gebruik.</div>
  </main>
</body>
</html>`
}

export function renderOfflinePage(path: string): string {
  return `<!doctype html>
<html lang="nl">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <meta name="robots" content="noindex, nofollow" />
  <title>Server offline · Chamfer</title>
  <style>${BASE_STYLES}</style>
</head>
<body>
  <main class="card">
    <div class="badge"><span class="dot warn"></span>Chamfer · Tunnel offline</div>
    <h1>Thuis-server tijdelijk niet bereikbaar</h1>
    <p class="sub">
      Je bent wel ingelogd, maar de verbinding met de laptop thuis (<code>cloudflared</code> / FastAPI)
      antwoordt op dit moment niet. Mogelijk herstart de service of staat de laptop in slaapstand.
    </p>
    <a class="btn" href="${escapeHtml(path)}">Opnieuw proberen</a>
    <form method="post" action="/auth/logout" style="margin-top: 10px;">
      <button type="submit" style="background: #e7e8ea; color: #1d2024;">Uitloggen</button>
    </form>
  </main>
</body>
</html>`
}
