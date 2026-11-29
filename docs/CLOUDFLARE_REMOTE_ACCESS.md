# Veilig werken vanaf school of onderweg (`https://cad.example.com`)

Met deze opstelling gebruik je jouw thuis-laptop (inclusief Open CASCADE, FreeCAD 1.1.4 en Autodesk Fusion 360) gewoon vanuit elke browser op school of op je telefoon — **zonder** dat je thuisnetwerk open op het internet staat en **zonder** dat je VPN-software op een schoolcomputer hoeft te installeren.

---

## 1. Hoe werkt het? (Zonder moeilijk gedoe)

Zie het als een beveiligd wachthuisje met een privé-tunnel naar je slaapkamer/werkplek:

1. **Het wachthuisje bij Cloudflare (`https://cad.example.com`):**
   - Niemand komt langs de deur zonder jouw **wachtwoord** én jouw **6-cijferige Proton Authenticator-code (2FA)**.
   - Probeert iemand te raden? Na **5 foute pogingen** gaat de deur vanaf dat IP-adres automatisch **15 minuten op slot**.
2. **De versleutelde tunnel (`cloudflared`):**
   - Je laptop thuis belt zélf veilig naar buiten richting Cloudflare. Er staat dus **geen enkele poort open** in je router thuis.
3. **Dubbele controle op je eigen laptop:**
   - Elk verzoek dat door het wachthuisje komt krijgt een geheime digitale handtekening mee. Je laptop controleert die handtekening bij élke klik. Klopt die niet? Direct geweigerd.
4. **Thuis & via Tailscale verandert er niets:**
   - Lokaal op je laptop (`http://127.0.0.1:8620`), voor je Fusion 360 Add-In, en op je eigen Tailscale-netwerk (`:8445`) blijft alles precies werken zoals je gewend bent.

---

## 2. Inloggen vanaf school of je telefoon

1. Open **`https://cad.example.com`** in Chrome, Edge, Firefox of Safari.
2. Vul je **wachtwoord** in.
3. Open **Proton Authenticator** (of Proton Pass / 1Password) op je telefoon en typ de **6-cijferige code** voor `PDF-to-STEP` in.
4. Klaar! Je zit direct in je volledige PDF → STEP werkstation. Je sessie blijft **12 uur** geldig.
5. **Belangrijk op een gedeelde schoolcomputer:** Klik als je klaar bent rechtsboven in de balk altijd even op **Uitloggen**. Die knop verschijnt automatisch zodra je via `cad.example.com` bent ingelogd.

---

## 3. Je laptop thuis klaarzetten vóór je naar school gaat

Er draait al een **automatische Windows-bewaker (watchdog)** op je laptop (`PDF-to-STEP service`). Die controleert **elke 5 minuten** (en bij het aanzetten van Windows) of de server, Tailscale én de Cloudflare-tunnel nog draaien — en start ze zelf opnieuw op als er iets wegvalt.

Check vóór je weggaat alleen deze 2 dingen:
1. **Laptop aan de lader** en in Windows Instellingen → *Energie en accu* → *Scherm en slaapstand* op netstroom op **Nooit in slaapstand** zetten (anders gaat de wifi/tunnel slapen!).
2. Wil je ook **Fusion 360 (Tier 3)** vanaf school kunnen aansturen? Laat Autodesk Fusion dan openstaan op je laptop thuis. (Tier 1 en **Tier 2 FreeCAD** werken altijd, ook zonder dat je een venster open hebt staan.)

Snel controleren of alles thuis groen is (in PowerShell vanuit `C:\path\to\pdf-to-step`):

```powershell
.\scripts\service.ps1 status
```

Je wilt bij de laatste regels zien:
- `API : http://127.0.0.1:8620 healthy=True`
- `Cloudflared : running (pid ...)`
- `Public Bridge URL : https://cad.example.com edge=HTTP 200 unauth-api=HTTP 401 (LOCKED OK)`

---

## 4. Proton Authenticator (2FA) via QR-code instellen of vernieuwen

Wil je later je 2FA-QR-code opnieuw op het scherm toveren (bijvoorbeeld voor een nieuwe telefoon), of je wachtwoord / 2FA helemaal verversen?

### Optie A — Alleen opnieuw de QR-code tonen voor een bestaande sleutel
```powershell
cd C:\path\to\pdf-to-step\cloudflare-gateway
node scripts/gen-secrets.mjs --qr <JOUW_BASE32_SLEUTEL>
```
Er verschijnt direct een scanbare QR-code in PowerShell én er wordt tijdelijk een scherpe afbeelding (`pdf-to-step-totp-qr.png`) in je Windows temp-map opgeslagen die je met **Proton Authenticator** kunt scannen (verwijder dat tijdelijke plaatje daarna weer).

### Optie B — Nieuw wachtwoord of nieuwe 2FA-sleutel instellen
```powershell
cd C:\path\to\pdf-to-step\cloudflare-gateway
npm run gen-secrets
```
Volg de vragen in PowerShell (je krijgt direct een nieuwe QR-code!), en upload daarna alleen de gewijzigde secrets naar Cloudflare:
```powershell
npx wrangler secret put AUTH_PASSWORD_HASH    # bij nieuw wachtwoord
npx wrangler secret put AUTH_TOTP_SECRET      # bij nieuwe 2FA-sleutel
```
*(Als je ook `BRIDGE_SHARED_SECRET` vernieuwt, plak die dan ook in je lokale `.env` en draai daarna `.\scripts\service.ps1 restart`.)*

---

## 5. Eerste hulp bij problemen

| Wat zie je? | Wat is er aan de hand & hoe los je het op? |
|---|---|
| **"Laptop thuis lijkt offline" (HTTP 503)** | Je laptop thuis is in slaapstand gegaan, heeft even geen internet, of de lokale server is gestopt. Zodra je laptop weer wakker is herstelt de 5-minuten watchdog alles vanzelf (of start handmatig met `.\scripts\service.ps1 ensure`). |
| **"Te veel mislukte pogingen"** | 5× verkeerd wachtwoord of verkeerde 6-cijferige code ingevuld. Wacht 15 minuten en probeer rustig opnieuw (check ook of de klok op je telefoon op automatisch staat voor TOTP!). |
| **Fusion Bridge staat offline, FreeCAD wel online** | Autodesk Fusion staat thuis niet open (of is afgesloten). FreeCAD (Tier 2) en NC-skeletten (Tier 1) blijven gewoon doorwerken. |
| **Service volledig stoppen of herstarten thuis** | `.\scripts\service.ps1 stop` · `.\scripts\service.ps1 restart` · `.\scripts\service.ps1 status` |
