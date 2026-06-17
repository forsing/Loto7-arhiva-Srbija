#!/usr/bin/env python3


"""
Preuzimanje arhive Srbija Loto 7/39 sa lutrija.rs 


Izvor: https://www.lutrija.rs/Results (igra LOTO, gameNo=1)
Loto 7/39 (rez01) + Loto+ (rez02) za isto kolo/datum. Bez Džokera.

  
  prvi put
  python fetch_loto7_rs.py --init          # puna arhiva od 2012
  --init skida celu arhivu od 2012
  

  posle izvlačenja (utorak/petak) — redovna dopuna
  python fetch_loto7_rs.py                 # dopuna (tekuci + prethodni mesec)
  

Izlaz: results.csv (Loto + Loto+ po kolu).
"""



from __future__ import annotations

import csv
import re
import sys
import time
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Iterable, NamedTuple

import requests
from requests import RequestException

RESULTS_CSV = Path(__file__).parent / "results.csv"
BASE_URL = "https://www.lutrija.rs"
SEARCH_URL = f"{BASE_URL}/Component/ComponentLotteryDrawsResults"
RESULTS_PAGE = f"{BASE_URL}/Results"

GAME_NO = 1
SEARCH_TYPE_LOTO = "1"
SEARCH_BY_DATE = "2"
SEARCH_BY_DRAW = "1"

FIRST_YEAR = 2012
NUMBER_MIN, NUMBER_MAX = 1, 39
PICK_SIZE = 7
REQUEST_PAUSE_SEC = 0.3

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
}

TITLE_RE = re.compile(
    r"Извештај за (?P<no>\d+)\. коло\s*(?:-\s*(?:датум извлачења\s*)?)?"
    r"(?P<dd>\d{2})\.(?P<mm>\d{2})\.(?P<yyyy>\d{4})",
    re.UNICODE,
)
LINK_RE = re.compile(
    r"/Results\?drawNo=(\d+)&(?:amp;)?gameNo=1&(?:amp;)?drawYear=(\d+)",
    re.UNICODE,
)
NUM_RE = re.compile(r'Rez_Brojevi_Txt(?:_Gray)?">(\d+)<', re.UNICODE)
TOKEN_RE = re.compile(
    r'name="__RequestVerificationToken" type="hidden" value="([^"]+)"',
)


class DrawKey(NamedTuple):
    draw_year: int
    draw_no: int


@dataclass(frozen=True)
class Draw:
    draw_no: int
    draw_year: int
    draw_date: str  # YYYY-MM-DD
    numbers: tuple[int, int, int, int, int, int, int]
    plus_numbers: tuple[int, ...]  # prazno ako nema Loto+ za to kolo

    @property
    def key(self) -> DrawKey:
        return DrawKey(self.draw_year, self.draw_no)


CSV_FIELDS = [
    "draw_no",
    "draw_year",
    "date",
    "Num1",
    "Num2",
    "Num3",
    "Num4",
    "Num5",
    "Num6",
    "Num7",
]


def draw_to_csv_rows(d: Draw) -> list[dict]:
    """Jedan red Loto: ispod njega Loto+ (ako postoji)."""
    base = {"draw_no": d.draw_no, "draw_year": d.draw_year, "date": d.draw_date}
    rows = []
    loto_row = dict(base)
    for i, n in enumerate(d.numbers, start=1):
        loto_row[f"Num{i}"] = n
    rows.append(loto_row)
    if len(d.plus_numbers) == PICK_SIZE:
        plus_row = dict(base)
        for i, n in enumerate(d.plus_numbers, start=1):
            plus_row[f"Num{i}"] = n
        rows.append(plus_row)
    return rows


def validate_numbers(nums: Iterable[int]) -> tuple[bool, str]:
    vals = list(nums)
    if len(vals) != PICK_SIZE:
        return False, f"ocekivano {PICK_SIZE} brojeva, dobijeno {len(vals)}"
    if len(set(vals)) != PICK_SIZE:
        return False, f"duplikati: {vals}"
    if not all(NUMBER_MIN <= n <= NUMBER_MAX for n in vals):
        return False, f"broj van opsega {NUMBER_MIN}-{NUMBER_MAX}: {vals}"
    return True, ""


