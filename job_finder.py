#!/usr/bin/env python3
"""
job_finder.py — Finds early-educator jobs that offer sponsorship within a
driving radius of your home, dedupes against previous runs, writes an HTML
digest + CSV, and (optionally) emails it to you.

Run once:        python job_finder.py
First-run reset:  python job_finder.py --reset-seen
Include unknowns: python job_finder.py --include-unknown
Skip email:       python job_finder.py --no-email

Schedule it daily with cron / Task Scheduler / GitHub Actions (see README).
"""
from __future__ import annotations  # lets `float | None` hints work on Python 3.9

import argparse
import csv
import datetime as dt
import html
import json
import math
import os
import re
import smtplib
import ssl
import sys
import time
from dataclasses import dataclass, field, asdict
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import requests

import config as cfg

SEEN_FILE = os.path.join(cfg.OUTPUT_DIR, "seen_jobs.json")
GEOCACHE_FILE = os.path.join(cfg.OUTPUT_DIR, "geocode_cache.json")
HTML_FILE = os.path.join(cfg.OUTPUT_DIR, "digest.html")
CSV_FILE = os.path.join(cfg.OUTPUT_DIR, "jobs.csv")
JOBS_DB = os.path.join(cfg.OUTPUT_DIR, "jobs_db.json")
SITE_DIR = getattr(cfg, "SITE_DIR", "docs")
BOARD_INDEX = os.path.join(SITE_DIR, "board.html")   # the job board (loads in a window)
SHELL_INDEX = os.path.join(SITE_DIR, "index.html")   # the XP login + desktop shell


def _fnv1a(s: str) -> str:
    """Tiny deterministic hash (matches the JS in the shell) so the login
    password isn't stored in plaintext in the page. Obfuscation, not security."""
    h = 0x811c9dc5
    for ch in s.encode("utf-8"):
        h = ((h ^ ch) * 0x01000193) % 2**32
    return format(h, "08x")

USER_AGENT = "edu-job-finder/1.0 (personal job search)"


def _redact(text) -> str:
    """Strip API keys/secrets out of any string before it's printed or logged.
    Adzuna requires its key in the URL, so raw error text would otherwise leak
    it into the terminal and into run.log."""
    s = str(text)
    # mask key=value pairs in URLs/query strings
    s = re.sub(r'(?i)\b(app_id|app_key|api[_-]?key|key|token)=([^&\s"\']+)',
               r'\1=***', s)
    # mask any literal secret values that appear elsewhere (headers, bodies)
    for v in (getattr(cfg, "ADZUNA_APP_ID", ""), getattr(cfg, "ADZUNA_APP_KEY", ""),
              getattr(cfg, "JSEARCH_API_KEY", ""), getattr(cfg, "ORS_API_KEY", "")):
        if v:
            s = s.replace(v, "***")
    return s


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------
@dataclass
class Job:
    uid: str                 # stable de-dupe id: "source:nativeid"
    source: str
    title: str
    company: str
    location: str
    url: str
    description: str
    posted: str = ""         # ISO date string if known (employer posting date)
    lat: float | None = None
    lon: float | None = None
    distance_km: float | None = None
    drive_hours: float | None = None
    sponsorship: str = "unknown"   # confirmed | likely | unknown
    profile_id: str = ""
    profile_label: str = ""


@dataclass
class Profile:
    id: str
    label: str
    home_city: str
    home_lat: float
    home_lon: float
    radius_km: float
    use_arbeitnow: bool
    use_adzuna: bool
    adzuna_countries: list
    adzuna_queries: list
    educator_keywords: list
    exclude_title_keywords: list
    sponsorship_keywords: list
    sponsor_patterns: list = field(default_factory=list)


def get_active_profiles():
    """Build Profile objects for the locations selected in ACTIVE_LOCATIONS."""
    active = set(getattr(cfg, "ACTIVE_LOCATIONS", []) or [])
    profiles = []
    for loc in getattr(cfg, "LOCATIONS", []):
        if active and loc["id"] not in active:
            continue
        p = Profile(
            id=loc["id"], label=loc["label"], home_city=loc["home_city"],
            home_lat=loc["home_lat"], home_lon=loc["home_lon"],
            radius_km=loc["radius_km"], use_arbeitnow=loc.get("use_arbeitnow", False),
            use_adzuna=loc.get("use_adzuna", True),
            adzuna_countries=loc.get("adzuna_countries", []),
            adzuna_queries=loc.get("adzuna_queries", []),
            educator_keywords=[k.lower() for k in loc["educator_keywords"]],
            exclude_title_keywords=[k.lower() for k in loc.get("exclude_title_keywords", [])],
            sponsorship_keywords=loc["sponsorship_keywords"],
        )
        p.sponsor_patterns = _compile_sponsor_patterns(p.sponsorship_keywords)
        profiles.append(p)
    return profiles


