# Aurelia Investments – portal + Dealfinder

**Portal** (`aurelia/`, investments.aureliagroup.eu) je pregled nad vsemi procesi: priložnosti
(zemljišča in hoteli iz Dealfinderja), projekti, procesi z občinami, državnimi ustanovami in arhitekti,
investitorji, finančne projekcije, predstavitve za investitorje, odobritve sporočil in AI agenti.
**Dealfinder** (`dealfinder/`) je motor za zajem in točkovanje priložnosti. Oba uporabljata isto bazo.

## Portal

| Stran | Kaj |
|---|---|
| Pregled | najboljša zemljišča in hoteli, procesi z rokom, projekti, odobritve, stroški agentov |
| Priložnosti | zavihki *Razvojna zemljišča* (≤ `LAND_MAX_PRICE`, 300.000 €), *Butični hoteli* (≤ `HOTEL_MAX_PRICE`, 500.000 €), *Distress*; AI ocena; »Ustvari projekt« |
| Projekti | faze, procesi, finančne projekcije (razvoj / hotel), predstavitve, dnevnik |
| Procesi | občine, državne ustanove, arhitekti, investitorji, financiranje, pravno; roki in naslednji koraki; »Pripravi dopis (AI)« |
| Kontakti | investitorji (pipeline od *predlog* do *zavezan*), občine, ustanove, arhitekti … |
| Odobritve | **nič se ne pošlje brez tebe**: osnutke agentov urediš, odobriš in pošlješ, zavrneš ali vrneš v popravke |
| Agenti | urnik (dnevi + ura po Ljubljani), mesečni proračun v USD, nastavitve, dnevnik zagonov, »Zaženi zdaj« |

**Agenti** (Claude API, tečejo v oblaku v istem procesu kot portal):
Deal Finder (privzeto pon + čet ob 6:00: zajem, točkovanje, AI ocena top 5 novih, digest ob ponedeljkih),
Analitik priložnosti, Investor Finder (web_search; doda *predloge*, nikogar ne kontaktira),
Pisec dopisov (osnutek v Odobritve; če e-mail ni znan, ga poišče na uradni strani),
Ustvarjalec predstavitev (iz projekta + projekcije; natisni ali shrani PDF).

**Railway – spremenljivke za portal:**
`PORTAL_PASSWORD` (obvezno), `PORTAL_SECRET` (dolg naključen niz), `ANTHROPIC_API_KEY`,
po želji `ANTHROPIC_MODEL` (privzeto `claude-sonnet-5-5`), `PORTAL_FROM` (preverjen pošiljatelj v Brevu),
`PORTAL_REPLY_TO`, `BREVO_API_KEY`, `HOTEL_MAX_PRICE`, `LAND_MAX_PRICE`, `LAND_COUNTRIES` (SI),
`AI_SWEEP_URLS`, `AI_SWEEP_MAX_PAGES`, ocene cen `AI_PRICE_IN` / `AI_PRICE_OUT` (USD / 1M tokenov).
`railway.json` zažene `uvicorn aurelia.app:app`; ločen cron ni več potreben (Deal Finder teče po urniku v portalu).
Domena: Railway → Settings → Networking → Custom domain `investments.aureliagroup.eu`, nato pri Neoservu CNAME na naslov, ki ga da Railway.

Lokalno: `PORTAL_PASSWORD=test PORTAL_HTTPS=0 uvicorn aurelia.app:app --reload`

---

# Dealfinder – iskalnik distressed nepremičninskih priložnosti

Vsak dan zajame sodne dražbe in oglase z Nepremicnine.net. Beleži zgodovino
(prvič/zadnjič opaženo, spremembe cene, umike, ponovne objave) in združi isti
objekt iz več oglasov. Vsakemu objektu izračuna **distress score** (0–100),
ob ponedeljkih pa pošlje digest z najboljšimi kandidati do `MAX_PRICE`.

## Viri

