from datetime import datetime, timedelta, timezone
import inspect
import json
import os
import re
import urllib.parse

import requests

try:
    from bse import BSE
    HAS_BSE = True
except ImportError:
    BSE = None
    HAS_BSE = False

IST = timezone(timedelta(hours=5, minutes=30))
now_ist = datetime.now(IST)
today_ist = now_ist.date()

ACTIONS_PATH = "actions.json"

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

BSE_HEADERS = {
    "User-Agent": BROWSER_UA,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.bseindia.com/corporates/corporate_act",
    "Origin": "https://www.bseindia.com",
}

NSE_HEADERS = {
    "User-Agent": BROWSER_UA,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com/companies-listing/corporate-filings-actions",
}


def is_dividend(text):
    t = (text or "").lower()
    return bool(re.search(r"\b(dividend|div\.?|interim\s*div|final\s*div|special\s*div)\b", t))


def parse_loose_date(date_str):
    if not date_str:
        return None
    s = str(date_str).strip()
    if s in ("-", "N/A", "TBA", "TBA (See PDF)", "None", "null"):
        return None
    s = s.split("T")[0].strip()
    formats = (
        "%Y-%m-%d",
        "%d %b %Y",
        "%d-%b-%Y",
        "%d/%m/%Y",
        "%d-%m-%Y",
        "%b %d, %Y",
        "%d %B %Y",
        "%d-%B-%Y",
        "%Y%m%d",
    )
    for fmt in formats:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def map_category(text):
    low = (text or "").strip().lower()
    if not low or is_dividend(low):
        return None

    if re.search(
        r"\b(rights?|right\s+issue|rights\s+issue|rights?\s+entitlement|preferential|preference|warrants?|qip)\b",
        low,
    ):
        return "Rights / Preference"

    if re.search(r"\b(buy\s*-?\s*back|offer\s+for\s+sale|ofs|delist\w*)\b", low):
        return "Buyback / OFS / Delisting"

    if re.search(
        r"\b(demerger|spin\s*-?\s*off|spinoff|amalgamation|merger|scheme\s+of\s+arrangement|open\s+offer|takeover|acquisition)\b",
        low,
    ):
        return "Demerger / Spin-off"

    if re.search(r"\b(bonus|split|sub\s*-?\s*division|stock\s+split|consolidation)\b", low):
        return "Split / Bonus"

    return None


def is_active_not_expired(ex_date_str, rec_date_str, ann_date_str=""):
    rec_dt = parse_loose_date(rec_date_str)
    ex_dt = parse_loose_date(ex_date_str)

    # Strict rule: if Record Date is known and already passed before today, exclude it
    if rec_dt is not None:
        return rec_dt >= today_ist

    # If only Ex-Date is known and already passed before today, exclude it
    if ex_dt is not None:
        return ex_dt >= today_ist

    # For Reg 30 announcements with TBA Record Date, keep only recent (last 2 days)
    ann_dt = parse_loose_date(ann_date_str)
    if ann_dt is not None:
        return ann_dt >= (today_ist - timedelta(days=2))

    return False


def normalize_company_key(name):
    cleaned = (name or "").lower()
    cleaned = re.sub(
        r"\b(limited|ltd|india|the|co|company|corp|corporation|pvt|private)\b",
        " ",
        cleaned,
    )
    cleaned = re.sub(r"[^a-z0-9]+", "", cleaned)
    return cleaned


def build_dedup_key(company, category, ex_date, record_date):
    dt = parse_loose_date(record_date) or parse_loose_date(ex_date)
    date_part = dt.isoformat() if dt else (record_date or ex_date or "").strip()
    return (normalize_company_key(company), category, date_part)


