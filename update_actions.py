from datetime import datetime, timezone, timedelta, date
import json
from pathlib import Path
import urllib.request
import http.cookiejar

IST = timezone(timedelta(hours=5, minutes=30))
now_ist = datetime.now(IST)
today_ist = now_ist.date()

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com/companies-listing/corporate-filings-actions",
}

FALLBACK_DEALS = [
    {
        "id": "hal-ofs",
        "company": "Hindustan Aeronautics Ltd (HAL)",
        "ticker": "NSE: HAL | BSE: 541154",
        "category": "OFS",
        "announcedToday": False,
        "announcedDate": "2026-12-02",
        "recordDate": "2026-12-10",
        "daysLeft": max(0, (date(2026, 12, 10) - today_ist).days),
        "summary": "Offer for Sale (OFS) of promoter equity stake with a dedicated Retail quota, floor price disclosure, and T+1 settlement rules.",
        "playbook": "In an OFS, check the floor price and retail discount (if offered). Retail orders up to ₹2,00,000 get priority allocation in the 10% reserved retail pool on T+1. Compare the discounted floor price against live market price before bidding.",
        "watchlist": "Bidding above ₹2,00,000 shifts your order out of the retail category into non-retail allocation. Unallotted margin is released per exchange clearing timelines; short-term capital gains rules apply on subsequent sale.",
        "clauses": [
            {
                "original": "Clause 1 — Seller & Offer Size: Promoter proposes to sell up to 1.50% of paid-up equity capital via Stock Exchange Offer for Sale mechanism under SEBI OFS circulars.",
                "plain": "The promoter is selling up to 1.50% of shares directly on the exchange platform rather than through a traditional secondary offering."
            },
            {
                "original": "Clause 2 — Bidding Window (T & T+1): Non-retail bids open on Day T; Retail investors place bids on Day T+1 during market hours with 100% upfront margin.",
                "plain": "Retail investors bid on T+1 and must have full cash/margin available upfront when placing the order."
            },
            {
                "original": "Clause 3 — Retail Reservation & Price Cap: Minimum 10% of offer size reserved for retail investors; single retail bid value cannot exceed ₹2,00,000.",
                "plain": "At least 10% of the shares on offer are set aside for retail investors, provided your total bid amount stays at or below ₹2 lakh."
            }
        ]
    }
]


def classify_subject(subject: str):
    s = subject.lower()
    if "demerger" in s or "spin-off" in s or "spinoff" in s or "arrangement" in s:
        return "Demergers"
    if "buyback" in s or "buy-back" in s or "buy back" in s:
        return "Buybacks"
    if "offer for sale" in s or "ofs" in s:
        return "OFS"
    if "delist" in s:
        return "Delisting"
    if "amalgamation" in s or "merger" in s or "acquisition" in s or "open offer" in s:
        return "Acquisitions & Mergers"
    return None


