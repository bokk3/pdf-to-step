// All marketing copy for the Chamfer site, Dutch (default, at /) and English (at /en/).
export type Lang = 'nl' | 'en'
export const LANGS: Lang[] = ['nl', 'en']

/** '/features/' -> '/en/features/' (or back) */
export function localePath(lang: Lang, path: string): string {
  const clean = path.replace(/^\/en(?=\/|$)/, '') || '/'
  return lang === 'en' ? `/en${clean === '/' ? '/' : clean}` : clean
}

export const ui = {
  nl: {
    meta: {
      title: 'Chamfer · Van tekening tot eerste spaan',
      description:
        'Chamfer leest je werktekening, bouwt een maatvast STEP-model, maakt de CAM in Fusion en levert een Heidenhain-programma dat tegen het model is gecontroleerd. Lokaal, op je eigen werkplek.',
    },
    nav: { features: 'Functies', how: 'Hoe het werkt', docs: 'Documentatie', brand: 'Huisstijl', cta: 'Demo aanvragen', start: 'Aan de slag', skip: 'Naar de inhoud', login: 'Inloggen' },
    hero: {
      eyebrow: 'Tekening → CNC-programma',
      title: ['Van tekening', 'tot eerste spaan.'],
      lead:
        'Chamfer leest je werktekening, bouwt een maatvast 3D-model, maakt de bewerkingen in Fusion en levert een Heidenhain-programma dat eerst tegen het model is nagefreesd. Gemeten, gefreesd, gecontroleerd.',
      primary: 'Bekijk hoe het werkt',
      secondary: 'Lees de documentatie',
      chips: ['Heidenhain TNC 640', 'Autodesk Fusion', 'STEP AP214 / AP242', 'Draait lokaal'],
    },
    flow: {
      label: 'De keten',
      stages: [
        { k: 'Tekening', d: 'PDF, DXF, schets of STEP' },
        { k: 'PartSpec', d: 'gemeten uit de vectoren' },
        { k: 'STEP', d: 'B-Rep, ±0,01 mm gecontroleerd' },
        { k: 'Fusion CAM', d: '7 vaste stappen of 3+2' },
        { k: 'Heidenhain NC', d: 'Klartext, RL/RR, cycli' },
        { k: 'NC-controle', d: 'nagefreesd tegen het model' },
      ],
    },
    pillars: {
      eyebrow: 'Waarom Chamfer',
      title: 'Drie beloftes die je aan de machine kunt controleren.',
      items: [
        {
          k: 'Gemeten',
          t: 'Maten komen uit de tekening, niet uit een gok.',
          d: 'CAD-PDF’s worden uit hun vectoren gelezen: echte lijnen en bogen, op het raster van de tekening gelegd. AI benoemt alleen wat het ziet; een geometrieslot zorgt dat een correctie nooit gemeten maten verschuift.',
        },
        {
          k: 'Gefreesd',
          t: 'Een volledig CAM-project, geen schets van een programma.',
          d: 'Chamfer zet de bewerkingen klaar in Fusion volgens een vaste werkplaatsvolgorde — vlakken, ruwen, nafrezen, centeren, boren, tappen, afbramen — met jouw gereedschappen en snijwaarden. Ook 3+2 voor vrije vormen.',
        },
        {
          k: 'Gecontroleerd',
          t: 'Elk programma wordt nagefreesd vóór het naar de machine gaat.',
          d: 'Het geposte Heidenhain-programma wordt opnieuw afgespeeld op een virtueel ruwdeel en vergeleken met het 3D-model: insnijdingen, restmateriaal, ijlgangen door materiaal en taps dieper dan het boorgat.',
        },
      ],
    },
    how: {
      eyebrow: 'Hoe het werkt',
      title: 'Zes stappen. Jij keurt elke stap goed.',
      steps: [
        { t: 'Tekening binnen', d: 'Sleep een PDF, screenshot, DXF of STEP in de werkplek — of fotografeer een A4-schets. Een multi-pagina offerteaanvraag wordt per onderdeel opgesplitst.' },
        { t: 'Maten nakijken', d: 'Tekening en 3D-model staan naast elkaar. Onzekere waarden zijn gemarkeerd; pas een getal aan en het STEP-model is binnen een seconde herbouwd.' },
        { t: 'Model & tekening', d: 'Een waterdicht B-Rep-model (geen mesh) met CAM-kleuren op de vlakken, een ISO-werktekening en een opspanblad met QR-code.' },
        { t: 'CAM in Fusion', d: 'De add-in bouwt de opspanning, het ruwdeel en alle bewerkingen in jouw Fusion — met jouw gereedschapsbibliotheek. Je volgt het live, bewerking per bewerking.' },
        { t: 'Heidenhain-programma', d: 'Klartext met radiuscorrectie (RL/RR), boor- en tapcycli en PLANE SPATIAL voor 3+2. Synchroon tappen staat vast op toerental × spoed.' },
        { t: 'Controle & vrijgave', d: 'De NC-controle staat bovenaan het programma. Speel het af in de TNC-weergave, bekijk de backplot en geef het vrij — of open het .f3d en stuur bij.' },
      ],
    },
    nc: {
      eyebrow: 'Heidenhain-native',
      title: 'Programma’s die een TNC-frezer meteen leest.',
      lead: 'Geen generieke G-code met een vertaallaag: Chamfer post rechtstreeks naar Klartext, met de conventies die je aan een TNC 640 verwacht.',
      bullets: [
        'Contouren met RL/RR — de besturing rekent met R + DR uit je gereedschapstabel.',
        'Boren, centeren en synchroon tappen als cycli (200, 207), kernboor gecontroleerd tegen de taptabel.',
        '3+2 met PLANE SPATIAL; 5-assig simultaan blijft achter een reviewpoort.',
        'Een veiligheidskop en het resultaat van de NC-controle bovenaan elk programma.',
      ],
      caption: 'Uittreksel van een gegenereerd programma (demo-onderdeel).',
    },
    gallery: {
      eyebrow: 'In de werkplek',
      title: 'Gemaakt voor de werkvloer, niet voor een demo.',
      items: [
        { src: '/shots/flow.webp', alt: 'Procesflow met tekening, 3D-model en de stappen tot NC', cap: 'Eén scherm per onderdeel: van tekening tot programma, met de volgende stap altijd in beeld.' },
        { src: '/shots/fusion-live.webp', alt: 'Live voortgang van de CAM-generatie in Fusion', cap: 'Fusion live: elke bewerking met gereedschap, status en looptijd.' },
        { src: '/shots/tnc-playback.webp', alt: 'TNC-weergave met backplot en programmaregels', cap: 'TNC-weergave: speel het programma af met backplot, DRO en bloklijst.' },
        { src: '/shots/material.webp', alt: 'Materiaalkiezer met werkstofnummers en verspaanbaarheid', cap: 'Materiaal met werkstofnummer, dichtheid en kilo­prijs — de offerte rekent mee.' },
      ],
    },
    who: {
      eyebrow: 'Voor wie',
      title: 'Voor mensen die zelf aan de machine staan.',
      items: [
        { t: 'Kleine werkplaatsen', d: 'Minder tijd tussen offerteaanvraag en eerste spaan. Offerte, werktekening, CAM en meetrapport uit dezelfde bron.' },
        { t: 'Prototype & onderhoud', d: 'Een tekening van een klant of een schets van een collega wordt binnen minuten een maatvast model en een programma om na te kijken.' },
        { t: 'Technische scholen', d: 'Leerlingen zien de hele keten: hoe een maat een vlak wordt, een vlak een bewerking en een bewerking een Klartext-regel.' },
      ],
    },
    local: {
      eyebrow: 'Lokaal',
      title: 'Je tekeningen blijven op je eigen werkplek.',
      d: 'Chamfer draait op een Windows-werkplek naast Fusion. DXF, STEP, sjablonen, productfamilies, CAM, NC-controle en QC werken volledig offline. Alleen het lezen van een gescande of gerasterde tekening gebruikt een visiemodel; vectortekeningen worden lokaal gemeten.',
      facts: [
        { k: '±0,01 mm', d: 'geometriepoort op elk model' },
        { k: '7', d: 'vaste CAM-stappen per onderdeel' },
        { k: '4', d: 'harde veiligheidsregels vóór elke run' },
        { k: '0', d: 'tekeningen in de cloud voor DXF/STEP' },
      ],
    },
    faq: {
      title: 'Vaak gevraagd',
      items: [
        { q: 'Vervangt Chamfer mijn CAM-programmeur?', a: 'Nee. Chamfer doet het voorbereidende werk en het saaie werk — model, opspanning, standaardbewerkingen, programma en controle. De programmeur keurt goed, stuurt bij in Fusion en beslist wat er naar de machine gaat. 5-assig simultaan werk wordt nooit automatisch vrijgegeven.' },
        { q: 'Welke besturingen worden ondersteund?', a: 'Heidenhain TNC 640 / 620 Klartext is de hoofdroute, inclusief PLANE SPATIAL voor 3+2. Daarnaast ISO G-code (G54, G81/G83/G84) voor frezen en ISO-draaicode met G50 vóór G96.' },
        { q: 'Heb ik een Fusion-licentie nodig?', a: 'Voor de volledige CAM-route wel: de add-in draait in jouw Fusion en gebruikt jouw gereedschapsbibliotheek en post. Zonder Fusion krijg je het STEP-model, de werktekening, de offerte en een basisprogramma met standaardcycli.' },
        { q: 'Hoe betrouwbaar zijn de maten?', a: 'Bij CAD-PDF’s komen de maten uit de vectoren van de tekening en worden ze op het raster gelegd; het 3D-model wordt gecontroleerd tegen ±0,01 mm. Onzekere waarden zijn gemarkeerd zodat je ze nakijkt vóór het model wordt vrijgegeven.' },
        { q: 'Vervangt de NC-controle de simulatie op de machine?', a: 'Nee. Ze vangt de typische fouten vroeg op — verkeerde kant van een contour, te diepe verzinkingen, overgeslagen bewerkingen — maar je simuleert en controleert nulpunt, opspanning en gereedschapslengte altijd zelf.' },
      ],
    },
    cta: {
      title: 'Benieuwd wat Chamfer met jouw tekening doet?',
      d: 'Stuur een tekening van een typisch onderdeel; je krijgt het model, de werktekening en het programma terug om na te kijken.',
      mail: 'Mail een tekening',
      docs: 'Begin met de documentatie',
    },
    footer: {
      tagline: 'Van tekening tot eerste spaan — gemeten, gefreesd, gecontroleerd.',
      product: 'Product',
      resources: 'Bronnen',
      tm: 'Heidenhain en TNC zijn merken van DR. JOHANNES HEIDENHAIN GmbH. Autodesk en Fusion zijn merken van Autodesk, Inc. Chamfer is een onafhankelijk product.',
    },
    features: {
      title: 'Functies',
      lead: 'Alles wat Chamfer doet, van het eerste bestand tot het meetrapport.',
      groups: [
        {
          t: 'Intake',
          items: [
            ['Vector-first PDF-lezing', 'Lijnen, bogen, steekcirkels en patronen rechtstreeks uit CAD-PDF’s, op het tekenraster gelegd.'],
            ['Screenshot & foto', 'Plak een schermafbeelding (Ctrl+V) of fotografeer een A4-schets met ArUco-markers.'],
            ['DXF & STEP', 'Gelaagde DXF deterministisch ingelezen; klant-STEP blijft 100 % origineel.'],
            ['Offerteaanvragen', 'Een multi-pagina PDF wordt per onderdeel opgesplitst, met één ZIP terug.'],
            ['Sjablonen & families', 'Parametrische 2,5D-sjablonen en 3D-productfamilies (flensnaaf, wiel, waaier) zonder AI.'],
          ],
        },
        {
          t: 'Model & tekening',
          items: [
            ['B-Rep STEP', 'build123d / Open CASCADE, één waterdichte solid, AP214 of AP242, nooit mesh-naar-STEP.'],
            ['CAM-kleuren', 'Schroefdraad, passingen, verzinkingen, fijne Ra en het nulpunt gekleurd op de vlakken.'],
            ['ISO-werktekening', 'Aanzichten, maatvoering, kader en titelblok als vector-PDF, SVG en DXF.'],
            ['DFM & ruwdeel', 'Controle tegen je eigen gereedschappen, wanddiktes, hoekradii en het kleinste passende ruwdeel.'],
            ['Dual-input', 'Koppel toleranties en schroefdraad uit de PDF aan exacte vlakken van het klantmodel.'],
          ],
        },
        {
          t: 'CAM & NC',
          items: [
            ['7-staps werkplaatsstandaard', 'Vlakken, ruwen, nafrezen, centeren, boren, tappen, afbramen — met recepten per materiaal.'],
            ['Fusion-add-in', 'Bouwt setups, ruwdeel en bewerkingen in jouw Fusion; live voortgang per bewerking.'],
            ['3+2 voor vrije vormen', 'Twee opspanningen, per richting adaptief ruwen, restmateriaal en steep & shallow.'],
            ['Heidenhain Klartext', 'RL/RR-contouren, cycli 200/207, PLANE SPATIAL, veiligheidskop.'],
            ['NC-controle', 'Z-map van het ruwdeel tegen het model: insnijdingen, restmateriaal, ijlgangen, tapdiepte.'],
            ['Draaiwerk', 'Radiusprofielen, diameterprogrammering en G50 vóór elke G96.'],
          ],
        },
        {
          t: 'Werkvloer & administratie',
          items: [
            ['Offerte', 'Vergelijk 3-as, 3+2, 5-as en draai-frezen; de prijs volgt de echte CAM-looptijd.'],
            ['Materiaalkiezer', 'Werkstofnummers, dichtheid, kiloprijs en verspaanbaarheid op één plek.'],
            ['QC volgens ISO 286', 'Meetplan, tabletinvoer met OK / grens / afkeur en een PDF-meetrapport.'],
            ['Kiosk & QR', 'Grote knoppen aan de machine; scan de QR op het opspanblad en zie het onderdeel in 3D.'],
            ['Integraties', 'Watch-folder, ondertekende webhooks en ERP-export in JSON, CSV of XML.'],
          ],
        },
      ],
    },
    brand: {
      title: 'Huisstijl',
      lead: 'Logo, kleuren en letters van Chamfer. Download wat je nodig hebt; gebruik het logo ongewijzigd.',
      logo: 'Logo',
      logoD: 'Het beeldmerk is een vette C waarvan elke hoek onder 45° is afgeschuind. Het petrolkleurige vlak linksboven is de afschuining die de frees net heeft gemaakt.',
      colors: 'Kleuren',
      type: 'Letters',
      typeD: 'Inter voor tekst en koppen, JetBrains Mono voor maten en NC-code.',
      download: 'Download',
      onDark: 'op donker',
      onLight: 'op licht',
      rules: ['Laat rond het logo minstens de breedte van de petrolband vrij.', 'Niet uitrekken, draaien of herkleuren; op donker de inverse versie.', 'Het woord “chamfer” in lopende tekst gewoon met hoofdletter: Chamfer.'],
    },
  },

  en: {
    meta: {
      title: 'Chamfer · From drawing to first chip',
      description:
        'Chamfer reads your engineering drawing, builds a dimensionally exact STEP model, programs the CAM in Fusion and delivers a Heidenhain program that has been checked against the model. Running locally, on your own workstation.',
    },
    nav: { features: 'Features', how: 'How it works', docs: 'Docs', brand: 'Brand', cta: 'Request a demo', start: 'Get started', skip: 'Skip to content', login: 'Sign in' },
    hero: {
      eyebrow: 'Drawing → CNC program',
      title: ['From drawing', 'to first chip.'],
      lead:
        'Chamfer reads your drawing, builds a dimensionally exact 3D model, sets up the machining in Fusion and delivers a Heidenhain program that was first re-machined against the model. Measured, machined, proven.',
      primary: 'See how it works',
      secondary: 'Read the docs',
      chips: ['Heidenhain TNC 640', 'Autodesk Fusion', 'STEP AP214 / AP242', 'Runs locally'],
    },
    flow: {
      label: 'The pipeline',
      stages: [
        { k: 'Drawing', d: 'PDF, DXF, sketch or STEP' },
        { k: 'PartSpec', d: 'measured from the vectors' },
        { k: 'STEP', d: 'B-Rep, checked to ±0.01 mm' },
        { k: 'Fusion CAM', d: '7 fixed steps or 3+2' },
        { k: 'Heidenhain NC', d: 'Klartext, RL/RR, cycles' },
        { k: 'NC check', d: 're-machined against the model' },
      ],
    },
    pillars: {
      eyebrow: 'Why Chamfer',
      title: 'Three promises you can check at the machine.',
      items: [
        {
          k: 'Measured',
          t: 'Dimensions come from the drawing, not from a guess.',
          d: 'CAD PDFs are read from their vectors: real lines and arcs, snapped to the drawing grid. AI only labels what it is shown; a geometry lock makes sure a correction never moves a measured dimension.',
        },
        {
          k: 'Machined',
          t: 'A complete CAM project, not a sketch of a program.',
          d: 'Chamfer sets up the operations in Fusion in a fixed shop sequence — face, rough, finish, spot, drill, tap, deburr — with your tools and cutting data. Including 3+2 for free-form parts.',
        },
        {
          k: 'Proven',
          t: 'Every program is re-machined before it reaches the machine.',
          d: 'The posted Heidenhain program is replayed on a virtual stock and compared with the 3D model: gouges, leftover material, rapids through material and taps deeper than the drilled hole.',
        },
      ],
    },
    how: {
      eyebrow: 'How it works',
      title: 'Six steps. You sign off on every one.',
      steps: [
        { t: 'Drawing in', d: 'Drop a PDF, screenshot, DXF or STEP into the workspace — or photograph an A4 sketch. A multi-page request for quote is split per part.' },
        { t: 'Check the numbers', d: 'Drawing and 3D model side by side. Uncertain values are flagged; change a number and the STEP model is rebuilt in about a second.' },
        { t: 'Model & drawing', d: 'A watertight B-Rep model (never a mesh) with CAM colours on its faces, an ISO detail drawing and a setup sheet with QR code.' },
        { t: 'CAM in Fusion', d: 'The add-in builds the setup, the stock and every operation in your Fusion — with your tool library. You follow it live, operation by operation.' },
        { t: 'Heidenhain program', d: 'Klartext with cutter compensation (RL/RR), drilling and tapping cycles and PLANE SPATIAL for 3+2. Rigid tapping feed is locked to speed × pitch.' },
        { t: 'Check & release', d: 'The NC check sits at the top of the program. Play it back in the TNC view, look at the backplot and release it — or open the .f3d and adjust.' },
      ],
    },
    nc: {
      eyebrow: 'Heidenhain-native',
      title: 'Programs a TNC machinist reads at a glance.',
      lead: 'No generic G-code behind a translation layer: Chamfer posts straight to Klartext, with the conventions you expect on a TNC 640.',
      bullets: [
        'Contours with RL/RR — the control works with R + DR from your tool table.',
        'Spot, drill and rigid tap as cycles (200, 207), tap drill checked against the thread table.',
        '3+2 with PLANE SPATIAL; simultaneous 5-axis stays behind a review gate.',
        'A safety header and the NC check result at the top of every program.',
      ],
      caption: 'Excerpt from a generated program (demo part).',
    },
    gallery: {
      eyebrow: 'In the workspace',
      title: 'Built for the shop floor, not for a demo.',
      items: [
        { src: '/shots/flow.webp', alt: 'Process flow with drawing, 3D model and the steps to NC', cap: 'One screen per part: from drawing to program, with the next step always in view.' },
        { src: '/shots/fusion-live.webp', alt: 'Live progress of CAM generation in Fusion', cap: 'Fusion live: every operation with its tool, status and run time.' },
        { src: '/shots/tnc-playback.webp', alt: 'TNC view with backplot and program blocks', cap: 'TNC view: play the program back with backplot, DRO and block list.' },
        { src: '/shots/material.webp', alt: 'Material picker with material numbers and machinability', cap: 'Materials with Werkstoff number, density and price per kilo — the quote follows.' },
      ],
    },
    who: {
      eyebrow: 'Who it is for',
      title: 'For people who run the machine themselves.',
      items: [
        { t: 'Small job shops', d: 'Less time between request for quote and first chip. Quote, drawing, CAM and inspection report from one source.' },
        { t: 'Prototyping & maintenance', d: 'A customer drawing or a colleague’s sketch becomes an exact model and a program to review in minutes.' },
        { t: 'Technical schools', d: 'Students see the whole chain: how a dimension becomes a face, a face an operation and an operation a line of Klartext.' },
      ],
    },
    local: {
      eyebrow: 'Local',
      title: 'Your drawings stay on your own workstation.',
      d: 'Chamfer runs on a Windows workstation next to Fusion. DXF, STEP, templates, product families, CAM, NC check and QC work fully offline. Only reading a scanned or rasterised drawing uses a vision model; vector drawings are measured locally.',
      facts: [
        { k: '±0.01 mm', d: 'geometry gate on every model' },
        { k: '7', d: 'fixed CAM steps per part' },
        { k: '4', d: 'hard safety rules before every run' },
        { k: '0', d: 'drawings in the cloud for DXF/STEP' },
      ],
    },
    faq: {
      title: 'Frequently asked',
      items: [
        { q: 'Does Chamfer replace my CAM programmer?', a: 'No. Chamfer does the preparation and the tedious work — model, setup, standard operations, program and check. The programmer signs off, adjusts in Fusion and decides what goes to the machine. Simultaneous 5-axis work is never released automatically.' },
        { q: 'Which controls are supported?', a: 'Heidenhain TNC 640 / 620 Klartext is the main route, including PLANE SPATIAL for 3+2. There is also ISO G-code (G54, G81/G83/G84) for milling and ISO turning code with G50 before G96.' },
        { q: 'Do I need a Fusion licence?', a: 'For the full CAM route, yes: the add-in runs inside your Fusion and uses your tool library and post. Without Fusion you get the STEP model, the detail drawing, the quote and a basic program with standard cycles.' },
        { q: 'How reliable are the dimensions?', a: 'For CAD PDFs the dimensions come from the drawing’s vectors and are snapped to its grid; the 3D model is checked to ±0.01 mm. Uncertain values are flagged so you review them before the model is released.' },
        { q: 'Does the NC check replace simulation on the machine?', a: 'No. It catches the typical mistakes early — wrong side of a contour, countersinks too deep, skipped operations — but you always simulate and check datum, clamping and tool length yourself.' },
      ],
    },
    cta: {
      title: 'Curious what Chamfer does with your drawing?',
      d: 'Send a drawing of a typical part; you get the model, the detail drawing and the program back to review.',
      mail: 'Email a drawing',
      docs: 'Start with the docs',
    },
    footer: {
      tagline: 'From drawing to first chip — measured, machined, proven.',
      product: 'Product',
      resources: 'Resources',
      tm: 'Heidenhain and TNC are trademarks of DR. JOHANNES HEIDENHAIN GmbH. Autodesk and Fusion are trademarks of Autodesk, Inc. Chamfer is an independent product.',
    },
    features: {
      title: 'Features',
      lead: 'Everything Chamfer does, from the first file to the inspection report.',
      groups: [
        {
          t: 'Intake',
          items: [
            ['Vector-first PDF reading', 'Lines, arcs, bolt circles and patterns straight from CAD PDFs, snapped to the drawing grid.'],
            ['Screenshot & photo', 'Paste a screenshot (Ctrl+V) or photograph an A4 sketch with ArUco markers.'],
            ['DXF & STEP', 'Layered DXF read deterministically; customer STEP stays 100 % original.'],
            ['Requests for quote', 'A multi-page PDF is split per part, with one ZIP back.'],
            ['Templates & families', 'Parametric 2.5D templates and 3D product families (flange hub, wheel, impeller) without AI.'],
          ],
        },
        {
          t: 'Model & drawing',
          items: [
            ['B-Rep STEP', 'build123d / Open CASCADE, one watertight solid, AP214 or AP242, never mesh-to-STEP.'],
            ['CAM colours', 'Threads, fits, countersinks, fine Ra and the datum coloured on the faces.'],
            ['ISO detail drawing', 'Views, dimensions, frame and title block as vector PDF, SVG and DXF.'],
            ['DFM & stock', 'Checked against your own tools, wall thickness, corner radii and the smallest fitting blank.'],
            ['Dual input', 'Bind tolerances and threads from the PDF to exact faces of the customer model.'],
          ],
        },
        {
          t: 'CAM & NC',
          items: [
            ['7-step shop standard', 'Face, rough, finish, spot, drill, tap, deburr — with recipes per material.'],
            ['Fusion add-in', 'Builds setups, stock and operations in your Fusion; live progress per operation.'],
            ['3+2 for free-form parts', 'Two setups, per direction adaptive roughing, rest machining and steep & shallow.'],
            ['Heidenhain Klartext', 'RL/RR contours, cycles 200/207, PLANE SPATIAL, safety header.'],
            ['NC check', 'Z-map of the stock against the model: gouges, leftover, rapids, tap depth.'],
            ['Turning', 'Radius profiles, diameter programming and G50 before every G96.'],
          ],
        },
        {
          t: 'Shop floor & office',
          items: [
            ['Quoting', 'Compare 3-axis, 3+2, 5-axis and turn-mill; the price follows the real CAM run time.'],
            ['Material picker', 'Werkstoff numbers, density, price per kilo and machinability in one place.'],
            ['QC to ISO 286', 'Inspection plan, tablet entry with pass / limit / fail and a PDF report.'],
            ['Kiosk & QR', 'Big buttons at the machine; scan the QR on the setup sheet and see the part in 3D.'],
            ['Integrations', 'Watch folder, signed webhooks and ERP export as JSON, CSV or XML.'],
          ],
        },
      ],
    },
    brand: {
      title: 'Brand',
      lead: 'Chamfer’s logo, colours and type. Download what you need; use the logo unchanged.',
      logo: 'Logo',
      logoD: 'The mark is a bold C with every corner cut at 45°. The petrol facet at the top left is the chamfer the cutter has just made.',
      colors: 'Colours',
      type: 'Type',
      typeD: 'Inter for text and headings, JetBrains Mono for dimensions and NC code.',
      download: 'Download',
      onDark: 'on dark',
      onLight: 'on light',
      rules: ['Keep at least the width of the petrol facet clear around the logo.', 'Do not stretch, rotate or recolour; use the inverse version on dark backgrounds.', 'In running text, write the name with a capital: Chamfer.'],
    },
  },
} as const

export type UI = (typeof ui)['nl']