def make_deal_obj(source, deal_id, company, ticker, category, ex_date, rec_date, summary, pdf_url):
    return {
        "id": deal_id,
        "company": company,
        "ticker": ticker,
        "category": category,
        "exDate": ex_date or "-",
        "recordDate": rec_date or "-",
        "summary": summary,
        "playbook": "Verify official exchange terms, T+1 cut-off, and eligibility in the filing link: " + pdf_url,
        "watchlist": "Confirm final dates, pricing, and regulatory approvals directly on BSE/NSE before acting.",
        "clauses": [
            {
                "original": source + " Filing (" + ticker + "): " + summary,
                "plain": "Category: " + category + ". Key Date: " + (rec_date or ex_date or "See PDF") + ". Open the official filing link to read signed terms.",
            }
        ],
        "fullFilingDocument": (
            "Company: " + company + "\n"
            "Exchange: " + ticker + "\n"
            "Category: " + category + "\n"
            "Ex-Date: " + (ex_date or "-") + "\n"
            "Record / Key Date: " + (rec_date or "-") + "\n"
            "Summary: " + summary + "\n"
            "Official Link: " + pdf_url
        ),
        "source": source,
    }


def fetch_nse_all():
    deals = []
    sess = requests.Session()
    sess.headers.update(NSE_HEADERS)
    sess.get("https://www.nseindia.com/companies-listing/corporate-filings-actions", timeout=15)

    from_s = today_ist.strftime("%d-%m-%Y")
    to_s = (today_ist + timedelta(days=45)).strftime("%d-%m-%Y")

    # 1. NSE Market-Wide Corporate Actions
    ca_url = "https://www.nseindia.com/api/corporates-corporateActions?index=equities&from_date=" + from_s + "&to_date=" + to_s
    r_ca = sess.get(ca_url, timeout=20)
    r_ca.raise_for_status()
    ca_rows = r_ca.json()

    if isinstance(ca_rows, list):
        for idx, row in enumerate(ca_rows):
            purpose = (row.get("subject") or "").strip()
            cat = map_category(purpose)
            if not cat:
                continue
            ex_str = (row.get("exDate") or "-").strip()
            rec_str = (row.get("recDate") or "-").strip()
            if rec_str in ("-", "") and ex_str not in ("-", ""):
                rec_str = ex_str
            if not is_active_not_expired(ex_str, rec_str):
                continue
            sym = (row.get("symbol") or "").strip()
            comp = (row.get("comp") or sym or "NSE Company").strip()
            link = "https://www.nseindia.com/get-quotes/equity?symbol=" + urllib.parse.quote(sym)
            summary = purpose + " | Ex-Date: " + ex_str + " | Record Date: " + rec_str
            deals.append(
                make_deal_obj(
                    "NSE",
                    "nse-ca-" + (sym.lower() or str(idx)) + "-" + rec_str,
                    comp,
                    "NSE: " + sym if sym else "NSE",
                    cat,
                    ex_str,
                    rec_str,
                    summary,
                    link,
                )
            )

    # 2. NSE Market-Wide Corporate Announcements (last 2 days for Buybacks, OFS, Rights, Pref, Demergers)
    ann_from = (today_ist - timedelta(days=2)).strftime("%d-%m-%Y")
    ann_url = "https://www.nseindia.com/api/corporate-announcements?index=equities&from_date=" + ann_from + "&to_date=" + from_s
    try:
        r_ann = sess.get(ann_url, timeout=20)
        if r_ann.status_code == 200:
            ann_rows = r_ann.json()
            if isinstance(ann_rows, list):
                for idx, row in enumerate(ann_rows):
                    desc = (row.get("desc") or "").strip()
                    txt = (row.get("attchmntText") or "").strip()
                    cat = map_category(desc + " " + txt)
                    if not cat or cat == "Split / Bonus":
                        continue
                    sym = (row.get("symbol") or "").strip()
                    comp = (row.get("sm_name") or sym or "NSE Company").strip()
                    ann_dt_str = (row.get("sort_date") or row.get("an_dt") or today_ist.isoformat())[:10]
                    pdf_url = (row.get("attchmntFile") or "").strip()
                    if not pdf_url:
                        pdf_url = "https://www.nseindia.com/companies-listing/corporate-filings-announcements?symbol=" + urllib.parse.quote(sym)
                    rec_match = re.search(r"record\s+date[^0-9]{0,20}(\d{1,2}[-/ ][A-Za-z]{3,9}[-/ ]202\d)", txt, re.I)
                    rec_label = rec_match.group(1) if rec_match else "TBA (See PDF)"
                    if not is_active_not_expired("", rec_label, ann_dt_str):
                        continue
                    seq = str(row.get("seq_id") or idx)
                    summary = (desc + ": " + txt).strip(": ")[:260]
                    deals.append(
                        make_deal_obj(
                            "NSE",
                            "nse-ann-" + (sym.lower() or str(idx)) + "-" + seq,
                            comp,
                            "NSE: " + sym if sym else "NSE",
                            cat,
                            ann_dt_str,
                            rec_label,
                            summary,
                            pdf_url,
                        )
                    )
    except Exception:
        pass

    return deals


