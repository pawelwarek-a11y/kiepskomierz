#!/usr/bin/env python3
"""
Synchronizuje dostępność pełnych odcinków "Świat według Kiepskich"
z oficjalnego kanału YouTube Polsat przy użyciu YouTube Data API v3.

Zmienne środowiskowe:
  YOUTUBE_API_KEY         (wymagane) - darmowy klucz z Google Cloud Console
  YOUTUBE_CHANNEL_HANDLE  (opcjonalne, domyślnie "@polsat")
  YOUTUBE_CHANNEL_ID      (opcjonalne, nadpisuje handle, np. "UC...")
  YOUTUBE_PLAYLIST_ID     (opcjonalne, jeśli podasz ID dedykowanej playlisty Kiepskich, skanowanie będzie błyskawiczne)
  MIN_DURATION_SECONDS    (opcjonalne, domyślnie 900 = 15 min, odfiltrowuje krótkie fragmenty/Shorts)
  MAX_PAGES               (opcjonalne, domyślnie 120 -> do 6000 ostatnich filmów na kanale)
"""

from __future__ import annotations

import difflib
import json
import os
import re
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

YT_API = "https://www.googleapis.com/youtube/v3"
DB_PATH = Path(__file__).resolve().parent.parent / "episodes.json"


def normalize_text(text: str) -> str:
    text = text.lower().replace("ł", "l")
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"[^a-z0-9]+", " ", text).strip()
    return text


def strip_boilerplate(norm_video_title: str) -> str:
    patterns = [
        r"\bswiat wedlug kiepskich\b",
        r"\bkiepskich\b",
        r"\bkiepscy\b",
        r"\bcaly odcinek\b",
        r"\bpelny odcinek\b",
        r"\bodcinek\s*\d+\b",
        r"\bodc\s*\d+\b",
        r"\bsezon\s*\d+\b",
        r"\bseria\s*\d+\b",
        r"\bs\d+e\d+\b",
        r"\bpolsat\b",
        r"\bhd\b",
        r"\bfull\b",
        r"\bpl\b",
    ]
    cleaned = norm_video_title
    for p in patterns:
        cleaned = re.sub(p, " ", cleaned)
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def extract_ep_number_from_video(title: str) -> int | None:
    patterns = [
        r"(?:odcinek|odc\.?|#)\s*(\d{1,3})\b",
        r"\bs\d+\s*e(\d{1,3})\b",
    ]
    low = title.lower()
    for p in patterns:
        m = re.search(p, low)
        if m:
            return int(m.group(1))
    return None


