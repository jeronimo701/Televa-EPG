# Televa-EPG

Current: disk-backed local pipeline; see section below. The first sections describe historical prototype design; later Disk-backed pipeline and Lite sections supersede old four-output / synthetic-only limitations. Earlier prototype retained for regression QA.

One canonical merged schedule, four XMLTV gzip exports:
- day-square.xml.gz / day-rect.xml.gz: calendar today in Europe/Moscow.
- week-square.xml.gz / week-rect.xml.gz: seven calendar days before today, today, seven after (15 dates / 14 days surrounding today). Programme intervals crossing a boundary are retained whole.
- aliases.json: namespaced source ID to stable canonical ID, and unambiguous raw ID shortcuts. Existing EPG.One IDs are canonical where the base was designated. Televa must read the sidecar or resolve aliases during playlist mapping; generic XMLTV players won't understand the sidecar.

Source order: EPG.One, EPGX/IPTVX/Loganet as one suspected family (verify by actual data hashes and coverage before production), Gabbarit Lite, AnZo. No fuzzy automatic identification: explicit vetted maps only. Different timezone/region/simulcast variants remain separate. Raw ID collisions are reported; use namespace to disambiguate. Candidate same-name pairs are reported for review. Fallback rows are inserted only if full timestamps do not intersect any accepted row, including base rows; no truncation, duplicate entries, or guessed stop timestamps. No assumption on HD/SD equivalence. Every accepted channel remains in each output even when no programmes cover a period.

The input manifest currently accepts synthetic files only. No network fetcher, data, logos, or downloaded code included. Use Python 3.10+:
```
python -m unittest -v
python merge.py local-config.json output/ --day 2026-12-25
```
The unit test exercises the actual CLI and builds temporary synthetic fixtures with no network. It validates raw ID collision, manual alias, shift retention, mirror family exclusivity, overlapping entry rejection and safe hole fill, archive/day split, SHA dedup of two local identical PNGs, failure cache and atomic generation pointer retention.

Prototype status: report.json stores actual successful output generation timestamp, source status and cache time, input channel and programme counts, timestamp range, bytes, conflicts, missing logos, and each output compressed/uncompressed size. current.json switches only after all four files succeed. A known cached source can be used on parse failure; missing required family stops output. Each source family should ultimately try fresh mirrors before accepting a stale snapshot; the prototype currently prioritizes last-good of the first available member. Production must set expiration and baseline coverage guards (including per-channel/day holes, unexpected drops), retain per-source successful snapshots/rolling archive, fingerprint mirrors (not filenames), and reject stale/partial refresh affecting required availability; use strict bounded streaming XML and SQLite interval indexes rather than full in-memory tree. Real source permission gate, HTTPS allowlist, ETag/If-Modified-Since, redirect and timeout bounds, DNS/SSRF controls, input compressed/uncompressed count/date limits, image decode/dimension checks and dedicated per-variant source mapping are required before production. Prototype PNG dedup verifies signature and bytes only; does not decode arbitrary images. Generate synthetic report during CI, never publish raw fixtures/cache/logos. Host a stable pointer or atomically promoted four public paths only when authorized; GC older generations conservatively. Preserve previous successful output if the hard cap is exceeded (64 MiB compressed / 512 MiB XML); warn at 50 MiB, never trim channels silently. Generic external clients may need separate aliases materialized; doing so increases programme size, so test full size before adding. No real-channel coverage/size benchmark yet.

## Sources and rights
- https://epg.one/ officially advertises separate square/rectangular icon variants; full weekly back/forward and separate time-shift schedules; simplified daily has titles only. Public download availability does not grant permission to redistribute programme compilations or icon assets. No explicit license established.
- https://epgx.club/ and https://iptvx.one/d/662 not accessible in current metadata search. Loganet is a potential mirror; establish identity and license from author-maintained docs, not forum claims. Do not use subscription feeds without permission.
- https://gabbarit.drm-play.com/ not accessible; community references lite XML, no explicit license established. AnZo mini-EPG likewise not verified from official author terms.
- EPG.PW is excluded from merged/published feeds owing to non-redistribution terms supplied in project context; direct personal client use is a separate option. Don't imply permission from silence.
- No publication of programme data or logo files before explicit rights are verified; source-only implementation can be published separately. No video or stream URLs are involved.