def parse_numbers_after_marker(html_chunk: str, marker: str) -> list[int] | None:
    idx = html_chunk.find(marker)
    if idx < 0:
        return None
    chunk = html_chunk[idx : idx + 2500]
    nums = [int(x) for x in NUM_RE.findall(chunk)]
    if len(nums) < PICK_SIZE:
        return None
    return nums[:PICK_SIZE]


def parse_loto7_main_numbers(html_chunk: str) -> list[int] | None:
    """7 brojeva Loto 7/39 posle rez01.png."""
    return parse_numbers_after_marker(html_chunk, "rez01.png")


def parse_lotoplus_numbers(html_chunk: str) -> list[int] | None:
    """7 brojeva Loto+ posle rez02.png."""
    return parse_numbers_after_marker(html_chunk, "rez02.png")


def parse_draw_page(html: str, draw_no: int, draw_year: int) -> Draw | None:
    """Parsira stranicu; bira sekciju sa brojevima gde kolo i godina odgovaraju URL-u."""
    marker = f"Извештај за {draw_no}. коло"
    section: str | None = None
    m = None
    start = 0
    while start < len(html):
        idx = html.find(marker, start)
        if idx < 0:
            break
        chunk = html[idx : idx + 8000]
        hit = TITLE_RE.search(chunk)
        if hit:
            page_no = int(hit.group("no"))
            page_year = int(hit.group("yyyy"))
            if page_no == draw_no and page_year == draw_year:
                nums_try = parse_loto7_main_numbers(chunk)
                ok, _ = validate_numbers(nums_try) if nums_try else (False, "")
                if ok:
                    section = chunk
                    m = hit
                    break
        start = idx + 1
    if section is None or m is None:
        return None

    draw_no = int(m.group("no"))
    draw_year = int(m.group("yyyy"))
    try:
        iso = date(
            int(m.group("yyyy")),
            int(m.group("mm")),
            int(m.group("dd")),
        ).isoformat()
    except ValueError:
        return None

    nums = parse_loto7_main_numbers(section)
    if nums is None:
        return None
    ok, reason = validate_numbers(nums)
    if not ok:
        print(f"  UPOZ: kolo {draw_year}/{draw_no} ({iso}) Loto — {reason}", file=sys.stderr)
        return None

    plus_nums = parse_lotoplus_numbers(section)
    plus_tuple: tuple[int, ...] = ()
    if plus_nums is not None:
        ok_plus, reason_plus = validate_numbers(plus_nums)
        if not ok_plus:
            print(f"  UPOZ: kolo {draw_year}/{draw_no} ({iso}) Loto+ — {reason_plus}", file=sys.stderr)
        else:
            plus_tuple = tuple(plus_nums)  # type: ignore[assignment]

    return Draw(
        draw_no,
        draw_year,
        iso,
        tuple(nums),  # type: ignore[arg-type]
        plus_tuple,  # type: ignore[arg-type]
    )


