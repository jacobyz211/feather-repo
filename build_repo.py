#!/usr/bin/env python3
"""Build a merged Feather/AltStore repo from fastsign.dev and Moe's App Hub.

Sources:
  * https://fastsign.dev/repo.json   (full AltStore-format JSON, ~16k apps)
  * https://moe.mohkg1017.pro/api/apps (JSON catalog used by Moe's own site;
    falls back to scraping the catalog pages if the API is unavailable)

Feather has to download, decode and import every app in this file, so the output is
written in a deliberately small shape: only fields Feather reads, one version per
app (upstream has exactly one anyway), duplicate icon/bundle/date keys dropped, long
descriptions clipped, and the whole file minified.

Run:  python build_repo.py
Out:  repo.json
"""

import html
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

FASTSIGN = "https://fastsign.dev/repo.json"
MOE = "https://moe.mohkg1017.pro"
MOE_API = f"{MOE}/api/apps"
OUT = "repo.json"
MAX_DESC = 500

REPO_NAME = "Moe x FastSign"
REPO_IDENTIFIER = "pro.moe.fastsign"
REPO_SUBTITLE = "Moe's App Hub + Alan's Gigantic Repo, combined"
REPO_ICON = f"{MOE}/static/icons/icon-180x180.png"
# Public URL where repo.json is hosted. Used for the AltStore/Feather sourceURL.
SOURCE_URL = os.environ.get("REPO_URL", "https://jacobyz211.github.io/feather-repo/repo.json")

UA = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
    ),
    "Accept": "*/*",
}


def fetch(url: str, attempts: int = 3) -> bytes:
    last = None
    for n in range(attempts):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=90) as r:
                return r.read()
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last = e
            if n + 1 < attempts:
                time.sleep(2 * (n + 1))
    raise RuntimeError(f"failed to fetch {url}: {last}")


def _unescape_all(s: str) -> str:
    """Moe's DB has some double/triple HTML-escaped ampersands (&amp;amp;)."""
    for _ in range(5):
        nxt = html.unescape(s)
        if nxt == s:
            break
        s = nxt
    return s


def google_drive_direct(url: str) -> str:
    """Turn every Google Drive share link into a link that returns the file bytes.

    The old `drive.google.com/uc?...&confirm=t` form is useless: Google 303-redirects
    it to `drive.usercontent.google.com/download?id=...&export=download` and *drops*
    `confirm=t`, so large files land on the "Virus scan warning" HTML page whose blue
    "Download anyway" button a signer like Feather cannot click. Using the
    usercontent endpoint directly with `confirm=t` returns the IPA/zip bytes straight
    away (works for small and large files, no cookies needed).
    """
    url = _unescape_all((url or "").strip())
    if not url:
        return url
    if "drive.google.com" not in url and "drive.usercontent.google.com" not in url:
        return url
    patterns = (
        r"/file/d/([\w-]{10,})",
        r"/d/([\w-]{10,})",
        r"[?&]id=([\w-]{10,})",
    )
    for pat in patterns:
        m = re.search(pat, url)
        if m:
            return (
                "https://drive.usercontent.google.com/download"
                f"?id={m.group(1)}&export=download&confirm=t"
            )
    return url


def parse_size(text) -> int | None:
    """Parse '339.9 MB', '12MB', '500 KB', '1.2GB', etc. (case-insensitive)."""
    if text is None:
        return None
    m = re.match(r"\s*([\d.]+)\s*(KB|MB|GB)\s*$", str(text), re.I)
    if not m:
        return None
    mult = {"KB": 1024, "MB": 1024 ** 2, "GB": 1024 ** 3}[m.group(2).upper()]
    try:
        return int(float(m.group(1)) * mult)
    except ValueError:
        return None


def iso_date(value, fallback_ts=None) -> str:
    """Return a YYYY-MM-DD string, falling back to a unix timestamp if needed."""
    s = str(value or "").strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}", s):
        return s[:10]
    if fallback_ts not in (None, ""):
        try:
            return datetime.fromtimestamp(int(float(fallback_ts)), tz=timezone.utc).strftime("%Y-%m-%d")
        except (ValueError, OverflowError, OSError, TypeError):
            pass
    return ""


