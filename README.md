# Nekath Workstation (localhost)

A single-user desktop tool. You enter a birth date, time and place, and it produces an A4 PDF:

1. **Cover**: your own picture if you add one, otherwise a plain typographic cover.
2. **Chart sheet** in the same layout as your sample, followed by a **Vimshottari appendix** (birth to age 80, Maha → antar → pratyantar dasha, no gaps, current period highlighted):
   - Rashi, Navamsa, Bhava, Dreshkana, Chandra and Gochara charts, plus a circular rashi chart;
   - the planet table: degree, R/C, rashi, nakshatra, pada, star/sub lord, dignity, avastha;
   - house lordships;
   - Vimshottari antardashas from the report date, and the 120-year maha dashas;
   - Ashtakavarga (all 8 rows, the 337 total, and a totals chart).

Everything is calculated by Swiss Ephemeris. No AI is used anywhere.

## Start it (Windows)

1. Install **Python 3.11 (64-bit)** from python.org. It must be 3.11: Swiss Ephemeris has no ready-made Windows package for 3.12 or newer, and installing it for those versions needs Microsoft C++ Build Tools. Other Python versions can stay installed alongside it.
2. Double-click **`START-NEKATH.bat`**. The first run installs the packages, which takes a few minutes. Your browser then opens at http://127.0.0.1:8765/.
3. Close the black window to stop it.

The server only listens on 127.0.0.1, so no other computer can reach it.

PDFs are rendered with **Microsoft Edge**, which is already on Windows. If Edge is missing, Chrome is used instead. If neither works, run `.venv\Scripts\python -m playwright install chromium` once.

## Using it

1. Click **New client** and enter the name, date and time.
2. Type the birth place and pick it from the list. Always check the latitude and longitude. For example, GeoNames puts Galle at 6.0461 N, while a printed horoscope may use 5°58′ N. That difference moves the Lagna by about 2′.
3. To keep your own coordinates for a place, enter them and press **Save place**. Saved places appear first in future searches.
4. Press **Check chart** to compare the positions with your own working.
5. Press **Generate PDF**. The preflight list must be all ✓ before **Download** is enabled.
6. Use **Settings** to set the name, credentials and contact details printed on the cover and footer.
7. For your own cover picture, put `cover.jpg` (A4 portrait shape) in `app\assets\`.
8. For your full place list, copy the Antigravity `sri_lanka_locations.json` into `app\data\`. It is picked up automatically.

## Full client book: five chapters for any client (Gemini API)

The dashboard writes the same five-chapter book as Kavinda Wimarshana's for any client:

1. පෞරුෂය, ජීවන පදනම සහ ග්‍රහ බල තුලනය
2. අතීත ජීවන ගමන්මග සමාලෝචනය (birth year – start of the current maha dasha)
3. වර්තමාන කාලසීමාව – the current maha dasha and antar dasha, with their dates
4. අනාගත දැක්ම සහ දශා විග්‍රහය (to age 80)
5. වර්තමාන කාලයට ගැළපෙන ශාන්තිකර්ම සහ ජීවන පිළිවෙත්

The titles are worked out from each client's own dashas.

How to use it:
1. Enter the client and press **Check chart**. Five cards appear, each with the client's own chapter title.
2. Press **Write** on a card, or **Write all remaining** to write every unwritten chapter one by one (15 seconds apart).
3. Read each chapter, edit it if needed (lines starting with `###` are subheadings), and press **Approve**. **Retry** on a card rewrites only that chapter.
4. When all five chapters are approved, press **Merge All Chapters & Generate PDF**. The book prints the data pages, then chapters 1–5 in order.

**Quota (free tier: 20 requests a day).** One press uses one request. A draft that fails the fact checks is retried at most twice. A quota or rate-limit error (429) is never retried: the card shows which quota was used up and how long to wait. If you have a second key, paste it under **Settings → Backup Gemini API key**. It is used from the next chapter on, with no restart.

**What keeps the chapters accurate.** Every planet, sign, nakshatra, house, date and number in a draft must come from this chart's facts; the service has to write them as tags, which the app fills in. A draft is rejected and rewritten (up to 3 tries) if it does any of the following:
- uses a fact the chart doesn't have;
- writes an untagged number or planet name;
- puts a planet with a sign or house it doesn't occupy, rule, aspect or transit;
- states the future as certain;
- mentions AI or a company;
- is too short.

**Privacy.** The client's name, birth date, birth time and birthplace are never sent. The first dasha starts at "birth", and age 80 is sent as "age 80".

### Setting up the writing service

1. **Set the API key.** Either:
   - in the dashboard, **Settings** → paste your Gemini API key (from Google AI Studio) and, if you want, a model name; this writes them to the `.env` file in the Nekath folder; or
   - copy `.env.example` to `.env` and fill in `GEMINI_API_KEY`; or
   - set `GEMINI_API_KEY` (and optionally `GEMINI_MODEL`) as Windows environment variables. These take priority over `.env`.

   | Variable | Meaning | Default |
   | --- | --- | --- |
   | `GEMINI_API_KEY` | API key, required | none |
   | `GEMINI_MODEL` | Model name | `gemini-3.8-flash` |
   | `GEMINI_MAX_OUTPUT_TOKENS` | Output budget per draft, including the model's thinking | `8192` |

   The key is never shown again in the dashboard, is sent only to `generativelanguage.googleapis.com`, and is never written to the logs. Keep `.env` private; it is not part of any package.