def parse_iso8601_duration(dur: str) -> int:
    m = re.match(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$", dur or "")
    if not m:
        return 0
    hours = int(m.group(1) or 0)
    minutes = int(m.group(2) or 0)
    seconds = int(m.group(3) or 0)
    return hours * 3600 + minutes * 60 + seconds


def yt_get(endpoint: str, params: dict[str, Any], api_key: str) -> dict[str, Any]:
    full_params = dict(params)
    full_params["key"] = api_key
    resp = requests.get(f"{YT_API}/{endpoint}", params=full_params, timeout=30)
    if not resp.ok:
        raise RuntimeError(f"YouTube API HTTP {resp.status_code}: {resp.text[:400]}")
    return resp.json()


def resolve_uploads_playlist(api_key: str) -> str:
    explicit_playlist = os.getenv("YOUTUBE_PLAYLIST_ID", "").strip()
    if explicit_playlist:
        print(f"Używam wskazanej playlisty: {explicit_playlist}")
        return explicit_playlist

    channel_id = os.getenv("YOUTUBE_CHANNEL_ID", "").strip()
    handle = os.getenv("YOUTUBE_CHANNEL_HANDLE", "@polsat").strip()

    if channel_id:
        data = yt_get("channels", {"part": "contentDetails,snippet", "id": channel_id}, api_key)
    else:
        data = yt_get("channels", {"part": "contentDetails,snippet", "forHandle": handle}, api_key)

    items = data.get("items", [])
    if not items:
        raise RuntimeError(
            f"Nie znaleziono kanału YouTube (handle={handle!r}, id={channel_id!r}). "
            "Ustaw poprawny YOUTUBE_CHANNEL_HANDLE lub YOUTUBE_CHANNEL_ID."
        )

    channel = items[0]
    title = channel.get("snippet", {}).get("title", "?")
    uploads_id = channel["contentDetails"]["relatedPlaylists"]["uploads"]
    print(f"Połączono z kanałem: {title} (uploads playlist: {uploads_id})")
    return uploads_id


def fetch_kiepscy_videos(api_key: str, playlist_id: str, max_pages: int) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    page_token: str | None = None
    explicit_playlist = bool(os.getenv("YOUTUBE_PLAYLIST_ID", "").strip())

    for page in range(max_pages):
        params: dict[str, Any] = {
            "part": "snippet",
            "playlistId": playlist_id,
            "maxResults": 50,
        }
        if page_token:
            params["pageToken"] = page_token

        data = yt_get("playlistItems", params, api_key)
        for item in data.get("items", []):
            snip = item.get("snippet", {})
            vid = snip.get("resourceId", {}).get("videoId")
            title = snip.get("title", "")
            if not vid or title in {"Private video", "Deleted video"}:
                continue

            norm = normalize_text(title)
            # Jeśli skanujemy cały kanał Polsat, filtrujemy po frazie "kiepsk"
            if explicit_playlist or "kiepsk" in norm:
                candidates.append(
                    {
                        "videoId": vid,
                        "title": title,
                        "normTitle": norm,
                        "cleanTitle": strip_boilerplate(norm),
                        "epNumHint": extract_ep_number_from_video(title),
                        "publishedAt": snip.get("publishedAt", ""),
                    }
                )

        page_token = data.get("nextPageToken")
        if not page_token:
            break

    print(f"Znaleziono {len(candidates)} filmów kandydatów na YouTube. Sprawdzanie czasu trwania...")
    return candidates


def enrich_with_durations(api_key: str, videos: list[dict[str, Any]], min_seconds: int) -> list[dict[str, Any]]:
    valid: list[dict[str, Any]] = []
    for i in range(0, len(videos), 50):
        batch = videos[i : i + 50]
        ids = ",".join(v["videoId"] for v in batch)
        data = yt_get("videos", {"part": "contentDetails,status", "id": ids}, api_key)
        info_map = {item["id"]: item for item in data.get("items", [])}

        for v in batch:
            info = info_map.get(v["videoId"])
            if not info:
                continue
            privacy = info.get("status", {}).get("privacyStatus", "")
            if privacy != "public":
                continue
            dur_sec = parse_iso8601_duration(info.get("contentDetails", {}).get("duration", ""))
            v["durationSec"] = dur_sec
            if dur_sec >= min_seconds:
                valid.append(v)

    print(f"Pełne odcinki (>= {min_seconds // 60} min, publiczne): {len(valid)}")
    return valid


def match_episode_to_video(ep: dict[str, Any], videos: list[dict[str, Any]]) -> dict[str, Any] | None:
    ep_norm = normalize_text(ep["title"])
    ep_num = ep.get("number")
    if not ep_norm:
        return None

    best_video: dict[str, Any] | None = None
    best_score = 0.0

    for v in videos:
        score = 0.0
        v_clean = v["cleanTitle"]
        v_full = v["normTitle"]

        # 1. Dokładne dopasowanie tytułu po oczyszczeniu z frazy "Świat według Kiepskich / odc. X"
        if v_clean == ep_norm:
            score = 1.0
        # 2. Tytuł odcinka występuje jako cała fraza w tytule filmu YouTube (dla tytułów >= 5 znaków)
        elif len(ep_norm) >= 5 and re.search(rf"\b{re.escape(ep_norm)}\b", v_full):
            score = 0.94
        # 3. Krótkie tytuły (np. "Piwo", "Szatan") wymagają dokładnego dopasowania lub bliskości numeru odcinka
        elif len(ep_norm) < 5 and re.search(rf"\b{re.escape(ep_norm)}\b", v_clean):
            if ep_num is not None and v["epNumHint"] is not None and abs(ep_num - v["epNumHint"]) <= 5:
                score = 0.92
            elif v_clean == ep_norm:
                score = 0.95
        else:
            # 4. Dopasowanie rozmyte (literówki, odmienna interpunkcja)
            ratio = difflib.SequenceMatcher(None, ep_norm, v_clean).ratio()
            if ratio >= 0.84:
                score = ratio

        # Bonus / kara na podstawie numeru odcinka z tytułu YT (z tolerancją na rozjazd numeracji Polsatu +/- 4)
        if score > 0 and ep_num is not None and v["epNumHint"] is not None:
            diff = abs(ep_num - v["epNumHint"])
            if diff == 0:
                score += 0.05
            elif diff <= 4:
                score += 0.02
            elif score < 0.95:
                score -= 0.15

        if score > best_score and score >= 0.86:
            best_score = score
            best_video = v

    return best_video


def main() -> int:
    api_key = os.getenv("YOUTUBE_API_KEY", "").strip()
    if not api_key:
        print("BŁĄD: Brak zmiennej środowiskowej YOUTUBE_API_KEY.", file=sys.stderr)
        print("Dodaj klucz w GitHub -> Settings -> Secrets and variables -> Actions -> YOUTUBE_API_KEY", file=sys.stderr)
        return 1

    if not DB_PATH.exists():
        print(f"BŁĄD: Nie znaleziono pliku {DB_PATH}. Najpierw uruchom scrape_wiki.py.", file=sys.stderr)
        return 1

    db = json.loads(DB_PATH.read_text(encoding="utf-8"))
    episodes = db.get("episodes", [])
    if not episodes:
        print("BŁĄD: Lista odcinków w episodes.json jest pusta.", file=sys.stderr)
        return 1

    min_dur = int(os.getenv("MIN_DURATION_SECONDS", "900"))
    max_pages = int(os.getenv("MAX_PAGES", "120"))

    playlist_id = resolve_uploads_playlist(api_key)
    candidates = fetch_kiepscy_videos(api_key, playlist_id, max_pages=max_pages)
    full_videos = enrich_with_durations(api_key, candidates, min_seconds=min_dur)

    matched_count = 0
    newly_matched = 0

    for ep in episodes:
        # Jeśli użytkownik ręcznie przypiął link (manual: true), nie nadpisuj go
        if ep.get("youtube", {}).get("manual"):
            if ep["youtube"].get("available"):
                matched_count += 1
            continue

        was_available = bool(ep.get("youtube", {}).get("available"))
        match = match_episode_to_video(ep, full_videos)
        if match:
            matched_count += 1
            if not was_available:
                newly_matched += 1
            ep["youtube"] = {
                "available": True,
                "videoId": match["videoId"],
                "url": f"https://www.youtube.com/watch?v={match['videoId']}",
                "videoTitle": match["title"],
                "publishedAt": match["publishedAt"],
                "durationSec": match.get("durationSec"),
            }
        else:
            ep["youtube"] = {
                "available": False,
                "videoId": None,
                "url": None,
                "videoTitle": None,
                "publishedAt": None,
            }

    db.setdefault("meta", {})
    db["meta"]["youtubeSyncedAt"] = datetime.now(timezone.utc).isoformat()
    db["meta"]["youtubeAvailableCount"] = matched_count

    DB_PATH.write_text(json.dumps(db, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"OK! Zsynchronizowano YouTube. Dostępne pełne odcinki: {matched_count}/{len(episodes)} (nowe: +{newly_matched})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
