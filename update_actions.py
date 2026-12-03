from datetime import datetime, timedelta, timezone
import json
import os
import re

from bse import BSE  # pip install -U bse

IST = timezone(timedelta(hours=5, minutes=30))
ACTIONS_PATH = "actions.json"
SCRIPS_FILE = "bse_scrips.json"  # Optional list of scrip codes/symbols

# Keep events from this date onward (adjust if you want a narrower window)
MIN_KEEP_DATE = datetime(2025, 1, 1).date()

# Add or remove BSE scrip codes here as needed
DEFAULT_SCRIPS = [
    "505192",  # SML Mahindra Ltd
    "532540",  # TCS
]


def is_dividend(text: str) -> bool:
    t = (text or "").lower()
    return bool(re.search(r"\b(dividend|div\.?|interim\s*div|final\s*div|special\s*div)\b", t))


def parse_loose_date(date_str: str):
    if not date_str:
        return None
    s = str(date_str).strip()
    formats = [
        "%d %b %Y",
        "%d-%b-%Y",
        "%d/%m/%Y",
        "%Y-%m-%d",
        "%d-%m-%Y",
        "%b %d, %Y",
    ]
    for fmt in formats:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def map_category(purpose: str):
    p = (purpose or "").strip()
    low = p.lower()

    if is_dividend(low):
        return None

    # Rights & Preferential issues (including warrants / QIP / preference shares)
    if re.search(
        r"\b(rights?|right\s+issue|rights\s+issue|preferential|preference|warrants?|qip)\b",
        low,
    ):
        return "Rights / Preference"

    # Buyback / OFS / Delisting
    if re.search(r"\b(buy\s*-?\s*back|offer\s+for\s+sale|ofs|delist\w*)\b", low):
        return "Buyback / OFS / Delisting"

    # Demerger / Spin-off / Merger / Scheme
    if re.search(
        r"\b(demerger|spin\s*-?\s*off|spinoff|amalgamation|merger|scheme\s+of\s+arrangement)\b",
        low,
    ):
        return "Demerger / Spin-off"

    # Bonus / Split
    if re.search(r"\b(bonus|split|sub\s*-?\s*division|stock\s+split)\b", low):
        return "Split / Bonus"

    return "Corporate Action"


def should_keep_deal(purpose_or_summary: str, ex_date: str = "", record_date: str = "", category: str = "") -> bool:
    if is_dividend(category) or is_dividend(purpose_or_summary):
        return False

    effective_date = parse_loose_date(ex_date) or parse_loose_date(record_date)
    if effective_date and effective_date < MIN_KEEP_DATE:
        return False

    return True


def normalize_company_key(name: str) -> str:
    cleaned = (name or "").lower()
    cleaned = re.sub(
        r"\b(limited|ltd|india|the|co|company|corp|corporation|pvt|private)\b",
        " ",
        cleaned,
    )
    cleaned = re.sub(r"[^a-z0-9]+", "", cleaned)
    return cleaned


def build_dedup_key(company: str, category: str, ex_date: str, record_date: str) -> tuple:
    date_part = (ex_date or record_date or "").strip()
    return (normalize_company_key(company), category, date_part)


def parse_bse_row(row: dict, scrip_code: str):
    company = (
        row.get("long_name")
        or row.get("short_name")
        or row.get("SCRIP_NAME")
        or str(scrip_code)
    ).strip()
    symbol = (row.get("short_name") or str(scrip_code)).strip()
    purpose = (row.get("Purpose") or row.get("purpose") or "").strip()
    ex_date = (row.get("Ex_date") or row.get("exDate") or "").strip()
    record_date = (row.get("RD_Date") or row.get("recordDate") or "").strip()
    payment_date = (row.get("payment_date") or "").strip()

    category = map_category(purpose)
    if not category:
        return None

    if not should_keep_deal(purpose, ex_date=ex_date, record_date=record_date, category=category):
        return None

    slug_date = re.sub(r"[^0-9a-zA-Z]+", "", ex_date or record_date or "undated")
    deal_id = f"bse-{scrip_code}-{slug_date}-{re.sub(r'[^a-z0-9]+', '-', category.lower()).strip('-')}"

    summary_bits = [purpose] if purpose else [category]
    if ex_date:
        summary_bits.append(f"Ex-Date: {ex_date}")
    if record_date:
        summary_bits.append(f"Record Date: {record_date}")
    if payment_date:
        summary_bits.append(f"Payment Date: {payment_date}")

    return {
        "id": deal_id,
        "company": company,
        "ticker": f"BSE:{symbol} ({scrip_code})",
        "category": category,
        "exDate": ex_date,
        "recordDate": record_date,
        "summary": " | ".join(summary_bits),
        "playbook": "",
        "watchlist": False,
        "clauses": [],
        "fullFilingDocument": "",
        "source": "BSE",
    }