def fetch_bse_all():
    deals = []

    # 1. Market-wide BSE Corporate Actions (using requests session or bse package)
    f_str = today_ist.strftime("%Y%m%d")
    t_str = (today_ist + timedelta(days=45)).strftime("%Y%m%d")
    ca_url = (
        "https://api.bseindia.com/BseIndiaAPI/api/DefaultData/w"
        "?scripcode=&Fdate=" + f_str + "&TDate=" + t_str +
        "&Purposecode=&ddlcategorys=E&ddlindustrys=&segment=0&strSearch=S"
    )

    ca_rows = []
    if HAS_BSE:
        with BSE(download_folder="./") as bse:
            # Try market-wide bse.actions() if scripcode is optional in installed bse version
            try:
                sig = inspect.signature(bse.actions)
                params = sig.parameters
                if "scripcode" in params and params["scripcode"].default is not inspect.Parameter.empty:
                    kwargs = {}
                    if "from_date" in params:
                        kwargs["from_date"] = today_ist
                    if "to_date" in params:
                        kwargs["to_date"] = today_ist + timedelta(days=45)
                    res = bse.actions(**kwargs)
                    if isinstance(res, list):
                        ca_rows = res
            except Exception:
                ca_rows = []

            # Fallback to direct DefaultData/w using requests if bse.actions didn't return market-wide rows
            if not ca_rows:
                try:
                    sess = getattr(bse, "session", None) or requests.Session()
                    r = sess.get(ca_url, headers=BSE_HEADERS, timeout=20)
                    if r.status_code == 200:
                        data = r.json()
                        if isinstance(data, list):
                            ca_rows = data
                except Exception:
                    pass

            for idx, row in enumerate(ca_rows):
                if not isinstance(row, dict):
                    continue
                purpose = (row.get("Purpose") or row.get("purpose") or "").strip()
                cat = map_category(purpose)
                if not cat:
                    continue
                comp = (row.get("long_name") or row.get("Long_Name") or row.get("short_name") or "").strip()
                sym = (row.get("short_name") or "").strip()
                scrip = str(row.get("scrip_code") or row.get("Scrip_code") or "").strip()
                ex_str = (row.get("Ex_date") or row.get("exdate") or "-").strip()
                rec_str = (row.get("RD_Date") or row.get("BCRD_FROM") or ex_str or "-").strip()
                if not is_active_not_expired(ex_str, rec_str):
                    continue
                if not comp:
                    comp = "BSE Scrip " + scrip
                ticker = ("BSE: " + sym + " (" + scrip + ")") if sym and scrip else ("BSE: " + (scrip or sym))
                pdf_url = "https://www.bseindia.com/corporates/corporate_act"
                summary = purpose + " | Ex-Date: " + ex_str + " | Record Date: " + rec_str
                deals.append(
                    make_deal_obj(
                        "BSE",
                        "bse-ca-" + (scrip or str(idx)) + "-" + rec_str.replace(" ", ""),
                        comp,
                        ticker,
                        cat,
                        ex_str,
                        rec_str,
                        summary,
                        pdf_url,
                    )
                )

            # 2. Market-wide BSE Corporate Announcements (first 5 pages for Buybacks, OFS, Rights, Pref, Demergers)
            for page in range(1, 6):
                try:
                    res = bse.announcements(page_no=page)
                except TypeError:
                    break
                except Exception:
                    break
                table = res.get("Table") if isinstance(res, dict) else None
                if not table:
                    break
                for idx, row in enumerate(table):
                    subj = (row.get("NEWSSUB") or row.get("HEADLINE") or "").strip()
                    cat = map_category(subj)
                    if not cat or cat == "Split / Bonus":
                        continue
                    comp = (row.get("SLONGNAME") or "").strip()
                    scrip = str(row.get("SCRIP_CD") or "").strip()
                    dt_raw = (row.get("NEWS_DT") or row.get("DT_TM") or today_ist.isoformat())[:10]
                    rec_match = re.search(r"record\s+date[^0-9]{0,20}(\d{1,2}[-/ ][A-Za-z]{3,9}[-/ ]202\d)", subj, re.I)
                    rec_label = rec_match.group(1) if rec_match else "TBA (See PDF)"
                    if not is_active_not_expired("", rec_label, dt_raw):
                        continue
                    attach = (row.get("ATTACHMENTNAME") or "").strip()
                    if attach:
                        pdf_url = "https://www.bseindia.com/xml-data/corpfiling/AttachLive/" + urllib.parse.quote(attach)
                    else:
                        pdf_url = "https://www.bseindia.com/corporates/ann.html"
                    news_id = str(row.get("NEWSID") or (str(page) + "-" + str(idx)))
                    deals.append(
                        make_deal_obj(
                            "BSE",
                            "bse-ann-" + (scrip or str(idx)) + "-" + news_id,
                            comp or ("BSE Scrip " + scrip),
                            "BSE: " + scrip if scrip else "BSE",
                            cat,
                            dt_raw,
                            rec_label,
                            subj[:260],
                            pdf_url,
                        )
                    )

    return deals