# ---------------------------------------------------------------------------
# Small utilities
# ---------------------------------------------------------------------------
def haversine_km(lat1, lon1, lat2, lon2):
    """Great-circle distance in km between two lat/lon points."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def strip_html(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def load_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------------------
# Geocoding (only needed for sources that don't return coordinates)
# ---------------------------------------------------------------------------
_geocache = load_json(GEOCACHE_FILE, {})


def geocode(place: str):
    """Return (lat, lon) for a place string using OpenStreetMap Nominatim.
    Cached on disk; returns None on failure. Polite 1s delay per new lookup."""
    if not place:
        return None
    key = place.strip().lower()
    if key in _geocache:
        v = _geocache[key]
        return tuple(v) if v else None
    try:
        resp = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={"q": place, "format": "json", "limit": 1},
            headers={"User-Agent": USER_AGENT},
            timeout=20,
        )
        resp.raise_for_status()
        data = resp.json()
        time.sleep(1)  # be nice to the free service
        if data:
            latlon = (float(data[0]["lat"]), float(data[0]["lon"]))
            _geocache[key] = latlon
            save_json(GEOCACHE_FILE, _geocache)
            return latlon
    except Exception as e:
        print(f"  ! geocode failed for {place!r}: {_redact(e)}")
    _geocache[key] = None
    save_json(GEOCACHE_FILE, _geocache)
    return None


# ---------------------------------------------------------------------------
# Source: Arbeitnow (free, no key, native visa_sponsorship flag)
# ---------------------------------------------------------------------------
def fetch_arbeitnow():
    jobs = []
    base = "https://arbeitnow.com/api/job-board-api"
    for page in range(1, cfg.ARBEITNOW_MAX_PAGES + 1):
        try:
            resp = requests.get(base, params={"page": page},
                                headers={"User-Agent": USER_AGENT}, timeout=30)
            resp.raise_for_status()
            payload = resp.json()
        except Exception as e:
            print(f"  ! Arbeitnow page {page} failed: {_redact(e)}")
            break
        rows = payload.get("data", [])
        if not rows:
            break
        for r in rows:
            jobs.append(Job(
                uid=f"arbeitnow:{r.get('slug')}",
                source="Arbeitnow",
                title=r.get("title", ""),
                company=r.get("company_name", ""),
                location=r.get("location", ""),
                url=r.get("url", ""),
                description=strip_html(r.get("description", "")),
                posted=_unix_to_iso(r.get("created_at")),
                sponsorship="confirmed" if r.get("visa_sponsorship") else "unknown",
            ))
    print(f"  Arbeitnow: pulled {len(jobs)} raw jobs")
    return jobs


def _unix_to_iso(ts):
    try:
        return dt.datetime.utcfromtimestamp(int(ts)).date().isoformat()
    except (TypeError, ValueError):
        return ""


# ---------------------------------------------------------------------------
# Source: Adzuna (free tier key, returns coordinates, broad coverage)
# ---------------------------------------------------------------------------
def fetch_adzuna(profile):
    jobs = []
    if not (cfg.ADZUNA_APP_ID and cfg.ADZUNA_APP_KEY):
        print("  Adzuna: skipped (no ADZUNA_APP_ID / ADZUNA_APP_KEY set)")
        return jobs
    queries = profile.adzuna_queries or ["early childhood", "kindergarten", "preschool"]
    for country in profile.adzuna_countries:
        for q in queries:
            for page in range(1, cfg.ADZUNA_MAX_PAGES + 1):
                url = f"https://api.adzuna.com/v1/api/jobs/{country}/search/{page}"
                params = {
                    "app_id": cfg.ADZUNA_APP_ID,
                    "app_key": cfg.ADZUNA_APP_KEY,
                    "what": q,
                    "where": profile.home_city,
                    "distance": profile.radius_km,
                    "results_per_page": 50,
                    "content-type": "application/json",
                }
                try:
                    resp = requests.get(url, params=params,
                                        headers={"User-Agent": USER_AGENT}, timeout=30)
                    if resp.status_code == 429:
                        print("  ! Adzuna rate limit hit; pausing 5s")
                        time.sleep(5)
                        continue
                    resp.raise_for_status()
                    results = resp.json().get("results", [])
                except Exception as e:
                    print(f"  ! Adzuna {country}/{q} p{page} failed: {_redact(e)}")
                    break
                if not results:
                    break
                for r in results:
                    loc = r.get("location", {}) or {}
                    jobs.append(Job(
                        uid=f"adzuna:{r.get('id')}",
                        source=f"Adzuna ({country.upper()})",
                        title=r.get("title", ""),
                        company=(r.get("company", {}) or {}).get("display_name", ""),
                        location=loc.get("display_name", ""),
                        url=r.get("redirect_url", ""),
                        description=strip_html(r.get("description", "")),
                        posted=(r.get("created", "") or "")[:10],
                        lat=r.get("latitude"),
                        lon=r.get("longitude"),
                    ))
                time.sleep(0.4)  # gentle pacing
    print(f"  Adzuna [{profile.id}]: pulled {len(jobs)} raw jobs")
    return jobs


# ---------------------------------------------------------------------------
# Source: JSearch (Google for Jobs -> Indeed, LinkedIn, Glassdoor, etc.)
# ---------------------------------------------------------------------------
def fetch_jsearch():
    jobs = []
    if not cfg.JSEARCH_API_KEY:
        print("  JSearch: skipped (no JSEARCH_API_KEY set)")
        return jobs
    headers = {
        "X-RapidAPI-Key": cfg.JSEARCH_API_KEY,
        "X-RapidAPI-Host": cfg.JSEARCH_HOST,
    }
    url = f"https://{cfg.JSEARCH_HOST}/search"
    for q in cfg.JSEARCH_QUERIES:
        params = {
            "query": f"{q} in {cfg.JSEARCH_LOCATION}",
            "page": "1",
            "num_pages": str(cfg.JSEARCH_NUM_PAGES),
            "country": cfg.JSEARCH_COUNTRY,
            "date_posted": cfg.JSEARCH_DATE_POSTED,
        }
        try:
            resp = requests.get(url, headers=headers, params=params, timeout=30)
        except Exception as e:
            print(f"  ! JSearch query {q!r} request error: {_redact(e)}")
            continue
        if resp.status_code == 429:
            print("  ! JSearch quota/rate limit hit (free plan = 200/month) — stopping JSearch")
            break
        if resp.status_code != 200:
            # surface the API's own reason (e.g. 'not subscribed', bad key)
            print(f"  ! JSearch query {q!r} HTTP {resp.status_code}: {_redact(resp.text[:200])}")
            continue
        try:
            payload = resp.json()
        except Exception as e:
            print(f"  ! JSearch query {q!r} bad JSON: {_redact(e)}")
            continue
        status = payload.get("status")
        if status and status != "OK":
            reason = payload.get("error") or payload.get("message") or ""
            print(f"  ! JSearch status={status} for {q!r}: {_redact(str(reason))[:200]}")
            continue
        n_before = len(jobs)
        for r in payload.get("data", []):
            city = r.get("job_city") or ""
            state = r.get("job_state") or ""
            country = r.get("job_country") or ""
            loc = ", ".join(x for x in (city, state, country) if x)
            publisher = r.get("job_publisher") or "web"
            jobs.append(Job(
                uid=f"jsearch:{r.get('job_id')}",
                source=f"JSearch/{publisher}",
                title=r.get("job_title", ""),
                company=r.get("employer_name", "") or "",
                location=loc,
                url=r.get("job_apply_link", "") or r.get("job_google_link", ""),
                description=strip_html(r.get("job_description", "")),
                posted=(r.get("job_posted_at_datetime_utc", "") or "")[:10],
                lat=r.get("job_latitude"),
                lon=r.get("job_longitude"),
            ))
        print(f"    JSearch {q!r}: {len(jobs) - n_before} results")
        time.sleep(0.5)
    print(f"  JSearch: pulled {len(jobs)} raw jobs")
    return jobs


# ---------------------------------------------------------------------------
# Filtering / enrichment
# ---------------------------------------------------------------------------
def matches_educator(job: Job, profile) -> bool:
    title = job.title.lower()
    for bad in profile.exclude_title_keywords:
        if bad in title:
            return False
    blob = f"{title} {job.description.lower()}"
    return any(k in blob for k in profile.educator_keywords)


def _compile_sponsor_patterns(terms):
    """Whole-word patterns so short terms don't match inside other words
    (e.g. 'ens' must not match 'gardens'; '482' must not match '4821').
    Spaces become flexible whitespace so 'visa  sponsorship' still matches."""
    pats = []
    for t in terms:
        esc = re.escape(t.strip()).replace(r"\ ", r"\s+").replace(" ", r"\s+")
        pats.append(re.compile(rf"\b{esc}\b", re.IGNORECASE))
    return pats


def classify_sponsorship(job: Job, profile) -> str:
    if job.sponsorship == "confirmed":
        return "confirmed"
    blob = f"{job.title} {job.description}"
    if any(p.search(blob) for p in profile.sponsor_patterns):
        return "likely"
    return "unknown"


def ors_drive_hours(lat, lon, profile):
    """Real driving time in hours via OpenRouteService, or None on failure."""
    try:
        resp = requests.post(
            "https://api.openrouteservice.org/v2/directions/driving-car",
            headers={"Authorization": cfg.ORS_API_KEY,
                     "Content-Type": "application/json"},
            json={"coordinates": [[profile.home_lon, profile.home_lat], [lon, lat]]},
            timeout=30,
        )
        resp.raise_for_status()
        secs = resp.json()["routes"][0]["summary"]["duration"]
        return secs / 3600.0
    except Exception as e:
        print(f"  ! ORS drive-time failed: {_redact(e)}")
        return None


def add_distance(job: Job, profile) -> bool:
    """Attach distance + drive estimate from this profile's home; return True if
    within the profile's radius/time."""
    if job.lat is None or job.lon is None:
        coords = geocode(job.location)
        if coords:
            job.lat, job.lon = coords
    if job.lat is None or job.lon is None:
        return True  # keep niche hits even if location couldn't be resolved
    job.distance_km = round(haversine_km(profile.home_lat, profile.home_lon,
                                         job.lat, job.lon), 1)
    if cfg.DRIVE_TIME_CHECK and cfg.ORS_API_KEY:
        h = ors_drive_hours(job.lat, job.lon, profile)
        if h is not None:
            job.drive_hours = round(h, 1)
            return h <= cfg.MAX_DRIVE_HOURS
    job.drive_hours = round(job.distance_km * cfg.ROAD_FACTOR / cfg.AVG_KMH, 1)
    return job.distance_km <= profile.radius_km


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------
def collect(include_unknown: bool):
    profiles = get_active_profiles()
    kept = []
    for p in profiles:
        print(f"Location '{p.id}' ({p.label})…")
        raw = []
        if p.use_arbeitnow:
            raw += fetch_arbeitnow()
        if p.use_adzuna:
            raw += fetch_adzuna(p)
        if getattr(cfg, "USE_JSEARCH", False):
            raw += fetch_jsearch()

        # de-dupe within this location (by uid and title+company)
        seen_uid, seen_pair, deduped = set(), set(), []
        for j in raw:
            pair = (j.title.lower().strip(), j.company.lower().strip())
            if j.uid in seen_uid or pair in seen_pair:
                continue
            seen_uid.add(j.uid); seen_pair.add(pair); deduped.append(j)

        n = 0
        for j in deduped:
            if not matches_educator(j, p):
                continue
            j.sponsorship = classify_sponsorship(j, p)
            if j.sponsorship == "unknown" and not include_unknown:
                continue
            if not add_distance(j, p):
                continue
            j.profile_id = p.id
            j.profile_label = p.label
            kept.append(j)
            n += 1
        print(f"  -> {n} matches for {p.id}")

    rank = {"confirmed": 0, "likely": 1, "unknown": 2}
    kept.sort(key=lambda j: (rank[j.sponsorship],
                             j.distance_km if j.distance_km is not None else 1e9,
                             j.posted), reverse=False)
    return kept


def split_new(jobs):
    seen = load_json(SEEN_FILE, {})
    today = dt.date.today().isoformat()
    new = [j for j in jobs if j.uid not in seen]
    for j in jobs:
        seen.setdefault(j.uid, today)
    save_json(SEEN_FILE, seen)
    return new


# ---------------------------------------------------------------------------
# Output: HTML digest + CSV
# ---------------------------------------------------------------------------
TIER = {
    "confirmed": ("✅ Sponsorship confirmed", "#0f7b3f", "#e6f4ea"),
    "likely":    ("🟡 Sponsorship likely",   "#9a6700", "#fdf3d7"),
    "unknown":   ("⚪ Sponsorship unclear",   "#5a5a5a", "#eeeeee"),
}


def render_html(jobs, title):
    e = html.escape
    today = dt.date.today().strftime("%A, %d %B %Y")
    cards = []
    for j in jobs:
        label, fg, bg = TIER[j.sponsorship]
        if j.distance_km is not None:
            dist = f"{j.distance_km:.0f} km · ~{j.drive_hours:.1f} h drive"
        else:
            dist = "distance unknown — check listing"
        snippet = e(j.description[:240]) + ("…" if len(j.description) > 240 else "")
        cards.append(f"""
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0"
               style="margin:0 0 14px 0;border:1px solid #e4e4e4;border-radius:10px;">
          <tr><td style="padding:16px 18px;">
            <span style="display:inline-block;font:600 12px/1 -apple-system,Segoe UI,Roboto,sans-serif;
                         color:{fg};background:{bg};padding:5px 9px;border-radius:99px;">{label}</span>
            <h3 style="margin:10px 0 2px;font:600 17px/1.3 -apple-system,Segoe UI,Roboto,sans-serif;color:#111;">
              {e(j.title)}</h3>
            <div style="font:400 14px/1.4 -apple-system,Segoe UI,Roboto,sans-serif;color:#444;">
              {e(j.company) or "Company not listed"} &nbsp;·&nbsp; {e(j.location) or "—"}</div>
            <div style="margin-top:4px;font:600 13px/1.4 -apple-system,Segoe UI,Roboto,sans-serif;color:#1a5;">
              📍 {dist}</div>
            <p style="margin:10px 0 12px;font:400 13px/1.5 -apple-system,Segoe UI,Roboto,sans-serif;color:#555;">
              {snippet}</p>
            <a href="{e(j.url)}" style="display:inline-block;background:#111;color:#fff;text-decoration:none;
               font:600 14px/1 -apple-system,Segoe UI,Roboto,sans-serif;padding:11px 18px;border-radius:8px;">
               Apply →</a>
            <span style="font:400 12px/1 -apple-system,Segoe UI,Roboto,sans-serif;color:#999;margin-left:10px;">
              {e(j.source)}{' · posted ' + e(j.posted) if j.posted else ''}</span>
          </td></tr>
        </table>""")

    if not cards:
        body = """<p style="font:400 15px/1.6 -apple-system,Segoe UI,Roboto,sans-serif;color:#555;">
                  No new matching jobs today. The search ran fine — there just
                  weren't fresh listings that fit. It'll check again tomorrow.</p>"""
    else:
        body = "".join(cards)

    return f"""<!DOCTYPE html><html><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"></head>
    <body style="margin:0;background:#f6f6f4;padding:24px 0;">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr><td align="center">
        <table role="presentation" width="640" cellpadding="0" cellspacing="0"
               style="max-width:640px;width:100%;">
          <tr><td style="padding:0 18px;">
            <h1 style="margin:0 0 2px;font:700 22px/1.2 -apple-system,Segoe UI,Roboto,sans-serif;color:#111;">
              {html.escape(title)}</h1>
            <p style="margin:0 0 18px;font:400 14px/1.4 -apple-system,Segoe UI,Roboto,sans-serif;color:#777;">
              {today} · {len(jobs)} job{'s' if len(jobs)!=1 else ''} matching your saved locations</p>
            {body}
            <p style="margin:22px 0 0;font:400 12px/1.5 -apple-system,Segoe UI,Roboto,sans-serif;color:#aaa;">
              Sources: Arbeitnow (live visa-sponsorship flag) + Adzuna. "Likely" means a
              sponsorship/relocation keyword was found in the listing — always confirm in
              the ad before applying.</p>
          </td></tr>
        </table>
      </td></tr></table>
    </body></html>"""