def clean_existing_deals(deals: list) -> tuple[list, int]:
    cleaned = []
    removed = 0
    for d in deals:
        if not isinstance(d, dict):
            continue

        raw_cat = (d.get("category") or "").strip()
        summary = (d.get("summary") or "").strip()
        ex_date = (d.get("exDate") or "").strip()
        record_date = (d.get("recordDate") or "").strip()

        if not should_keep_deal(summary, ex_date=ex_date, record_date=record_date, category=raw_cat):
            removed += 1
            continue

        remapped = map_category(f"{raw_cat} {summary}")
        if not remapped:
            removed += 1
            continue

        d["category"] = remapped
        cleaned.append(d)

    return cleaned, removed


def load_actions_file(path: str) -> dict:
    if not os.path.exists(path):
        return {"updatedAt": "", "lastUpdated": "", "updated_at": "", "source_status": "", "deals": []}
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        return {"updatedAt": "", "lastUpdated": "", "updated_at": "", "source_status": "", "deals": []}
    if not isinstance(data.get("deals"), list):
        data["deals"] = []
    return data


def get_scrip_list() -> list[str]:
    env_scrips = os.environ.get("BSE_SCRIPS", "").strip()
    if env_scrips:
        return [s.strip() for s in env_scrips.split(",") if s.strip()]

    if os.path.exists(SCRIPS_FILE):
        try:
            with open(SCRIPS_FILE, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, list):
                cleaned = [str(s).strip() for s in loaded if str(s).strip()]
                if cleaned:
                    return cleaned
        except Exception:
            pass

    return DEFAULT_SCRIPS


def stamp_time(payload: dict, now_str: str) -> None:
    payload["updatedAt"] = now_str
    payload["lastUpdated"] = now_str
    payload["updated_at"] = now_str


def sync_bse_to_actions(scrip_codes: list[str], actions_path: str = ACTIONS_PATH) -> dict:
    payload = load_actions_file(actions_path)
    now_str = datetime.now(IST).strftime("%Y-%m-%d %H:%M IST")

    existing_deals, removed_count = clean_existing_deals(payload["deals"])

    seen_keys = {
        build_dedup_key(
            d.get("company", ""),
            d.get("category", "Corporate Action"),
            d.get("exDate", ""),
            d.get("recordDate", ""),
        )
        for d in existing_deals
    }

    added = 0
    fetched_items = []

    try:
        with BSE(download_folder="./") as bse:
            for raw_code in scrip_codes:
                code = str(raw_code).strip()
                if not code:
                    continue
                if not code.isdigit():
                    resolved = bse.getScripCode(code)
                    if not resolved:
                        continue
                    code = str(resolved).strip()

                rows = bse.actions(scripcode=code)
                if isinstance(rows, list):
                    for r in rows:
                        if isinstance(r, dict):
                            item = parse_bse_row(r, code)
                            if item:
                                fetched_items.append(item)

        for item in fetched_items:
            key = build_dedup_key(
                item["company"], item["category"], item["exDate"], item["recordDate"]
            )
            if key not in seen_keys:
                seen_keys.add(key)
                existing_deals.append(item)
                added += 1

        payload["deals"] = existing_deals
        stamp_time(payload, now_str)
        payload["source_status"] = (
            f"BSE sync ok (+{added} new, -{removed_count} removed, {len(existing_deals)} total deals)"
        )
    except Exception as exc:
        payload["deals"] = existing_deals
        stamp_time(payload, now_str)
        payload["source_status"] = (
            f"BSE sync skipped ({type(exc).__name__}: {exc}); existing deals preserved"
        )

    with open(actions_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)

    return payload


if __name__ == "__main__":
    result = sync_bse_to_actions(get_scrip_list())
    print(result["source_status"], "|", result["updatedAt"])
