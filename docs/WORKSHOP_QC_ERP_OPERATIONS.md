# Werkplaats, EN ISO 286 QC, Kiosk, Machineprofielen & ERP Gids (v3.0+)

Deze gids behandelt alle operationele werkplaats- en integratiefuncties van het platform: kwaliteitsinspectie (**EN ISO 286**), de touchscreen **Werkplaats-Kiosk**, automatische **Watch-Folder** verwerking, **HMAC-SHA256 Webhooks**, **ERP-exports**, **Machineprofielen** en **Tailscale-beveiliging**.

---

## 1. EN ISO 286 Kwaliteitscontrole (QC)

De QC-module (`backend/app/services/qc_engine.py`, `api/qc.py`) maakt van elke job direct een bruikbaar meetprotocol voor de meetkamer of aan de machine.

### Exacte ISO 286-2 Passingstabel
- Endpoint: `GET /api/iso286/lookup?nominal_mm=20&fit=H7`
- Berekent exacte boven- en onderafwijking (`ES`/`EI` voor boringen, `es`/`ei` voor assen) en onder-/bovengrens in millimeters (ondersteuning voor gangbare werkplaatspassingen zoals `H7`, `H8`, `G6`, `g6`, `h6`, `js6`, `k6`, `m6`, `p6`, etc.).

### Inspectieplan & Tablet-Meetsessies (`/jobs/:jobId/qc`)
1. **Automatisch Inspectieplan (`GET /api/jobs/{id}/qc/plan` & `plan.pdf`):** Verzamelt alle kritieke maten uit de `PartSpec` (en bij v4.0 Dual-Input / v4.5 Turn-Mill ook de gebonden B-Rep toleranties en rotationele maten) met nominale waarde, tolerantiegrenzen en aanbevolen meetmiddel (schuifmaat, driepuntsmicrometer, schroefdraadkaliber).
2. **Meetsessie starten (`POST /api/jobs/{id}/qc/sessions`):** Per serie of productnummer (`serial_number`, operatornaam) start je een meetsessie.
3. **Touch-vriendelijke meetinvoer (`PATCH /api/qc/sessions/{session_id}/measurements`):**
   - Voer gemeten waarden in via de tablet-UI (`/jobs/:id/qc`, `QcInspectionPage.tsx`).
   - Elk meetpunt krijgt live een status:
     - **`PASS`** (groen): binnen tolerantie met marge,
     - **`WARN`** (amber): binnen tolerantie maar nabij de tolerantiegrens (≥ 85% benut),
     - **`FAIL`** (rood): buiten tolerantie.
4. **PDF Meetrapport (`GET /api/qc/sessions/{session_id}/report.pdf`):** Genereert een ondertekenbaar A4 kwaliteitsrapport met alle metingen, afwijkingen, eindoordeel en job-/revisiegegevens.

---

## 2. Werkplaats-Kiosk & Live QR-Scanner (`/kiosk` & `/shopfloor/:id`)

- **Werkplaats-Kiosk (`/kiosk`, `KioskHome.tsx`):**
  - Grote, handschoen- en touch-vriendelijke knoppen voor operators aan de machine.
  - Toont de actuele job-wachtrij (`GET /api/kiosk/jobs`) met materiaal, status en directe links naar 3D-shopfloor en QC-inspectie.
  - **Live Camera QR-Scanner:** Leest via de tabletcamera (`BarcodeDetector` met handmatige code-invoer als fallback) de QR-code op een geprinte EN ISO-tekening of A4 Setup-Sheet en opent direct de juiste job.
- **Read-Only Shopfloor 3D-Weergave (`/shopfloor/:jobId`):**
  - Interactieve 3D-weergave met snijvlakken (section planes), CAM-kleurfilters (blauw = schroefdraad, rood = passing `IT ≤ 7`, paars = verzonken, amber = fijne `Ra`, groen = `G54`-nulpunt), en **tik-op-een-vlak** voor tolerantie, ruwheid en aanbevolen gereedschap.
  - Stel `PUBLIC_TAILSCALE_URL` in `.env` in zodat alle gegenereerde QR-codes direct naar `https://<machine>.<tailnet>.ts.net:8445/shopfloor/<job_id>` verwijzen.

---

## 3. Instellingen & Machineprofielen (`/settings/*`)

Onder **Instellingen** beheer je alle werkplaatsconfiguraties zonder handmatig JSON-bestanden te hoeven bewerken:

