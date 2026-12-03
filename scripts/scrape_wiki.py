#!/usr/bin/env python3
"""
Pobiera kompletną listę odcinków serialu "Świat według Kiepskich"
z polskiej Wikipedii (przez oficjalne MediaWiki API) i zapisuje ją do episodes.json.
Zachowuje istniejące powiązania z YouTube, jeśli plik episodes.json już istnieje.
"""

from __future__ import annotations

import json
import re
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests
from bs4 import BeautifulSoup, Tag

WIKI_API = "https://pl.wikipedia.org/w/api.php"
WIKI_PAGE = "Lista odcinków serialu Świat według Kiepskich"
OUTPUT_PATH = Path(__file__).resolve().parent.parent / "episodes.json"
USER_AGENT = "KiepskomierzPWA/1.0 (https://github.com/kiepskomierz; personal-episode-tracker)"

MONTHS_PL = {
    "stycznia": "01",
    "lutego": "02",
    "marca": "03",
    "kwietnia": "04",
    "maja": "05",
    "czerwca": "06",
    "lipca": "07",
    "sierpnia": "08",
    "września": "09",
    "października": "10",
    "listopada": "11",
    "grudnia": "12",
}


def normalize_key(text: str) -> str:
    text = text.lower().replace("ł", "l")
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"[^a-z0-9]+", " ", text).strip()
    return text


def clean_cell_text(cell: Tag) -> str:
    clone = BeautifulSoup(str(cell), "html.parser")
    for tag in clone.select("sup.reference, style, script, .mw-editsection, .noprint"):
        tag.decompose()
    for br in clone.find_all("br"):
        br.replace_with(" ")
    text = clone.get_text(" ", strip=True)
    text = re.sub(r"\[\d+\]", "", text)
    text = re.sub(r"\[[a-z]\]", "", text)
    text = re.sub(r"\s+([.,;:!?])", r"\1", text)
    text = re.sub(r"\s{2,}", " ", text)
    return text.strip()


def parse_polish_date(raw: str) -> str:
    raw = raw.strip()
    if not raw or raw in {"–", "-", "—", "b.d."}:
        return ""
    # Already YYYY-MM-DD
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", raw)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    # DD.MM.YYYY
    m = re.search(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", raw)
    if m:
        return f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
    # DD miesiąca YYYY
    m = re.search(r"(\d{1,2})\s+([a-ząćęłńóśźż]+)\s+(\d{4})", raw.lower())
    if m and m.group(2) in MONTHS_PL:
        return f"{m.group(3)}-{MONTHS_PL[m.group(2)]}-{int(m.group(1)):02d}"
    return raw


def expand_table_grid(table: Tag) -> list[list[dict[str, Any]]]:
    """Rozwija colspan i rowspan w tabeli HTML do regularnej siatki komórek."""
    rows = table.find_all("tr")
    grid: list[list[dict[str, Any]]] = []
    spans: dict[tuple[int, int], dict[str, Any]] = {}

    for r_idx, tr in enumerate(rows):
        cells = tr.find_all(["th", "td"], recursive=False)
        if not cells:
            continue
        row_out: list[dict[str, Any]] = []
        c_idx = 0

        def fill_existing_spans() -> None:
            nonlocal c_idx
            while (r_idx, c_idx) in spans:
                row_out.append(spans.pop((r_idx, c_idx)))
                c_idx += 1

        fill_existing_spans()
        for cell in cells:
            fill_existing_spans()
            rowspan = int(cell.get("rowspan", 1) or 1)
            colspan = int(cell.get("colspan", 1) or 1)
            entry = {
                "tag": cell.name,
                "text": clean_cell_text(cell),
                "colspan": colspan,
                "rowspan": rowspan,
                "raw_cells_in_tr": len(cells),
            }
            for dc in range(colspan):
                row_out.append(entry)
                for dr in range(1, rowspan):
                    spans[(r_idx + dr, c_idx + dc)] = entry
            c_idx += colspan
        fill_existing_spans()
        grid.append(row_out)

    return grid


def detect_season_from_heading(heading_text: str, current_season: tuple[int, str]) -> tuple[int, str]:
    clean = re.sub(r"\[edytuj.*?\]", "", heading_text, flags=re.IGNORECASE).strip()
    low = clean.lower()

    if "pilota" in low:
        return (1, "Sezon 1")

    if "specjaln" in low or "dodatkow" in low:
        return (0, clean if len(clean) <= 40 else "Odcinki specjalne")

    m = re.search(r"(?:seria|sezon)\s+(\d+)", low)
    if m:
        num = int(m.group(1))
        return (num, f"Sezon {num}")

    # Np. "1999 (seria 1)" albo samo "Seria I"
    m_num = re.search(r"\b(\d{1,2})\b", low)
    if m_num and ("seria" in low or "sezon" in low):
        num = int(m_num.group(1))
        return (num, f"Sezon {num}")

    return current_season


def fetch_wiki_html(page_title: str) -> str:
    params = {
        "action": "parse",
        "page": page_title,
        "prop": "text",
        "format": "json",
        "formatversion": "2",
        "redirects": "1",
    }
    headers = {"User-Agent": USER_AGENT}
    resp = requests.get(WIKI_API, params=params, headers=headers, timeout=30)
    resp.raise_for_status()
    data = resp.json()
    if "error" in data:
        raise RuntimeError(f"MediaWiki API error: {data['error']}")
    return data["parse"]["text"]


def find_col_index(headers: list[str], patterns: list[str]) -> int | None:
    for idx, h in enumerate(headers):
        h_low = h.lower()
        for pat in patterns:
            if re.search(pat, h_low):
                return idx
    return None


def load_existing_youtube_map() -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], str | None]:
    if not OUTPUT_PATH.exists():
        return {}, {}, None
    try:
        old = json.loads(OUTPUT_PATH.read_text(encoding="utf-8"))
        by_id: dict[str, dict[str, Any]] = {}
        by_title: dict[str, dict[str, Any]] = {}
        for ep in old.get("episodes", []):
            yt = ep.get("youtube")
            if isinstance(yt, dict) and yt.get("videoId"):
                by_id[str(ep.get("id"))] = yt
                by_title[normalize_key(ep.get("title", ""))] = yt
        return by_id, by_title, old.get("meta", {}).get("youtubeSyncedAt")
    except Exception:
        return {}, {}, None


