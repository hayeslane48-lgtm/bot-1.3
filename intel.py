"""Extra Bitcoin readings from the article: order book, derivatives, sentiment, spikes,
and a learning log that measures which readings actually predicted the next 5 minutes."""
import json, os, time
import pandas as pd
import requests
import streamlit as st
from polybot import COINBASE, get

LOG = "learn.json"


def safe(fn):
    try:
        return fn()
    except Exception:
        return None  # source blocked or down, so skip it


def book_imbalance():
    book = get(f"{COINBASE}/book", level=2)
    bids, asks = book["bids"], book["asks"]
    mid = (float(bids[0][0]) + float(asks[0][0])) / 2
    near = lambda rows, sign: sum(float(r[1]) for r in rows if abs(float(r[0]) - mid) <= mid * .001)
    b, a = near(bids, 1), near(asks, -1)
    return (b - a) / (b + a) if b + a else 0.0


def funding_and_oi():
    okx = "https://www.okx.com/api/v5/public"
    f = get(f"{okx}/funding-rate", instId="BTC-USDT-SWAP")["data"][0]["fundingRate"]
    oi = get(f"{okx}/open-interest", instType="SWAP", instId="BTC-USDT-SWAP")["data"][0]["oi"]
    return float(f), float(oi)


def fear_greed():
    return int(get("https://api.alternative.me/fng/")["data"][0]["value"])


def sign(x, dead=0.0):
    return 1 if x > dead else -1 if x < -dead else 0


def record(d, readings, start):
    rows = []
    if os.path.exists(LOG):
        with open(LOG) as f:
            rows = json.load(f)
    if all(r["start"] != start for r in rows) and time.time() - start < 90:
        rows.append({"start": start, **readings, "won": None})
    by_t = d.set_index("t")
    for r in rows:
        end = r["start"] + 300
        if r.get("up") is None and end in by_t.index and r["start"] in by_t.index:
            r["up"] = bool(by_t.loc[end - 60].close >= by_t.loc[r["start"]].open)
    with open(LOG, "w") as f:
        json.dump(rows[-2000:], f)
    return rows


def panel(d, trend_score, start):
    last = d.iloc[-1]
    move = d.close.diff().iloc[-1]
    spike_vol = last.volume / d.volume.tail(30).mean()
    spike_move = abs(move) / (d.close.diff().tail(60).std() or 1)
    spike = spike_vol > 2.5 or spike_move > 3
    imb = safe(book_imbalance)
    deriv = safe(funding_and_oi)
    fg = safe(fear_greed)

    votes = {"trend": sign(trend_score), "book": sign(imb or 0, 0.1),
             "spike": sign(move) if spike else 0}
    live = {k: v for k, v in votes.items() if v}
    side = sign(sum(live.values()))
    agree = sum(v == side for v in live.values()) / len(live) if live and side else 0
    st.subheader("Market intelligence")
    a, b, c = st.columns(3)
    a.metric("Order book", "n/a" if imb is None else f"{imb:+.0%}", "buyers vs sellers near price", delta_color="off")
    b.metric("Spike", "Yes" if spike else "No", f"volume {spike_vol:.1f}x usual", delta_color="off")
    c.metric("Agreement", f"{agree:.0%}", f"{len(live)} readings voting", delta_color="off")
    if agree >= 0.7 and side:
        st.success(f"Strong agreement: {'UP' if side > 0 else 'DOWN'}. Not a guarantee. See the table below for how often this has worked.")
    else:
        st.info("Readings don't agree strongly enough. Wait.")
    x, y, z = st.columns(3)
    x.metric("Funding rate", "n/a" if not deriv else f"{deriv[0] * 100:+.4f}%")
    y.metric("Open interest", "n/a" if not deriv else f"{deriv[1]:,.0f}")
    z.metric("Fear & Greed", "n/a" if fg is None else fg)
    st.caption("Funding, open interest and Fear & Greed move slowly, so they set the background "
               "and don't vote on the next five minutes. Some sources may be blocked in the US.")

    rows = record(d, {**votes, "agree": agree}, start)
    done = pd.DataFrame([r for r in rows if r.get("up") is not None])
    st.subheader("What it has learned")
    if len(done) < 5:
        st.write(f"{len(done)} windows scored so far. Keep this page open to collect more.")
        return
    table = {}
    for k in votes:
        used = done[done[k] != 0]
        if len(used):
            table[k] = {"times used": len(used), "right": f"{((used[k] > 0) == used.up).mean():.0%}"}
    strong = done[done.agree >= 0.7]
    if len(strong):
        table["70%+ agreement"] = {"times used": len(strong),
                                   "right": f"{((strong.trend > 0) == strong.up).mean():.0%}"}
    st.dataframe(pd.DataFrame(table).T)
    st.caption("Under about 30 samples, treat these percentages as noise. 50% is a coin flip.")
