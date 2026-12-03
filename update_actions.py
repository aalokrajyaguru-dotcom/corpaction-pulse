import json
import os
import re
from datetime import datetime, timedelta, timezone

from bse import BSE  # pip install -U bse

IST = timezone(timedelta(hours=5, minutes=30))
ACTIONS_PATH = "actions.json"


def normalize_company_key(name: str) -> str:
    cleaned = (name or "").lower()
    cleaned = re.sub(r"\b(limited|ltd|india|the|co|company|corp|corporation|pvt|private)\b", " ", cleaned)
    cleaned = re.sub(r"[^a-z0-9]+", "", cleaned)
    return cleaned


def map_category(purpose: str) -> str:
    p = (purpose or "").lower()
    if any(k in p for k in ["dividend", "interim", "final div", "special div"]):
        return "Dividend"
    if any(k in p for k in ["bonus", "split", "sub-division", "sub division", "stock split"]):
        return "Split / Bonus"
    if any(k in p for k in ["buyback", "buy-back", "ofs", "offer for sale", "delist"]):
        return "Buyback / OFS / Delisting"
    if any(k in p for k in ["demerger", "amalgamation", "merger", "scheme"]):
        return "Demerger / Merger"
    return "Corporate Action"


def build_dedup_key(company: str, category: str, ex_date: str, record_date: str) -> tuple:
    date_part = (ex_date or record_date or "").strip()
    return (normalize_company_key(company), category, date_part)


def parse_bse_row(row: dict, scrip_code: str) -> dict:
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


def load_actions_file(path: str) -> dict:
    if not os.path.exists(path):
        return {"updatedAt": "", "source_status": "", "deals": []}
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        return {"updatedAt": "", "source_status": "", "deals": []}
    if not isinstance(data.get("deals"), list):
        data["deals"] = []
    return data


def sync_bse_to_actions(scrip_codes: list[str], actions_path: str = ACTIONS_PATH) -> dict:
    payload = load_actions_file(actions_path)
    existing_deals = payload["deals"]

    seen_keys = {
        build_dedup_key(
            d.get("company", ""),
            d.get("category", "Corporate Action"),
            d.get("exDate", ""),
            d.get("recordDate", ""),
        )
        for d in existing_deals
        if isinstance(d, dict)
    }

    added = 0
    fetched_rows = []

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
                            fetched_rows.append(parse_bse_row(r, code))

        for item in fetched_rows:
            key = build_dedup_key(
                item["company"], item["category"], item["exDate"], item["recordDate"]
            )
            if key not in seen_keys:
                seen_keys.add(key)
                existing_deals.append(item)
                added += 1

        payload["updatedAt"] = datetime.now(IST).strftime("%Y-%m-%d %H:%M IST")
        payload["source_status"] = f"BSE sync ok (+{added} new, {len(existing_deals)} total deals)"
    except Exception as exc:
        # Preserve all existing deals untouched on any failure
        payload["source_status"] = f"BSE sync skipped ({type(exc).__name__}: {exc}); existing deals preserved"

    with open(actions_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)

    return payload


if __name__ == "__main__":
    # Pass BSE scrip codes (e.g., "532540" for TCS) or symbols (e.g., "infy")
    sample_scrips = ["532540", "infy"]
    result = sync_bse_to_actions(sample_scrips)
    print(result["source_status"])