def iso_from_ts(ts) -> str:
    """Unix timestamp (seconds) -> 2026-12-22T20:16:28Z."""
    if ts in (None, ""):
        return ""
    try:
        return datetime.fromtimestamp(int(float(ts)), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (ValueError, OverflowError, OSError, TypeError):
        return ""


def to_iso_timestamp(value, fallback_ts=None) -> str:
    """Normalise any upstream date to ISO 8601 UTC with a time component.

    Feather parses a bare "YYYY-MM-DD" as UTC midnight and renders it in the
    device's local timezone, so in US timezones the date shows one day early
    (e.g. 2026-11-19 -> "November 18"). A full timestamp with an explicit time
    (like the working TwitchUnblock repo uses) fixes that. When upstream only
    gives a date we anchor it at 12:00 UTC so it stays on the same calendar day
    across US/European timezones.
    """
    s = str(value or "").strip()
    if not s:
        return iso_from_ts(fallback_ts)
    if re.match(r"^\d{4}-\d{2}-\d{2}$", s):
        return s + "T12:00:00Z"
    if re.match(r"^\d{4}-\d{2}-\d{2}[T ]", s):
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            pass
    if re.match(r"^\d{9,}(\.\d+)?$", s):
        return iso_from_ts(s)
    return iso_from_ts(fallback_ts)


def moe_timestamp(last_updated, last_modified=None) -> str:
    """Exact release/update timestamp for a Moe app.

    Moe's site shows `last_updated` as the release date. When the unix
    `last_modified` timestamp falls on that same calendar day (UTC), use its
    exact time so Feather renders the same date as the website. A handful of
    old migrated rows have a `last_modified` on a different day; for those keep
    the website's `last_updated` date and anchor at midday UTC.
    """
    d = iso_date(last_updated)
    ts = iso_from_ts(last_modified)
    if ts and (not d or ts[:10] == d):
        return ts
    if d:
        return d + "T12:00:00Z"
    return ts


def abs_moe_url(url: str) -> str:
    url = _unescape_all((url or "").strip())
    if not url:
        return ""
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("/"):
        return MOE + url
    return url


# ---------------------------------------------------------------------------
# Moe's App Hub
# ---------------------------------------------------------------------------

def card_from_api(app: dict) -> dict:
    """Normalise one /api/apps record into the card shape used below."""
    icon = abs_moe_url(app.get("real_icon_url") or app.get("icon") or "")
    if not icon or not re.search(r"\.(png|jpe?g|webp|gif|svg)(\?|$)", icon, re.I):
        icon = abs_moe_url(app.get("icon") or "") if str(app.get("icon") or "").startswith("/") else ""
    desc = (
        app.get("description")
        or app.get("mod_description")
        or app.get("about")
        or app.get("changelog")
        or ""
    )
    dl = app.get("download_url") or app.get("download_url_2") or ""
    return {
        "id": app.get("id") or "",
        "name": (app.get("name") or "").strip(),
        "version": str(app.get("version") or "").strip(),
        "downloadURL": google_drive_direct(dl),
        "bundleIdentifier": (app.get("bundle_id") or "").strip(),
        "iconURL": icon,
        "description": str(desc).strip(),
        "size": parse_size(app.get("file_size")),
        "date": moe_timestamp(app.get("last_updated"), app.get("last_modified")),
    }


def fetch_moe_api():
    data = json.loads(fetch(MOE_API).decode("utf-8"))
    apps = data.get("apps") if isinstance(data, dict) else data
    out = []
    for app in apps or []:
        if not isinstance(app, dict) or app.get("enabled") is False:
            continue
        card = card_from_api(app)
        if card["id"] and card["name"] and card["downloadURL"]:
            out.append(card)
    return out


def parse_moe_cards(page: str):
    """Parse catalog cards from Moe's HTML (fallback; markup changes occasionally)."""
    cards = []
    for art in page.split('<article class="app-card"')[1:]:
        art = art.split("</article>")[0]

        def attr(key):
            m = re.search(r'(?<![\w-])' + re.escape(key) + r'="([^"]*)"', art)
            return _unescape_all(m.group(1)) if m else ""

        app_id = attr("data-app-id")
        if not app_id:
            continue

        desc_m = re.search(r'<p class="app-description[^"]*">(.*?)</p>', art, re.S)
        desc = _unescape_all(re.sub(r"<[^>]+>", "", desc_m.group(1))).strip() if desc_m else ""

        name = attr("data-name") or attr("data-app-name")
        version = attr("data-version")
        if not version:
            meta_m = re.search(r'<div class="app-meta-row">\s*<span>([^<]+)</span>', art)
            version = meta_m.group(1).strip() if meta_m else ""

        size_m = re.search(r"<span>\s*([\d.]+)\s*(KB|MB|GB)\s*</span>", art, re.I)
        dl = attr("data-download-url")
        if not dl:
            dl_m = re.search(r'<a[^>]*href="([^"]+)"[^>]*class="[^"]*download-link', art)
            dl = _unescape_all(dl_m.group(1)) if dl_m else ""

        icon = attr("data-icon-url")
        if not icon:
            icon_m = re.search(r'<img[^>]*src="([^"]+)"', art)
            icon = icon_m.group(1) if icon_m else ""

        cards.append({
            "id": app_id,
            "name": name,
            "version": version,
            "downloadURL": google_drive_direct(dl),
            "bundleIdentifier": attr("data-bundle-id"),
            "iconURL": icon,
            "description": desc,
            "size": parse_size(" ".join(size_m.groups())) if size_m else None,
            "date": moe_timestamp(attr("data-updated"), attr("data-modified")),
        })
    return cards


def scrape_moe_html():
    apps = {}
    total = None
    stale = 0
    for page_no in range(1, 31):
        page = fetch(f"{MOE}/?page={page_no}").decode("utf-8", "replace")
        if total is None:
            m = re.search(r"of\s+(\d+)\s+apps", page)
            if m:
                total = int(m.group(1))
        before = len(apps)
        for card in parse_moe_cards(page):
            apps.setdefault(card["id"], card)
        if len(apps) == before:
            stale += 1
        else:
            stale = 0
        if total and len(apps) >= total:
            break
        # Pages overlap heavily; three pages with no new apps means we're done.
        if stale >= 3:
            break
    if total and len(apps) < total:
        print(f"warning: found {len(apps)} of {total} Moe apps via HTML", file=sys.stderr)
    return list(apps.values())


def fetch_moe():
    try:
        cards = fetch_moe_api()
        if cards:
            print(f"  Moe API returned {len(cards)} apps")
            return cards
        print("warning: Moe API returned no apps; falling back to HTML", file=sys.stderr)
    except Exception as e:
        print(f"warning: Moe API failed ({e}); falling back to HTML", file=sys.stderr)
    cards = scrape_moe_html()
    print(f"  Moe HTML returned {len(cards)} apps")
    return cards


def moe_to_app(card, default_date=""):
    icon = card["iconURL"] or REPO_ICON
    name = card["name"].strip() or "Untitled"
    version = card["version"].strip() or "1.0"
    bundle = card["bundleIdentifier"].strip()
    if not bundle:
        # A handful of Moe entries don't declare a bundle ID. Fabricate a stable
        # reverse-DNS one so Feather keeps them distinct instead of grouping them.
        slug = re.sub(r"[^a-z0-9]+", ".", name.lower()).strip(".")[:40].strip(".")
        slug = re.sub(r"\.+", ".", slug)
        bundle = f"pro.moe.{slug}.{card['id'].rsplit('_', 1)[-1]}"

    desc = card["description"] or f"{name} for iOS (version {version}). Source: Moe's App Hub."
    entry = {
        "name": name,
        "bundleIdentifier": bundle,
        "developerName": "Moe",
        "version": version,
        "versionDate": card["date"] or default_date,
        "downloadURL": card["downloadURL"],
        "iconURL": icon,
        "localizedDescription": desc[:MAX_DESC],
        "type": 1,
    }
    if card["size"]:
        entry["size"] = card["size"]
    return entry


def slim_fastsign(app):
    """Reduce a fastsign entry to the fields Feather reads.

    The upstream entry repeats itself: `icon` == `iconURL`, `bundleID` ==
    `bundleIdentifier`, `fullDate` duplicates `versionDate`, and `versions` always
    holds exactly one copy of the same version. Dropping those cuts the file roughly
    in half without losing anything Feather displays.
    """
    versions = app.get("versions") or []
    first = versions[0] if versions and isinstance(versions[0], dict) else {}
    dl = app.get("downloadURL") or first.get("downloadURL")
    icon = app.get("iconURL")
    bundle = app.get("bundleIdentifier") or app.get("bundleID")
    if not dl or not icon or not bundle:
        return None

    version = app.get("version") or first.get("version") or "1.0"
    date = (
        to_iso_timestamp(app.get("versionDate") or app.get("date"), app.get("fullDate"))
        or to_iso_timestamp(first.get("date"))
        or "1970-01-01T12:00:00Z"
    )

    entry = {
        "name": app.get("name") or "Untitled",
        "bundleIdentifier": bundle,
        "developerName": app.get("developerName") or "Unknown",
        "version": str(version),
        "versionDate": date,
        "downloadURL": google_drive_direct(dl),
        "iconURL": icon,
        "localizedDescription": (app.get("localizedDescription") or "")[:MAX_DESC],
        "type": 1,
    }
    if app.get("subtitle"):
        entry["subtitle"] = app["subtitle"]
    size = app.get("size")
    if size in (None, "") and first.get("size") not in (None, ""):
        size = first.get("size")
    if size not in (None, ""):
        try:
            entry["size"] = int(size)
        except (TypeError, ValueError):
            parsed = parse_size(size)
            if parsed:
                entry["size"] = parsed
    if app.get("minOSVersion"):
        entry["minOSVersion"] = str(app["minOSVersion"])
    elif first.get("minOSVersion"):
        entry["minOSVersion"] = str(first["minOSVersion"])
    if app.get("tintColor"):
        entry["tintColor"] = app["tintColor"]
    return entry


def main():
    print("fetching fastsign...")
    fs = json.loads(fetch(FASTSIGN).decode("utf-8"))
    fs_apps = [a for a in (slim_fastsign(a) for a in fs["apps"]) if a]
    print(f"  {len(fs_apps)} apps")

    print("fetching moe...")
    moe_cards = fetch_moe()
    today = datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT12:00:00Z")
    # If an entry has no usable date, use the newest Moe date as a sane fallback
    # rather than a hardcoded date that would look wrong in Feather.
    newest_moe = max((c["date"] for c in moe_cards if c["date"]), default=today)
    moe_apps = [moe_to_app(c, newest_moe) for c in moe_cards]
    print(f"  {len(moe_apps)} apps")

    # Moe names collide with a few fastsign names; tag those so both are findable.
    taken = {a["name"].strip().lower() for a in fs_apps}
    for app in moe_apps:
        base = app["name"]
        name = base
        n = 2
        while name.strip().lower() in taken:
            name = f"{base} (Moe{'' if n == 2 else ' ' + str(n)})"
            n += 1
        app["name"] = name
        taken.add(name.strip().lower())

    seen = set()
    apps = []
    for app in fs_apps + moe_apps:
        key = (app["bundleIdentifier"].lower(), app.get("downloadURL", ""))
        if key in seen:
            continue
        seen.add(key)
        apps.append(app)

    apps.sort(key=lambda a: (a["name"].lower(), a["bundleIdentifier"].lower()))

    repo = {
        "name": REPO_NAME,
        "identifier": REPO_IDENTIFIER,
        "subtitle": REPO_SUBTITLE,
        "description": "Every app from fastsign.dev's repo plus Moe's App Hub in one Feather source.",
        "website": MOE,
        "iconURL": REPO_ICON,
        "META": {"repoName": REPO_NAME, "repoIcon": REPO_ICON},
        "userInfo": {},
        "apps": apps,
    }
    if SOURCE_URL:
        repo["sourceURL"] = SOURCE_URL

    # Minified + explicit newline="" so the file stays LF-only and as small as
    # possible; GitHub Pages gzips it further in transit.
    with io.open(OUT, "w", encoding="utf-8", newline="") as f:
        json.dump(repo, f, ensure_ascii=False, separators=(",", ":"))

    newest = max((a["versionDate"] for a in apps), default="")
    print(f"wrote {OUT}: {len(apps)} apps total (newest versionDate {newest})")
    print(f"  fastsign: {len(fs_apps)}  moe: {len(moe_apps)}")


if __name__ == "__main__":
    main()