## Planned schedule
UTC 05:30 (08:30 Europe/Moscow): one cloud run daily. GitHub Actions schedule can be delayed. CI currently performs only local synthetic tests on code changes/manual trigger; real scheduler must be explicitly enabled after permission, output ownership and hosting reviewed. Output status should be derived from successful promoted manifest, not workflow start.

## Lite variants
For each standard export, a corresponding -lite.xml.gz is generated with the same channel entries and channel icon URLs, and identical programme channel/start/stop/title elements. Descriptions, programme artwork, categories and other supplemental metadata are omitted. All eight outputs are checked together before promotion, and each compressed/decoded size is reported. The synthetic test includes descriptions and programme artwork to verify removal. Its eight files are intentionally tiny and are not a real-volume forecast.

Private metadata-only live-source diagnostic scripts are deliberately excluded from this source package.

## Disk-backed pipeline (recommended local CLI)
```
python pipeline.py local-config.json private-output --day YYYY-MM-DD
python -m unittest -v
python bench_pipeline.py 4000
```
Input config follows the earlier prototype's required_families/sources/approved structure; each source has name, family, base boolean, path (local file) or exact URL, permission (synthetic for local synthetic inputs, authorized only with rights_note). Remote fetch requires exact URL in authorized_urls, HTTPS, no redirects, no credentials in URL, bounded elapsed time and input byte count. A source's legal permission is a human decision, not established by config. Example config intentionally includes synthetic placeholders only. EPG.PW explicitly blocked.

Streaming Expat processes 64 KiB chunks; conventional external xmltv.dtd declaration permitted but external resolution and internal subsets/entities disabled. Each record capped at 2 Mi characters, SQLite page cache 16 MiB, file-backed temp store. SQLite stores source rows and maintains non-overlapping intervals by indexed canonical channel/start. Input files buffered privately on disk with SHA-256; a fresh mirror is preferred over last-good, cache is revalidated and expires by default after 48 hours. Missing a required or formerly contributing family, >20% channel unanticipated loss, output hard cap, parse/corruption failure without fallback prevent promotion. Roll past only: prior generation's completely past rows fill safe holes for still-recognized channels inside the rolling window. No false claim of complete coverage if upstream lacks it. XMLTV timestamps emitted with Moscow offset (equivalent absolute time); programme metadata copied except outer attributes are rebuilt from channel/start/stop. Lite preserves title(s), times and channel ID plus channel logos. Output JSON lists all eight hashes, decoded and gzip bytes, counts and threshold warnings. STATUS.md generated from successful manifest; no run-time claims for a failed attempt. Atomic pointer only promotes completed new generation; adjacent cache and SQLite are PRIVATE, never include in release.

Optional local_logos deduplicates local explicitly approved PNG bytes by SHA256; logo_links uses approved HTTPS channel logo links and per-variant mapping. Missing mappings leave channel without icon, not an invented one. SVG/bitmap transformation and logo decoding are out of scope. Keep local generation directories (including private SQLite) until explicitly pruned; operational deployment requires bounded retention and disk monitoring, authenticated private hosting for private data, stale-lock monitoring, explicit verified permissions and license/attribution mapping for every public asset, and source-specific threshold tuning. For deployment, serve only the eight authorized XMLTV files, alias JSON, status and properly licensed logos; never serve the entire generation directory or its private cache/SQLite. Daily workflow template is disabled (even renaming it does not enable the job). No live source fetch or publication occurs in CI.

### Synthetic scale result
4000 invented channels, 480000 invented events: 70.99 s pipeline run, peak RSS 56,648 KiB (~55.3 MiB). Full synthetic input 30,365,238 B gzip. Both square/rect output sizes match in this synthetic setup; actual logos/description and source data will alter compression.

| Scope | Full gzip | Lite gzip | Full XML | Lite XML |
|---|---:|---:|---:|---:|
| Day | 1,962,711 | 351,230 | 16,491,835 | 5,172,003 |
| Week (15 dates) | 30,425,808 | 5,101,624 | 240,742,792 | 70,903,726 |

All eight within the 64/512 MiB limits. This benchmark was performed before the final local exclusive lock and 50k channel cap were added; final code regression tests passed afterward. Actual source-volume results remain unverified. Run-time limits are explicit; no silent truncation. Cache and old output generations are private and need a deployment-specific retention policy.
