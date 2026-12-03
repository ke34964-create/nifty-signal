import pandas as pd
import requests
import streamlit as st
import yfinance as yf

INDICES = {"NIFTY 50": "^NSEI", "BANK NIFTY": "^NSEBANK"}
LEVELS = [0.4, 1.0, 1.5, 2.0, 2.5]


@st.cache_data(ttl=60, show_spinner=False)
def load(symbol, interval, period):
    df = yf.Ticker(symbol).history(period=period, interval=interval)
    if df.empty:
        return df
    if interval.endswith("m"):  # adhoori candle hatao
        step = pd.Timedelta(minutes=int(interval[:-1]))
        df = df[df.index + step <= pd.Timestamp.now(tz=df.index.tz)]
    return df[["Open", "High", "Low", "Close"]].dropna()


@st.cache_data(ttl=1800, show_spinner=False)
def fetch_fii_dii():
    """NSE se FII/DII (cash market, Rs crore). Fail hone par error uthata hai."""
    s = requests.Session()
    s.headers.update({"User-Agent": "Mozilla/5.0", "Accept": "application/json",
                      "Referer": "https://www.nseindia.com/"})
    s.get("https://www.nseindia.com", timeout=10)
    r = s.get("https://www.nseindia.com/api/fiidiiTradeReact", timeout=10)
    r.raise_for_status()
    out = {}
    for row in r.json():
        key = "FII" if row["category"].upper().startswith("FII") else "DII"
        out[key] = float(str(row["netValue"]).replace(",", ""))
        out["date"] = row["date"]
    if "FII" not in out or "DII" not in out:
        raise ValueError("FII/DII data adhoora hai")
    return out


def rsi(close):
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    down = (-d.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    return 100 - 100 / (1 + up / down)


def atr(df):
    prev = df["Close"].shift()
    tr = pd.concat([df["High"] - df["Low"], (df["High"] - prev).abs(),
                    (df["Low"] - prev).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / 14, adjust=False).mean()


def ema(s, n):
    return s.ewm(span=n, adjust=False).mean()


def analyse(intra, daily, fii=None, dii=None):
    """Har factor +1 (tezi), -1 (mandi) ya 0. fii/dii None ho to gine nahi jaate."""
    c, d = intra["Close"], daily["Close"]
    sign = lambda x: 1 if x > 0 else -1 if x < 0 else 0
    r = rsi(c).iloc[-1]
    factors = {
        "Intraday trend (EMA 9 vs 21)": sign(ema(c, 9).iloc[-1] - ema(c, 21).iloc[-1]),
        "Bhaav vs EMA 50": sign(c.iloc[-1] - ema(c, 50).iloc[-1]),
        f"RSI ({r:.0f})": 1 if r > 55 else -1 if r < 45 else 0,
        "Daily trend (20 EMA)": sign(d.iloc[-1] - ema(d, 20).iloc[-1]),
    }
    if fii is not None:
        factors[f"FII net ({fii:,.0f} Cr)"] = 1 if fii > 500 else -1 if fii < -500 else 0
    if dii is not None:
        factors[f"DII net ({dii:,.0f} Cr)"] = 1 if dii > 500 else -1 if dii < -500 else 0
    score = sum(factors.values())
    need = max(3, round(len(factors) * 0.6))
    side = 1 if score >= need else -1 if score <= -need else 0
    return factors, score, side


def main():
    st.set_page_config(page_title="Nifty & Bank Nifty Signal")
    st.title("📈 Nifty & Bank Nifty")

    interval = st.sidebar.selectbox("Timeframe", ["5m", "15m", "30m"], index=1)
    atr_mult = st.sidebar.slider("SL (ATR guna)", 0.5, 3.0, 1.5, 0.1)
    if st.sidebar.button("🔄 Refresh"):
        st.cache_data.clear()

    fii = dii = None
    try:
        f = fetch_fii_dii()
        fii, dii = f["FII"], f["DII"]
        st.caption(f"FII/DII: NSE, tareekh {f['date']}")
    except Exception:
        st.warning("NSE se FII/DII data nahi mila. Neeche khud bhariye.")
        if st.checkbox("FII/DII khud bharna hai"):
            fii = st.number_input("FII net (Rs Cr)", value=0.0, step=100.0)
            dii = st.number_input("DII net (Rs Cr)", value=0.0, step=100.0)

    for tab, (name, symbol) in zip(st.tabs(list(INDICES)), INDICES.items()):
        with tab:
            try:
                intra = load(symbol, interval, "30d")
                daily = load(symbol, "1d", "1y")
            except Exception as e:
                st.error(f"Data nahi mila: {e}")
                continue
            if len(intra) < 60 or len(daily) < 30:
                st.error("Kaafi data nahi mila.")
                continue
            factors, score, side = analyse(intra, daily, fii, dii)
            price = intra["Close"].iloc[-1]
            st.metric(name, f"{price:,.2f}")
            st.caption(f"Candle: {intra.index[-1]:%d %b %Y, %H:%M}. Data late ho sakta hai.")
            if side == 0:
                st.info(f"**WAIT: saaf signal nahi** (score {score})")
            else:
                risk = atr(intra).iloc[-1] * atr_mult
                lines = [f"**{'BUY' if side == 1 else 'SELL'} Observation @ {price:,.2f}** (score {score})",
                         f"Ref SL: {price - side * risk:,.2f}"]
                lines += [f"Ref Lvl {i}: {price + side * risk * m:,.2f}"
                          for i, m in enumerate(LEVELS, 1)]
                (st.success if side == 1 else st.error)("  \n".join(lines))
            icon = {1: "🟢 Tezi", -1: "🔴 Mandi", 0: "⚪ Neutral"}
            st.dataframe(pd.DataFrame({"Factor": list(factors),
                                       "Raay": [icon[v] for v in factors.values()]}),
                         hide_index=True)
            st.line_chart(intra["Close"].tail(100).reset_index(drop=True))

    st.caption("Score probability nahi hai. Yeh logic backtest nahi hua. Investment salah nahi.")


if __name__ == "__main__":
    main()
