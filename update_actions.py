from datetime import datetime, timezone, timedelta
import gzip
import json
from pathlib import Path
import time
import urllib.request
import urllib.error
import urllib.parse
import http.cookiejar

IST = timezone(timedelta(hours=5, minutes=30))
now_ist = datetime.now(IST)
today_ist = now_ist.date()

BSE_PAGE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
}

BSE_API_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate",
    "Referer": "https://www.bseindia.com/",
    "Origin": "https://www.bseindia.com",
    "Sec-Fetch-Dest": "empty",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Site": "same-site",
}

NSE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com/companies-listing/corporate-filings-actions",
}


def _read_response(resp) -> str:
    raw_bytes = resp.read()
    encoding = (resp.headers.get("Content-Encoding") or "").lower()
    if "gzip" in encoding:
        raw_bytes = gzip.decompress(raw_bytes)
    return raw_bytes.decode("utf-8", errors="replace")


def classify_action(text: str):
    s = (text or "").lower()
    if any(k in s for k in ["demerger", "spin-off", "spinoff", "scheme of arrangement"]):
        return "Demerger / Merger"
    if any(k in s for k in ["amalgamation", "merger", "open offer", "takeover", "acquisition"]):
        return "Demerger / Merger"
    if any(k in s for k in ["buyback", "buy-back", "buy back"]):
        return "Buyback / OFS / Delisting"
    if any(k in s for k in ["offer for sale", " ofs "]):
        return "Buyback / OFS / Delisting"
    if "delist" in s:
        return "Buyback / OFS / Delisting"
    if any(k in s for k in ["split", "sub-division", "subdivision", "bonus"]):
        return "Split / Bonus"
    if "dividend" in s:
        return "Dividend"
    return None


def _parse_bse_rows(rows):
    deals = []
    for idx, row in enumerate(rows or []):
        subj = (
            row.get("NEWSSUB")
            or row.get("HEADLINE")
            or row.get("PURPOSE")
            or row.get("purpose")
            or ""
        ).strip()
        bucket = classify_action(subj)
        if not bucket:
            continue
        comp = (
            row.get("SLONGNAME")
            or row.get("LONG_NAME")
            or row.get("SCRIP_NAME")
            or ""
        ).strip() or "BSE Listed Company"
        scrip = str(row.get("SCRIP_CD") or row.get("scrip_cd") or "").strip()
        dt_raw = (
            row.get("NEWS_DT")
            or row.get("EX_DATE")
            or row.get("Ex_date")
            or ""
        )[:10] or today_ist.isoformat()
        attach = (row.get("ATTACHMENTNAME") or "").strip()
        pdf_url = (
            f"https://www.bseindia.com/xml-data/corpfiling/AttachLive/{urllib.parse.quote(attach)}"
            if attach
            else "https://www.bseindia.com/corporates/ann.html"
        )
        deals.append({
            "id": f"bse-{scrip or idx}-{dt_raw}-{idx}",
            "company": comp,
            "ticker": f"BSE: {scrip}" if scrip else "BSE",
            "category": bucket,
            "exDate": dt_raw,
            "recordDate": dt_raw,
            "summary": subj,
            "playbook": f"Verify terms, eligibility dates, and conditions in the official BSE filing: {pdf_url}",
            "watchlist": "Confirm exact record dates, offer prices, or approvals directly on BSE India before acting.",
            "clauses": [
                {
                    "original": f"BSE Filing ({comp}, {scrip}): {subj}",
                    "plain": f"Classified under {bucket}. Open the official BSE attachment to verify exact terms and dates.",
                }
            ],
            "fullFilingDocument": f"Company: {comp}\nScrip: {scrip}\nDate: {dt_raw}\nSubject: {subj}\nFiling URL: {pdf_url}",
        })
    return deals


def fetch_bse_announcements():
    from_str = (today_ist - timedelta(days=2)).strftime("%Y%m%d")
    to_str = today_ist.strftime("%Y%m%d")
    to_iso = (today_ist + timedelta(days=30)).strftime("%Y%m%d")

    candidate_urls = [
        (
            "api-ann",
            "https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w"
            f"?pageno=1&str
