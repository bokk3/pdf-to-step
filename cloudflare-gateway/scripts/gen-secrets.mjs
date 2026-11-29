#!/usr/bin/env node
/**
 * Interactive helper to generate all secrets for `cloudflare-gateway` and local `.env`.
 * Uses Node.js built-in crypto (zero external npm dependencies) and optionally renders
 * a scannable TOTP QR code (terminal + temp PNG for Proton Authenticator / 1Password)
 * using the project's local backend Python `qrcode` package when available.
 *
 * Usage:
 *   npm run gen-secrets
 *   node scripts/gen-secrets.mjs --qr <BASE32_SECRET> [email]
 */

import crypto from 'node:crypto'
import { spawnSync } from 'node:child_process'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import readline from 'node:readline/promises'
import { fileURLToPath } from 'node:url'
import { stdin as input, stdout as output } from 'node:process'

const BASE32_ALPHABET = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'
const SCRIPT_DIR = path.dirname(fileURLToPath(import.meta.url))
const REPO_ROOT = path.resolve(SCRIPT_DIR, '..', '..')

function toBase32(buf) {
  let bits = 0
  let value = 0
  let out = ''
  for (const byte of buf) {
    value = (value << 8) | byte
    bits += 8
    while (bits >= 5) {
      out += BASE32_ALPHABET[(value >>> (bits - 5)) & 31]
      bits -= 5
    }
  }
  if (bits > 0) {
    out += BASE32_ALPHABET[(value << (5 - bits)) & 31]
  }
  return out
}

function hashPasswordPbkdf2(password, iterations = 100_000) {
  const salt = crypto.randomBytes(16)
  const derived = crypto.pbkdf2Sync(password, salt, iterations, 32, 'sha256')
  return `pbkdf2_sha256$${iterations}$${salt.toString('base64')}$${derived.toString('base64')}`
}

function buildOtpUri(email, totpSecret) {
  return `otpauth://totp/PDF-to-STEP:${encodeURIComponent(email)}?secret=${totpSecret}&issuer=PDF-to-STEP&algorithm=SHA1&digits=6&period=30`
}

function findLocalPython() {
  const candidates = [
    path.join(REPO_ROOT, 'backend', '.venv', 'Scripts', 'python.exe'),
    path.join(REPO_ROOT, 'backend', '.venv', 'bin', 'python'),
    'python3',
    'python',
  ]
  for (const c of candidates) {
    if (c.includes(path.sep) && !fs.existsSync(c)) continue
    const probe = spawnSync(c, ['-c', 'import qrcode'], { stdio: 'ignore' })
    if (probe.status === 0) return c
  }
  return null
}

function printTotpQr(otpUri) {
  const py = findLocalPython()
  if (!py) {
    console.log('  (Tip: installeer Python `qrcode` of plak de Base32-sleutel handmatig in Proton Authenticator.)\n')
    return
  }
  const pngOut = path.join(os.tmpdir(), 'pdf-to-step-totp-qr.png')
  const pyCode = [
    'import sys, qrcode',
    'uri, out = sys.argv[1], sys.argv[2]',
    'qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=10, border=2)',
    'qr.add_data(uri)',
    'qr.make(fit=True)',
    'qr.print_ascii(invert=True)',
    'try:',
    '    qr.make_image(fill_color="black", back_color="white").save(out)',
    '    print(f"\\nQR-afbeelding opgeslagen in: {out} (verwijder na het scannen)")',
    'except Exception:',
    '    pass',
  ].join('\n')
  console.log('\nScan deze QR-code met Proton Authenticator / Proton Pass / 1Password:\n')
  spawnSync(py, ['-c', pyCode, otpUri, pngOut], { stdio: 'inherit' })
  console.log('')
}

async function main() {
  const args = process.argv.slice(2)
  if (args[0] === '--qr' && args[1]) {
    const secret = args[1].trim().toUpperCase()
    const email = (args[2] || 'operator@example.com').trim()
    const otpUri = buildOtpUri(email, secret)
    console.log(`\nAccount : PDF-to-STEP (${email})`)
    console.log(`Secret  : ${secret}`)
    console.log(`URI     : ${otpUri}`)
    printTotpQr(otpUri)
    return
  }

  const rl = readline.createInterface({ input, output })
  try {
    console.log('\n=== PDF-to-STEP Cloudflare Gateway · Secret Generator ===\n')
    const password = (await rl.question('Kies een sterk wachtwoord voor https://cad.example.com: ')).trim()
    if (password.length < 8) {
      console.error('Fout: gebruik minimaal 8 tekens voor een publiek endpoint.')
      process.exit(1)
    }

    const wantTotp = (await rl.question('Wil je ook TOTP 2FA (Proton Authenticator / 1Password) aanzetten? [J/n]: '))
      .trim()
      .toLowerCase()
    const email = (await rl.question('Gebruikersnaam / e-mail [operator@example.com]: ')).trim() || 'operator@example.com'

    const passwordHash = hashPasswordPbkdf2(password)
    const sessionSecret = crypto.randomBytes(32).toString('hex')
    const bridgeSecret = crypto.randomBytes(32).toString('hex')
    const totpSecret = wantTotp === 'n' || wantTotp === 'nee' ? '' : toBase32(crypto.randomBytes(20))

    console.log('\n--- 1) Zet deze secrets in Cloudflare Worker (map: cloudflare-gateway/) ---')
    console.log('Voer elk commando uit en plak de waarde daaronder:\n')
    console.log('  npx wrangler secret put AUTH_PASSWORD_HASH')
    console.log(`  => ${passwordHash}\n`)
    console.log('  npx wrangler secret put SESSION_SECRET')
    console.log(`  => ${sessionSecret}\n`)
    console.log('  npx wrangler secret put BRIDGE_SHARED_SECRET')
    console.log(`  => ${bridgeSecret}\n`)

    if (totpSecret) {
      const otpUri = buildOtpUri(email, totpSecret)
      console.log('  npx wrangler secret put AUTH_TOTP_SECRET')
      console.log(`  => ${totpSecret}\n`)
      console.log('Voeg deze TOTP-sleutel toe aan Proton Authenticator / 1Password:')
      console.log(`  Secret : ${totpSecret}`)
      console.log(`  URI    : ${otpUri}`)
      printTotpQr(otpUri)
    }

    console.log('--- 2) Voeg dit toe aan je lokale .env in de project-root ---\n')
    console.log(`BRIDGE_SHARED_SECRET=${bridgeSecret}`)
    console.log('PUBLIC_BRIDGE_URL=https://cad.example.com')
    console.log('CLOUDFLARE_TUNNEL_NAME=pdf-to-step\n')
  } finally {
    rl.close()
  }
}

main()
