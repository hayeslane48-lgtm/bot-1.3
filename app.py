"""Website for polybot. Keep in the same folder as polybot.py."""
import html, json, math, os, statistics, time
from datetime import datetime, timezone
import requests
import streamlit as st
import kalshi
import positions
import scanner
import signals
from polybot import GATEWAY, COINBASE, ai_odds, get

st.set_page_config(page_title="Odds Desk", page_icon="🎯")
CSS = """<style>
@import url('https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@400;500;700&display=swap');
.stApp{background:#0b0e11;color:#e9edf1;font-family:'Space Grotesk',system-ui,sans-serif}
header[data-testid="stHeader"]{background:transparent}
.block-container{max-width:720px;padding-top:3rem}
.stApp h1,.stApp h2,.stApp h3,.stApp p,.stApp label,.stApp button{color:#e9edf1;font-family:'Space Grotesk',system-ui,sans-serif}
.stApp h1{font-size:2.6rem;letter-spacing:-.03em;padding-bottom:0}
.stTextInput div[data-baseweb],.stSelectbox div[data-baseweb="select"]>div{background:#151a20;border-color:#2a323c}
.stTextInput input{color:#e9edf1;background:#151a20}
.stButton button{width:100%;min-height:3rem;border-radius:8px;background:#151a20;border:1px solid #2a323c}
.stButton button[kind="primary"]{background:#f2b63d;border:0}
.stButton button[kind="primary"] p{color:#14100a;font-weight:700}
.ticket{border:1px solid #2a323c;border-radius:14px;background:#12161c;overflow:hidden;margin:1rem 0}
.row{display:flex;justify-content:space-between;gap:1rem;padding:1.1rem 1.3rem}
.verdict{font-size:1.5rem;font-weight:700;padding:1.1rem 1.3rem;border-bottom:1px dashed #2a323c}
.big{font-size:3.6rem;font-weight:700;line-height:1;font-variant-numeric:tabular-nums}
.bar{height:12px;margin:0 1.3rem;border-radius:6px;background:#f0616d}
.bar div{height:100%;border-radius:6px 0 0 6px;background:#2fcf8b}
.dim{color:#8d99a6;font-size:.9rem}
.stApp{background:radial-gradient(900px 420px at 50% -120px,#2a2310 0%,#0b0e11 70%)}
.hero{padding:1.2rem 0 .6rem}
.hero h1{margin:0;font-size:3rem}
.hero h1 span{color:#f2b63d}
.chips{display:flex;gap:.5rem;flex-wrap:wrap;margin-top:.6rem}
.chip{border:1px solid #2a323c;border-radius:99px;padding:.2rem .7rem;font-size:.8rem;color:#b4bfca;background:#12161c}
.stTabs [data-baseweb="tab-list"]{gap:.4rem;border-bottom:1px solid #1f262e;padding-bottom:.5rem;flex-wrap:wrap}
.stTabs [data-baseweb="tab"]{height:2.4rem;padding:0 1rem;border-radius:99px;background:#12161c;border:1px solid #2a323c}
.stTabs [aria-selected="true"]{background:#f2b63d;border-color:#f2b63d}
.stTabs [aria-selected="true"] p{color:#14100a;font-weight:700}
.stTabs [data-baseweb="tab-highlight"],.stTabs [data-baseweb="tab-border"]{display:none}
[data-testid="stMetric"]{background:#12161c;border:1px solid #2a323c;border-radius:12px;padding:.9rem 1.1rem}
[data-testid="stMetricLabel"] p{color:#8d99a6}
[data-testid="stMetricValue"]{font-variant-numeric:tabular-nums}
[data-testid="stExpander"]{border:1px solid #2a323c;border-radius:12px;background:#12161c}
[data-testid="stAlert"]{border-radius:12px}
[data-testid="stDataFrame"],.stTable{border:1px solid #2a323c;border-radius:12px;overflow:hidden}
.stButton button:hover{border-color:#f2b63d}
.stTabs [data-baseweb="tab-panel"]{padding-top:1.2rem}
.ticket{box-shadow:0 12px 40px rgba(0,0,0,.45)}
.verdict{background:linear-gradient(90deg,#1a1f27,#12161c)}
@media(max-width:640px){.hero h1{font-size:2.2rem}.big{font-size:2.8rem}}
</style>"""
st.markdown(CSS, unsafe_allow_html=True)


