"""Tracks what you bought and suggests when to sell. It never places trades."""
import json, os
import streamlit as st

FILE = "positions.json"


def load():
    if os.path.exists(FILE):
        with open(FILE) as f:
            return json.load(f)
    return []


def save(rows):
    with open(FILE, "w") as f:
        json.dump(rows, f)


def render(find, estimate, quotes):
    rows = load()
    with st.expander("Add something you bought", expanded=not rows):
        link = st.text_input("Polymarket US or Kalshi link", key="pos_link")
        if link:
            try:
                title, rules, markets = find(link)
                markets = [m for m in markets if not m.get("closed")]
                i = st.selectbox("Which market?", range(len(markets)), key="pos_market",
                                 format_func=lambda n: markets[n].get("title") or markets[n]["slug"])
                side = st.radio("Side", ["Yes / Up", "No / Down"], horizontal=True, key="pos_side")
                paid = st.number_input("Price you paid (cents)", 1.0, 99.0, 50.0)
                count = st.number_input("Number of contracts", 1.0, value=10.0)
                if markets and st.button("Add position"):
                    m = markets[i]
                    save(rows + [{"title": f"{title} - {m.get('title') or ''}", "rules": rules,
                                  "m": m, "side": side, "paid": paid / 100, "count": count}])
                    st.rerun()
            except Exception as e:
                st.warning(str(e))

    watch = st.toggle("Watch all positions automatically (every 30 seconds, page must stay open)")
    show(rows, estimate, quotes, watch)


def verdict(r, estimate, quotes):
    p = estimate(r["m"], r["title"], r["rules"])
    bid, ask = quotes(r["m"]["slug"])
    if r["side"].startswith("No"):
        p, bid = 1 - p, 1 - ask
    fee = float(r["m"].get("feeCoefficient") or 0) * bid * (1 - bid)
    net = bid - fee
    call = "SELL" if net >= p else "HOLD"
    text = (f"You can sell for about {bid * 100:.0f}¢ now ({(net - r['paid']) * r['count']:+.2f} dollars "
            f"after the exit fee). The estimate says each contract is worth {p * 100:.0f}¢.")
    return call, min(0.99, p + fee), text


@st.fragment(run_every=30)
def show(rows, estimate, quotes, watch):
    for n, r in enumerate(rows):
        st.markdown(f"**{r['title']}** · {r['side']} · {r['count']:g} at {r['paid'] * 100:.0f}¢")
        a, b = st.columns(2)
        if a.button("Should I sell?", key=f"check{n}") or watch:
            try:
                call, point, text = verdict(r, estimate, quotes)
                (st.error if call == "SELL" else st.info)(f"{call} · sell point about {point * 100:.0f}¢")
                st.write(text)
            except Exception as e:
                st.warning(str(e))
        if b.button("Remove", key=f"remove{n}"):
            save(rows[:n] + rows[n + 1:])
            st.rerun()