| Vir | Kako | Pokritost |
|---|---|---|
| **SodneDrazbe.si** | javni JSON API, ki ga uporablja stran (`api.sodnedrazbe.si/public/publication/list`) | vse objave nepremičnin (izvršbe + stečaji), ~600 objav |
| **eDražbe.si** | isti tip API-ja (`api.sys.edrazbe.si`) – javne dražbe države (MNZJU), občin, družb, upraviteljev | vse objave nepremičnin |
| **GoHome.si** | HTML seznam (`li.result`), združuje oglase ~34 agencij in portalov, vključno z zgodovino cene | kategorija »hiša«, do 80 strani |
| **FINA Očevidnik** (HR) | uradni CSV celotnega registra sodnih e-dražb (`ponip.fina.hr/ocevidnik-web/preuzmi/csv`) | vse nepremičnine z nadmetanjem, ki še ni končano (~530) |
| **PVP** (IT) | JSON API Portale delle Vendite Pubbliche; pot API-ja se poišče ob zagonu | prihajajoče prodaje v regijah `PVP_REGIONS` (privzeto FJK, Benečija, Toskana, Umbrija) do `MAX_PRICE` |
| **AI zajem** (`aisweep`) | Claude iz strani izlušči oglase; če portal strežnik zavrne, stran prebere Claude z `web_fetch`. Blokad ne obhajamo. | `AI_SWEEP_URLS` (privzeto Casa.it Umbrija, Toskana), `AI_SWEEP_MAX_PAGES` strani |
| **Nepremicnine.net** | HTML seznam kategorij (kartice `.property-box`), upošteva robots.txt, 4 s zamika | privzeto prvih 40 strani kategorije »hiša« (iz Railwaya trenutno 403) |

Iz Nepremicnine.net se hranijo le povezava in osnovna dejstva (cena, m², leto,
kraj, prodajalec, kratek povzetek). Ne hranijo se slike in celotni opisi.

## Distress score

| Signal | Točke |
|---|---|
| sodna dražba / stečajna prodaja | +30 |
| javna dražba (država, občina, družba) | +15 |
| 2. prodaja / 3. ali kasnejša | +10 / +20 |
| izklicna cena ≤70 % / ≤50 % ocenjene vrednosti | +15 / +25 |
| cena znižana ≥10 % / ≥20 % (od prvega opažanja, tudi čez ponovne objave) | +10 / +20 |
| ≥2 znižanji | +5 |
| opažen ≥90 / ≥180 dni (`LONG_DAYS`), ali datum objave na GoHome, če je starejši | +10 / +15 |
| ponovno objavljen pod novim ID-jem | +10 |
| na več portalih | +5 |
| distress ključne besede (SLO/IT/HR/FR) | +10 |
| fit ključne besede (grad, dvorec, posestvo, castello …) | +5 |
| €/m² pod 60 % / 75 % mediane kraja (≥5 primerjav) | +15 / +8 |
| **kazen:** le solastniški delež (npr. 1/8) | −25 |
| **kazen:** samo zemljišče brez objekta | −10 |
| **kazen:** objekt ni prost (stanovalci/stvari; HR in IT podatek) | −10 |

Uteži so v `dealfinder/scoring.py`, ključne besede v `dealfinder/config.py`.

## Razvojna zemljišča (land fit, `dealfinder/landfit.py`)

Zemljišča (posest, parcela, terreno … brez objekta nad 150 m²) dobijo strategijo `land` in land fit 0–100:
zemljišče +20, stavbno/zazidljivo +25 (kmetijsko, gozd −30), pripravljenost (OPPN, dovoljenje, komunala) do +15,
večja pozidava +5, velikost ≥5000 / ≥2500 / ≥`LAND_MIN_M2` m² +20 / +15 / +8 (manjše −20),
≤15 / ≤35 km od Ljubljane ali drugega središča +15 / +8, država izven `LAND_COUNTRIES` −25.
Skupna ocena = 60 % land fit + 40 % distress. Zemljišča se pri distress točkah ne kaznujejo več.

## Butični wellness hotel (privzeti način razvrščanja)

Vsak objekt dobi poleg distress točk še **hotel fit** (0–100, `dealfinder/hotelfit.py`):

| Signal | Točke |
|---|---|
| tip: hotel, penzion, gostišče, apartmaji, dvorec, grad, graščina, castello, dimora storica, casale, agriturismo … | +30 |
| tip: vila, kmetija, posestvo, domačija, rustico, samostojna hiša | +15 |
| objekt 250–1500 m² (≈ 6–33 sob) / manjši ali večji | +25 / +10 |
| zemljišče ≥600 / ≥1500 / ≥5000 m² | +4 / +10 / +15 |
| ≤15 km od turistične točke (Bled, Piran, Brda, Istra, Toskana, Umbrija …) / ≤35 km | +15 / +6 |
| termalno območje (Rogaška, Olimia, Čatež, Tuhelj, Saturnia, Bagno Vignoni …) | +10 |
| wellness potencial v opisu: bazen, savna, termalni vrelec, jezero, razgled, gozd, vinograd … | do +15 |
| **kazen:** stanovanje / del stavbe | −40 |
| **kazen:** industrija, skladišče, garaža, pisarna | −20 do −35 |
| **kazen:** objekt < 150 m² | −20 |

Skupna ocena = 60 % hotel fit + 40 % distress (`FIT_WEIGHT`). V digest gredo objekti s
hotel fit ≥ `FIT_MIN` (40). Za klasični način (samo distress) nastavi `RANK_BY=distress`.
Ciljno velikost spremeniš s `HOTEL_MIN_M2` / `HOTEL_MAX_M2`.