class LutrijaClient:
    def __init__(self) -> None:
        self.session = requests.Session()
        self.session.headers.update(HEADERS)

    def _get_token(self) -> str:
        resp = self.session.get(RESULTS_PAGE, timeout=45)
        resp.raise_for_status()
        m = TOKEN_RE.search(resp.text)
        if not m:
            raise RuntimeError("Nije pronadjen __RequestVerificationToken na /Results")
        return m.group(1)

    def _post_search(self, data: dict[str, str]) -> str:
        payload = {"__RequestVerificationToken": self._get_token(), **data}
        resp = self.session.post(SEARCH_URL, data=payload, timeout=60)
        resp.raise_for_status()
        time.sleep(REQUEST_PAUSE_SEC)
        return resp.text

    def search_month(self, year: int, month: int) -> list[DrawKey]:
        last_day = monthrange(year, month)[1]
        html = self._post_search(
            {
                "SelectedRSearchType": SEARCH_TYPE_LOTO,
                "SelectedRSearchBy": SEARCH_BY_DATE,
                "FromDate": f"01.{month:02d}.{year}. 00:00:00",
                "ToDate": f"{last_day:02d}.{month:02d}.{year}. 00:00:00",
            }
        )
        keys = [DrawKey(int(y), int(n)) for n, y in LINK_RE.findall(html)]
        return list(dict.fromkeys(keys))

    def fetch_draw(self, key: DrawKey) -> Draw | None:
        url = f"{BASE_URL}/Results?drawNo={key.draw_no}&gameNo={GAME_NO}&drawYear={key.draw_year}"
        resp = self.session.get(url, timeout=45)
        resp.raise_for_status()
        time.sleep(REQUEST_PAUSE_SEC)
        return parse_draw_page(resp.text, key.draw_no, key.draw_year)

    def fetch_latest_on_homepage(self) -> Draw | None:
        resp = self.session.get(RESULTS_PAGE, timeout=45)
        resp.raise_for_status()
        m = re.search(
            r"resultsModel\s*=\s*\{[^}]*\"DrawNo\":(\d+)[^}]*\"DrawYear\":(\d+)",
            resp.text,
        )
        if not m:
            return None
        draw_no, draw_year = int(m.group(1)), int(m.group(2))
        return parse_draw_page(resp.text, draw_no, draw_year)


def _read_number_tuple(row: dict) -> tuple[int, ...]:
    vals: list[int] = []
    for i in range(1, 8):
        raw = row.get(f"Num{i}", "").strip()
        if not raw:
            return ()
        vals.append(int(raw))
    return tuple(vals)


def _row_draw_key(row: dict) -> DrawKey | None:
    try:
        return DrawKey(int(row["draw_year"]), int(row["draw_no"]))
    except (KeyError, ValueError):
        return None


def load_existing_draws(csv_path: Path) -> dict[DrawKey, Draw]:
    if not csv_path.exists():
        return {}
    out: dict[DrawKey, Draw] = {}
    with csv_path.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    i = 0
    while i < len(rows):
        row = rows[i]
        key = _row_draw_key(row)
        nums = _read_number_tuple(row)
        if key is None or len(nums) != PICK_SIZE:
            i += 1
            continue
        # stari format: PlusNum u istom redu
        plus = _read_number_tuple_legacy(row)
        if plus:
            out[key] = Draw(
                key.draw_no, key.draw_year, row.get("date", ""),
                nums,  # type: ignore[arg-type]
                plus,  # type: ignore[arg-type]
            )
            i += 1
            continue
        # novi format: sledeći red = Loto+ (isti draw_no/year)
        plus_tuple: tuple[int, ...] = ()
        if i + 1 < len(rows):
            nxt = rows[i + 1]
            if _row_draw_key(nxt) == key:
                p = _read_number_tuple(nxt)
                if len(p) == PICK_SIZE:
                    plus_tuple = p
                    i += 1
        out[key] = Draw(
            key.draw_no, key.draw_year, row.get("date", ""),
            nums,  # type: ignore[arg-type]
            plus_tuple,  # type: ignore[arg-type]
        )
        i += 1
    return out


def _read_number_tuple_legacy(row: dict) -> tuple[int, ...]:
    vals: list[int] = []
    for i in range(1, 8):
        raw = row.get(f"PlusNum{i}", "").strip()
        if not raw:
            return ()
        vals.append(int(raw))
    return tuple(vals)


def keys_missing_plus(draws: dict[DrawKey, Draw]) -> set[DrawKey]:
    return {k for k, d in draws.items() if len(d.plus_numbers) != PICK_SIZE}


def keys_invalid(draws: dict[DrawKey, Draw]) -> set[DrawKey]:
    bad: set[DrawKey] = set()
    for k, d in draws.items():
        if not d.draw_date or int(d.draw_date[:4]) != d.draw_year:
            bad.add(k)
    return bad


