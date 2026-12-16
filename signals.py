"""Dashboard, signal, paper-trade journal and backtest for BTC 5-minute markets."""
import json, os, time
from datetime import datetime, timezone
import pandas as pd
import streamlit as st
import intel
from polybot import GATEWAY, COINBASE, get

JOURNAL = "journal.json"


def candles(pages=1):
    rows, end = [], int(time.time())
    for _ in range(pages):
        iso = lambda t: datetime.fromtimestamp(t, timezone.utc).isoformat()
        rows += get(f"{COINBASE}/candles", granularity=60, start=iso(end - 17940), end=iso(end))
        end -= 18000
    df = pd.DataFrame(rows, columns=["t", "low", "high", "open", "close", "volume"])
    return df.drop_duplicates("t").sort_values("t").reset_index(drop=True)


def indicators(df):
    d, c = df.copy(), df.close
    ema = lambda s, n: s.ewm(span=n, adjust=False).mean()
    d["ema9"], d["ema21"] = ema(c, 9), ema(c, 21)
    macd = ema(c, 12) - ema(c, 26)
    d["macd"] = macd - ema(macd, 9)
    change = c.diff()
    up, down = change.clip(lower=0).rolling(14).mean(), (-change.clip(upper=0)).rolling(14).mean()
    d["rsi"] = 100 * up / (up + down)
    typical = (d.high + d.low + c) / 3
    d["vwap"] = (typical * d.volume).rolling(60).sum() / d.volume.rolling(60).sum()
    mid, sd = c.rolling(20).mean(), c.rolling(20).std()
    d["band"] = (c - mid) / (2 * sd)
    d["vol_ratio"] = d.volume / d.volume.rolling(30).mean()
    d["mom"] = c.diff(5)
    # Four trend readings vote together, from -4 to +4
    d["score"] = sum((x > 0).astype(int) - (x < 0).astype(int)
                     for x in (d.ema9 - d.ema21, d.macd, c - d.vwap, d.mom))
    return d


def signal(r):
    stretched = r.rsi > 70 or r.rsi < 30 or abs(r.band) > 1
    if abs(r.score) < 4 or stretched or r.vol_ratio < 0.8:
        return "WAIT"
    return "UP" if r.score > 0 else "DOWN"


def auto_paper(slug, s, bid, ask, seconds_in):
    """Makes one pretend trade per window on UP or DOWN signals. No money moves."""
    rows = []
    if os.path.exists("auto.json"):
        with open("auto.json") as f:
            rows = json.load(f)
    on = st.toggle("Auto paper trade (pretend money, only while this page is open)", key="auto")
    if on and s != "WAIT" and seconds_in < 60 and all(r["slug"] != slug for r in rows):
        rows.append({"slug": slug, "side": s, "cost": ask if s == "UP" else 1 - bid, "won": None})
    for r in rows:
        if r["won"] is None and r["slug"] != slug:
            try:
                result = float(get(f"{GATEWAY}/v1/markets/{r['slug']}/settlement")["settlement"])
                r["won"] = (result == 1) == (r["side"] == "UP")
            except Exception:
                pass
    with open("auto.json", "w") as f:
        json.dump(rows, f)
    done = [r for r in rows if r["won"] is not None]
    profit = sum(r["won"] - r["cost"] for r in done)
    st.write(f"Auto paper: {sum(r['won'] for r in done)} wins, "
             f"{len(done) - sum(r['won'] for r in done)} losses, "
             f"{len(rows) - len(done)} open, ${profit:+.2f} per share before fees")