GoHome zdaj išče: hiša, hotel, penzion, kmetija, vila (`GOHOME_PATHS`).

## Lokalno

```bash
pip install -r requirements.txt
python -m dealfinder init
python -m dealfinder collect --source sodnedrazbe
python -m dealfinder collect --source nepremicnine
python -m dealfinder score
python -m dealfinder top --limit 20
python -m dealfinder digest --out digest.html     # --send za pošiljanje
python -m dealfinder export --out kandidati.csv   # za Excel / Sheets
python -m dealfinder deal add --property 12 --stage desk_check --note "preveri ZK in bremena"
python -m dealfinder deal list
python -m pytest -q
```

Brez `DATABASE_URL` se uporabi lokalna datoteka `dealfinder.db` (SQLite).

## Railway

1. Nov projekt → **Deploy from GitHub repo** (ali `railway up` iz te mape).
2. **+ New → Database → PostgreSQL**. V servisu dealfinder dodaj spremenljivko
   `DATABASE_URL = ${{Postgres.DATABASE_URL}}`.
3. Spremenljivke:
   - `DIGEST_TO` – tvoj e-mail (več naslovov ločiš z vejico)
   - `DIGEST_FROM` – preverjen pošiljatelj v Brevu
   - `BREVO_API_KEY` – ali namesto tega `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`
   - po želji `MAX_PRICE` (500000), `MIN_SCORE` (35), `LONG_DAYS` (90),
     `NEPREMICNINE_MAX_PAGES` (40), `NEPREMICNINE_CATEGORIES` (seznam URL-jev, ločenih z vejico),
     `GOHOME_PATHS` (`/nepremicnine/hisa`), `GOHOME_MAX_PAGES` (80),
     `PVP_REGIONS` (`Friuli-Venezia Giulia,Veneto,Toscana,Umbria`),
     `SOURCES` (`sodnedrazbe,edrazbe,gohome,nepremicnine,fina,pvp`)
4. `railway.json` nastavi cron `15 5 * * *` (UTC, približno 6:15 po našem času):
   vsak dan zajem in score, ob ponedeljkih še digest.

Ročni zagon na Railwayu: `railway run python -m dealfinder top`.

## Omejitve in naslednji koraki

- **Nepremicnine.net lahko blokira strežniške IP-je.** Zajem se ob 403/429
  ustavi in zabeleži napako v tabeli `runs`, umaknjeni oglasi se v tem primeru
  ne označijo. Če se blokade ponavljajo, preveri pogoje uporabe portala in
  zaprosi za dostop, ali uporabi e-poštna obvestila portala kot vir.
- SodneDrazbe.si nima neposredne povezave na posamezno objavo, zato digest
  izpiše **ID objave** in opravilno številko (npr. `St 875/2024`). Po njem
  iščeš na strani.
- Pri dražbah vedno preveri ZK, bremena, solastniški delež, varščino in rok prijave.
- Italijanske dražbe znižujejo izhodiščno ceno ob vsakem neuspelem poskusu
  (običajno −25 %); ker je `source_id` sodišče + postopek + lot, se to vidi kot znižanje cene.
- Naslednji viri: Immobiliare/Casa.it, Njuškalo (komercialni portali z zaščito pred boti). Vsak je nov razred v `dealfinder/collectors/`
  z metodo `collect()`, ki vrne `CollectResult`.
- Deduplikacija je namenoma konzervativna (kraj + površina ±3 % + zemljišče ±10 %
  ali koordinate <400 m). Podobnost slik je za 2. fazo.

## Struktura

```
dealfinder/
  collectors/   sodnedrazbe.py, nepremicnine.py, base.py
  pipeline.py   zapis, posnetki, dogodki, dedupe
  scoring.py    distress score + mediane €/m²
  digest.py     besedilo/HTML + pošiljanje (Brevo / SMTP)
  schema.sql    properties, listings, snapshots, events, runs, deals
  __main__.py   CLI
tests/          parserji na resničnih vzorcih + celoten tok
```

## Tedenski ročni pregled (ponedeljek 19:00)

Portali: Nepremicnine.net, Bolha, Njuškalo, Idealista, Immobiliare.it (le ročno – blokira avtomatski dostop), Casa.it, **Gate-away.com**, **astegiudiziarie.it** (+ astetelematiche.it).
Rezultat se shrani kot `data/manual/<datum>.json` (seznam Listing objektov) in se ob naslednjem zagonu na Railwayu uvozi enkrat.
`data/manual/2026-12-01-prijatelj.json` = prijateljeva IT tabela (120 objektov: obratujoči hoteli, casali, dražbe).