def clean_invalid_csv(csv_path: Path = RESULTS_CSV) -> int:
    """Ukloni kola gde draw_year ne odgovara godini iz date."""
    draws = load_existing_draws(csv_path)
    bad = keys_invalid(draws)
    if not bad:
        return 0
    for k in bad:
        del draws[k]
    sorted_draws = sorted(
        draws.values(),
        key=lambda d: (d.draw_date, d.draw_year, d.draw_no),
    )
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for d in sorted_draws:
            for row in draw_to_csv_rows(d):
                writer.writerow(row)
    return len(bad)


def iter_months(start: date, end: date) -> Iterable[tuple[int, int]]:
    y, m = start.year, start.month
    while (y, m) <= (end.year, end.month):
        yield y, m
        m += 1
        if m > 12:
            m = 1
            y += 1


def discover_keys(client: LutrijaClient, start: date, end: date) -> list[DrawKey]:
    keys: list[DrawKey] = []
    seen: set[DrawKey] = set()
    for year, month in iter_months(start, end):
        print(f"  Pretraga {month:02d}.{year}...")
        try:
            month_keys = client.search_month(year, month)
        except RequestException as exc:
            print(f"  UPOZ: {month:02d}.{year} — {exc}", file=sys.stderr)
            continue
        for key in month_keys:
            if key not in seen:
                seen.add(key)
                keys.append(key)
    return keys


def fetch_new_draws(init: bool = False, repair: bool = False) -> list[Draw]:
    client = LutrijaClient()
    existing_draws = load_existing_draws(RESULTS_CSV)
    invalid = keys_invalid(existing_draws)
    existing = set(existing_draws) - invalid
    missing_plus = keys_missing_plus(existing_draws)
    today = date.today()

    if init or repair:
        start = date(FIRST_YEAR, 1, 1)
        keys = discover_keys(client, start, today)
    else:
        keys: list[DrawKey] = []
        # tekuca + prethodni mesec
        if today.month == 1:
            months = [(today.year - 1, 12), (today.year, 1)]
        else:
            months = [(today.year, today.month - 1), (today.year, today.month)]
        seen: set[DrawKey] = set()
        for y, m in months:
            print(f"  Pretraga {m:02d}.{y}...")
            try:
                for key in client.search_month(y, m):
                    if key not in seen:
                        seen.add(key)
                        keys.append(key)
            except RequestException as exc:
                print(f"  UPOZ: {m:02d}.{y} — {exc}", file=sys.stderr)
        try:
            latest = client.fetch_latest_on_homepage()
            if latest and latest.key not in seen:
                keys.append(latest.key)
        except RequestException as exc:
            print(f"  UPOZ: pocetna strana — {exc}", file=sys.stderr)

    new_draws: list[Draw] = []
    seen_draw: set[DrawKey] = set()
    pending = [
        k for k in dict.fromkeys(keys)
        if k not in existing or k in missing_plus
    ]
    print(f"  Novih kola za preuzimanje: {len(pending)}")

    for i, key in enumerate(pending, start=1):
        if i % 25 == 0 or i == len(pending):
            print(f"  Preuzimanje {i}/{len(pending)}...")
        try:
            draw = client.fetch_draw(key)
        except RequestException as exc:
            print(f"  UPOZ: kolo {key.draw_year}/{key.draw_no} — {exc}", file=sys.stderr)
            continue
        if draw is not None and draw.key not in seen_draw:
            seen_draw.add(draw.key)
            new_draws.append(draw)

    return new_draws


def write_draws(new_draws: list[Draw]) -> None:
    merged = load_existing_draws(RESULTS_CSV)
    for draw in new_draws:
        merged[draw.key] = draw
    for k in keys_invalid(merged):
        del merged[k]

    sorted_draws = sorted(
        merged.values(),
        key=lambda d: (d.draw_date, d.draw_year, d.draw_no),
    )
    RESULTS_CSV.parent.mkdir(parents=True, exist_ok=True)
    with RESULTS_CSV.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for d in sorted_draws:
            for row in draw_to_csv_rows(d):
                writer.writerow(row)


def summarize_csv(csv_path: Path = RESULTS_CSV) -> tuple[int, int]:
    """Broj kola i redova u CSV (Loto + Loto+)."""
    draws = load_existing_draws(csv_path)
    n_rows = sum(len(draw_to_csv_rows(d)) for d in draws.values())
    return len(draws), n_rows