def write_csv(jobs):
    with open(CSV_FILE, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["sponsorship", "title", "company", "location",
                    "distance_km", "drive_hours", "source", "posted", "url"])
        for j in jobs:
            w.writerow([j.sponsorship, j.title, j.company, j.location,
                        j.distance_km, j.drive_hours, j.source, j.posted, j.url])


_SHELL_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#245edb">
<title>__TITLE__</title>
<style>
  *{box-sizing:border-box}
  html,body{height:100%;margin:0}
  body{font-family:Tahoma,Geneva,Verdana,sans-serif;overflow:hidden;
    -webkit-font-smoothing:antialiased;color:#fff}
  button{font-family:inherit}

  /* ============ LOGIN (XP welcome homage) ============ */
  #login{position:fixed;inset:0;display:flex;flex-direction:column;
    background:linear-gradient(180deg,#5b86d6 0%,#7aa0e3 18%,#86aae8 50%,#6f97df 82%,#46659c 100%)}
  #login .topline{flex:0 0 auto;height:3px;
    background:linear-gradient(90deg,rgba(255,255,255,0),rgba(255,255,255,.7),rgba(255,255,255,0));
    box-shadow:0 1px 0 rgba(0,0,0,.25);margin-top:120px}
  #login .stage{flex:1 1 auto;display:flex;align-items:center;justify-content:center;gap:0}
  #login .left{flex:1;text-align:right;padding-right:46px;max-width:430px}
  #login .left .logo{font-size:30px;font-weight:700;letter-spacing:-.5px;
    text-shadow:0 2px 4px rgba(0,0,0,.3)}
  #login .left .logo small{display:block;font-size:13px;font-weight:400;opacity:.9;margin-top:6px}
  #login .rule{width:2px;align-self:stretch;margin:40px 0;
    background:linear-gradient(180deg,transparent,rgba(255,255,255,.6),transparent)}
  #login .right{flex:1;padding-left:46px;max-width:430px}
  .panel{display:flex;flex-direction:column;align-items:center;gap:2px}
  .tile{display:flex;flex-direction:column;align-items:center;gap:12px;padding:10px;border-radius:7px;cursor:default}
  #users{display:flex;flex-direction:column;gap:6px;width:min(340px,90vw)}
  #users.multi .tile{flex-direction:row;align-items:flex-start;gap:14px;padding:9px 12px;cursor:pointer;
    border:1px solid transparent;opacity:.85}
  #users.multi .tile:hover{opacity:1;background:rgba(255,255,255,.08)}
  #users.multi .tile.on{opacity:1;cursor:default;border-color:rgba(255,255,255,.35);
    background:linear-gradient(90deg,rgba(14,60,170,.85),rgba(14,60,170,0))}
  #users.multi .who{font-size:19px;margin-top:6px}
  #users.multi .pwwrap{justify-content:flex-start;margin-top:8px}
  .tile .side{display:flex;flex-direction:column;align-items:center}
  #users.multi .tile .side{align-items:flex-start}
  img.avatar{object-fit:cover;background:#fff}
  .avatar{width:74px;height:74px;border-radius:9px;flex:none;border:2px solid #fff;
    background:conic-gradient(from 200deg,#ff9a5a,#ffd25a,#7ad1ff,#9b8cff,#ff9a5a);
    box-shadow:0 2px 6px rgba(0,0,0,.35)}
  .tile .who{font-size:22px;font-weight:700;text-shadow:0 1px 2px rgba(0,0,0,.3)}
  .pwwrap{margin:16px 0 0;display:flex;align-items:center;justify-content:center;gap:8px}
  .pwwrap input{font-family:inherit;font-size:14px;padding:6px 9px;border:1px solid #2a4d86;
    border-radius:3px;width:150px;background:#dfe8f7;color:#10254a;box-shadow:inset 0 1px 2px rgba(0,0,0,.25)}
  .pwwrap input:focus{outline:2px solid #ffd25a;outline-offset:1px}
  .go{width:28px;height:28px;border-radius:50%;border:2px solid #fff;cursor:pointer;
    background:radial-gradient(circle at 35% 30%,#9be86a,#3a9e1e);color:#fff;font-size:14px;
    display:grid;place-items:center;box-shadow:0 1px 3px rgba(0,0,0,.4)}
  .go:hover{filter:brightness(1.08)}
  .hint{margin:12px 0 0;font-size:12px;opacity:.9;text-align:center}
  .hint.err{color:#ffe08a;font-weight:700}
  .shake{animation:shake .4s}
  @keyframes shake{0%,100%{transform:translateX(0)}25%{transform:translateX(-6px)}75%{transform:translateX(6px)}}
  #login .botline{flex:0 0 auto;height:3px;margin-bottom:14px;
    background:linear-gradient(90deg,rgba(255,255,255,0),rgba(255,255,255,.7),rgba(255,255,255,0));
    box-shadow:0 -1px 0 rgba(0,0,0,.25)}
  #login .foot{flex:0 0 auto;display:flex;justify-content:space-between;align-items:center;
    padding:0 28px 26px;font-size:12px;opacity:.92}
  .power{display:inline-flex;align-items:center;gap:9px;cursor:default}
  .power i{width:26px;height:26px;border-radius:50%;display:grid;place-items:center;
    background:radial-gradient(circle at 35% 30%,#ff7a6a,#c0241a);border:2px solid #fff;font-size:13px}

  /* ============ DESKTOP ============ */
  #desktop{position:fixed;inset:0;overflow:hidden}
  .wallpaper{position:absolute;inset:0;background:linear-gradient(180deg,#2e5fa3 0%,#5a8fcf 38%,#9fc0e6 56%,#bcd6ee 60%);z-index:0}
  .wallpaper svg{position:absolute;left:0;right:0;bottom:0;width:100%;height:46%}
  #icons{position:absolute;top:18px;left:14px;z-index:1;display:flex;flex-direction:column;gap:6px}
  .icon{width:88px;padding:8px 6px 9px;border-radius:4px;text-align:center;cursor:pointer;
    user-select:none;border:1px solid transparent}
  .icon .glyph{font-size:38px;line-height:1;filter:drop-shadow(0 2px 3px rgba(0,0,0,.45))}
  .icon .glyph img{width:44px;height:44px;display:block;margin:0 auto}
  .win .bar .icn img,.task .ti img{width:16px;height:16px;display:block}
  .win .body iframe.web{background:#0b0f17}
  #startmenu{position:absolute;left:0;bottom:34px;z-index:9001;width:250px;border-radius:8px 8px 0 0;overflow:hidden;
    background:#fff;box-shadow:2px -2px 12px rgba(0,0,0,.45);border:1px solid #0831d9}
  #startmenu .sm-top{display:flex;align-items:center;gap:10px;padding:8px 10px;color:#fff;font:700 15px Tahoma,sans-serif;
    background:linear-gradient(180deg,#1868ce,#0e60cb 60%,#3f8ae8);text-shadow:0 1px 2px rgba(0,0,0,.4)}
  #startmenu .sm-top .avatar{width:42px;height:42px;border-width:2px}
  #startmenu .sm-mid{min-height:70px;padding:8px 0;color:#10254a;font:12px Tahoma,sans-serif}
  #startmenu .sm-mid button{all:unset;display:flex;align-items:center;gap:8px;width:calc(100% - 20px);padding:6px 10px;cursor:pointer}
  #startmenu .sm-mid button:hover{background:#316ac5;color:#fff}
  #startmenu .sm-mid button img,#startmenu .sm-mid button span.e{width:24px;height:24px;font-size:20px;text-align:center}
  #startmenu .sm-bot{display:flex;justify-content:flex-end;gap:6px;padding:6px 8px;background:linear-gradient(180deg,#4282d6,#3b75c9)}
  #startmenu .sm-bot button{all:unset;cursor:pointer;display:flex;align-items:center;gap:6px;color:#fff;font:12px Tahoma,sans-serif;padding:3px 6px}
  #startmenu .sm-bot button i{width:22px;height:22px;border-radius:4px;display:grid;place-items:center;font-style:normal;
    background:linear-gradient(180deg,#f7b733,#e07b16);border:1px solid #fff}
  .icon .lbl{margin-top:5px;font-size:12px;color:#fff;text-shadow:0 1px 3px rgba(0,0,0,.9);line-height:1.2}
  .icon.sel{background:rgba(49,106,197,.45);border:1px dotted rgba(255,255,255,.7)}
  .icon:focus-visible{outline:2px solid #ffd25a}

  .win{position:absolute;z-index:5;display:flex;flex-direction:column;
    width:min(900px,92vw);height:min(620px,82vh);background:#ECE9D8;
    border:1px solid #0831d9;border-radius:8px 8px 3px 3px;
    box-shadow:0 14px 40px rgba(0,0,0,.5);overflow:hidden}
  .win.max{width:100%!important;height:calc(100% - 34px)!important;left:0!important;top:0!important;border-radius:0}
  .win .bar{flex:0 0 auto;height:30px;display:flex;align-items:center;gap:8px;padding:0 5px 0 8px;
    cursor:move;color:#fff;
    background:linear-gradient(180deg,#0a64e6 0%,#2a7bf0 9%,#0a5ad6 50%,#0a52c6 90%,#3f8ae8 100%);
    border-radius:7px 7px 0 0}
  .win .bar .t{font-size:13px;font-weight:700;text-shadow:0 1px 2px rgba(0,0,0,.4);flex:1;
    white-space:nowrap;overflow:hidden;text-overflow:ellipsis;pointer-events:none}
  .win .bar .icn{font-size:14px;pointer-events:none}
  .ctrl{width:21px;height:21px;border:1px solid #fff;border-radius:3px;cursor:pointer;color:#fff;
    font:700 12px/1 Tahoma,sans-serif;display:grid;place-items:center;
    background:linear-gradient(180deg,#3f8ae8,#0a5ad6)}
  .ctrl.x{background:linear-gradient(180deg,#f08a6a,#d23a1e)}
  .ctrl:hover{filter:brightness(1.12)}
  .win .body{flex:1 1 auto;background:#fff;overflow:auto;position:relative}
  .win .body iframe{width:100%;height:100%;border:0;display:block}
  .note{padding:18px 20px;color:#10254a;font-size:13.5px;line-height:1.7;white-space:pre-wrap;background:#fff;height:100%}
  .linkpanel{padding:26px;text-align:center;color:#10254a;background:#fff;height:100%;
    display:flex;flex-direction:column;align-items:center;justify-content:center;gap:14px}
  .linkpanel a{display:inline-block;background:#0a5ad6;color:#fff;text-decoration:none;
    padding:9px 18px;border-radius:6px;font-weight:700;font-size:13px}
  /* taskbar */
  #taskbar{position:absolute;left:0;right:0;bottom:0;height:34px;z-index:9000;display:flex;align-items:center;
    background:linear-gradient(180deg,#3168d6 0,#2a8bf0 8%,#125ee0 15%,#1453c8 88%,#2f7be6 100%);
    box-shadow:0 -1px 4px rgba(0,0,0,.45)}
  #startbtn{height:28px;margin:3px 10px 3px 3px;padding:0 18px 0 9px;border:0;cursor:pointer;
    border-radius:0 14px 14px 0/0 15px 15px 0;display:flex;align-items:center;gap:7px;
    background:linear-gradient(180deg,#6fc63a,#4a9e22 45%,#3a8a1e);color:#fff;
    font:italic 700 15px Tahoma,sans-serif;text-shadow:0 1px 2px rgba(0,0,0,.45)}
  #startbtn .flag{width:15px;height:15px;border-radius:3px;
    background:conic-gradient(from 135deg,#f55,#fd5,#5c5,#59f,#f55);box-shadow:0 0 0 1px rgba(255,255,255,.6)}
  #tasks{flex:1;display:flex;gap:5px;overflow:hidden;padding-right:8px}
  .task{height:25px;max-width:180px;flex:0 1 180px;display:flex;align-items:center;gap:7px;padding:0 10px;
    border:1px solid rgba(255,255,255,.28);border-radius:3px;cursor:pointer;color:#fff;
    font:400 12px Tahoma,sans-serif;overflow:hidden;
    background:linear-gradient(180deg,#4a90ea,#1a63d6)}
  .task .ti{font-size:13px;flex:none}
  .task .tt{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .task.active{background:linear-gradient(180deg,#10489f,#2f7be6);box-shadow:inset 0 2px 5px rgba(0,0,0,.5)}
  #tray{display:flex;align-items:center;padding:0 12px;height:24px;margin:0 6px;color:#fff;
    font:400 12px Tahoma,sans-serif;background:linear-gradient(180deg,#168ee0,#1366c8);
    border-left:1px solid rgba(255,255,255,.35);box-shadow:inset 1px 0 0 rgba(0,0,0,.2)}
  @media (prefers-reduced-motion:reduce){*{animation:none!important}}
  [hidden]{display:none!important}

  /* ============ PHONES (and small touch screens) ============ */
  @media (max-width:700px), (pointer:coarse) and (max-width:900px){
    body{-webkit-text-size-adjust:100%;-webkit-tap-highlight-color:transparent}
    /* login: one column, big tap targets */
    #login .topline{margin-top:max(48px,env(safe-area-inset-top))}
    #login .stage{flex-direction:column;justify-content:center;padding:0 16px;overflow-y:auto}
    .panel{width:100%}
    #users{width:100%;max-width:420px;gap:8px}
    #users.multi .tile{padding:12px;gap:12px;opacity:.92}
    #users.multi .tile .side{flex:1;min-width:0}
    .avatar{width:58px;height:58px}
    #users.multi .who{font-size:20px;margin-top:4px}
    .pwwrap{width:100%}
    .pwwrap input{flex:1;min-width:0;width:auto;font-size:16px;padding:9px 10px}
    .go{width:38px;height:38px;font-size:17px;flex:none}
    .hint{font-size:13px}
    #login .foot{padding:0 18px calc(18px + env(safe-area-inset-bottom))}
    /* desktop: icons in a grid, one tap opens */
    #icons{top:max(14px,env(safe-area-inset-top));left:8px;right:8px;display:grid;grid-template-columns:repeat(4,1fr);gap:4px}
    .icon{width:auto;padding:10px 2px}
    .icon .glyph{font-size:40px}
    .icon .glyph img{width:46px;height:46px}
    .icon .lbl{font-size:11.5px;overflow-wrap:anywhere}
    /* windows: full screen apps */
    .win,.win.max{left:0!important;top:0!important;width:100%!important;height:calc(100% - 46px - env(safe-area-inset-bottom))!important;border-radius:0;border:0;box-shadow:none}
    .win .bar{height:42px;border-radius:0;cursor:default;padding:env(safe-area-inset-top) 6px 0 10px;box-sizing:content-box}
    .win .bar .t{font-size:15px}
    .win .bar .icn img{width:20px;height:20px}
    .ctrl{width:32px;height:32px;font-size:15px;border-radius:5px}
    .ctrl.max{display:none}
    .note{font-size:15px}
    /* taskbar + start menu */
    #taskbar{height:calc(46px + env(safe-area-inset-bottom));padding-bottom:env(safe-area-inset-bottom)}
    #startbtn{height:38px;margin:4px 8px 4px 0;padding:0 16px 0 10px;font-size:17px}
    #startbtn .flag{width:18px;height:18px}
    .task{height:34px;flex:0 1 150px;padding:0 9px;font-size:13px}
    .task .ti img{width:18px;height:18px}
    #tray{height:34px;padding:0 9px;margin:0 4px}
    #startmenu{bottom:calc(46px + env(safe-area-inset-bottom));width:min(320px,94vw)}
    #startmenu .sm-top{padding:12px;font-size:17px}
    #startmenu .sm-top .avatar{width:48px;height:48px}
    #startmenu .sm-mid{font-size:15px}
    #startmenu .sm-mid button{padding:11px 12px}
    #startmenu .sm-mid button img,#startmenu .sm-mid button span.e{width:28px;height:28px;font-size:24px}
    #startmenu .sm-bot button{font-size:14px;padding:8px 8px}
    #startmenu .sm-bot button i{width:28px;height:28px}
  }
  @media (max-width:380px){ .task .tt{display:none} .task{flex:0 0 auto} }
</style>
</head>
<body>

<div id="login" role="dialog" aria-label="Log in">
  <div class="topline"></div>
  <div class="stage">
    <div class="panel">
      <div id="users"></div>
      <div class="hint" id="hint">To begin, click your user name</div>
    </div>
    <form class="pwwrap" id="pwform" hidden>
      <input type="password" id="pw" aria-label="Password" autocomplete="off">
      <button class="go" type="submit" title="Log in" aria-label="Log in">&#10148;</button>
    </form>
  </div>
  <div class="botline"></div>
  <div class="foot">
    <span class="power"><i>&#9211;</i> Turn off computer</span>
    <span>build __BUILD__</span>
  </div>
</div>

<div id="desktop" hidden>
  <div class="wallpaper" aria-hidden="true">
    <svg viewBox="0 0 1440 400" preserveAspectRatio="none">
      <defs><linearGradient id="h" x1="0" x2="0" y1="0" y2="1">
        <stop offset="0" stop-color="#8bc34a"/><stop offset="1" stop-color="#3f7a25"/></linearGradient></defs>
      <path d="M0,150 C260,60 520,40 760,110 C1000,180 1230,150 1440,80 L1440,400 L0,400 Z" fill="url(#h)"/>
      <path d="M0,220 C300,160 600,180 900,230 C1140,270 1300,250 1440,210 L1440,400 L0,400 Z" fill="#3f7a25" opacity=".55"/>
    </svg>
  </div>
  <div id="icons"></div>
  <div id="windows"></div>
  <div id="taskbar">
    <button id="startbtn" type="button"><span class="flag" aria-hidden="true"></span>start</button>
    <div id="tasks"></div>
    <div id="tray"><span id="clock"></span></div>
  </div>
</div>

<script>
const USERS=__USERS__;   // [{name, pwhash, avatar, projects:[...]}]
let USER=null, PROJECTS=[];
function fnv1a(s){let h=0x811c9dc5;for(let i=0;i<s.length;i++){h^=s.charCodeAt(i);h=Math.imul(h,0x01000193)>>>0;}return("0000000"+h.toString(16)).slice(-8);}
const esc=s=>(s||"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const isImg=s=>/^(https?:|data:image)|\.(svg|png|jpe?g|gif|ico|webp)$/i.test(s||"");
const ico=s=>isImg(s)?'<img src="'+esc(s)+'" alt="" draggable="false">':esc(s||"📁");
const isPhone=()=>matchMedia("(max-width:700px), (pointer:coarse) and (max-width:900px)").matches;
const avatarHTML=(u,cls)=>u.avatar?'<img class="avatar '+(cls||"")+'" src="'+esc(u.avatar)+'" alt="" draggable="false">':'<span class="avatar '+(cls||"")+'" aria-hidden="true"></span>';

/* ---- login ---- */
const login=document.getElementById("login"), desktop=document.getElementById("desktop");
const form=document.getElementById("pwform"), hint=document.getElementById("hint"), usersBox=document.getElementById("users");
let picked=null;
function pickUser(i){
  picked=i; const tiles=usersBox.querySelectorAll(".tile");
  tiles.forEach((t,j)=>t.classList.toggle("on",j===i));
  tiles[i].querySelector(".side").appendChild(form); form.hidden=false;
  hint.textContent="Type your password"; hint.classList.remove("err");
  const pw=document.getElementById("pw"); pw.value=""; pw.focus();
}
USERS.forEach((u,i)=>{
  const t=document.createElement("div"); t.className="tile"; t.tabIndex=0;
  t.innerHTML=avatarHTML(u)+'<div class="side"><span class="who">'+esc(u.name)+'</span></div>';
  t.addEventListener("click",e=>{ if(picked!==i && !e.target.closest("form")) pickUser(i); });
  t.addEventListener("keydown",e=>{ if(e.key==="Enter" && picked!==i){ e.preventDefault(); pickUser(i); } });
  usersBox.appendChild(t);
});
usersBox.classList.toggle("multi",USERS.length>1);
if(USERS.length===1) pickUser(0);
function unlock(i){
  USER=USERS[i]; PROJECTS=USER.projects||[];
  login.style.display="none"; desktop.hidden=false;
  try{sessionStorage.setItem("xp_user",USER.name);}catch(e){}
  buildDesktop(); startClock();
}
function logOff(){
  document.getElementById("windows").innerHTML=""; document.getElementById("tasks").innerHTML="";
  closeStart(); try{sessionStorage.removeItem("xp_user");sessionStorage.removeItem("xp_unlocked");}catch(e){}
  desktop.hidden=true; login.style.display=""; USER=null;
  if(USERS.length>1){ picked=null; form.hidden=true; usersBox.querySelectorAll(".tile").forEach(t=>t.classList.remove("on"));
    hint.textContent="To begin, click your user name"; hint.classList.remove("err"); } else pickUser(0);
}
form.addEventListener("submit",e=>{
  e.preventDefault();
  const v=document.getElementById("pw").value;
  if(picked!==null && fnv1a(v)===USERS[picked].pwhash){ unlock(picked); }
  else{ hint.textContent="That password is incorrect."; hint.classList.add("err");
    const t=usersBox.querySelectorAll(".tile")[picked||0]; t.classList.remove("shake"); void t.offsetWidth; t.classList.add("shake");
    document.getElementById("pw").value=""; }
});
try{
  const n=sessionStorage.getItem("xp_user"), i=USERS.findIndex(u=>u.name===n);
  if(i>=0) unlock(i); else if(sessionStorage.getItem("xp_unlocked")==="1") unlock(0);
}catch(e){}

/* ---- start menu (user + log off) ---- */
function closeStart(){ const m=document.getElementById("startmenu"); if(m) m.remove(); }
document.getElementById("startbtn").addEventListener("click",e=>{
  e.stopPropagation(); if(document.getElementById("startmenu")) return closeStart();
  const m=document.createElement("div"); m.id="startmenu";
  m.innerHTML='<div class="sm-top">'+avatarHTML(USER)+esc(USER.name)+'</div><div class="sm-mid">'+
    PROJECTS.map((p,i)=>'<button data-i="'+i+'">'+(isImg(p.icon)?ico(p.icon):'<span class="e">'+esc(p.icon||"📁")+'</span>')+esc(p.name)+'</button>').join("")+
    '</div><div class="sm-bot"><button data-off><i>&#9211;</i>Log Off</button></div>';
  m.addEventListener("click",ev=>{ ev.stopPropagation(); const b=ev.target.closest("[data-i]");
    if(b){ closeStart(); openProject(PROJECTS[+b.dataset.i]); } else if(ev.target.closest("[data-off]")) logOff(); });
  desktop.appendChild(m);
});
document.addEventListener("click",closeStart);

/* ---- desktop icons ---- */
function buildDesktop(){
  const box=document.getElementById("icons"); box.innerHTML="";
  let last=0,lastEl=null;
  PROJECTS.forEach(p=>{
    const el=document.createElement("div"); el.className="icon"; el.tabIndex=0;
    el.innerHTML='<div class="glyph">'+ico(p.icon)+'</div><div class="lbl">'+esc(p.name)+'</div>';
    el.addEventListener("click",()=>{
      document.querySelectorAll(".icon").forEach(i=>i.classList.remove("sel")); el.classList.add("sel");
      const now=Date.now(); if(isPhone() || (lastEl===el && now-last<450)){ openProject(p); } last=now; lastEl=el;
    });
    el.addEventListener("keydown",e=>{ if(e.key==="Enter") openProject(p); });
    box.appendChild(el);
  });
}

/* ---- windows + taskbar ---- */
let zTop=5, offset=0, activeWin=null;
const tasksBox=()=>document.getElementById("tasks");

function setActive(win){ activeWin=win||null;
  document.querySelectorAll(".task").forEach(b=>b.classList.toggle("active", !!win && b.dataset.pid===win.dataset.pid)); }
function focusWin(win){ win.style.display=""; win.dataset.min=""; win.style.zIndex=(++zTop); setActive(win); }
function minimize(win){ win.style.display="none"; win.dataset.min="1"; if(activeWin===win) setActive(null); }
function closeWin(win){ const t=document.querySelector('.task[data-pid="'+win.dataset.pid+'"]'); if(t) t.remove();
  win.remove(); if(activeWin===win) setActive(null); }

function makeTask(p,win){
  const t=document.createElement("button"); t.type="button"; t.className="task"; t.dataset.pid=p.id;
  t.innerHTML='<span class="ti">'+ico(p.icon)+'</span><span class="tt">'+esc(p.name)+'</span>';
  t.addEventListener("click",()=>{
    if(win.dataset.min==="1") focusWin(win);       // restore a minimised window
    else if(activeWin===win) minimize(win);        // active window -> minimise
    else focusWin(win);                            // otherwise bring to front
  });
  tasksBox().appendChild(t);
}

function openProject(p){
  const ex=document.querySelector('.win[data-pid="'+p.id+'"]');
  if(ex){ focusWin(ex); return; }                  // already open -> focus/restore
  const win=document.createElement("div"); win.className="win"; win.dataset.pid=p.id;
  const ox=24+offset, oy=22+offset; offset=(offset+28)%140;
  win.style.left=Math.max(8,(window.innerWidth*0.5-420+ox))+"px"; win.style.top=(18+oy)+"px";
  let bodyHTML;
  if(p.kind==="board"){ bodyHTML='<iframe src="board.html" title="'+esc(p.name)+'" loading="lazy"></iframe>'; }
  else if(p.kind==="note"){ bodyHTML='<div class="note">'+esc(p.note||"")+'</div>'; }
  else if(p.kind==="web"){ bodyHTML='<iframe class="web" src="'+esc(p.target||"about:blank")+'" title="'+esc(p.name)+'" allow="fullscreen; clipboard-write"></iframe>'; }
  else if(p.kind==="link"){ bodyHTML='<div class="linkpanel"><div>'+esc(p.name)+'</div><a href="'+esc(p.target||"#")+'" target="_blank" rel="noopener">Open in new tab ↗</a></div>'; }
  else { bodyHTML='<div class="note">Nothing here yet.</div>'; }
  win.innerHTML=
    '<div class="bar"><span class="icn">'+ico(p.icon)+'</span><span class="t">'+esc(p.name)+'</span>'+
    (p.kind==="web"?'<button class="ctrl ext" title="Open in new tab" aria-label="Open in new tab">↗</button>':'')+
    '<button class="ctrl min" title="Minimize" aria-label="Minimize">_</button>'+
    '<button class="ctrl max" title="Maximize" aria-label="Maximize">▢</button>'+
    '<button class="ctrl x" title="Close" aria-label="Close">✕</button></div>'+
    '<div class="body">'+bodyHTML+'</div>';
  document.getElementById("windows").appendChild(win);
  makeTask(p,win);
  focusWin(win);
  win.querySelector(".x").addEventListener("click",e=>{e.stopPropagation();closeWin(win);});
  win.querySelector(".max").addEventListener("click",e=>{e.stopPropagation();win.classList.toggle("max");});
  win.querySelector(".min").addEventListener("click",e=>{e.stopPropagation();minimize(win);});
  const ext=win.querySelector(".ext"); if(ext) ext.addEventListener("click",e=>{e.stopPropagation();window.open(p.target,"_blank","noopener");});
  if(p.maximized || isPhone()) win.classList.add("max");
  if(isPhone()){ try{ history.pushState({xpwin:p.id},""); }catch(e){} }
  win.addEventListener("mousedown",()=>focusWin(win));
  dragify(win);
}

/* phones: the back button / swipe-back closes the app on top instead of leaving the site */
window.addEventListener("popstate",()=>{
  const open=[...document.querySelectorAll(".win")].filter(w=>w.dataset.min!=="1");
  if(!open.length) return;
  open.sort((a,b)=>(+b.style.zIndex||0)-(+a.style.zIndex||0));
  minimize(open[0]);
});

/* taskbar clock */
function startClock(){ const c=document.getElementById("clock"); if(!c||c.dataset.on) return; c.dataset.on="1";
  const tick=()=>{ const d=new Date(); let h=d.getHours(); const m=d.getMinutes(), ap=h<12?"AM":"PM";
    h=h%12||12; c.textContent=h+":"+(m<10?"0":"")+m+" "+ap; }; tick(); setInterval(tick,15000); }

/* drag by title bar (mouse + touch) */
function dragify(win){
  const bar=win.querySelector(".bar"); let sx,sy,ox,oy,drag=false;
  function down(e){ if(e.target.closest(".ctrl")||win.classList.contains("max"))return;
    drag=true; const pt=e.touches?e.touches[0]:e; sx=pt.clientX; sy=pt.clientY;
    const r=win.getBoundingClientRect(); ox=r.left; oy=r.top; focusWin(win); e.preventDefault(); }
  function move(e){ if(!drag)return; const pt=e.touches?e.touches[0]:e;
    win.style.left=Math.max(0,ox+pt.clientX-sx)+"px"; win.style.top=Math.max(0,oy+pt.clientY-sy)+"px"; }
  function up(){ drag=false; }
  bar.addEventListener("mousedown",down); document.addEventListener("mousemove",move); document.addEventListener("mouseup",up);
  bar.addEventListener("touchstart",down,{passive:false}); document.addEventListener("touchmove",move,{passive:false}); document.addEventListener("touchend",up);
}
</script>
</body>
</html>"""


# ---------------------------------------------------------------------------
# Persistent job database + daily webpage (GitHub Pages)
# ---------------------------------------------------------------------------
_SITE_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Sora:wght@600;700&family=Inter:wght@400;500;600&family=IBM+Plex+Mono:wght@400;500&display=swap" rel="stylesheet">
<style>
  :root{
    --bg:#0A0A0C; --surface:#101013; --surface2:#141418; --raise:#17171C;
    --line:rgba(255,255,255,.07); --line2:rgba(255,255,255,.12);
    --ink:#F2F3F5; --body:#B9BDC7; --muted:#7E8490; --faint:#555964;
    --brand:#7C8AFF; --brand-ink:#A9B3FF; --brand-soft:rgba(124,138,255,.12);
    --ok:#4ADE80; --ok-soft:rgba(74,222,128,.10);
    --warn:#FBBF24; --warn-soft:rgba(251,191,36,.10);
    --na:#9CA3AF; --na-soft:rgba(156,163,175,.08);
    --syd:#FB923C; --lud:#38BDF8;
    --shadow:0 1px 2px rgba(0,0,0,.5),0 8px 24px rgba(0,0,0,.35);
    --r:10px;
  }
  *{box-sizing:border-box}
  html{-webkit-text-size-adjust:100%;scroll-behavior:smooth}
  body{margin:0;background:var(--bg);color:var(--body);
    font:400 14.5px/1.55 Inter,system-ui,sans-serif;
    -webkit-font-smoothing:antialiased}
  .wrap{max-width:980px;margin:0 auto;padding:0 22px}
  ::selection{background:var(--brand);color:#0A0A0C}
  a{color:var(--brand-ink)}

  /* ===== top nav ===== */
  nav{border-bottom:1px solid var(--line);background:rgba(10,10,12,.8);
    backdrop-filter:blur(14px);position:sticky;top:0;z-index:30}
  nav .wrap{display:flex;align-items:center;gap:14px;height:56px}
  .mark{display:flex;align-items:center;gap:9px;color:var(--ink);
    font:600 14.5px Sora,sans-serif;letter-spacing:-.01em;text-decoration:none}
  .mark .dotlogo{width:22px;height:22px;border-radius:7px;flex:none;
    background:conic-gradient(from 210deg,var(--syd),var(--brand),var(--lud),var(--syd));
    box-shadow:inset 0 0 0 1px rgba(255,255,255,.15)}
  .nav-right{margin-left:auto;display:flex;align-items:center;gap:14px;
    font:500 12px "IBM Plex Mono",monospace;color:var(--muted)}
  .live{display:inline-flex;align-items:center;gap:6px}
  .live::before{content:"";width:6px;height:6px;border-radius:50%;
    background:var(--ok);box-shadow:0 0 6px var(--ok)}

  /* ===== hero ===== */
  header.hero{padding:52px 0 8px;
    background:radial-gradient(620px 220px at 18% 0%,var(--brand-soft),transparent 70%)}
  h1{font:700 clamp(26px,4vw,38px)/1.12 Sora,sans-serif;letter-spacing:-.025em;
    color:var(--ink);margin:0;max-width:24ch}
  .sub{margin:12px 0 0;font-size:15px;color:var(--muted);max-width:58ch}
  .kpis{display:flex;flex-wrap:wrap;gap:0;margin:30px 0 0;border:1px solid var(--line);
    border-radius:12px;background:var(--surface);overflow:hidden}
  .kpi{flex:1 1 130px;padding:14px 18px;border-right:1px solid var(--line)}
  .kpi:last-child{border-right:0}
  .kpi b{display:block;font:600 20px/1.2 Sora,sans-serif;letter-spacing:-.02em;color:var(--ink)}
  .kpi span{font:500 11px "IBM Plex Mono",monospace;letter-spacing:.06em;
    text-transform:uppercase;color:var(--muted)}
  .kpi.accent b{color:var(--brand-ink)}

  /* ===== toolbar ===== */
  .toolbar{position:sticky;top:56px;z-index:20;background:rgba(10,10,12,.85);
    backdrop-filter:blur(14px);border-bottom:1px solid var(--line);
    padding:12px 0;margin-top:26px}
  .toolbar .wrap{display:flex;flex-wrap:wrap;gap:9px;align-items:center}
  .tabs{display:inline-flex;background:var(--surface);border:1px solid var(--line);
    border-radius:9px;padding:3px;gap:2px}
  .tab{font:500 13px Inter,sans-serif;color:var(--muted);background:transparent;
    border:0;border-radius:7px;padding:7px 13px;cursor:pointer;
    transition:color .12s,background .12s}
  .tab:hover{color:var(--ink)}
  .tab[aria-selected="true"]{background:var(--raise);color:var(--ink);
    box-shadow:0 1px 2px rgba(0,0,0,.4)}
  .tab .ct{font:500 11px "IBM Plex Mono",monospace;color:var(--muted);margin-left:5px}
  select{font:500 13px Inter,sans-serif;color:var(--body);background:var(--surface);
    border:1px solid var(--line);border-radius:9px;padding:8px 28px 8px 11px;cursor:pointer;
    appearance:none;background-image:linear-gradient(45deg,transparent 50%,var(--muted) 50%),linear-gradient(135deg,var(--muted) 50%,transparent 50%);
    background-position:calc(100% - 15px) 50%,calc(100% - 10px) 50%;
    background-size:5px 5px;background-repeat:no-repeat;
    transition:border-color .12s}
  select:hover{border-color:var(--line2)}
  .search{flex:1 1 170px;min-width:150px;position:relative}
  .search input{width:100%;font:400 13.5px Inter,sans-serif;color:var(--ink);
    background:var(--surface);border:1px solid var(--line);border-radius:9px;
    padding:9px 34px 9px 12px;transition:border-color .12s,box-shadow .12s}
  .search input:hover{border-color:var(--line2)}
  .search input:focus{border-color:var(--brand);box-shadow:0 0 0 3px var(--brand-soft);outline:0}
  .search .kbd{position:absolute;right:8px;top:50%;transform:translateY(-50%);
    font:500 11px "IBM Plex Mono",monospace;color:var(--muted);
    border:1px solid var(--line2);border-radius:5px;padding:2px 6px;pointer-events:none}
  input::placeholder{color:var(--faint)}
  :focus-visible{outline:2px solid var(--brand);outline-offset:2px;border-radius:6px}

  /* ===== date chips row ===== */
  .chiprow{padding:11px 0 0}
  .chiprow .wrap{display:flex;gap:6px;flex-wrap:wrap;align-items:center}
  .chip{font:500 12px Inter,sans-serif;color:var(--muted);background:transparent;
    border:1px solid var(--line);border-radius:99px;padding:6px 12px;cursor:pointer;
    transition:all .12s}
  .chip:hover{border-color:var(--line2);color:var(--ink)}
  .chip[aria-pressed="true"]{background:var(--brand-soft);border-color:var(--brand);color:var(--brand-ink)}
  .hidden-link{margin-left:auto;font:500 12px Inter,sans-serif;color:var(--muted);
    background:none;border:0;cursor:pointer;text-decoration:underline dotted;padding:6px 0}
  .hidden-link:hover{color:var(--ink)}

  /* ===== list ===== */
  main{padding:10px 0 80px}
  .group{margin:30px 0 0}
  .group h2{font:600 11px "IBM Plex Mono",monospace;letter-spacing:.1em;
    text-transform:uppercase;color:var(--muted);margin:0 0 10px;
    display:flex;align-items:center;gap:10px}
  .group h2::after{content:"";flex:1;height:1px;background:var(--line)}
  .card{position:relative;background:var(--surface);border:1px solid var(--line);
    border-radius:var(--r);padding:16px 18px;margin:0 0 10px;
    transition:border-color .14s,background .14s,transform .14s;animation:rise .3s ease both}
  @keyframes rise{from{opacity:0;transform:translateY(4px)}to{opacity:1;transform:none}}
  .card:hover{border-color:var(--line2);background:var(--surface2)}
  .card.applied{opacity:.55}
  .rowtop{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
  .badge{display:inline-flex;align-items:center;gap:5px;font:500 11px Inter,sans-serif;
    padding:4px 9px;border-radius:99px;border:1px solid}
  .badge.confirmed{color:var(--ok);background:var(--ok-soft);border-color:rgba(74,222,128,.25)}
  .badge.likely{color:var(--warn);background:var(--warn-soft);border-color:rgba(251,191,36,.25)}
  .badge.unknown{color:var(--na);background:var(--na-soft);border-color:rgba(156,163,175,.2)}
  .badge.new{color:var(--brand-ink);background:var(--brand-soft);border-color:rgba(124,138,255,.3)}
  .locdot{display:inline-flex;align-items:center;gap:6px;font:500 12px Inter,sans-serif;color:var(--muted)}
  .locdot i{width:7px;height:7px;border-radius:50%;flex:none}
  .actions{margin-left:auto;display:flex;gap:4px}
  .icon-btn{width:30px;height:30px;display:grid;place-items:center;border-radius:7px;
    background:transparent;border:1px solid transparent;color:var(--muted);cursor:pointer;
    transition:all .12s;font-size:14px;line-height:1}
  .icon-btn:hover{background:var(--raise);border-color:var(--line);color:var(--ink)}
  .icon-btn.on{color:var(--warn)}
  .icon-btn.on-ok{color:var(--ok)}
  .title{font:600 16.5px/1.35 Sora,sans-serif;letter-spacing:-.012em;color:var(--ink);margin:10px 0 3px}
  .org{font-size:13.5px;color:var(--muted)}
  .meta{margin-top:7px;font:500 12px "IBM Plex Mono",monospace;color:var(--body)}
  .meta .sep{color:var(--faint);margin:0 6px}
  .desc{margin:10px 0 13px;font-size:13.5px;color:var(--muted);line-height:1.6;max-width:78ch}
  .cardfoot{display:flex;align-items:center;gap:12px}
  .apply{display:inline-flex;align-items:center;gap:7px;background:var(--ink);color:#0A0A0C;
    text-decoration:none;font:600 13px Inter,sans-serif;padding:9px 16px;border-radius:8px;
    transition:transform .1s,box-shadow .12s}
  .apply:hover{transform:translateY(-1px);box-shadow:0 4px 16px rgba(242,243,245,.18)}
  .apply::after{content:"→";font-size:13px}
  .src{font:400 11px "IBM Plex Mono",monospace;color:var(--faint)}
  .empty{text-align:center;padding:70px 20px;border:1px dashed var(--line2);border-radius:14px;margin-top:28px}
  .empty h3{font:600 16px Sora,sans-serif;color:var(--ink);margin:0 0 6px}
  .empty p{margin:0;color:var(--muted);font-size:13.5px}
  footer{border-top:1px solid var(--line);padding:26px 0 60px;color:var(--faint);
    font-size:12px;line-height:1.8}
  /* toast */
  #toast{position:fixed;left:50%;bottom:26px;transform:translate(-50%,16px);
    background:var(--raise);border:1px solid var(--line2);color:var(--ink);
    font:500 13px Inter,sans-serif;padding:10px 16px;border-radius:9px;
    box-shadow:var(--shadow);opacity:0;pointer-events:none;transition:all .2s;z-index:50}
  #toast.show{opacity:1;transform:translate(-50%,0)}
  @media (prefers-reduced-motion:reduce){*{transition:none!important;animation:none!important}}
  @media (max-width:620px){.kpi{flex-basis:50%;border-bottom:1px solid var(--line)}
    .actions{margin-left:0;width:100%;justify-content:flex-end}}
</style>
</head>
<body>
<nav><div class="wrap">
  <a class="mark" href="#"><span class="dotlogo" aria-hidden="true"></span>__TITLE__</a>
  <div class="nav-right"><span class="live">LIVE</span><span>UPDATED __BUILD__</span></div>
</div></nav>

<header class="hero"><div class="wrap">
  <h1>Every sponsored early-childhood role. One board.</h1>
  <p class="sub">__SUBTITLE__</p>
  <div class="kpis" id="kpis"></div>
</div></header>

<div class="toolbar"><div class="wrap">
  <div class="tabs" role="tablist" aria-label="Views">
    <button class="tab" role="tab" data-tab="all" aria-selected="true">All roles</button>
    <button class="tab" role="tab" data-tab="saved" aria-selected="false">Saved <span class="ct" id="ct-saved"></span></button>
    <button class="tab" role="tab" data-tab="applied" aria-selected="false">Applied <span class="ct" id="ct-applied"></span></button>
  </div>
  <select id="loc" aria-label="Location">__LOCATIONS__</select>
  <select id="sort" aria-label="Sort">
    <option value="added">Newest added</option>
    <option value="posted">Newest posted</option>
    <option value="distance">Nearest</option>
  </select>
  <select id="spons" aria-label="Sponsorship">
    <option value="all">Any sponsorship</option>
    <option value="likely">Likely / confirmed only</option>
  </select>
  <span class="search"><input type="search" id="q" placeholder="Search roles, employers, suburbs" aria-label="Search"><span class="kbd">/</span></span>
</div></div>

<div class="chiprow"><div class="wrap" id="chips" role="group" aria-label="Date added">
  <button class="chip" data-days="0">Today</button>
  <button class="chip" data-days="2">3 days</button>
  <button class="chip" data-days="6">7 days</button>
  <button class="chip" data-days="29">30 days</button>
  <button class="chip" data-days="all" aria-pressed="true">All time</button>
  <button class="hidden-link" id="hiddenToggle" hidden></button>
</div></div>

<main><div class="wrap" id="list"></div></main>

<footer><div class="wrap">
  Built __BUILD__ · __COUNT__ roles tracked · refreshed every morning.<br>
  "Likely" means a sponsorship or relocation keyword was found in the ad; "confirmed" means the source flagged it — always verify in the listing before applying.
  "Added" is when a role first appeared here; "posted" is the employer's date. Saved, applied and hidden roles are stored privately in this browser.
</div></footer>
<div id="toast" role="status"></div>

<script>
const DATA = __DATA__;
const BUILD = new Date("__BUILD__T00:00:00");
const state = {tab:"all", days:"all", loc:"all", spons:"all", sort:"added", q:"", showHidden:false};
const dayMs = 86400000;

/* ---- persistence (graceful if storage is blocked) ---- */
const store = {
  get(k){ try{ return new Set(JSON.parse(localStorage.getItem(k)||"[]")); }catch(e){ return new Set(); } },
  set(k,s){ try{ localStorage.setItem(k, JSON.stringify([...s])); }catch(e){} }
};
let saved = store.get("weezy_saved"), applied = store.get("weezy_applied"), hidden = store.get("weezy_hidden");
const keyOf = j => (j.profile_id||"")+"|"+j.uid;

function dAgo(iso){ if(!iso) return null; return Math.round((BUILD - new Date(iso+"T00:00:00"))/dayMs); }
function rel(d){ return d==null?"unknown":d<=0?"today":d===1?"yesterday":d+" days ago"; }
function bucket(d){ if(d==null) return ["9","Date unknown"];
  if(d<=0) return ["0","today"]; if(d===1) return ["1","yesterday"];
  if(d<=6) return ["2","this week"]; if(d<=29) return ["3","this month"]; return ["4","older"]; }
function distText(j){ if(j.distance_km==null) return "distance unknown";
  return Math.round(j.distance_km)+" km · ~"+(j.drive_hours!=null?j.drive_hours:"?")+" h drive"; }
const TIER={confirmed:"Confirmed sponsorship",likely:"Likely sponsorship",unknown:"Sponsorship unclear"};
const LOCC={}; [...new Set(DATA.map(x=>x.profile_id))].sort().forEach((id,i)=>LOCC[id]=i%2===0?"var(--syd)":"var(--lud)");
const esc=s=>(s||"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
function toast(msg){ const t=document.getElementById("toast"); t.textContent=msg;
  t.classList.add("show"); clearTimeout(t._h); t._h=setTimeout(()=>t.classList.remove("show"),1800); }

/* ---- KPIs ---- */
function kpis(){
  const todayN = DATA.filter(j=>dAgo(j.date_added)<=0).length;
  const sponsN = DATA.filter(j=>j.sponsorship!=="unknown").length;
  const el=document.getElementById("kpis");
  el.innerHTML =
    '<div class="kpi accent"><b>'+DATA.length+'</b><span>Roles tracked</span></div>'+
    '<div class="kpi"><b>'+todayN+'</b><span>Added today</span></div>'+
    '<div class="kpi"><b>'+sponsN+'</b><span>Sponsorship signals</span></div>'+
    '<div class="kpi"><b>'+saved.size+'</b><span>Saved</span></div>'+
    '<div class="kpi"><b>'+applied.size+'</b><span>Applied</span></div>';
  document.getElementById("ct-saved").textContent = saved.size||"";
  document.getElementById("ct-applied").textContent = applied.size||"";
}

/* ---- render ---- */
function render(){
  kpis();
  const max = state.days==="all" ? Infinity : +state.days;
  const q = state.q.trim().toLowerCase();
  let rows = DATA.filter(j=>{
    const k=keyOf(j);
    if(state.tab==="saved" && !saved.has(k)) return false;
    if(state.tab==="applied" && !applied.has(k)) return false;
    if(state.tab==="all" && hidden.has(k) && !state.showHidden) return false;
    const da=dAgo(j.date_added);
    if(da!=null && da>max) return false;
    if(state.loc!=="all" && j.profile_id!==state.loc) return false;
    if(state.spons==="likely" && j.sponsorship==="unknown") return false;
    if(q){ const b=(j.title+" "+j.company+" "+j.location).toLowerCase(); if(!b.includes(q)) return false; }
    return true;
  });

  const ht=document.getElementById("hiddenToggle");
  if(hidden.size && state.tab==="all"){ ht.hidden=false;
    ht.textContent = state.showHidden ? "Conceal hidden roles" : "Show hidden ("+hidden.size+")"; }
  else ht.hidden=true;

  const list=document.getElementById("list");
  if(!rows.length){
    const msgs={saved:["Nothing saved yet","Tap the star on any role to keep it here."],
                applied:["No applications tracked","Mark roles as applied with the check button to build your pipeline."],
                all:["No roles match","Widen the date range, switch location, or clear the search — the board refreshes every morning."]};
    const m=msgs[state.tab]||msgs.all;
    list.innerHTML='<div class="empty"><h3>'+m[0]+'</h3><p>'+m[1]+'</p></div>'; return;
  }

  let groups={}, titles={}, order;
  if(state.sort==="distance"){
    rows.sort((a,b)=>(a.distance_km==null?1e9:a.distance_km)-(b.distance_km==null?1e9:b.distance_km));
    groups={"x":rows}; titles={"x":"Nearest first"}; order=["x"];
  } else {
    const field = state.sort==="posted" ? "posted" : "date_added";
    rows.sort((a,b)=>(b[field]||"").localeCompare(a[field]||""));
    order=["0","1","2","3","4","9"];
    const verb = state.sort==="posted" ? "Posted " : "Added ";
    rows.forEach(j=>{ const [k,t]=bucket(dAgo(j[field])); (groups[k]=groups[k]||[]).push(j);
      titles[k]= t==="Date unknown" ? (state.sort==="posted"?"Posting date unknown":"Date unknown") : verb+t; });
  }

  let html="";
  order.forEach(k=>{
    if(!groups[k]) return;
    html+='<section class="group"><h2>'+esc(titles[k])+'</h2>';
    groups[k].forEach(j=>{
      const key=keyOf(j), tier=j.sponsorship||"unknown", da=dAgo(j.date_added);
      const isNew = da!=null && da<=0;
      html+='<article class="card'+(applied.has(key)?" applied":"")+'" data-k="'+esc(key)+'">'+
        '<div class="rowtop">'+
          (isNew?'<span class="badge new">New</span>':'')+
          '<span class="badge '+tier+'">'+TIER[tier]+'</span>'+
          (j.profile_label?'<span class="locdot"><i style="background:'+(LOCC[j.profile_id]||"var(--na)")+'"></i>'+esc(j.profile_label)+'</span>':'')+
          '<div class="actions">'+
            '<button class="icon-btn'+(saved.has(key)?" on":"")+'" data-act="save" title="Save" aria-label="Save role">'+(saved.has(key)?"★":"☆")+'</button>'+
            '<button class="icon-btn'+(applied.has(key)?" on-ok":"")+'" data-act="applied" title="Mark applied" aria-label="Mark applied">✓</button>'+
            '<button class="icon-btn" data-act="copy" title="Copy link" aria-label="Copy link">⧉</button>'+
            '<button class="icon-btn" data-act="hide" title="'+(hidden.has(key)?"Unhide":"Hide")+'" aria-label="Hide role">'+(hidden.has(key)?"⊕":"✕")+'</button>'+
          '</div>'+
        '</div>'+
        '<h3 class="title">'+esc(j.title)+'</h3>'+
        '<div class="org">'+(esc(j.company)||"Employer not listed")+' · '+(esc(j.location)||"—")+'</div>'+
        '<div class="meta">'+esc(distText(j))+'<span class="sep">·</span>added '+esc(rel(da))+
          '<span class="sep">·</span>'+(j.posted?('posted '+esc(j.posted)):'posting date n/a')+'</div>'+
        (j.description?'<p class="desc">'+esc(j.description)+'</p>':'<div style="height:6px"></div>')+
        '<div class="cardfoot"><a class="apply" href="'+esc(j.url)+'" target="_blank" rel="noopener">Apply</a>'+
        '<span class="src">'+esc(j.source)+'</span></div>'+
      '</article>';
    });
    html+='</section>';
  });
  list.innerHTML=html;
}

/* ---- events ---- */
document.getElementById("list").addEventListener("click",e=>{
  const btn=e.target.closest(".icon-btn"); if(!btn) return;
  const card=e.target.closest(".card"); const k=card.dataset.k; const act=btn.dataset.act;
  const job=DATA.find(j=>keyOf(j)===k);
  if(act==="save"){ saved.has(k)?saved.delete(k):saved.add(k); store.set("weezy_saved",saved);
    toast(saved.has(k)?"Saved":"Removed from saved"); }
  if(act==="applied"){ applied.has(k)?applied.delete(k):applied.add(k); store.set("weezy_applied",applied);
    toast(applied.has(k)?"Marked as applied":"Unmarked"); }
  if(act==="hide"){ hidden.has(k)?hidden.delete(k):hidden.add(k); store.set("weezy_hidden",hidden);
    toast(hidden.has(k)?"Hidden — restore via “Show hidden”":"Restored"); }
  if(act==="copy"){ const link=(job&&job.url)||location.href;
    if(navigator.clipboard){ navigator.clipboard.writeText(link).then(()=>toast("Link copied")); }
    else toast("Copy not available"); return; }
  render();
});
document.querySelectorAll(".tab").forEach(t=>t.addEventListener("click",()=>{
  document.querySelectorAll(".tab").forEach(x=>x.setAttribute("aria-selected","false"));
  t.setAttribute("aria-selected","true"); state.tab=t.dataset.tab; render();
}));
document.getElementById("chips").addEventListener("click",e=>{
  const b=e.target.closest(".chip"); if(!b) return;
  document.querySelectorAll(".chip").forEach(c=>c.setAttribute("aria-pressed","false"));
  b.setAttribute("aria-pressed","true"); state.days=b.dataset.days; render();
});
document.getElementById("hiddenToggle").addEventListener("click",()=>{state.showHidden=!state.showHidden;render();});
document.getElementById("loc").addEventListener("change",e=>{state.loc=e.target.value;render();});
document.getElementById("sort").addEventListener("change",e=>{state.sort=e.target.value;render();});
document.getElementById("spons").addEventListener("change",e=>{state.spons=e.target.value;render();});
document.getElementById("q").addEventListener("input",e=>{state.q=e.target.value;render();});
document.addEventListener("keydown",e=>{
  if(e.key==="/" && !/^(INPUT|SELECT|TEXTAREA)$/.test(document.activeElement.tagName)){
    e.preventDefault(); document.getElementById("q").focus(); }
});
render();
</script>
</body>
</html>"""


# ---------------------------------------------------------------------------
# Persistent job database + daily webpage (GitHub Pages)
# ---------------------------------------------------------------------------
def update_jobs_db(matches):
    """Merge today's matches into a persistent store, stamping each job with the
    date it was first added to the page. Prunes listings not seen recently.
    Returns the listings sorted newest-added first, then nearest."""
    db = load_json(JOBS_DB, {})
    # Self-heal: keep only entries that use the composite "location|uid" key
    # AND belong to a location still defined in config. This (a) clears legacy
    # pre-multi-location duplicates, and (b) removes a location's listings from
    # the board immediately when you delete it from LOCATIONS.
    known_ids = {loc["id"] for loc in getattr(cfg, "LOCATIONS", [])}
    db = {k: v for k, v in db.items()
          if "|" in k and v.get("profile_id") in known_ids}
    today = dt.date.today().isoformat()
    for j in matches:
        key = f"{j.profile_id}|{j.uid}"
        fields = dict(
            uid=j.uid, source=j.source, title=j.title, company=j.company,
            location=j.location, url=j.url, description=j.description[:280],
            distance_km=j.distance_km, drive_hours=j.drive_hours,
            sponsorship=j.sponsorship, posted=j.posted, last_seen=today,
            profile_id=j.profile_id, profile_label=j.profile_label,
        )
        if key in db:
            fields["date_added"] = db[key].get("date_added", today)
            db[key].update(fields)
        else:
            fields["date_added"] = today
            db[key] = fields

    retention = getattr(cfg, "RETENTION_DAYS", 45)
    cutoff = (dt.date.today() - dt.timedelta(days=retention)).isoformat()
    db = {u: e for u, e in db.items() if e.get("last_seen", "") >= cutoff}
    save_json(JOBS_DB, db)

    entries = sorted(db.values(),
                     key=lambda e: e["distance_km"] if e.get("distance_km") is not None else 1e9)
    entries.sort(key=lambda e: e.get("date_added", ""), reverse=True)  # stable
    return entries


def render_site(entries):
    os.makedirs(SITE_DIR, exist_ok=True)
    build_date = dt.date.today().isoformat()
    title = getattr(cfg, "SITE_TITLE", "Jobs with sponsorship")
    subtitle = getattr(cfg, "SITE_SUBTITLE", "Updated daily")
    data_json = json.dumps(entries, ensure_ascii=False).replace("</", "<\\/")

    # location dropdown options, from the locations present in the data
    seen, opts = set(), ['<option value="all">All locations</option>']
    for e in entries:
        pid = e.get("profile_id", "")
        if pid and pid not in seen:
            seen.add(pid)
            opts.append(f'<option value="{html.escape(pid)}">{html.escape(e.get("profile_label", pid))}</option>')
    locations_html = "".join(opts)

    html_doc = _SITE_TEMPLATE
    for key, val in {
        "__TITLE__": html.escape(title),
        "__SUBTITLE__": html.escape(subtitle),
        "__BUILD__": build_date,
        "__COUNT__": str(len(entries)),
        "__LOCATIONS__": locations_html,
        "__DATA__": data_json,
    }.items():
        html_doc = html_doc.replace(key, val)

    with open(BOARD_INDEX, "w", encoding="utf-8") as f:
        f.write(html_doc)


def render_shell():
    """Build the Windows-XP-style login + desktop shell (index.html). The job
    board (board.html) loads inside a draggable window."""
    os.makedirs(SITE_DIR, exist_ok=True)
    build_date = dt.date.today().isoformat()
    projects = getattr(cfg, "PROJECTS", [
        {"id": "jobs", "name": "Early Educator Jobs", "icon": "🍎", "kind": "board"}])
    # The main user (SITE_USER / SITE_PASSWORD / PROJECTS) comes first; cfg.EXTRA_USERS adds more login tiles,
    # each with its own desktop. Extra users give "pwhash" (fnv1a of the password), never the password itself.
    users = [{"name": getattr(cfg, "SITE_USER", "User"), "pwhash": _fnv1a(getattr(cfg, "SITE_PASSWORD", "educator")),
              "avatar": getattr(cfg, "SITE_AVATAR", ""), "projects": projects}]
    for u in getattr(cfg, "EXTRA_USERS", []):
        users.append({"name": u["name"], "pwhash": u.get("pwhash") or _fnv1a(u.get("password", "")),
                      "avatar": u.get("avatar", ""), "projects": u.get("projects", [])})
    doc = _SHELL_TEMPLATE
    for key, val in {
        "__TITLE__": html.escape(getattr(cfg, "SITE_TITLE", "Desktop")),
        "__BUILD__": build_date,
        "__USERS__": json.dumps(users, ensure_ascii=False).replace("</", "<\\/"),
    }.items():
        doc = doc.replace(key, val)
    with open(SHELL_INDEX, "w", encoding="utf-8") as f:
        f.write(doc)


def send_email(html_body, count):
    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"🍎 {count} new educator job{'s' if count != 1 else ''} (sponsorship) — {dt.date.today():%d %b}"
    msg["From"] = cfg.EMAIL_FROM
    msg["To"] = cfg.EMAIL_TO
    msg.attach(MIMEText("Open in an HTML-capable client to view your jobs.", "plain"))
    msg.attach(MIMEText(html_body, "html"))
    if int(cfg.SMTP_PORT) == 465:
        # implicit SSL from the start (QQ Mail / Foxmail, and many others)
        with smtplib.SMTP_SSL(cfg.SMTP_HOST, int(cfg.SMTP_PORT),
                              context=ssl.create_default_context()) as s:
            s.login(cfg.SMTP_USER, cfg.SMTP_PASSWORD)
            s.sendmail(cfg.EMAIL_FROM, [cfg.EMAIL_TO], msg.as_string())
    else:
        # STARTTLS (Gmail 587, and QQ also supports 587)
        with smtplib.SMTP(cfg.SMTP_HOST, int(cfg.SMTP_PORT)) as s:
            s.starttls(context=ssl.create_default_context())
            s.login(cfg.SMTP_USER, cfg.SMTP_PASSWORD)
            s.sendmail(cfg.EMAIL_FROM, [cfg.EMAIL_TO], msg.as_string())
    print(f"  Emailed digest to {cfg.EMAIL_TO}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="Daily early-educator job finder")
    ap.add_argument("--include-unknown", action="store_true",
                    help="also show jobs with no sponsorship signal")
    ap.add_argument("--no-email", action="store_true", help="don't send email")
    ap.add_argument("--no-web", action="store_true", help="don't build the webpage")
    ap.add_argument("--all", action="store_true",
                    help="show all current matches, not just new ones")
    ap.add_argument("--reset-seen", action="store_true",
                    help="forget previously-seen jobs (treat everything as new)")
    args = ap.parse_args()

    if args.reset_seen and os.path.exists(SEEN_FILE):
        os.remove(SEEN_FILE)
        print("Reset: cleared seen-jobs history.")

    include_unknown = args.include_unknown or cfg.INCLUDE_UNKNOWN_SPONSORSHIP

    print("Fetching jobs…")
    matches = collect(include_unknown)
    print(f"Matched {len(matches)} educator + sponsorship jobs in radius.")

    to_show = matches if args.all or not cfg.SHOW_ONLY_NEW else split_new(matches)
    if cfg.SHOW_ONLY_NEW and not args.all:
        print(f"{len(to_show)} are NEW since the last run.")

    title = "New early-educator jobs with sponsorship"
    html_body = render_html(to_show, title)
    with open(HTML_FILE, "w", encoding="utf-8") as f:
        f.write(html_body)
    write_csv(to_show)
    print(f"Wrote {HTML_FILE} and {CSV_FILE}")

    if getattr(cfg, "WEB_ENABLED", False) and not args.no_web:
        entries = update_jobs_db(matches)
        render_site(entries)
        render_shell()
        added_today = sum(1 for e in entries if e.get("date_added") == dt.date.today().isoformat())
        print(f"Wrote {SHELL_INDEX} + {BOARD_INDEX} — {len(entries)} listings, {added_today} added today.")

    if cfg.EMAIL_ENABLED and not args.no_email:
        try:
            send_email(html_body, len(to_show))
        except Exception as e:
            print(f"  ! Email failed: {_redact(e)}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