2. **Rule meanings** → read and tick each meaning you agree with. Only approved meanings are sent. If a meaning's wording changes, it must be approved again.
3. In **Report sections**, press **Write draft**. The draft is checked automatically:
   - every planet, sign, house and date must come from the engine's facts;
   - no untagged numbers;
   - no wording that states the future as certain;
   - no mention of AI, a model or a company.

   A failed draft is rewritten up to two more times. After that, you write or edit the section yourself. If the service declines to write a section (a safety block), the section is marked for you to write by hand.
4. Edit the text if needed and press **Approve**. Only approved sections are printed.

**Errors.** Rate limits (429) and temporary server errors (5xx) are retried automatically with increasing waits (up to 4 retries, at most 20 seconds each). A wrong key, a missing permission or an invalid model name is reported at once. Details go to `logs\nekath.log`.

**Privacy.** The service receives only the section's facts (signs, houses, planets, dignities, the approved meanings and an age band). It never receives the client's name, birth date, birth time, birthplace or coordinates. A guard in the code blocks the request if any of these would be sent. Click "Facts sent to the writing service" under a section to see exactly what was sent.

**White-label PDFs.** After rendering, the PDF's metadata is rewritten: Creator and Producer show the astrologer name from Settings (or are left empty), and the browser's own stamps are removed. Preflight fails, and the download is held back, if the text or metadata contains a provider name (Gemini, Google, Claude, AI and similar) or the browser stamp.

## Client book (data pages + chapters) in one step

A client book is a JSON file in `clients\` that holds the birth details, the report date, the chapters and a list of every chart fact the chapters rely on. Build it with:

```
MAKE-BOOK.bat clients\1981-11-05_kavinda.json
```

(or `python -m app.book clients\1981-11-05_kavinda.json --out D:\Books\name.pdf`). The PDF goes to `app\data\reports\` unless you give `--out`.

Before anything is rendered, the builder:
- re-checks every fact in `facts_cited` (signs, houses, nakshatras, dignities, lordships, D-9 signs, vargottama planets, Ashtakavarga points, transits, dasha dates) against the engine;
- rejects any date or year in the text that is not one of those checked dates;
- rejects provider names (Gemini, Google, Claude, AI and similar) and certainty wording;
- requires the five chapter titles in their fixed order;
- confirms every character is in the embedded Noto fonts.

After rendering, the usual preflight runs, plus: no overlapping or cut-off text on any page, chapters in order after the six data pages, the book title in the PDF metadata, and clean bookmarks (data pages, then one per chapter).

## Calculation conventions

These were checked against the reference chart sheet (Kavinda Wimarshana) in `tests/test_sample.py`.

| Item | Convention |
| --- | --- |
| Zodiac | Sidereal, Lahiri ayanamsa |
| Rahu/Ketu | True node. The sample uses true node; mean node differs by about 45′ for this chart. |
| Houses / lordship | Whole sign from the Lagna. The Bhava chart uses Sripati. |
| Dignity | Exaltation/debilitation, Moolatrikona by degree (BPHS), own sign, then the compound (natural + temporal) relationship with the sign lord |
| Avastha | Baladi: Inf / Yth / Ado / Old / Dd, reversed in even signs |
| Star/Sub lord | KP sub-lord division of each nakshatra |
| Vimshottari | Dasha year = 365.2425 days; dates in the birth time zone |
| Combustion (C) | Moon 12°, Mars 17°, Mercury 14° (12° if retrograde), Jupiter 11°, Venus 10° (8° if retrograde), Saturn 15° |
| Ephemeris | Built-in Moshier mode of Swiss Ephemeris. Results agree with the sample to within 2″; the Moon can differ by a few arc-seconds. |

Dasha boundaries that fall within 3 hours of midnight are marked **±1** in the PDF. Another program may show the neighbouring date for these boundaries.

## Tests

Double-click **`run-tests.bat`**. Every value on the sample's chart sheet is checked:

- all 10 positions (within 15″);
- nakshatras, padas, star/sub lords, dignities and avasthas;
- lordships;
- all 8 Ashtakavarga rows and the 337 total;
- 11 maha and 12 antar dasha dates;
- the varga-lagna time windows, the Bhava chart and the Navamsa lagna;
- the same calculation on a web-server thread, and the API's date and daylight-saving validation.

## Not included yet

- **Shadbala (SB column):** not shown until it can be verified against a reference.
- **Written Sinhala reading** (sample pages 3–41): needs your paragraph library. See the handover notes.

Logs go to `logs\nekath.log`. Clients and PDFs are stored in `app\data\`.