def main() -> int:
    init = "--init" in sys.argv
    repair = "--repair" in sys.argv
    if init and repair:
        print("Koristi --init ILI --repair, ne oba.", file=sys.stderr)
        return 1
    if repair:
        mode = "popravka (faleca kola)"
    elif init:
        mode = "puna arhiva"
    else:
        mode = "dopuna"
    print(f"Preuzimanje RS Loto 7/39 ({mode}) -> {RESULTS_CSV.name}...")

    removed = clean_invalid_csv()
    if removed:
        print(f"  Uklonjeno {removed} losih kola iz {RESULTS_CSV.name}.")

    try:
        new_draws = fetch_new_draws(init=init, repair=repair)
    except Exception as exc:
        print(f"Greska: {exc}", file=sys.stderr)
        return 1

    if new_draws:
        print(f"  Pronadjeno {len(new_draws)} novih kola.")
        shown = sorted(new_draws, key=lambda x: (x.draw_date, x.draw_year, x.draw_no))
        for d in shown[:5]:
            nums = " ".join(f"{n:02d}" for n in d.numbers)
            plus = " ".join(f"{n:02d}" for n in d.plus_numbers)
            print(f"    {d.draw_date} kolo {d.draw_no}/{d.draw_year}: Loto {nums} | Loto+ {plus}")
        if len(new_draws) > 5:
            print(f"    ... i jos {len(new_draws) - 5}")
        write_draws(new_draws)
        n_kola, n_rows = summarize_csv()
        print(f"  Upisano u {RESULTS_CSV.name}: {n_kola} kola, {n_rows} redova (Loto + Loto+).")
    else:
        print("  Nema novih kola.")
        if RESULTS_CSV.exists():
            n_kola, n_rows = summarize_csv()
            print(f"  {RESULTS_CSV.name}: {n_kola} kola, {n_rows} redova.")

    return 0


if __name__ == "__main__":
    sys.exit(main())



"""
python fetch_loto7_rs.py --init
Preuzimanje RS Loto 7/39 (puna arhiva) -> results.csv...
  Pretraga 01.2012...
  Pretraga 02.2012...
  Pretraga 03.2012...
  ...
  Pretraga 04.2026...
  Pretraga 05.2026...
  Pretraga 06.2026...

  Upisano u results.csv: 1504 kola, 3008 redova (Loto + Loto+).





python fetch_loto7_rs.py  
Preuzimanje RS Loto 7/39 (dopuna) -> results.csv...
  Pretraga 05.2026...
  Pretraga 06.2026...
  Novih kola za preuzimanje: 1
  Preuzimanje 1/1...
  Nema novih kola.
  results.csv: 1504 kola, 3008 redova.
"""



"""
lutrija.rs pretraga po mesecu → lista kola
    → GET stranica svakog kola
    → rez01 = Loto, rez02 = Loto+
    → upis u results.csv

dopuna
2 meseca + početna strana (~15 kola)

--init
mesečno 2012→danas + svako kolo 


Prednosti: 
zvaničan izvor, Loto+Loto+, validacija 1-39, deduplikacija po draw_year/draw_no.

Slabosti:
(--init = hiljade HTTP zahteva, pauza 0.3 s)
dopuna ne vidi starije od 2 meseca — za punu istoriju mora --init
zavisi od HTML strukture sajta (ako promene layout, parser puca)

Preporuka
--init jednom — da napuni celu arhivu.
Posle utorka i petka — obična dopuna.



python fetch_loto7_rs.py --repair
--repair — skida samo kola koja fale (bez punog --init)
"""



"""
Lutrija 3008 kombinacija (1504 parova-kola) 06.01.2012.- 16.06.2026. kolo 48
nije cela arhiva — nedostaje 1626 kombinacija  

cela arhiva ima 4634 izvlacenja-kombinacije 30.07.1985.- 16.06.2026. kolo 48
MOJ CSV loto7_4634_k48.csv
"""
