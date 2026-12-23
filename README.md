# Moe x FastSign — Feather repo

**Live source URL:** `https://jacobyz211.github.io/feather-repo/repo.json`

Add that URL in Feather → Sources → Add Source. Served by GitHub Pages as
`application/json` and gzipped in transit.

A single Feather/AltStore-format source that combines:

- The full [fastsign.dev/repo.json](https://fastsign.dev/repo.json) catalog (the full
  repo, not the 997-app lite one)
- All apps from [moe.mohkg1017.pro](https://moe.mohkg1017.pro) (Moe's App Hub)

Entries are deduplicated on bundle ID + download URL and sorted by name.
Moe entries show `Moe` as the developer; duplicates of fastsign names get a `(Moe)` suffix.

## Auto-updates

`repo.json` is rebuilt automatically by GitHub Actions
(`.github/workflows/refresh.yml`) **every hour**, and on demand via
**Actions → Refresh repo.json → Run workflow** or any push that touches
`build_repo.py`. If the data changed, the workflow commits the new `repo.json`
to `main` and GitHub Pages redeploys it within a few minutes.

Feather caches imported sources locally (and GitHub Pages allows a 10-minute HTTP
cache), so after an upstream refresh, pull-to-refresh on Feather's Sources screen
(or force-quit and reopen Feather) to see newly added apps.

## Dates

- Dates are written as full ISO 8601 UTC timestamps, e.g. `2026-12-22T20:16:28Z`,
  matching the format used by working Feather repos. This matters because Feather
  parses a bare `YYYY-MM-DD` as UTC midnight and renders it in local time, which
  makes the date appear one day early in US timezones.
- **Moe apps** use Moe's exact `last_modified` release timestamp whenever it falls on
  the same day as the `last_updated` date shown on Moe's website (232 of 242 apps).
  The remaining old migrated rows keep the website's `last_updated` date anchored at
  `12:00:00Z`.
- **fastsign apps** only publish a calendar date upstream, so they are anchored at
  `12:00:00Z` to keep the same calendar day in US/European timezones.

## Why it still loads fast

The upstream fastsign repo is ~25 MB. Feather downloads, decodes, and imports every
app, so the build rewrites each entry into the smallest shape Feather actually reads:

| Change | Effect |
| --- | --- |
| Drop the `versions` array | every upstream app has exactly one version, and it duplicates the top-level fields |
| Drop `icon`, `bundleID`, `fullDate` | exact duplicates of `iconURL`, `bundleIdentifier`, `versionDate` |
| Clip descriptions to 500 chars | median is short, so only long outliers lose text |
| Minify JSON, LF-only | removes formatting whitespace |

Feather still shows name, developer, icon, version, date, size, minimum iOS, subtitle,
tint color, and description for every app. Feather resolves downloads from the
top-level `downloadURL`, and falls back to the top-level `version` / `versionDate`
when `versions` is absent.

## Files

| File | Purpose |
| --- | --- |
| `repo.json` | The source itself — this is the file you host. |
| `build_repo.py` | Rebuilds `repo.json` from both upstreams (Python standard library only). |
| `.github/workflows/refresh.yml` | Scheduled rebuild + commit + Pages redeploy. |

## Using it in Feather

1. Open Feather → **Sources** (or Settings → Sources) → **Add Source**.
2. Paste `https://jacobyz211.github.io/feather-repo/repo.json`.

First import of ~16k apps will take a while — that's Feather inserting rows, not the
download. Once cached, the source list is instant.

## Refreshing manually

```bash
REPO_URL=https://jacobyz211.github.io/feather-repo/repo.json python build_repo.py
git commit -am "Refresh apps" && git push
```

## Notes on the data

- **Moe's catalog** is read from the JSON endpoint Moe's own site uses
  (`/api/apps`), which includes every enabled app, version, bundle ID, icon,
  description, size, and exact `last_modified` / `last_updated` release dates. If
  the API is unavailable the script falls back to scraping the catalog pages
  (including the newer card markup).
- **Google Drive links** from Moe are rewritten to
  `https://drive.usercontent.google.com/download?id=…&export=download&confirm=t`.
  The old `drive.google.com/uc` links redirect to `usercontent` *without* `confirm=t`,
  which for large files returns Google's "Virus scan warning" HTML page (the blue
  "Download anyway" button). The direct `usercontent` URL returns the IPA bytes with
  no extra click. Moe links that use `open?id=`, `file/d/…/view`, `uc?export=download`
  and HTML-escaped `&amp;` variants are all normalised to this form.
- A few Moe links point to Proton Drive; these are left untouched.
- Moe entries without a bundle ID get a stable generated one
  (`pro.moe.<app-slug>.<id>`) so they stay visible and distinct in Feather.
- Many apps share a bundle ID (the full fastsign repo has thousands of variants).
  Feather keys entries on bundle ID + download URL, so all variants remain listed.
- Availability of the underlying downloads is still controlled by the upstream
  hosts (Moe, Google Drive, GitHub, etc.).
