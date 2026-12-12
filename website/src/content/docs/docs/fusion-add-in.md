---
title: Fusion-add-in
description: De Chamfer-add-in installeren, configureren en wat hij in Fusion doet.
---

De add-in werkt met een **pull-wachtrij**: Fusion vraagt de lokale backend om werk, nooit andersom. Fusion hoeft dus
geen poorten te openen.

## Installeren

1. Installeer op Windows in één commando (`.\fusion_addin\install_addin.ps1`), of kopieer `fusion_addin/ChamferCamBridge/` handmatig naar de add-inmap van Fusion:
   - **Windows:** `%APPDATA%\Autodesk\Autodesk Fusion 360\API\AddIns\ChamferCamBridge\`
   - **macOS:** `~/Library/Application Support/Autodesk/Autodesk Fusion 360/API/AddIns/ChamferCamBridge/`

   Je kunt de add-in ook rechtstreeks vanuit de repository laden (*Scripts and Add-Ins → +*).
2. Controleer `config.json`:

   ```json
   {
     "api_base_url": "http://127.0.0.1:8620",
     "poll_interval_s": 2.0,
     "heartbeat_interval_s": 5.0,
     "custom_post_dir": ""
   }
   ```

   Gebruik je eigen `.cps`-posts, vul dan `custom_post_dir` in.
3. In Fusion: `Shift + S` → tab **Add-Ins** → selecteer de add-in → vink **Run on Startup** aan → **Run**.
4. Binnen tien seconden staat **Fusion** op *online* in de werkplek (met het versienummer).

:::note[Upgrade vanaf een oudere installatie]
Het installatiescript `.\fusion_addin\install_addin.ps1` kopieert automatisch je bestaande `config.json` mee en ruimt een eventuele oude `PdfToStepCamBridge`-map op zodat er nooit twee pollers tegelijk draaien.
:::

## Wat de add-in doet

- **7-staps SOP:** bouwt de setup (ruwdeel, nulpunt, opspanning), alle bewerkingen en genereert ze; post naar
  Heidenhain of ISO en meldt per bewerking de voortgang.
- **Meerdere opspanningen:** Op 1 … Op N, met het ruwdeel van de vorige opspanning en optionele zachte bekken.
- **3+2:** per geïndexeerde richting een eigen gereedschapsoriëntatie (zie [3+2 & 5-assig](/docs/3plus2-en-5-assig/)).
- **Draaiwerk:** een draaisetup op basis van het rotatieprofiel.
- **Gereedschap:** je gereedschapslijst wordt gesynchroniseerd naar een Fusion-bibliotheek **Chamfer shop**. Een
  oudere bibliotheek met de vroegere naam blijft gewoon staan; je mag ze verwijderen als je ze niet meer gebruikt.

## Wat de add-in zelf opvangt

- **Ongeldige toolpaths:** de post slaat die stil over. De add-in genereert ze opnieuw en controleert of elke
  bewerking in het programma staat; ontbrekende worden gemeld.
- **Lege afschuiningen:** opnieuw geprobeerd met omgekeerde ketens, daarna zonder in- en uitloop.
- **Venster *Recovered Documents*:** na een crash blokkeert het de generatie. De add-in probeert het te sluiten en
  geeft na tien minuten zonder voortgang op met een duidelijke melding.
- **Radiuscorrectie:** contouren worden voor Heidenhain met compensatie `control` gepost (RL/RR in de besturing);
  `wear` zou de correctie dubbel toepassen.

## Problemen oplossen

- Logboek: `bridge.log` in de add-inmap.
- Staat Fusion niet op online? Controleer `api_base_url` en of de backend draait
  (`http://127.0.0.1:8620/api/cam/health`).
- Lange generaties (zware 3D-delen) mogen duren; de add-in stopt pas na tien minuten **zonder voortgang**.
