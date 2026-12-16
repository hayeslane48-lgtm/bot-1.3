"""Read-only Kalshi market data. No key needed and it never places trades."""
import requests
from polybot import get

BASE = "https://api.elections.kalshi.com/trade-api/v2"


def shape(m):
    name = m.get("yes_sub_title") or m.get("title") or m["ticker"]
    return {"slug": m["ticker"], "title": name, "question": m.get("title"),
            "description": f"{m.get('rules_primary', '')} {m.get('rules_secondary', '')}",
            "closed": m.get("status") not in ("active", "open"),
            "feeCoefficient": 0.07}  # approximate standard fee


def find(link):
    """Accept a kalshi.com link or ticker. Returns title, rules, markets."""
    ticker = link.strip().split("?")[0].split("#")[0].rstrip("/").split("/")[-1].upper()
    if ticker.startswith(("KXBTC", "KXETH")):
        raise LookupError("Kalshi crypto markets aren't supported yet. Its price targets and "
                          "settlement rules differ from the Polymarket ones.")
    for path in (f"events/{ticker}", f"markets/{ticker}", f"markets?series_ticker={ticker}&status=open"):
        try:
            data = get(f"{BASE}/{path}")
        except requests.HTTPError as e:
            if e.response.status_code not in (400, 404):
                raise
            continue
        markets = data.get("markets") or ([data["market"]] if "market" in data else [])
        if markets:
            title = data.get("event", {}).get("title") or markets[0].get("title")
            return title, "", [shape(m) for m in markets]
    raise LookupError("Kalshi has no market for that link. Copy the full address of the market page.")


def quotes(ticker):
    m = get(f"{BASE}/markets/{ticker}")["market"]
    return float(m["yes_bid_dollars"]), float(m["yes_ask_dollars"])


def settlement(ticker):
    """1 for yes, 0 for no. Raises KeyError if not decided."""
    return {"yes": 1.0, "no": 0.0}[get(f"{BASE}/markets/{ticker}")["market"].get("result")]
