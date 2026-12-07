#!/usr/bin/env python3
"""Krypto-halytys.

Käy läpi Hyperliquidin perpit ja lähettää Telegram-viestin, kun 15 min, 1 h ja 6 h
ovat kaikki samassa suunnassa täydellä pistemäärällä (+4/4 tai -4/4).
Pisteytys on sama kuin Krypto Long/Short -apurisivulla.
Ei tarvitse ulkopuolisia kirjastoja.
"""
import json, math, os, sys, time, urllib.error, urllib.request

API = "https://api.hyperliquid.xyz/info"
MIN_DAY_VOLUME = float(os.environ.get("MIN_DAY_VOLUME", "10000000"))  # dollaria / vrk
MIN_SCORE = int(os.environ.get("MIN_SCORE", "4"))
STATE_FILE = "state.json"
HOUR = 3_600_000


def post(url, payload, retries=4):
    data = json.dumps(payload).encode()
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            last = e
            if e.code == 429 or e.code >= 500:
                time.sleep(2 * (i + 1))
                continue
            raise
        except Exception as e:  # verkkovirhe
            last = e
            time.sleep(2 * (i + 1))
    raise RuntimeError(f"pyyntö epäonnistui: {url} ({last})")


def candles(coin, interval, n):
    ms = {"15m": 900_000, "1h": HOUR}[interval]
    now = int(time.time() * 1000)
    res = post(API, {"type": "candleSnapshot",
                     "req": {"coin": coin, "interval": interval,
                             "startTime": now - (n + 2) * ms, "endTime": now}})
    out = []
    for c in res:
        if c["t"] + ms <= now:  # vain suljetut kynttilät
            out.append({"t": c["t"], "o": float(c["o"]), "h": float(c["h"]),
                        "l": float(c["l"]), "c": float(c["c"])})
    return out