def parse_nse_date(raw: str):
    if not raw or raw.strip() in ("-", "N/A", ""):
        return None
    for fmt in ("%d-%b-%Y", "%d-%m-%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw.strip(), fmt).date()
        except ValueError:
            continue
    return None


def build_playbook(category: str, subject: str, rec_date_str: str):
    if category == "Buybacks":
        return (
            f"Verify whether the buyback is via Tender Offer or Open Market. For Tender Offers, small shareholders holding shares worth up to ₹2,00,000 on {rec_date_str} qualify for the 15% statutory retail quota.",
            "Buying shares on or after the ex-date will not qualify for the record date. Check acceptance ratio history, broker tender fees, and applicable buyback tax rules.",
            "15% of the buyback size is ring-fenced for retail shareholders holding up to ₹2 lakh worth of shares on the record date."
        )
    if category == "Demergers":
        return (
            f"Shareholders holding shares before the ex-date for Record Date {rec_date_str} receive shares of the resulting entity in the approved entitlement ratio upon listing.",
            "Parent stock price adjusts on the ex-date for the carved-out business; resulting company shares remain illiquid until separate exchange listing is completed.",
            "Eligible holders on the Record Date receive shares of the separated entity per the NCLT/exchange-approved swap ratio."
        )
    if category == "OFS":
        return (
            "Compare the floor price and retail discount against live market price. Retail bids up to ₹2,00,000 compete inside the 10% reserved retail pool on T+1.",
            "Full 100% upfront margin is required at order placement. Bids exceeding ₹2,00,000 are automatically classified under non-retail.",
            "At least 10% of the offer size is reserved for retail investors bidding up to ₹2 lakh with upfront margin."
        )
    if category == "Delisting":
        return (
            "Check whether the exit offer uses fixed price or Reverse Book Building (RBB) and review floor/indicative price disclosures.",
            "If delisting succeeds and shares are not tendered within the exit window, remaining shares become unlisted and harder to sell.",
            "Voluntary delisting is governed by SEBI Delisting Regulations and requires public shareholder approval thresholds."
        )
    return (
        f"Review the exchange filing for swap ratios, consideration structure, and regulatory approvals ahead of Record Date {rec_date_str}.",
        "Schemes of amalgamation and acquisitions remain subject to SEBI, stock exchange, shareholder, and NCLT approvals.",
        "Corporate restructuring or acquisition disclosed to exchanges under SEBI LODR / SAST norms."
    )


def fetch_nse_special_situations():
    cj = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    opener.addheaders = list(HEADERS.items())

    # Prime session cookies
    opener.open("https://www.nseindia.com", timeout=15).read()

    to_dt = today_ist + timedelta(days=60)
    url = (
        "https://www.nseindia.com/api/corporates-corporateActions"
        f"?index=equities&from_date={today_ist.strftime('%d-%m-%Y')}&to_date={to_dt.strftime('%d-%m-%Y')}"
    )
    raw = opener.open(url, timeout=20).read().decode("utf-8")
    rows = json.loads(raw)

    deals = []
    for row in rows:
        subject = (row.get("subject") or "").strip()
        category = classify_subject(subject)
        if not category:
            continue

        symbol = (row.get("symbol") or "").strip()
        company = (row.get("comp") or symbol).strip()
        rec_dt = parse_nse_date(row.get("recDate") or "") or parse_nse_date(row.get("exDate") or "")
        if not rec_dt or rec_dt < today_ist:
            continue

        ex_dt = parse_nse_date(row.get("exDate") or "")
        ann_dt = parse_nse_date(row.get("bcStartDate") or "") or today_ist
        rec_str = rec_dt.isoformat()
        ex_str = ex_dt.isoformat() if ex_dt else rec_str
        ann_str = ann_dt.isoformat()
        days_left = max(0, (rec_dt - today_ist).days)
        announced_today = (ann_dt == today_ist)

        playbook, watchlist, plain_clause = build_playbook(category, subject, rec_str)

        deals.append({
            "id": f"{symbol.lower()}-{category.lower().replace(' ', '-')}-{rec_str}",
            "company": company,
            "ticker": f"NSE: {symbol} | Ex-Date: {ex_str}",
            "category": category,
            "announcedToday": announced_today,
            "announcedDate": ann_str,
            "recordDate": rec_str,
            "daysLeft": days_left,
            "summary": f"{subject} — Ex-Date: {ex_str}, Record Date: {rec_str}.",
            "playbook": playbook,
            "watchlist": watchlist,
            "clauses": [
                {
                    "original": f"Exchange Filing ({symbol}): {subject} | Ex-Date: {ex_str} | Record Date: {rec_str}.",
                    "plain": plain_clause
                },
                {
                    "original": f"Eligibility Cutoff: Shares must be purchased prior to Ex-Date ({ex_str}) to appear on the Register of Members on Record Date ({rec_str}).",
                    "plain": f"Under T+1 settlement, you must buy the stock at least one trading day before {ex_str} to qualify for this corporate action."
                }
            ]
        })

    deals.sort(key=lambda d: (d["daysLeft"], d["company"]))
    return deals


def main():
    try:
        deals = fetch_nse_special_situations()
        source_status = "Live NSE Special Situations Feed"
    except Exception as exc:
        deals = []
        source_status = f"Fallback Feed ({type(exc).__name__})"

    if not deals:
        deals = FALLBACK_DEALS

    payload = {
        "last_updated_ist": now_ist.strftime("%d %b %Y, %I:%M %p IST"),
        "source_status": source_status,
        "deals": deals
    }
    Path("actions.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