def find(link):
    """Accept Polymarket or Kalshi links."""
    if "kalshi" in link.lower() or link.strip().upper().startswith("KX"):
        return kalshi.find(link)
    slug = link.strip().split("?")[0].split("#")[0].rstrip("/").split("/")[-1].lower()
    for path, key in (("events/slug", "event"), ("market/slug", "market")):
        try:
            item = get(f"{GATEWAY}/v1/{path}/{slug}")[key]
        except requests.HTTPError as e:
            if e.response.status_code != 404:
                raise
            continue
        if key == "market":
            return item.get("question") or item.get("title"), "", [item]
        return item.get("title"), item.get("description"), item.get("markets", [])
    raise LookupError("Polymarket has no market for that link. Check you copied all of it, "
                      "or try again in a minute if the market is brand new.")


def quotes(slug):
    if slug.startswith("KX"):
        return kalshi.quotes(slug)
    bbo = get(f"{GATEWAY}/v1/markets/{slug}/bbo")["marketData"]
    return float(bbo["bestBid"]["value"]), float(bbo["bestAsk"]["value"])


def settle(slug):
    if slug.startswith("KX"):
        return kalshi.settlement(slug)
    return float(get(f"{GATEWAY}/v1/markets/{slug}/settlement")["settlement"])


def stamp(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


def price_odds(terms):
    """Up/Down BTC odds using Polymarket's own target price and close time."""
    now, start, end = time.time(), stamp(terms["windowStart"]), stamp(terms["windowEnd"])
    if now >= end:
        raise LookupError("That window has closed. Use a quick button for the current one.")
    if now < start:
        return 0.5, "Window hasn't started, so it's a coin flip."
    if not terms.get("priceToBeat"):
        raise LookupError("The target price isn't posted yet. Try again in a few seconds.")
    target = float(terms["priceToBeat"]["value"])
    price = float(get(f"{COINBASE}/ticker")["price"])
    closes = [c[4] for c in sorted(get(f"{COINBASE}/candles", granularity=60))[-180:]]
    moves = [math.log(b / a) for a, b in zip(closes, closes[1:])]
    # Lean toward recent choppiness, without forgetting the longer stretch
    vol = math.sqrt((statistics.pvariance(moves[-30:]) + statistics.pvariance(moves)) / 2)
    z = math.log(price / target) / (vol * math.sqrt((end - now) / 60))
    p = min(0.99, max(0.01, 0.5 * (1 + math.erf(z / math.sqrt(2)))))
    return p, (f"Target ${target:,.2f} · Coinbase now ${price:,.2f} · "
               f"{(end - now) / 60:.1f} min left. Settlement uses a different price index, "
               "so close calls are less certain than they look.")


def quick(minutes, label):
    begin = int(time.time() // (minutes * 60)) * minutes * 60
    st.session_state.link = (f"btc-updown-{label}-"
                             f"{datetime.fromtimestamp(begin, timezone.utc):%Y-%m-%d-%H%M}z")


HISTORY = "history.json"
if "history" not in st.session_state:
    st.session_state.history = {}
    if os.path.exists(HISTORY):
        with open(HISTORY) as f:
            st.session_state.history = json.load(f)

def save():
    with open(HISTORY, "w") as f:
        json.dump(st.session_state.history, f)


@st.fragment(run_every=10)
def live(m, event_title, rules):
    try:
        title = f"{event_title} - {m.get('title') or m.get('question') or ''}"
        terms = m.get("assetPriceTerms") or {}
        is_btc = (terms.get("marketType", "").endswith("UP_DOWN")
                  and terms.get("asset", {}).get("symbol") == "btc")
        with st.spinner("Working it out..."):
            if is_btc:
                p, why = price_odds(terms)
            else:
                ai = st.session_state.setdefault("ai", {})
                if m["slug"] not in ai:
                    ai[m["slug"]] = ai_odds(title, m.get("description") or rules)
                p, why = ai[m["slug"]]
            bid, ask = quotes(m['slug'])
            coef = float(m.get("feeCoefficient") or 0)
        edges = {name: c - cost - coef * cost * (1 - cost) for name, c, cost in
                 (("Yes / Up", p, ask), ("No / Down", 1 - p, 1 - bid))}
        best = max(edges, key=edges.get)
        if edges[best] >= 0.05:
            verdict, color = f"Possible value: {best}", "#f2b63d"
        else:
            verdict, color = "Skip this one", "#8d99a6"
        top, chance = ("YES", p) if p >= 0.5 else ("NO", 1 - p)
        strength = "Strong favorite" if chance >= 0.75 else "Lean" if chance >= 0.6 else "Toss-up"
        label = m.get("title") or m.get("question") or ""
        st.markdown(
            f'<div class="ticket"><div class="row"><div><div class="dim">Likely winner</div>'
            f'<div class="big">{top}</div><div class="dim">{html.escape(label)}</div></div>'
            f'<div style="text-align:right"><div class="dim">{strength}</div>'
            f'<div class="big">{chance:.0%}</div></div></div></div>', unsafe_allow_html=True)
        entry = st.session_state.history.setdefault(
            m["slug"], {"market": title, "slug": m["slug"], "tool": p, "price": (bid + ask) / 2})
        st.markdown(
            f'<div class="ticket"><div class="verdict" style="color:{color}">{verdict}</div>'
            f'<div class="row dim">{html.escape(title)}</div>'
            f'<div class="row"><div><div class="dim">Yes / Up</div>'
            f'<div class="big" style="color:#2fcf8b">{p:.0%}</div></div>'
            f'<div style="text-align:right"><div class="dim">No / Down</div>'
            f'<div class="big" style="color:#f0616d">{1 - p:.0%}</div></div></div>'
            f'<div class="bar"><div style="width:{p * 100:.0f}%"></div></div>'
            f'<div class="row dim"><span>Costs {ask * 100:.0f}¢<br>Expected '
            f'{edges["Yes / Up"] * 100:+.1f}¢</span><span style="text-align:right">Costs '
            f'{(1 - bid) * 100:.0f}¢<br>Expected {edges["No / Down"] * 100:+.1f}¢</span></div></div>',
            unsafe_allow_html=True)
        with st.expander("Why this estimate", expanded=is_btc):
            st.markdown(why.replace("$", "\\$"))
        st.caption(f"Updated {time.strftime('%H:%M:%S', time.gmtime())} UTC. Refreshes every 10 seconds.")
        if entry.get("mine"):
            st.write(f"Your pick: **{entry['mine']}** at {entry['cost'] * 100:.0f}¢")
        else:
            choice = st.radio("Which one did you choose?", ["Yes / Up", "No / Down"],
                              index=None, horizontal=True, key=f"choice-{m['slug']}")
            if st.button("Save my pick", disabled=choice is None):
                entry.update(mine=choice, fee=coef, cost=ask if choice.startswith("Yes") else 1 - bid)
                save()
                st.rerun(scope="fragment")
    except (LookupError, SystemExit) as e:
        st.warning(str(e))
    except Exception as e:
        st.error(f"Couldn't get the odds: {e}")


st.markdown(
    '<div class="hero"><h1>Odds <span>Desk</span></h1>'
    '<div class="dim">Read a market, get an estimate, decide for yourself.</div>'
    '<div class="chips"><span class="chip">Polymarket US</span><span class="chip">Kalshi</span>'
    '<span class="chip">Paper trading</span><span class="chip">You place every trade</span></div></div>',
    unsafe_allow_html=True)
check_tab, score_tab, record_tab, pro_tab, hold_tab, scan_tab = st.tabs(["Check a market", "Scoreboard", "Win / Loss", "BTC 5-min", "My positions", "Best edge"])

with check_tab:
    a, b = st.columns(2)
    a.button("Bitcoin · this 5 minutes", on_click=quick, args=(5, "5m"))
    b.button("Bitcoin · this hour", on_click=quick, args=(60, "1h"))
    link = st.text_input("Paste a Polymarket US or Kalshi link and the answer appears", key="link")
    if link:
        try:
            event_title, rules, markets = find(link)
            markets = [m for m in markets if not m.get("closed")]
            if not markets:
                raise LookupError("That market is closed. Try a newer one.")
            i = st.selectbox("Market", range(len(markets)), format_func=lambda n:
                             markets[n].get("title") or markets[n].get("question") or markets[n]["slug"])
            m = markets[i]
            live(m, event_title, rules)
        except (LookupError, SystemExit) as e:
            st.warning(str(e))
        except Exception as e:
            st.error(f"Couldn't get the odds: {e}")

with score_tab:
    history = st.session_state.get("history", {})
    if history:
        st.dataframe([{"Market": h["market"], "Tool": f"{h['tool']:.0%}",
                       "Polymarket": f"{h['price']:.0%}"} for h in history.values()])
        if st.button("Check results"):
            mine, theirs = [], []
            for h in history.values():
                try:
                    won = settle(h['slug'])
                except (requests.HTTPError, KeyError):
                    continue
                mine.append((h["tool"] >= 0.5) == (won >= 0.5))
                theirs.append((h["price"] >= 0.5) == (won >= 0.5))
            if mine:
                st.write(f"{len(mine)} finished. Tool picked the winner {sum(mine)} times, "
                         f"Polymarket {sum(theirs)} times.")
            else:
                st.write("Nothing has settled yet.")
        st.caption("Saved on the app server. It can reset when the app restarts.")
    else:
        st.write("Check a market and it will show up here.")

with record_tab:
    st.caption("Counts the picks you saved, as if each was one share at the price shown then.")
    if st.button("Update record"):
        wins = losses = 0
        profit = 0.0
        for h in st.session_state.history.values():
            if not h.get("mine"):
                continue
            try:
                won = settle(h['slug'])
            except (requests.HTTPError, KeyError):
                continue
            if won not in (0.0, 1.0):
                continue
            hit = h["mine"].startswith("Yes") == (won == 1.0)
            wins, losses = wins + hit, losses + (not hit)
            profit += hit - h["cost"] - h["fee"] * h["cost"] * (1 - h["cost"])
        if wins + losses:
            x, y, z = st.columns(3)
            x.metric("Wins - losses", f"{wins} - {losses}")
            y.metric("Win rate", f"{wins / (wins + losses):.0%}")
            z.metric("Profit per share, total", f"{profit * 100:+.0f}¢")
        else:
            st.write("None of your picks have finished yet.")

with pro_tab:
    signals.render(price_odds)


def estimate(m, title, rules):
    terms = m.get("assetPriceTerms") or {}
    if terms.get("marketType", "").endswith("UP_DOWN") and terms.get("asset", {}).get("symbol") == "btc":
        return price_odds(terms)[0]
    ai = st.session_state.setdefault("ai", {})
    if m["slug"] not in ai:
        try:
            ai[m["slug"]] = ai_odds(title, m.get("description") or rules)
        except SystemExit as e:
            raise LookupError(str(e))
    return ai[m["slug"]][0]


with hold_tab:
    positions.render(find, estimate, quotes)

with scan_tab:
    scanner.render(estimate, quotes)