def to6h(c1h):
    groups = {}
    for c in c1h:
        groups.setdefault(c["t"] // (6 * HOUR), []).append(c)
    out = []
    for k in sorted(groups):
        b = groups[k]
        if len(b) == 6:
            out.append({"t": b[0]["t"], "o": b[0]["o"], "h": max(x["h"] for x in b),
                        "l": min(x["l"] for x in b), "c": b[-1]["c"]})
    return out


def ema(a, n):
    k = 2 / (n + 1)
    o = [a[0]]
    for x in a[1:]:
        o.append(x * k + o[-1] * (1 - k))
    return o


def rsi_series(c):
    n = len(c)
    r = [None] * n
    if n < 16:
        return r
    g = l = 0.0
    for i in range(1, 15):
        d = c[i] - c[i - 1]
        if d > 0:
            g += d
        else:
            l -= d
    g /= 14
    l /= 14
    r[14] = 100 - 100 / (1 + g / (l or 1e-9))
    for i in range(15, n):
        d = c[i] - c[i - 1]
        g = (g * 13 + max(d, 0)) / 14
        l = (l * 13 + max(-d, 0)) / 14
        r[i] = 100 - 100 / (1 + g / (l or 1e-9))
    return r


def atr_last(cs):
    tr = [cs[0]["h"] - cs[0]["l"]]
    for p, c in zip(cs, cs[1:]):
        tr.append(max(c["h"] - c["l"], abs(c["h"] - p["c"]), abs(c["l"] - p["c"])))
    a = sum(tr[:14]) / 14
    for x in tr[14:]:
        a = (a * 13 + x) / 14
    return a


def score(cs):
    """Pisteet -4...+4 viimeisimmälle suljetulle kynttilälle (sama kuin sivulla)."""
    c = [x["c"] for x in cs]
    n = len(c)
    if n < 60:
        return None
    e20, e50, e12, e26 = ema(c, 20), ema(c, 50), ema(c, 12), ema(c, 26)
    macd = [a - b for a, b in zip(e12, e26)]
    sg = ema(macd, 9)
    hist = [m - s for m, s in zip(macd, sg)]
    rsi = rsi_series(c)
    i = n - 1
    s = 0
    if c[i] > e50[i] and e20[i] > e50[i]:
        s += 1
    elif c[i] < e50[i] and e20[i] < e50[i]:
        s -= 1
    if hist[i] > 0 and hist[i] > hist[i - 1]:
        s += 1
    elif hist[i] < 0 and hist[i] < hist[i - 1]:
        s -= 1
    if rsi[i] > 60:
        s += 1
    elif rsi[i] < 40:
        s -= 1
    w = c[i - 19:i + 1]
    m = sum(w) / 20
    sd = math.sqrt(sum((x - m) ** 2 for x in w) / 20)
    lo, up = m - 2 * sd, m + 2 * sd
    pb = (c[i] - lo) / ((up - lo) or 1e-9)
    if pb > 0.8:
        s += 1
    elif pb < 0.2:
        s -= 1
    if (s >= 3 and rsi[i] > 75) or (s <= -3 and rsi[i] < 25):
        s += -1 if s > 0 else 1  # venynyt liike: vähennetään yksi piste
    return s


def sign(x):
    return (x > 0) - (x < 0)


def levels(c1h, d):
    last = c1h[-1]["c"]
    a = atr_last(c1h)
    lo = min(x["l"] for x in c1h[-10:])
    hi = max(x["h"] for x in c1h[-10:])
    sw = max(lo - 0.2 * a, last - 3 * a) if d > 0 else min(hi + 0.2 * a, last + 3 * a)
    r = abs(last - sw)
    if r < a:
        r = 1.5 * a
    stop = last - d * r
    return last, stop, [last + d * k * r for k in (1.5, 2.5, 4)]


def fmt(x):
    return f"{x:,.2f}" if x >= 100 else f"{x:.5g}"


def send(token, chat, text):
    post(f"https://api.telegram.org/bot{token}/sendMessage", {"chat_id": chat, "text": text})


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except Exception:
        return {}


def main():
    token = os.environ.get("TELEGRAM_TOKEN")
    chat = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        sys.exit("TELEGRAM_TOKEN ja TELEGRAM_CHAT_ID puuttuvat (lisää ne GitHubin Secrets-kohtaan).")
    if os.environ.get("SEND_TEST") == "1":
        send(token, chat, "✅ Krypto-hälytys toimii. Saat viestin, kun 15 min, 1 h ja 6 h ovat kaikki ±4/4 samaan suuntaan.")
        print("Testiviesti lähetetty")
        return

    meta, ctxs = post(API, {"type": "metaAndAssetCtxs"})
    coins = [u["name"] for u, c in zip(meta["universe"], ctxs)
             if not u.get("isDelisted") and float(c.get("dayNtlVlm") or 0) >= MIN_DAY_VOLUME]
    print(f"Tarkistetaan {len(coins)} kolikkoa")

    hits, errors = {}, 0
    for coin in coins:
        try:
            time.sleep(0.5)
            h1 = candles(coin, "1h", 720)
            s1, s6 = score(h1), score(to6h(h1))
            if s1 is None or s6 is None:
                continue
            if min(abs(s1), abs(s6)) < MIN_SCORE or sign(s1) != sign(s6):
                continue
            time.sleep(0.5)
            s15 = score(candles(coin, "15m", 150))
            if s15 is None or abs(s15) < MIN_SCORE or sign(s15) != sign(s1):
                continue
            d = sign(s1)
            hits[f"{coin}|{'LONG' if d > 0 else 'SHORT'}"] = (coin, d, s15, s1, s6, levels(h1, d))
        except Exception as e:
            errors += 1
            print(f"{coin}: {e}")

    if errors > len(coins) / 2:
        sys.exit("Liian monta virhettä, tarkistus epäonnistui.")

    state = load_state()
    for key, (coin, d, s15, s1, s6, (last, stop, tps)) in hits.items():
        if key in state:
            continue  # sama signaali on jo ilmoitettu
        pct = (stop / last - 1) * 100
        text = (f"🔔 {coin} {'LONG' if d > 0 else 'SHORT'}\n"
                f"15 min {s15:+d} · 1 h {s1:+d} · 6 h {s6:+d}\n"
                f"Hinta {fmt(last)}\n"
                f"Stop {fmt(stop)} ({pct:+.1f} %)\n"
                f"TP1 {fmt(tps[0])} · TP2 {fmt(tps[1])} · TP3 {fmt(tps[2])}\n\n"
                "Sääntöpohjainen signaali, ei sijoitusneuvontaa. Tarkista tasot pörssistä.")
        send(token, chat, text)
        print("Ilmoitettu:", key)

    # tallennetaan vain nykyiset signaalit; poistunut signaali voidaan ilmoittaa uudelleen
    new_state = {k: state.get(k, int(time.time())) for k in hits}
    if new_state != state:
        with open(STATE_FILE, "w") as f:
            json.dump(new_state, f, indent=1)


if __name__ == "__main__":
    main()
