"""Polymarket US odds helper. It never places trades.

  pip install requests
  python polybot.py <market link>    # get odds
  python polybot.py score            # check past predictions

Non-Bitcoin markets need the OPENROUTER_API_KEY environment variable.
"""
import csv, math, os, re, statistics, sys, time
from datetime import datetime, timezone
import requests

GATEWAY = "https://gateway.polymarket.us"
COINBASE = "https://api.exchange.coinbase.com/products/BTC-USD"
LOG = "predictions.csv"
MODELS = ["~anthropic/claude-sonnet-latest", "~openai/gpt-latest",
          "~google/gemini-pro-latest"]
LENGTHS = {"5m": 5, "15m": 15, "1h": 60, "4h": 240, "1d": 1440}


def get(url, **params):
    r = requests.get(url, params=params, timeout=15)
    r.raise_for_status()
    return r.json()


def btc_odds(slug):
    """Chance BTC finishes above its starting price (simple random-walk model)."""
    m = re.match(r"btc-updown-(\w+)-(\d{4}-\d\d-\d\d-\d{4})z", slug)
    if not m or m[1] not in LENGTHS:
        return None
    start = datetime.strptime(m[2], "%Y-%m-%d-%H%M").replace(tzinfo=timezone.utc).timestamp()
    now = time.time()
    left = (start + LENGTHS[m[1]] * 60 - now) / 60
    if left <= 0:
        sys.exit("That market has already closed.")
    if now < start:
        return 0.5, "Window hasn't started, so it's a coin flip."

    iso = lambda t: datetime.fromtimestamp(t, timezone.utc).isoformat()
    first = get(f"{COINBASE}/candles", granularity=60, start=iso(start), end=iso(start + 60))
    if not first:
        sys.exit("No starting price yet. Try again in a minute.")
    open_price = min(first, key=lambda c: c[0])[3]
    price = float(get(f"{COINBASE}/ticker")["price"])
    closes = [c[4] for c in sorted(get(f"{COINBASE}/candles", granularity=60))[-180:]]
    vol = statistics.stdev(math.log(b / a) for a, b in zip(closes, closes[1:]))
    z = math.log(price / open_price) / (vol * math.sqrt(left))
    p = 0.5 * (1 + math.erf(z / math.sqrt(2)))
    return p, f"Start ${open_price:,.2f}, now ${price:,.2f}, {left:.1f} min left."


def ask_model(model, prompt):
    r = requests.post("https://openrouter.ai/api/v1/chat/completions", timeout=180,
                      headers={"Authorization": f"Bearer {os.environ['OPENROUTER_API_KEY']}"},
                      json={"model": model, "max_tokens": 4000,
                            "tools": [{"type": "openrouter:web_search"}],
                            "messages": [{"role": "user", "content": prompt}]})
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"] or ""


def ai_odds(title, rules):
    """Ask several AIs separately and take the middle answer. None sees the market price."""
    if not os.environ.get("OPENROUTER_API_KEY"):
        sys.exit("Add your OPENROUTER_API_KEY first.")
    prompt = (f"Today is {datetime.now():%Y-%m-%d %H:%M}. Estimate the chance this market "
              f"resolves YES. Search for current evidence. Don't rely on prediction-market "
              f"prices.\n\nMarket: {title}\nRules: {rules}\n\nGive the best points for and "
              f"against, briefly. End with exactly: PROBABILITY: 0.XX")
    votes, notes = [], []
    for model in MODELS:
        name = model.split("/")[1]
        try:
            text = ask_model(model, prompt)
            p = float(re.findall(r"PROBABILITY:\W*([01]?\.\d+)", text)[-1])
        except Exception as e:
            notes.append(f"{name}: no answer ({e})")
            continue
        votes.append(p)
        notes.append(f"\n{name}: {p:.0%}\n{text.split('PROBABILITY')[0].strip()}")
    if not votes:
        sys.exit("\n".join(notes))
    summary = f"Middle of {len(votes)} AIs. Spread: {min(votes):.0%} to {max(votes):.0%}"
    return statistics.median(votes), "\n".join([summary] + notes)


def predict(link):
    slug = link.rstrip("/").split("/")[-1].split("?")[0]
    event = get(f"{GATEWAY}/v1/events/slug/{slug}")["event"]
    markets = [m for m in event.get("markets", []) if not m.get("closed")]
    if not markets:
        sys.exit("No open markets found.")
    if len(markets) > 1:
        for i, m in enumerate(markets):
            print(i, m.get("title") or m.get("question") or m["slug"])
        markets = [markets[int(input("Which number? "))]]
    market = markets[0]
    title = f"{event.get('title')} - {market.get('title') or market.get('question') or ''}"

    result = btc_odds(slug)
    if result is None:
        result = ai_odds(title, market.get("description") or event.get("description"))
    p, why = result

    # Read prices after the estimate so they're fresh
    bbo = get(f"{GATEWAY}/v1/markets/{market['slug']}/bbo")["marketData"]
    bid = float(bbo["bestBid"]["value"])
    ask = float(bbo["bestAsk"]["value"])
    coef = float(market.get("feeCoefficient") or 0)

    print(f"\n{title}\n{why}\n")
    print(f"YES/UP odds: {p:.0%}    NO/DOWN odds: {1 - p:.0%}")
    for name, chance, cost in (("YES/UP", p, ask), ("NO/DOWN", 1 - p, 1 - bid)):
        edge = chance - cost - coef * cost * (1 - cost)
        print(f"  Buy {name} at {cost * 100:.0f}c: expected {edge * 100:+.1f}c per share")

    new = not os.path.exists(LOG)
    with open(LOG, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["time", "market", "my_prob", "market_prob"])
        w.writerow([datetime.now().isoformat(), market["slug"], round(p, 4), (bid + ask) / 2])


def score():
    """Brier score on settled markets: lower is better."""
    mine, theirs = [], []
    with open(LOG) as f:
        for row in csv.DictReader(f):
            try:
                won = float(get(f"{GATEWAY}/v1/markets/{row['market']}/settlement")["settlement"])
            except (requests.HTTPError, KeyError):
                continue  # not settled yet
            mine.append((float(row["my_prob"]) - won) ** 2)
            theirs.append((float(row["market_prob"]) - won) ** 2)
    if not mine:
        sys.exit("Nothing has settled yet.")
    print(f"{len(mine)} settled. Tool: {statistics.mean(mine):.3f}  "
          f"Market: {statistics.mean(theirs):.3f}  (lower wins)")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    score() if sys.argv[1] == "score" else predict(sys.argv[1])