| Tab / Route | Bestand | API | Inhoud |
|---|---|---|---|
| **Machineprofielen** (`/settings/machines`) | `data/config/machines.json` & `lathes.json` | `GET`/`PUT /api/machines`, `GET /api/lathes` | Volledige CRUD voor freesmachines (controller Heidenhain/ISO, toerentallen, ijlgang, werkbereik X/Y/Z, post-processor) + overzicht van draaibanken/Turn-Mill profielen |
| **Opspanklauwen** (`/settings/vises`) | `data/config/vises.json` | `GET`/`PUT /api/config/vises` | Klembreedtes, boutpatronen en afmetingen voor automatische Op 2 softjaws (`softjaws.step`) |
| **Tarieven** (`/settings/rates`) | `data/config/shop_rates.json` | `GET`/`PUT /api/config/shop-rates` | Uurtarieven, omsteltijden en materiaalopslagen voor Calculatie v1 (zie `quoting_rates_v2.json` voor Multi-Machine v2) |
| **Integraties** (`/settings/integrations`) | `data/config/webhooks.json` | `/api/integrations/*` | Watch-Folder status & handmatige scan, Webhook-endpoints, test-aflevering en delivery-log met retry |

Gereedschappen en stafmateriaal staan op `/tools` (`data/config/tools.json`, `data/config/stock_catalog.json`) met directe import uit Fusion 360 / CSV en export/sync naar FreeCAD ToolBits en Fusion 360.

---

## 4. Watch-Folder, HMAC-SHA256 Webhooks & ERP-Export

### Watch-Folder (`data/inbox/incoming/`)
- Plaats PDF-, DXF- of STEP-bestanden (bijv. vanuit een netwerkshare of ERP-export) in `data/inbox/incoming/`.
- De achtergrondservice (`watchfolder.py`) wacht `WATCHFOLDER_STABILITY_S` (standaard `1.5 s`) tot de bestandsgrootte stabiel is, verplaatst het bestand veilig naar `processing/` → `processed/` (of `failed/`) en start automatisch de juiste intake-pipeline.
- Beheer via `/settings/integrations` of `GET /api/integrations/watchfolder/status` en `POST /api/integrations/watchfolder/scan`.

### HMAC-SHA256 Webhooks (SQLite Outbox)
- Gebeurtenissen zoals `job.ready`, `job.verified`, `qc.completed` en `cam.completed` worden transactioneel in een persistente SQLite outbox gezet (`webhooks.py`) — geen externe message broker nodig.
- Elke HTTP POST krijgt de headers `X-Event-Id`, `X-Event-Type` en `X-Signature-256: sha256=<hex>` (HMAC-SHA256 van de body met het geconfigureerde webhook-secret).
- Mislukte afleveringen worden met backoff opnieuw geprobeerd of handmatig herstart via `POST /api/integrations/webhooks/deliveries/{delivery_id}/retry`.

### ERP-Export (`JSON`, `CSV`, `XML`)
- Enkele job: `GET /api/jobs/{job_id}/export/erp.json` · `.csv` · `.xml`
- Hele RFQ-batch: `GET /api/batches/{batch_id}/export/erp.csv`
- CSV gebruikt standaard `;` voor Europese Excel/ERP-imports (instelbaar via `ERP_CSV_DELIMITER` in `.env`).
- **Automatische koppeling met Calculatie v2:** Zodra voor een job een **Quote v2** (`POST /api/jobs/{id}/quote-v2`) of een `cam_verified` cyclustijd beschikbaar is, worden de geactualiseerde bewerkingstijd, machinekeuze en stuksprijs automatisch meegenomen in de ERP-export.

---

## 5. Beveiliging & Tailscale-Identiteit

- **Alleen loopback (`127.0.0.1`):** De backend weigert bij opstarten elk niet-loopback IP in `HOST`.
- **Tailscale Serve (`:8445`):** Externe toegang binnen het bedrijf gaat uitsluitend via versleutelde tailnet-HTTPS (`.\scripts\service.ps1` op Windows of `scripts/start_tailscale.sh` op Linux/macOS).
- **Gebruikersidentiteit (`GET /api/auth/me`):** Leest de door `tailscale serve` meegegeven `Tailscale-User-Login` / `Tailscale-User-Name` headers om operators en inspecteurs automatisch te identificeren op QC-rapporten en vrijgaves (lokaal zonder Tailscale wordt een veilige lokale standaardgebruiker gebruikt).
