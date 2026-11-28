\# SPEC v5.5 — Standardized 7-Staps CAM SOP Engine (FreeCAD 1.1 & Fusion 360\)

\> \*\*Versie:\*\* 5.5.0    
\> \*\*Bouwt voort op:\*\* \`SPEC\_V3\_0\_CNC\_BRIDGE\_QC\_ERP.md\` (v3.0), \`SPEC\_V3\_5\_HYBRID\_CAM\_ENGINE.md\` (v3.5), \`SPEC\_V4\_8\_5AX\_MULTI\_SETUP\_HANDOFF.md\` (v4.8), \`SPEC\_V5\_0\_PARAMETRIC\_FAMILIES\_FEM.md\` (v5.0)    
\> \*\*Doel:\*\* Elke 2.5D- en prismatische freesbewerking in zowel \*\*Tier 2 (FreeCAD 1.1 Headless)\*\* als \*\*Tier 3 (Fusion 360 Bridge)\*\* volautomatisch, voorspelbaar en veilig opbouwen volgens de \*\*vaste 7-staps werkplaats-SOP (Standard Operating Procedure)\*\*:  
\> 1\. \*\*Vlakken\*\* van \`Z+1.0\` naar \`Z0.0\` in \*\*1 vaste richting\*\* (altijd meelopend, geen teruggaande strepen).  
\> 2\. \*\*Omtrek wegfrezen met 0,2 mm overmaat\*\* (ruwfrezen op volle snijvoeding, stopt veilig boven klembekken).  
\> 3\. \*\*Omtrek wegfrezen aan lagere snelheid tot 0,0 mm overmaat\*\* (nafrezen met slijtagecompensatie \`G41\`/\`RL\`).  
\> 4\. \*\*Contouren wegfrezen met (+0,2 mm) en zonder (0,0 mm) overmaat\*\* (open contouren, schouders, eilanden).  
\> 5\. \*\*Kamers uitfrezen met (+0,2 mm) en zonder (0,0 mm) overmaat\*\* (spiraal-inloop / \*Adaptive\* ruw \+ nafrezen met hoekveilige freesdiameter).  
\> 6\. \*\*Boorpunten centreren, boren en eventueel ruimen/tappen\*\* (gegroepeerd per gereedschap, peck-drilling \> 3×D, exacte kernmaat & spoed).  
\> 7\. \*\*Alles chamferen\*\* (alle toegankelijke scherpe bovenranden afschuinen met verplichte puntvrijloop en wandbotsingscheck).

\---

\#\# 0\. Copy-Paste Kickoff Prompt voor Coding Agents

Plak onderstaande prompt rechtstreeks in Antigravity / Claude Code zodra \`SPEC\_V5\_5\_CAM\_SOP\_ENGINE.md\` en \`v5\_5\_starter\_pack.zip\` in de repo staan:

\`\`\`text  
Lees SPEC\_V3\_5\_HYBRID\_CAM\_ENGINE.md, SPEC\_V4\_8\_5AX\_MULTI\_SETUP\_HANDOFF.md en SPEC\_V5\_5\_CAM\_SOP\_ENGINE.md volledig door voordat je code schrijft.

Note: 8 geverifieerde v5.5 starter-bestanden uit \`v5\_5\_starter\_pack.zip\` staan AL in de repo:  
\- \`data/cam\_sops/standard\_milling\_alu.json\`  
\- \`data/cam\_sops/standard\_milling\_steel.json\`  
\- \`backend/app/schemas/cam\_sop.py\`  
\- \`backend/app/services/cam\_sop/\_\_init\_\_.py\`  
\- \`backend/app/services/cam\_sop/sop\_compiler.py\`  
\- \`backend/app/services/cam\_sop/freecad\_sop\_translator.py\`  
\- \`backend/app/services/cam\_sop/fusion\_sop\_translator.py\`  
\- \`backend/tests/test\_v5\_5\_starter.py\`

Implementeer v5.5 strikt volgens SPEC\_V5\_5\_CAM\_SOP\_ENGINE.md met de volgende harde randvoorwaarden:  
1\. DECLARATIEVE SOP-RECEPTEN (NOOIT HARDCODEN): Alle parameters (overmaat 0.2 mm, finish voedingsfactor 0.65, Z1-\>Z0 one-way, klemhoogte-marge, chamfer tip-offset) komen uit \`data/cam\_sops/\*.json\`. Behoud \`sop\_compiler.py\`, de translators en \`test\_v5\_5\_starter.py\` 100% groen.  
2\. KLEMHOOGTE-BESCHERMING OP STAP 2 & 3 (VERPLICHT): In Op 1 mag de buitenomtrek NOOIT tot de onderkant van het ruwblok frezen als het stuk in de klem zit. \`max\_perimeter\_z \= \-(part\_z \- clamp\_bite\_mm \- clamp\_safety\_margin\_mm)\`. Alleen bij Op 2 (Softjaws/opspanplaat) of expliciet \`clamp\_bite\_mm \= 0\` mag tot volle diepte gefreesd worden.  
3\. HOEKRADIUS-REGEL OP STAP 5 (NAFREZEN KAMERS): De nafrees voor een kamer met hoekradius \`R\` MOET voldoen aan \`D\_finish \<= 1.6 \* R\` (zodat de frees niet 180° vol in de hoek klapt). Als alleen een grotere frees beschikbaar is, selecteert de compiler de grootst geldige frees of emitteert een expliciete \`WARNING\` met verlaagde hoekvoeding.  
4\. FREECAD NATIVE TAPPING (STAP 6): FreeCAD's standaard \`Path.Op.Drilling\` heeft geen betrouwbare native rigid-tapping voor elke besturing. \`freecad\_sop\_translator.py\` emitteert daarom een expliciet \`custom\_tap\_cycle\` blok (\`CYCL DEF 207\` voor Heidenhain / \`M29 \+ G84\` voor ISO) dat \`freecad\_cam\_worker.py\` via \`Path.Op.Custom\` injecteert.  
5\. PUNTVRIJLOOP & WANDBOTSING OP STAP 7 (CHAMFEREN): Een 90° afschuinfrees mag nooit op de punt snijden (\`tip\_offset\_mm \>= 1.2 mm\` verplicht) en moet randen binnen \`wall\_clearance\_mm\` van een hogere opstaande wand overslaan met een duidelijke warning.  
6\. ZERO-LLM CAM & MAIN-THREAD FUSION REGEL: Alle SOP-operaties blijven 100% deterministisch, Fusion draait strikt via \`CustomEventHandler\` op de main thread, en alle NC-output krijgt de verplichte \`safety\_header.py\` simulator-waarschuwing.

Start met Fase 1 (DB-migratie \`sop\_runs\` \+ \`api/cam\_sop.py\`), bouw daarna Fase 2 (\`freecad\_cam\_worker.py\` SOP-executor & \`fusion\_addin/PdfToStepCamBridge/cam\_executor.py\` SOP-executor), en sluit af met Fase 3 (\`CamSopPanel.tsx\` in de frontend).  
\`\`\`

\---

\#\# 1\. De Vaste 7-Staps Werkplaats-SOP (\`SOPExecutionPlan\`)

De kern van v5.5 is één backend-onafhankelijk \*\*\`SOPExecutionPlan\`\*\*, samengesteld door \`sop\_compiler.py\` uit \`PartSpec\` \+ \`SetupPlan\` \+ \`SOPRecipe\` \+ \`tools.json\`. Zowel FreeCAD 1.1 als Fusion 360 voeren vervolgens \*\*exact dezelfde 7 stappen in identieke volgorde\*\* uit:

\`\`\`text  
PartSpec \+ SetupPlan \+ tools.json \+ data/cam\_sops/\<materiaal\>.json  
                              │  
                              ▼  
                  sop\_compiler.py (100% deterministisch)  
                  \-\> SOPExecutionPlan (stappen 1..7 \+ tool-keuze \+ safety checks)  
                              │  
             ┌────────────────┴────────────────┐  
             ▼                                 ▼  
  freecad\_sop\_translator.py         fusion\_sop\_translator.py  
  \-\> Tier 2 FreeCAD 1.1 worker      \-\> Tier 3 Fusion Add-In executor  
  \-\> .FCStd \+ .h/.nc (safety hdr)   \-\> .f3d \+ .h/.nc (safety hdr)  
\`\`\`

\#\#\# Exacte Mapping van de 7 Stappen naar FreeCAD 1.1 & Fusion 360

\| \# \| Werkplaatsprocedure \| Belangrijkste SOP-parameters \| FreeCAD 1.1 (\`Path.Op\`) \| Fusion 360 (\`adsk.cam\`) \|  
\|---\|---\|---\|---\|---\|  
\| \*\*1\*\* \| \*\*Vlakken \`Z+1.0 → Z0.0\` in 1 richting\*\* \| \`z\_start=+1.0\`, \`z\_end=0.0\`, \`direction="one\_way\_climb"\`, \`overtravel=5.0\` \| \`Path.Op.MillFace\` (\`Pattern="Line"\`, \`CutMode="Climb"\`, \`StartDepth=+1.0\`, \`FinalDepth=0.0\`, \`BoundaryShape="Boundbox"\`) \| \`face\` (\`passDirection="oneWay"\`, \`direction="climb"\`, \`topHeight=+1.0\`, \`bottomHeight=0.0\`, \`passExtension=5.0\`) \|  
\| \*\*2\*\* \| \*\*Omtrek ruwfrezen (\`+0,2 mm\` overmaat)\*\* \| \`radial\_stock=0.2\`, \`axial\_stock=0.0\`, \`feed\_factor=1.0\`, \`clamp\_safety\_margin=2.0\`, boog-inloop \| \`Path.Op.Profile\` (\`Side="Outside"\`, \`ExtraOffset=+0.2\`, \`CutMode="Climb"\`, \`LeadInOut\` dressup, \`FinalDepth=max\_perimeter\_z\`) \| \`2d\_contour\` (\`stockToLeave=0.2\`, \`verticalStockToLeave=0.0\`, \`bottomHeight=max\_perimeter\_z\`, tangential arc lead-in/out) \|  
\| \*\*3\*\* \| \*\*Omtrek nafrezen (\`0,0 mm\`, lagere snelheid)\*\* \| \`radial\_stock=0.0\`, \`feed\_factor=0.65\`, \`cutter\_comp="wear"\`, optioneel \`spring\_pass\` \| \`Path.Op.Profile\` (\`Side="Outside"\`, \`ExtraOffset=0.0\`, aparte finish-\`ToolController\` op \`0.65 × F\`, \`UseComp=True\`) \| \`2d\_contour\` (\`stockToLeave=0.0\`, \`compensationType="wear"\`, \`feed\_cutting \= 0.65 × F\_rough\`, optioneel 1 spring pass) \|  
\| \*\*4\*\* \| \*\*Contouren ruw (\`+0,2\`) & na (\`0,0\`)\*\* \| Open contouren, \`step\_cut\` schouders & \`boss\` eilanden: 4A ruw (\`+0,2\`), 4B na (\`0,0\`, lagere feed, volle diepte indien \`depth \<= 2.5×D\`) \| \`Path.Op.Profile\` (\`ExtraOffset=+0.2\`) → \`Path.Op.Profile\` (\`ExtraOffset=0.0\`, lagere feed, \`UseComp=True\`) \| \`2d\_contour\` (\`stockToLeave=0.2\`) → \`2d\_contour\` (\`stockToLeave=0.0\`, \`wear\` comp, lagere feed) \|  
\| \*\*5\*\* \| \*\*Kamers ruw (\`+0,2\`) & na (\`0,0\`)\*\* \| \`entry="helical\_ramp"\`, 5A ruw (\`radial=0.2\`, \`axial=0.15\`), 5B na (\`0.0\`, \`D\_finish \<= 1.6×R\_corner\`, lagere feed) \| \`Path.Op.Adaptive\` (\`StockToLeave=0.2\`, \`HelixDiameterLimit\`) → \`Path.Op.PocketShape\` bodem \+ \`Path.Op.Profile\` wand op \`0.0\` \| \`adaptive2d\` (\`stockToLeave=0.2\`, \`verticalStockToLeave=0.15\`, \`rampType="helix"\`) → \`pocket2d\` / \`2d\_contour\` finish \`0.0\` \|  
\| \*\*6\*\* \| \*\*Centreren, boren & optioneel ruimen/tappen\*\* \| 6A NC-centerboor 90° op alle gaten, 6B boren (kernmaat voor tap / voorboor voor H7, \`peck\` bij \`depth \> 3×D\`), 6C ruimen (\`H7\`), 6D tappen (\`M\`-spoed) \| \`Path.Op.Drilling\` (center \+ boor met \`PeckDepth\`) \+ \`Path.Op.Custom\` (\`CYCL DEF 207\` / \`M29 G84\` voor star tappen) \| \`drill\` (\`drilling\` center → \`chip-breaking\`/\`deep-drilling\` → \`reaming\` → \`tapping\` met exacte spoed) \|  
\| \*\*7\*\* \| \*\*Alles chamferen\*\* \| \`chamfer\_width=0.4\` (of \`PartSpec\` waarde), \`tip\_offset=1.5 mm\`, \`wall\_clearance=0.5 mm\`, 90° afschuinfrees, sla fillets over \| \`Path.Op.Deburr\` (\`W=0.4\`, \`h=1.5\`) met automatische randfilter op wandafstand \| \`2d\_chamfer\` (\`chamferWidth=0.4\`, \`chamferTipOffset=1.5\`, \`chamferClearance=0.5\`) \|

\---

\#\# 2\. Nieuwe Bestanden & Mappenstructuur (Delta t.o.v. v5.0)

\`\`\`text  
pdf-to-step/  
├── data/  
│   └── cam\_sops/  
│       ├── standard\_milling\_alu.json             \# STARTER: 7-staps SOP recept voor aluminium (6082 / 6061 / 7075\)  
│       └── standard\_milling\_steel.json           \# STARTER: 7-staps SOP recept voor staal / 42CrMo4 / RVS  
├── backend/  
│   ├── app/  
│   │   ├── api/  
│   │   │   └── cam\_sop.py                        \# NIEUW: SOP recepten CRUD, preview SOPExecutionPlan, run op Tier 2 / Tier 3  
│   │   ├── schemas/  
│   │   │   └── cam\_sop.py                        \# STARTER: Pydantic v2 contracten voor SOPRecipe & SOPExecutionPlan  
│   │   └── services/  
│   │       ├── cam\_sop/  
│   │       │   ├── \_\_init\_\_.py                   \# STARTER  
│   │       │   ├── sop\_compiler.py               \# STARTER: Deterministische 7-staps planner \+ alle 4 CNC-veiligheidsregels  
│   │       │   ├── freecad\_sop\_translator.py     \# STARTER: SOPExecutionPlan \-\> FreeCAD 1.1 worker manifest  
│   │       │   └── fusion\_sop\_translator.py      \# STARTER: SOPExecutionPlan \-\> Fusion 360 adsk.cam operatie-payload  
│   │       └── cam/  
│   │           └── workers/  
│   │               └── freecad\_cam\_worker.py     \# UPDATE: Ondersteun \`sop\_operations\` (7-staps SOP \+ Path.Op.Custom tap \+ Deburr)  
│   └── tests/  
│       ├── test\_v5\_5\_starter.py                  \# STARTER: Compiler, 4 veiligheidsregels & beide translators unit tests  
│       ├── test\_sop\_freecad\_worker.py            \# NIEUW: Mocked \+ optionele live FreeCADCmd 7-staps SOP integratietest  
│       └── test\_sop\_api.py                       \# NIEUW: REST API tests voor recepten, overrides & Tier 2/3 dispatch  
├── fusion\_addin/  
│   └── PdfToStepCamBridge/  
│       └── cam\_executor.py                       \# UPDATE: Voeg \`execute\_sop\_operations(...)\` toe voor programmatische 7-staps SOP  
└── frontend/  
    └── src/  
        └── components/  
            └── CamSopPanel.tsx                   \# NIEUW: Interactieve 7-staps checklist/preview, receptkeuze & 1-klik FreeCAD/Fusion run  
\`\`\`

\---

\#\# 3\. De 4 Harde CNC-Veiligheidsregels in \`sop\_compiler.py\`

1\. \*\*Klemhoogte-bescherming (Stap 2 & 3 — Omtrek):\*\*  
   \* Berekent \`safe\_perimeter\_depth \= part\_thickness \- clamp\_bite\_mm \- clamp\_safety\_margin\_mm\`.  
   \* Indien \`safe\_perimeter\_depth \<= 0.5 mm\`, worden stap 2 en 3 op Op 1 automatisch overgeslagen met \`WARNING\` (\*"Onderdeel is te dun voor omtrekfrezen in klem — verplaats naar Op 2 / opspanplaat"\*).  
   \* In Op 1 blijft dus altijd een veilig restvoetje zitten zodat de omtrekfrees nooit in de stalen machineklem slaat.  
2\. \*\*Hoekradius vs. Nafreesdiameter (Stap 5 — Kamers):\*\*  
   \* Voor elke kamer met \`corner\_radius \= R\` zoekt de compiler voor stap 5B (0,0 mm naloop) een vingerfrees met \$D \\le 1{,}6 \\cdot R\$ (bijv. max Ø8 mm voor een R5-hoek).  
   \* Bestaat die frees niet in \`tools.json\`, dan valt hij terug op de kleinst passende frees met \$D \< 2 \\cdot R\$, verlaagt de voeding met een extra factor \`0.75\` en voegt een expliciete \`WARNING\` toe.  
3\. \*\*Gatenketen & FreeCAD Rigid Tapping (Stap 6 — Boren/Ruimen/Tappen):\*\*  
   \* Alle gaten op het actieve vlak worden eerst \*\*gegroepeerd\*\* zodat 1 NC-centerboor alle gaten in één cyclus centreert vóór gereedschapswissel.  
   \* Voor getapte gaten berekent de compiler exact de ISO kerngatdiameter (\`M6 → Ø5.0\`, \`M8 → Ø6.8\`, \`M10 → Ø8.5\`, \`M12 → Ø10.2\`) en voor \`H7\`-gaten de voorboordiameter (\`D \- 0.2 mm\`) \+ ruimer (\`D\`).  
   \* Voor Tier 2 (FreeCAD) genereert \`freecad\_sop\_translator.py\` kant-en-klare \`Path.Op.Custom\` tap-blokken (\`CYCL DEF 207\` voor Heidenhain of \`M29 \+ G84\` voor ISO) zodat star tappen foutloos mee-post-processt.  
4\. \*\*Chamfer Puntvrijloop & Wandbotsing (Stap 7 — Alles Chamferen):\*\*  
   \* Dwingt \`tip\_offset\_mm \>= 1.2 mm\` af (standaard \`1.5 mm\`), zodat de 90° afschuinfrees altijd snijdt op een effectieve diameter van minimaal \`2 × tip\_offset\_mm ≈ Ø3.0 mm\` (geen bramen door \$V\_c \= 0\$ op de punt).  
   \* Controleert voor elke te chamferen rand (omtrek, contour, kamer, gat) de berekende radiale frees-envelop \`effective\_cut\_radius \= chamfer\_width \+ tip\_offset \+ wall\_clearance\` tegen nabije hogere wanden/eilanden, en markeert krappe zones als \`skipped\_due\_to\_wall\_clearance\` in de warning-lijst.

\---

\#\# 4\. Uitbreiding FreeCAD Worker & Fusion Bridge Executor

\#\#\# 4.1 FreeCAD 1.1 (\`freecad\_cam\_worker.py\`)  
Wanneer het input-manifest \`"mode": "sop\_7step"\` en \`"sop\_operations": \[...\]\` bevat:  
\* Gebruikt \`freecad\_cam\_worker.py\` de exacte geordende lijst uit \`freecad\_sop\_translator.py\` i.p.v. de generieke v3.5 loop.  
\* Maakt per unieke \`(tool\_number, speed\_tier)\` (ruw vs. na) een aparte \`Path.Tool.Controller\` aan zodat de nafrees-operaties (stap 3, 4B, 5B) daadwerkelijk de verlaagde \`HorizFeed\` in de G-code krijgen.  
\* Voor \`op\_kind \== "custom\_tap\_cycle"\` gebruikt de worker \`Path.Op.Custom.Create(...)\` met de kant-en-klare \`gcode\_lines\` uit de translator.  
\* Voor \`op\_kind \== "deburr"\` maakt hij \`Path.Op.Deburr.Create(...)\` aan met \`Width \= chamfer\_width\_mm\` en \`ExtraDepth \= tip\_offset\_mm\`.

\#\#\# 4.2 Fusion 360 Bridge (\`fusion\_addin/PdfToStepCamBridge/cam\_executor.py\`)  
Wanneer een Tier-3 taak \`"mode": "sop\_7step"\` en \`"fusion\_sop\_operations": \[...\]\` bevat:  
\* Voert op Fusion's main UI-thread de 7 stappen sequentieel uit via \`setup.operations.createInput(strategy\_id)\` (of vult de parameters van een bijbehorende base \`.f3dhsm-template\` programmatisch in):  
  \* Stap 1: \`face\` met \`passDirection \= 'oneWay'\`, \`direction \= 'climb'\`, \`topHeight\_offset \= \+1.0 mm\`, \`bottomHeight\_offset \= 0.0 mm\`.  
  \* Stap 2 & 3: twee \`contour2d\` operaties op de buitenomtrek (\`stockToLeave \= 0.2 mm\` → \`0.0 mm\`, \`compensationType \= 'wear'\`, lagere \`tool\_feedCutting\`).  
  \* Stap 4: per contour/shoulder een ruw- en na-\`contour2d\`.  
  \* Stap 5: per kamer een \`adaptive2d\` (\`stockToLeave \= 0.2\`, \`verticalStockToLeave \= 0.15\`, \`rampType \= 'helix'\`) gevolgd door \`pocket2d\`/\`contour2d\` op \`0.0 mm\`.  
  \* Stap 6: \`drill\` operaties in volgorde \`drilling\` (center) → \`chip-breaking\`/\`deep-drilling\` → \`reaming\` → \`tapping\`.  
  \* Stap 7: \`chamfer2d\` met \`chamferWidth\`, \`chamferTipOffset\` en \`chamferClearance\`.  
\* Slaat de volledig opgebouwde, gestructureerde 7-staps \`.f3d\` op (elke operatie netjes benoemd \`01\_Vlakken\_Z1\_Z0\`, \`02\_Omtrek\_Ruw\_0p2\`, \`03\_Omtrek\_Na\_0p0\`, ..., \`07\_Chamfer\_All\`) en post-processt naar \`.h\`/\`.nc\` met verplichte veiligheidsheader.

\---

\#\# 5\. Database-Migratie & REST API-Endpoints (\`backend/app/api/cam\_sop.py\`)

\#\#\# SQLite Migratie (\`backend/app/db.py\`)

\`\`\`sql  
CREATE TABLE IF NOT EXISTS cam\_sop\_runs (  
    id TEXT PRIMARY KEY,  
    job\_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,  
    cam\_task\_id TEXT REFERENCES cam\_tasks(id) ON DELETE SET NULL,  
    sop\_id TEXT NOT NULL,  
    backend TEXT NOT NULL,                 \-- freecad\_headless \| fusion\_bridge  
    setup\_index INTEGER NOT NULL DEFAULT 1,  
    clamp\_bite\_mm REAL NOT NULL DEFAULT 4.0,  
    overrides\_json TEXT NOT NULL DEFAULT '{}',  
    execution\_plan\_json TEXT NOT NULL,  
    warnings\_json TEXT NOT NULL DEFAULT '\[\]',  
    created\_by TEXT NOT NULL,  
    created\_at TEXT NOT NULL  
);  
\`\`\`

\#\#\# Nieuwe REST API-Endpoints

\| Method \| Endpoint \| Beschrijving \|  
\|---\|---\|---\|  
\| \`GET\` \| \`/api/cam/sops\` \| Lijst alle beschikbare 7-staps SOP-recepten in \`data/cam\_sops/\`. \|  
\| \`POST\` \| \`/api/jobs/{job\_id}/cam/sop/preview\` \| Compileert \`SOPExecutionPlan\` (\<20 ms) zonder FreeCAD/Fusion te starten — retourneert exact alle 7 stappen, gekozen gereedschappen, snijparameters, veilige klem-Z en warnings. \|  
\| \`POST\` \| \`/api/jobs/{job\_id}/cam/sop/run\` \| Compileert \+ vertaalt \`SOPExecutionPlan\` en stuurt direct naar \*\*Tier 2 (\`freecad\_headless\`)\*\* of \*\*Tier 3 (\`fusion\_bridge\`)\*\*, inclusief optionele per-stap aan/uit vinkjes of \`clamp\_bite\_mm\` override. \|  
\| \`GET\` \| \`/api/jobs/{job\_id}/cam/sop/runs\` \| Lijst van eerder uitgevoerde 7-staps SOP runs voor deze job met links naar \`.FCStd\`, \`.f3d\` en \`.h\`/\`.nc\`. \|

\---

\#\# 6\. Parallelle Taakverdeling voor Coding Agents (Agents 41 t/m 44\)

\#\#\# Agent 41 — SOP REST API & DB-Migratie (\`api/cam\_sop.py\`)  
\- \*\*Scope:\*\* \`api/cam\_sop.py\`, \`db.py\` migratie (\`cam\_sop\_runs\`), koppeling met \`tier2\_freecad\_adapter.py\` en \`tier3\_fusion\_adapter.py\`, \`tests/test\_sop\_api.py\`.  
\- \*\*Definition of Done:\*\* \`/preview\` retourneert binnen 50 ms een volledig \`SOPExecutionPlan\` voor elk \`PartSpec\`-onderdeel; \`/run\` zet het vertaalde SOP-manifest foutloos door naar Tier 2 of Tier 3 en logt het resultaat in \`cam\_sop\_runs\`.

\#\#\# Agent 42 — FreeCAD 1.1 7-Staps SOP Executor (\`freecad\_cam\_worker.py\`)  
\- \*\*Scope:\*\* Uitbreiding \`backend/app/services/cam/workers/freecad\_cam\_worker.py\`, \`tests/test\_sop\_freecad\_worker.py\`.  
\- \*\*Definition of Done:\*\* Verwerkt \`mode \== "sop\_7step"\` in de exacte volgorde 1 t/m 7 met aparte ruw-/na-\`ToolController\` snelheden, \`MillFace\` Line/Climb, \`Profile\` \+0.2/0.0, \`Adaptive\` \+ \`PocketShape\`, \`Drilling\` \+ \`Path.Op.Custom\` tap-blokken, en \`Deburr\` met tip-offset; slaat een overzichtelijk gelabelde \`.FCStd\` \+ NC met safety header op.

\#\#\# Agent 43 — Fusion 360 7-Staps SOP Executor (\`cam\_executor.py\`)  
\- \*\*Scope:\*\* Uitbreiding \`fusion\_addin/PdfToStepCamBridge/cam\_executor.py\` met \`execute\_sop\_operations(...)\` op de main thread.  
\- \*\*Definition of Done:\*\* Bouwt in Fusion de 7 netjes benoemde operaties (\`01\_Vlakken\_Z1\_Z0\` t/m \`07\_Chamfer\_All\`) op basis van \`fusion\_sop\_operations\`, genereert toolpaths, post-processt naar \`.h\`/\`.nc\` en uploadt zowel \`.f3d\` als NC terug zonder ooit een UI-dialoog te blokkeren.

\#\#\# Agent 44 — Frontend 7-Staps CAM SOP Studio (\`CamSopPanel.tsx\`)  
\- \*\*Scope:\*\* \`frontend/src/components/CamSopPanel.tsx\`, integratie als tabblad binnen \`CamOrchestratorPanel.tsx\`.  
\- \*\*Definition of Done:\*\* Toont de 7 stappen visueel in vaste volgorde met aan/uit-schakelaars, materiaalspecifieke receptkeuze (Alu / Staal), instelbare \`clamp\_bite\_mm\`, live tool- & voedingsoverzicht (zichtbaar verschil tussen ruw- en nafreesvoeding), duidelijke klem-/hoekradius-/chamfer-warnings en twee grote knoppen: \*\*"Genereer in FreeCAD (Headless)"\*\* en \*\*"Genereer in Fusion (.f3d)"\*\*; \`npm run build\` slaagt met nul fouten.

\---

\#\# 7\. Acceptatiecriteria (Release Gate v5.5)

1\. \*\*Exacte 7-Staps Volgorde:\*\* Voor een aluminium plaat (200×100×20 mm) met een buitencontour, 1 schouder (\`step\_cut\`), 1 kamer (\`R6\` hoeken), 4× \`M8\` tapgaten en 2× \`Ø10 H7\` pasgaten genereert \`/sop/preview\` exact stappen 1 t/m 7 in strikte volgorde met:  
   \- Stap 1: \`Z+1.0 → Z0.0\`, \`one\_way\_climb\`.  
   \- Stap 2 & 3: omtrek \`+0.2 mm\` (volle feed) → \`0.0 mm\` (\`0.65×\` feed, \`wear\` comp), diepte veilig beperkt boven 4 mm klemhoogte (\`Z-14.0 mm\`).  
   \- Stap 4: schouder ruw (\`+0.2\`) → na (\`0.0\`).  
   \- Stap 5: kamer ruw (\`+0.2\` wand / \`+0.15\` bodem, \`helical\_ramp\`) → na (\`0.0\`, frees Ø ≤ \`9.6 mm\`).  
   \- Stap 6: alle 6 gaten eerst centreren → boren (\`Ø6.8\` voor M8, \`Ø9.8\` voor H7) → ruimen (\`Ø10 H7\`) → tappen (\`M8×1.25\`).  
   \- Stap 7: alle toegankelijke randen chamferen (\`0.4 mm × 45°\`, \`tip\_offset \= 1.5 mm\`).  
2\. \*\*Dubbele Backend-Uitvoer:\*\* Zowel Tier 2 (FreeCAD \`.FCStd\` \+ NC) als Tier 3 (Fusion \`.f3d\` \+ NC) accepteren en verwerken exact hetzelfde \`SOPExecutionPlan\` met verplichte simulator-veiligheidsheader.  
3\. \*\*Geen Regressie:\*\* Alle bestaande v1.0–v5.0 \`pytest\`-suites en \`npm run build\` blijven 100% groen.  