def parse_episodes(html: str) -> list[dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    episodes: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    special_counter = 0

    current_season: tuple[int, str] = (1, "Sezon 1")

    # Przechodzimy po nagłówkach i tabelach w kolejności dokumentu
    elements = soup.find_all(["h2", "h3", "h4", "table"])
    for el in elements:
        if el.name in {"h2", "h3", "h4"}:
            heading_text = clean_cell_text(el)
            if heading_text:
                current_season = detect_season_from_heading(heading_text, current_season)
            continue

        classes = el.get("class") or []
        if "wikitable" not in classes:
            continue

        grid = expand_table_grid(el)
        if len(grid) < 2:
            continue

        header_row = [c["text"] for c in grid[0]]
        header_joined = " ".join(header_row).lower()

        # Pomijamy tabelę "Przegląd serii" oraz tabele bez tytułu
        if "liczba odcink" in header_joined or "tytuł" not in header_joined:
            continue

        col_num = find_col_index(header_row, [r"^nr\b", r"^lp\b", r"numer", r"odc\."])
        col_title = find_col_index(header_row, [r"tytuł"])
        col_desc = find_col_index(header_row, [r"opis", r"streszczenie", r"fabuła"])
        col_date = find_col_index(header_row, [r"premiera", r"data", r"emisja"])
        col_season = find_col_index(header_row, [r"seria", r"sezon"])

        if col_title is None:
            continue

        for row in grid[1:]:
            # Sprawdź czy to wiersz z opisem pod odcinkiem (jedna szeroka komórka colspan)
            if (
                row
                and row[0]["raw_cells_in_tr"] == 1
                and row[0]["colspan"] >= max(2, len(header_row) - 1)
                and episodes
            ):
                desc_text = row[0]["text"]
                if desc_text and desc_text.lower() not in {"opis", "brak opisu"}:
                    if not episodes[-1]["description"]:
                        episodes[-1]["description"] = desc_text
                    elif desc_text not in episodes[-1]["description"]:
                        episodes[-1]["description"] += " " + desc_text
                continue

            # Pomijamy ewentualne powtórzone wiersze nagłówkowe
            if all(c["tag"] == "th" for c in row):
                continue

            if col_title >= len(row):
                continue

            title = row[col_title]["text"].strip()
            if not title or title.lower() in {"tytuł", "brak tytułu", "—", "–", "-"}:
                continue

            raw_num = row[col_num]["text"].strip() if (col_num is not None and col_num < len(row)) else ""
            raw_date = row[col_date]["text"].strip() if (col_date is not None and col_date < len(row)) else ""
            raw_desc = row[col_desc]["text"].strip() if (col_desc is not None and col_desc < len(row)) else ""

            season_num, season_label = current_season
            if col_season is not None and col_season < len(row):
                s_txt = row[col_season]["text"].strip()
                m_s = re.search(r"\d+", s_txt)
                if m_s:
                    season_num = int(m_s.group(0))
                    season_label = f"Sezon {season_num}"

            # Wyciągnięcie numeru odcinka (np. "123", "123 / 1", "S1", "—")
            m_ep = re.match(r"^(\d+)", raw_num)
            if m_ep and season_num > 0:
                ep_num: int | None = int(m_ep.group(1))
                ep_id = str(ep_num)
                num_label = str(ep_num)
            elif m_ep and season_num == 0:
                special_counter += 1
                ep_num = None
                ep_id = f"S{special_counter}"
                num_label = raw_num or ep_id
            else:
                special_counter += 1
                ep_num = None
                ep_id = f"S{special_counter}"
                num_label = raw_num if raw_num and raw_num not in {"—", "–", "-"} else ep_id

            # Zabezpieczenie przed duplikatem ID
            base_id = ep_id
            suffix = 2
            while ep_id in seen_ids:
                ep_id = f"{base_id}-{suffix}"
                suffix += 1
            seen_ids.add(ep_id)

            episodes.append(
                {
                    "id": ep_id,
                    "number": ep_num,
                    "numberLabel": num_label,
                    "season": season_num,
                    "seasonLabel": season_label,
                    "title": title,
                    "airDate": parse_polish_date(raw_date),
                    "description": raw_desc,
                    "youtube": {
                        "available": False,
                        "videoId": None,
                        "url": None,
                        "videoTitle": None,
                        "publishedAt": None,
                    },
                }
            )

    return episodes


def main() -> int:
    print(f"Pobieranie strony z Wikipedii: {WIKI_PAGE} ...")
    html = fetch_wiki_html(WIKI_PAGE)
    episodes = parse_episodes(html)

    if len(episodes) < 50:
        print(
            f"BŁĄD: Wykryto tylko {len(episodes)} odcinków. Struktura artykułu na Wikipedii mogła się zmienić.",
            file=sys.stderr,
        )
        return 1

    # Zachowaj dotychczasowe dopasowania YouTube
    yt_by_id, yt_by_title, prev_yt_sync = load_existing_youtube_map()
    preserved_yt = 0
    for ep in episodes:
        yt = yt_by_id.get(ep["id"]) or yt_by_title.get(normalize_key(ep["title"]))
        if yt:
            ep["youtube"] = yt
            if yt.get("available"):
                preserved_yt += 1

    missing_desc = sum(1 for e in episodes if not e["description"])
    missing_date = sum(1 for e in episodes if not e["airDate"])
    seasons = sorted({e["season"] for e in episodes})

    payload = {
        "meta": {
            "isPlaceholder": False,
            "source": f"https://pl.wikipedia.org/wiki/{WIKI_PAGE.replace(' ', '_')}",
            "wikiUpdatedAt": datetime.now(timezone.utc).isoformat(),
            "youtubeSyncedAt": prev_yt_sync,
            "totalEpisodes": len(episodes),
            "seasonsCount": len([s for s in seasons if s > 0]),
            "youtubeAvailableCount": preserved_yt,
            "missingDescriptionsCount": missing_desc,
        },
        "episodes": episodes,
    }

    OUTPUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"OK! Zapisano {len(episodes)} odcinków do {OUTPUT_PATH}")
    print(f"  - Sezony: {len([s for s in seasons if s > 0])} (+ specjalne: {sum(1 for e in episodes if e['season'] == 0)})")
    print(f"  - Odcinki bez opisu na Wikipedii: {missing_desc}")
    print(f"  - Odcinki bez daty emisji: {missing_date}")
    print(f"  - Zachowane linki YouTube: {preserved_yt}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
