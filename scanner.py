"""Ranks busy Polymarket US markets by estimated edge. It never places trades."""
import pandas as pd
import streamlit as st
from polybot import GATEWAY, get


def edge(p, bid, ask, coef):
    """Best side and its expected gain per share after the estimated fee."""
    yes = p - ask - coef * ask * (1 - ask)
    no = (1 - p) - (1 - bid) - coef * (1 - bid) * bid
    return ("Yes / Up", yes, ask) if yes >= no else ("No / Down", no, 1 - bid)


def render(estimate, quotes):
    st.caption("Looks at today's busiest open markets and ranks them by the gap between the "
               "estimate and the price. Each market costs AI credit, so start small.")
    count = st.slider("Markets to scan", 3, 10, 5)
    by = st.radio("Rank by", ["Edge", "Chance to win"], horizontal=True)
    if not st.button("Scan for edge", type="primary"):
        return
    data = get(f"{GATEWAY}/v1/events", active="true", closed="false", limit=60)
    events = data if isinstance(data, list) else data.get("events", [])
    events = sorted(events, key=lambda e: float(e.get("volume24hr") or 0), reverse=True)
    rows, bar = [], st.progress(0.0)
    for n, e in enumerate(events[:count]):
        bar.progress((n + 1) / count)
        try:
            m = next(x for x in e.get("markets", []) if not x.get("closed"))
            title = f"{e.get('title')} - {m.get('title') or ''}"
            bid, ask = quotes(m["slug"])
            if not 0.05 <= (bid + ask) / 2 <= 0.95:
                continue  # nearly decided, so there's little to gain
            p = estimate(m, title, e.get("description") or "")
            side, gain, cost = edge(p, bid, ask, float(m.get("feeCoefficient") or 0))
            rows.append({"Market": title, "Likely winner": "YES" if p >= 0.5 else "NO",
                         "Win chance": round(max(p, 1 - p) * 100), "Side": side, "Cost": f"{cost * 100:.0f}¢",
                         "Estimate": f"{(p if side.startswith('Yes') else 1 - p):.0%}",
                         "Edge (¢)": round(gain * 100, 1)})
        except Exception:
            continue
    bar.empty()
    if not rows:
        st.write("Nothing usable came back. Check your OpenRouter key and credit.")
        return
    table = pd.DataFrame(rows).sort_values("Edge (¢)" if by == "Edge" else "Win chance", ascending=False)
    st.dataframe(table, hide_index=True)
    top = table.sort_values("Edge (¢)", ascending=False).iloc[0]
    if top["Edge (¢)"] >= 5:
        st.success(f"Biggest gap: {top['Side']} on {top['Market']}. Open it in Check a market "
                   "to read the reasons before deciding.")
    else:
        st.info("No market shows a clear gap right now. Skipping is a fine answer.")
