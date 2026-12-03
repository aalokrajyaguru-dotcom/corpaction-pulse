from datetime import datetime, timezone, timedelta
import gzip
import http.cookiejar
import json
from pathlib import Path
import time
import urllib.error
import urllib.parse
import urllib.request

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

    ann_qs = f"?pageno=1&strCat=-1&strPrevDate={from_str}&strScrip=&strSearch=P&strToDate={to_str}&strType=C&subcategory=-1"
    ca_qs = f"?fdate={today_ist.strftime('%Y%m%d')}&tdate={to_iso}&Purposecode=&Segment=Equity&Scripcode=&page=1"

    candidate_urls = [
        ("api-ann", "https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w" + ann_qs),
        ("api-ca", "https://api.bseindia.com/BseIndiaAPI/api/CorpActions/w" + ca_qs),
        ("www-ann", "https://www.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w" + ann_qs),
    ]

    cj = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))

    for warm_url in [
        "https://www.bseindia.com/",
        "https://www.bseindia.com/corporates/ann.html",
    ]:
        try:
            page_req = urllib.request.Request(warm_url, headers=BSE_PAGE_HEADERS)
            with opener.open(page_req, timeout=15) as resp:
                _read_response(resp)
            time.sleep(0.8)
        except Exception:
            pass

    errors = []
    for tag, url in candidate_urls:
        try:
            api_req = urllib.request.Request(url, headers=BSE_API_HEADERS)
            with opener.open(api_req, timeout=20) as resp:
                raw = _read_response(resp)
            data = json.loads(raw)
            if isinstance(data, dict):
                rows = data.get("Table") or data.get("table") or data.get("data") or []
            elif isinstance(data, list):
                rows = data
            else:
                rows = []
            return _parse_bse_rows(rows)
        except urllib.error.HTTPError as exc:
            errors.append(f"{tag}:{exc.code}")
        except Exception as exc:
            errors.append(f"{tag}:{type(exc).__name__}")

    raise RuntimeError(" | ".join(errors))


def fetch_nse_corporate_actions():
    cj = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    opener.addheaders = list(NSE_HEADERS.items())
    opener.open("https://www.nseindia.com/companies-listing/corporate-filings-actions", timeout=15).read()

    to_dt = today_ist + timedelta(days=30)
    url = (
        "https://www.nseindia.com/api/corporates-corporateActions"
        f"?index=equities&from_date={today_ist.strftime('%d-%m-%Y')}&to_date={to_dt.strftime('%d-%m-%Y')}"
    )
    rows = json.loads(opener.open(url, timeout=20).read().decode("utf-8"))

    deals = []
    for idx, row in enumerate(rows if isinstance(rows, list) else []):
        purpose = (row.get("subject") or "").strip()
        bucket = classify_action(purpose)
        if not bucket:
            continue
        symbol = (row.get("symbol") or "").strip()
        comp = (row.get("comp") or symbol or "NSE Listed Company").strip()
        ex_dt = (row.get("exDate") or "-").strip()
        rec_dt = (row.get("recDate") or ex_dt or "-").strip()
        deals.append({
            "id": f"nse-{symbol.lower() or idx}-{ex_dt}-{idx}",
            "company": comp,
            "ticker": f"NSE: {symbol}" if symbol else "NSE",
            "category": bucket,
            "exDate": ex_dt,
            "recordDate": rec_dt,
            "summary": f"{purpose} (Ex-Date: {ex_dt} | Record Date: {rec_dt})",
            "playbook": f"Check T+1 settlement cut-off ahead of Ex-Date ({ex_dt}) and Record Date ({rec_dt}) on NSE India.",
            "watchlist": "Verify official NSE corporate action and announcement filings before trading.",
            "clauses": [
                {
                    "original": f"NSE Corporate Action ({symbol}): {purpose} | Ex: {ex_dt} | Record: {rec_dt}",
                    "plain": f"Classified under {bucket}. Confirm T+1 eligibility before the Ex-Date.",
                }
            ],
            "fullFilingDocument": f"Company: {comp}\nSymbol: {symbol}\nPurpose: {purpose}\nEx-Date: {ex_dt}\nRecord Date: {rec_dt}",
        })
    return deals


def main():
    collected = []
    status = []

    for label, fn in [("BSE", fetch_bse_announcements), ("NSE", fetch_nse_corporate_actions)]:
        try:
            items = fn()
            collected.extend(items)
            status.append(f"{label}: {len(items)} items")
        except urllib.error.HTTPError as exc:
            status.append(f"{label}: HTTPError {exc.code} ({exc.reason})")
        except Exception as exc:
            status.append(f"{label}: blocked/unavailable ({type(exc).__name__}: {exc})")

    out_path = Path("actions.json")
    existing_deals = []
    if out_path.exists():
        try:
            prev = json.loads(out_path.read_text(encoding="utf-8"))
            raw_deals = prev.get("deals")
            existing_deals = raw_deals if isinstance(raw_deals, list) else []
        except Exception:
            existing_deals = []

    final_deals = collected if collected else existing_deals

    payload = {
        "last_updated_ist": now_ist.strftime("%d %b %Y, %I:%M %p IST"),
        "source_status": " | ".join(status),
        "deals": final_deals,
    }
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