def purge_and_deduplicate(deals):
    merged = {}
    for d in deals:
        if not isinstance(d, dict):
            continue
        summary = (d.get("summary") or "").strip()
        raw_cat = (d.get("category") or "").strip()
        ex_date = (d.get("exDate") or "").strip()
        rec_date = (d.get("recordDate") or "").strip()

        if is_dividend(raw_cat) or is_dividend(summary):
            continue

        mapped = map_category(raw_cat + " " + summary)
        if not mapped:
            continue

        if not is_active_not_expired(ex_date, rec_date, ex_date):
            continue

        d["category"] = mapped
        key = build_dedup_key(d.get("company", ""), mapped, ex_date, rec_date)

        if key not in merged:
            merged[key] = d
        else:
            existing = merged[key]
            # Merge NSE + BSE ticker labels cleanly without duplicating the card
            t1 = existing.get("ticker", "")
            t2 = d.get("ticker", "")
            if t2 and t2 not in t1:
                existing["ticker"] = t1 + " | " + t2
            # Prefer real PDF links over generic portal URLs
            if "AttachLive" in d.get("playbook", "") or "nsearchives" in d.get("playbook", ""):
                existing["playbook"] = d["playbook"]
                existing["fullFilingDocument"] = d.get("fullFilingDocument", existing.get("fullFilingDocument", ""))

    def sort_key(item):
        dt = parse_loose_date(item.get("recordDate")) or parse_loose_date(item.get("exDate"))
        return (0 if dt else 1, dt.isoformat() if dt else "9999-99-99", item.get("company", ""))

    return sorted(merged.values(), key=sort_key)


def main():
    collected = []
    status_parts = []

    for label, fn in (("BSE", fetch_bse_all), ("NSE", fetch_nse_all)):
        try:
            items = fn()
            collected.extend(items)
            status_parts.append(label + ": " + str(len(items)) + " raw")
        except Exception as exc:
            status_parts.append(label + ": err(" + type(exc).__name__ + ")")

    existing_deals = []
    if os.path.exists(ACTIONS_PATH):
        try:
            with open(ACTIONS_PATH, "r", encoding="utf-8") as f:
                prev = json.load(f)
            if isinstance(prev, dict) and isinstance(prev.get("deals"), list):
                existing_deals = prev["deals"]
        except Exception:
            existing_deals = []

    # If live fetch got items, clean + deduplicate them; otherwise clean expired/dividend items out of existing_deals
    raw_pool = collected if collected else existing_deals
    final_deals = purge_and_deduplicate(raw_pool)

    now_str = now_ist.strftime("%d %b %Y, %I:%M %p IST")
    payload = {
        "updatedAt": now_str,
        "lastUpdated": now_str,
        "updated_at": now_str,
        "last_updated_ist": now_str,
        "source_status": " | ".join(status_parts) + " | Active Unique: " + str(len(final_deals)),
        "deals": final_deals,
    }

    with open(ACTIONS_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)

    print(payload["source_status"], "|", now_str)


if __name__ == "__main__":
    main()