@st.fragment(run_every=3)
def dashboard(price_odds):
    try:
        d = indicators(candles())
        r = d.iloc[-2]
        # Latest Coinbase trade, which is fresher than the minute candle
        tick = get(f"{COINBASE}/ticker")
        price = float(tick["price"])
        trades = get(f"{COINBASE}/trades")
        now = time.time()
        recent = [float(x["price"]) for x in trades
                  if now - datetime.fromisoformat(x["time"].replace("Z", "+00:00")).timestamp() <= 30]
        move30 = price - recent[-1] if recent else 0.0
        start = int(time.time() // 300) * 300
        slug = f"btc-updown-5m-{datetime.fromtimestamp(start, timezone.utc):%Y-%m-%d-%H%M}z"
        a1, a2 = st.columns(2)
        a1.metric("Bitcoin (Coinbase live)", f"${price:,.2f}", f"{move30:+,.2f} in 30 sec")
        a2.metric("Coinbase buy / sell", f"${float(tick['ask']):,.2f} / ${float(tick['bid']):,.2f}")
        for col, n in zip(st.columns(3), (1, 5, 15)):
            col.metric(f"{n} min", f"${price - d.close.iloc[-1 - n]:+,.2f}")  # vs candle closes
        st.metric("Time left", f"{int(start + 300 - time.time())} s")
        s = signal(r)
        trend = "Bullish" if r.score > 0 else "Bearish" if r.score < 0 else "Flat"
        st.header(f"Signal: {s}")
        st.write(f"Trend readings are {trend.lower()} ({r.score:+.0f} of 4). RSI {r.rsi:.0f}, "
                 f"volume {r.vol_ratio:.1f}x usual. "
                 + ("Not enough agreement or volume to act." if s == "WAIT"
                    else "Readings agree, but check the price and backtest first."))
        intel.panel(d, r.score, start)
        st.table(pd.DataFrame({"Reading": [
            "Above" if r.ema9 > r.ema21 else "Below", f"{r.macd:+.2f}",
            "Above" if r.close > r.vwap else "Below", f"{r.band:+.2f}", f"${r.mom:+,.2f}"]},
            index=["EMA 9 vs 21", "MACD histogram", "Price vs VWAP",
                   "Bollinger position", "5 min momentum"]))
        m = get(f"{GATEWAY}/v1/events/slug/{slug}")["event"]["markets"][0]
        bbo = get(f"{GATEWAY}/v1/markets/{m['slug']}/bbo")["marketData"]
        bid, ask = float(bbo["bestBid"]["value"]), float(bbo["bestAsk"]["value"])
        auto_paper(m["slug"], s, bid, ask, time.time() - start)
        p, why = price_odds(m["assetPriceTerms"])
        a, b = st.columns(2)
        a.metric("Chance UP", f"{p:.0%}", f"Price {ask * 100:.0f}¢", delta_color="off")
        b.metric("Chance DOWN", f"{1 - p:.0%}", f"Price {(1 - bid) * 100:.0f}¢", delta_color="off")
        usual = d.close.diff().tail(60).std() * max(0, (start + 300 - time.time()) / 60) ** 0.5
        st.caption(f"Spread {(ask - bid) * 100:.0f}¢ · Market volume {m.get('volume', 'n/a')} · "
                   f"Typical move left ±${usual:,.0f}. {why}")
    except Exception as e:
        st.warning(f"Waiting for data: {e}")


def journal():
    st.caption("Paper trades. Prices are in cents. Enter 100 or 0 as the exit if held to the end.")
    rows = []
    if os.path.exists(JOURNAL):
        with open(JOURNAL) as f:
            rows = json.load(f)
    a, b, c = st.columns(3)
    balance = a.number_input("Balance $", 1.0, value=100.0)
    risk = b.number_input("Max loss per trade %", 1.0, 100.0, 5.0)
    limit = c.number_input("Daily loss limit $", 1.0, value=10.0)
    cost = st.number_input("Planned entry price ¢ (include fees and slippage)", 1.0, 99.0, 52.0)
    st.write(f"Most contracts for this trade: **{int(balance * risk / cost)}**")
    today = f"{datetime.now():%Y-%m-%d}"
    cols = ["date", "signal", "contracts", "entry", "exit", "fees $"]
    blank = pd.DataFrame(rows, columns=cols).astype(
        {"date": str, "signal": str, "contracts": float, "entry": float, "exit": float, "fees $": float})
    t = st.data_editor(blank, num_rows="dynamic", key="journal", column_config={
        "date": st.column_config.TextColumn(default=today),
        "signal": st.column_config.SelectboxColumn(options=["UP", "DOWN", "WAIT"])})
    if st.button("Save trades"):
        with open(JOURNAL, "w") as f:
            f.write(t.to_json(orient="records"))
    done = t.dropna(subset=["contracts", "entry", "exit"]).copy()
    if len(done):
        done["profit"] = done.contracts * (done.exit - done.entry) / 100 - done["fees $"].fillna(0)
        st.write(f"Profit ${done.profit.sum():+.2f} · Win rate {(done.profit > 0).mean():.0%} · "
                 f"Average per trade ${done.profit.mean():+.2f}")
        st.dataframe(done.groupby("signal").profit.agg(["count", "sum", "mean"]))
        if done[done.date == today].profit.sum() <= -limit:
            st.error("Daily loss limit reached. Stop for today.")


def backtest():
    st.caption("Tests the signal on about two days of Bitcoin. It checks direction only, "
               "not Polymarket prices, fees or settlement index.")
    if not st.button("Run backtest"):
        return
    d = indicators(candles(10))
    by_time = d.set_index("t")
    trades = []
    for t in by_time.index[by_time.index % 300 == 0]:
        if t - 60 in by_time.index and t + 240 in by_time.index:
            r = by_time.loc[t - 60]  # only what was known before the window
            s = signal(r)
            if s != "WAIT":
                went_up = by_time.loc[t + 240].close >= by_time.loc[t].open
                choppy = "High volume" if r.vol_ratio > 1.5 else "Normal volume"
                trades.append((choppy, (s == "UP") == went_up))
    if not trades:
        st.write("No signals in this period.")
        return
    x = pd.DataFrame(trades, columns=["condition", "win"])
    # Assumes every entry costs 52 cents and pays 100
    x["profit"] = x.win - 0.52
    total = x.profit.cumsum()
    st.write(f"{len(x)} signals · Win rate {x.win.mean():.1%} · Profit per share at 52¢: "
             f"${total.iloc[-1]:+.2f} · Max drawdown ${(total.cummax().clip(lower=0) - total).max():.2f} · "
             "Each held 5 minutes")
    st.dataframe(x.groupby("condition").win.agg(["count", "mean"]))
    st.line_chart(total)


def render(price_odds):
    live, log, test = st.tabs(["Live", "Paper trades", "Backtest"])
    with live:
        dashboard(price_odds)
    with log:
        journal()
    with test:
        backtest()
