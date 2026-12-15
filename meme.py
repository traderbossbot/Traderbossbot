#!/usr/bin/env python3
"""Meemitutka (Solana): hakee uusia kolikoita, suodattaa ne ja lähettää hälytyksen Telegramiin.

Ajetaan GitHub Actionsissa (meme.yml) 5 min välein. Vain Pythonin vakiokirjasto.
Tila: meme_state.json (jo ilmoitetut kolikot). Raportti lähetetään myös Cloudflare-botille (/meme-komento).
"""
import json, os, sys, time, urllib.error, urllib.request
from datetime import datetime, timezone

STATE_FILE = "meme_state.json"
UA = "Mozilla/5.0 (krypto-meemitutka)"


def env(name, default=""):
    v = (os.environ.get(name) or "").strip()
    return v if v else default


def num(name, default):
    try:
        return float(env(name, str(default)))
    except ValueError:
        sys.exit(f"Asetus {name} ei ole luku.")


CFG = {
    "min_liq": num("MEME_MIN_LIQ", 12000), "min_fdv": num("MEME_MIN_FDV", 30000), "max_fdv": num("MEME_MAX_FDV", 30e6),
    "min_age": num("MEME_MIN_AGE_MIN", 30), "max_age": num("MEME_MAX_AGE_H", 48) * 60, "min_buyers": num("MEME_MIN_BUYERS", 60),
    "max_h1": num("MEME_MAX_H1", 150), "min_vol_liq": num("MEME_MIN_VOL_LIQ", 0.3), "max_vol_liq": num("MEME_MAX_VOL_LIQ", 25),
    "max_alerts": int(num("MEME_MAX_PER_RUN", 3)),
}
GT = "https://api.geckoterminal.com/api/v2/networks/solana"
DEX = "https://api.dexscreener.com"


def get_json(url, accept="application/json", retries=3):
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={"accept": accept, "user-agent": UA})
            with urllib.request.urlopen(req, timeout=25) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code} ({url.split('/')[2]})"
            if e.code == 429 or e.code >= 500:
                time.sleep(3 * (i + 1))
                continue
            break
        except Exception as e:
            last = f"{type(e).__name__} ({url.split('/')[2]})"
            time.sleep(2 * (i + 1))
    raise RuntimeError(last or "tuntematon virhe")


def post_json(url, payload, headers=None):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                 headers={"content-type": "application/json", "user-agent": UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.status


def fl(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def iso_ts(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return time.time()


# ---------------------------------------------------------------- lähteet
def from_gecko(p):
    a, rel = p.get("attributes") or {}, p.get("relationships") or {}
    bid = (((rel.get("base_token") or {}).get("data")) or {}).get("id", "")
    tx = ((a.get("transactions") or {}).get("h1")) or {}
    pc, vol = a.get("price_change_percentage") or {}, a.get("volume_usd") or {}
    name = str(a.get("name") or "?")
    if name.upper().endswith("/ SOL"):
        name = name[:-5].strip()
    return {"mint": bid.replace("solana_", ""), "pool": a.get("address"), "name": name, "src": "gecko",
            "age": (time.time() - iso_ts(a.get("pool_created_at"))) / 60, "liq": fl(a.get("reserve_in_usd")),
            "fdv": fl(a.get("fdv_usd") or a.get("market_cap_usd")), "vol1": fl(vol.get("h1")), "vol24": fl(vol.get("h24")),
            "buys": fl(tx.get("buys")), "sells": fl(tx.get("sells")),
            "buyers": fl(tx["buyers"]) if tx.get("buyers") is not None else None,
            "sellers": fl(tx["sellers"]) if tx.get("sellers") is not None else None,
            "ch1": fl(pc.get("h1")), "ch6": fl(pc.get("h6")), "ch24": fl(pc.get("h24")), "links": None}


def from_dex(p):
    inf = p.get("info") or {}
    tx = ((p.get("txns") or {}).get("h1")) or {}
    pc, vol = p.get("priceChange") or {}, p.get("volume") or {}
    links = {"web": [x.get("url") for x in inf.get("websites", []) if x.get("url")][:2],
             "soc": [(str(x.get("type") or "link"), x.get("url")) for x in inf.get("socials", []) if x.get("url")][:4]}
    return {"mint": (p.get("baseToken") or {}).get("address"), "pool": p.get("pairAddress"),
            "name": (p.get("baseToken") or {}).get("symbol") or "?", "src": "dex",
            "age": (time.time() - fl(p.get("pairCreatedAt")) / 1000) / 60 if p.get("pairCreatedAt") else 0,
            "liq": fl((p.get("liquidity") or {}).get("usd")), "fdv": fl(p.get("fdv") or p.get("marketCap")),
            "vol1": fl(vol.get("h1")), "vol24": fl(vol.get("h24")), "buys": fl(tx.get("buys")), "sells": fl(tx.get("sells")), "buyers": None, "sellers": None,
            "ch1": fl(pc.get("h1")), "ch6": fl(pc.get("h6")), "ch24": fl(pc.get("h24")), "links": links}


def discover(errs):
    pools = {}
    for url in (f"{GT}/new_pools?page=1", f"{GT}/new_pools?page=2", f"{GT}/trending_pools?duration=1h"):
        try:
            for p in (get_json(url, "application/json;version=20230302").get("data") or []):
                i = from_gecko(p)
                if i["mint"] and i["mint"] not in pools:
                    pools[i["mint"]] = i
        except Exception as e:
            errs.append(str(e))
        time.sleep(1.5)
    mints = []
    for url in (f"{DEX}/token-profiles/latest/v1", f"{DEX}/token-boosts/latest/v1"):
        try:
            for x in get_json(url):
                m = x.get("tokenAddress")
                if x.get("chainId") == "solana" and m and m not in pools and m not in mints:
                    mints.append(m)
        except Exception as e:
            errs.append(str(e))
    if mints:
        try:
            best = {}
            for p in get_json(f"{DEX}/tokens/v1/solana/{','.join(mints[:30])}"):
                m = (p.get("baseToken") or {}).get("address")
                if m and p.get("chainId") == "solana" and fl((p.get("liquidity") or {}).get("usd")) >= fl((best.get(m) or {}).get("_liq")):
                    best[m] = {**p, "_liq": fl((p.get("liquidity") or {}).get("usd"))}
            for m, p in best.items():
                pools[m] = from_dex(p)
        except Exception as e:
            errs.append(str(e))
    return list(pools.values())


# ---------------------------------------------------------------- suodatus
def evaluate(i):
    c, why = CFG, []
    if not i["mint"] or not i["pool"]:
        why.append("tiedot puuttuvat")
    if i["age"] < c["min_age"]:
        why.append(f"liian uusi ({round(i['age'])} min, väh. {c['min_age']:.0f})")
    if i["age"] > c["max_age"]:
        why.append("liian vanha")
    if i["liq"] < c["min_liq"]:
        why.append(f"likviditeetti {i['liq'] / 1000:.0f}k $ alle {c['min_liq'] / 1000:.0f}k")
    if i["fdv"] < c["min_fdv"] or i["fdv"] > c["max_fdv"]:
        why.append(f"FDV {i['fdv'] / 1e6:.2f} milj. $ rajojen ulkopuolella")
    if i["buyers"] is None:
        if i["buys"] + i["sells"] < c["min_buyers"] * 3:
            why.append(f"kauppoja 1h vain {i['buys'] + i['sells']:.0f}")
    elif i["buyers"] < c["min_buyers"]:
        why.append(f"ostajia 1h vain {i['buyers']:.0f}")
    if i["buys"] < i["sells"] * 0.8:
        why.append("myyntipainetta (ostoja selvästi vähemmän kuin myyntejä)")
    vl = i["vol1"] / i["liq"] if i["liq"] else 0
    if vl < c["min_vol_liq"]:
        why.append("volyymi pieni likviditeettiin nähden")
    if vl > c["max_vol_liq"]:
        why.append("volyymi epäilyttävän suuri likviditeettiin nähden")
    if i["ch1"] > c["max_h1"]:
        why.append(f"jo noussut {i['ch1']:.0f} % tunnissa (myöhäistä)")
    if i["ch1"] < -30:
        why.append("laskussa")
    return why


def rugcheck(mint):
    j = get_json(f"https://api.rugcheck.xyz/v1/tokens/{mint}/report/summary", retries=2)
    risks = j.get("risks") or []
    return {"danger": [x.get("name") for x in risks if x.get("level") == "danger"],
            "warn": [x.get("name") for x in risks if x.get("level") == "warn"]}


def dex_links(mint):
    """Hakee projektin sivun ja sosiaalisen median: DexScreener, sitten GeckoTerminal, sitten pump.fun."""
    web, soc = [], []

    def add(w, kind, url):
        if url and url.startswith("http") and url not in [x[1] for x in soc] and url not in web:
            (web if w else soc).append(url if w else (kind, url))

    try:
        j = get_json(f"{DEX}/tokens/v1/solana/{mint}", retries=2)
        for p in j if isinstance(j, list) else []:
            inf = p.get("info") or {}
            for x in inf.get("websites", []):
                add(True, "", x.get("url"))
            for x in inf.get("socials", []):
                add(False, str(x.get("type") or "link"), x.get("url"))
            if web or soc:
                break
    except Exception as e:
        print("DexScreener-linkit:", e)
    if not (web and soc):
        try:
            a = (get_json(f"{GT}/tokens/{mint}/info", "application/json;version=20230302", retries=2).get("data") or {}).get("attributes") or {}
            for u in a.get("websites") or []:
                add(True, "", u)
            if a.get("twitter_handle"):
                add(False, "twitter", "https://x.com/" + str(a["twitter_handle"]).lstrip("@"))
            if a.get("telegram_handle"):
                add(False, "telegram", "https://t.me/" + str(a["telegram_handle"]).lstrip("@"))
            if a.get("discord_url"):
                add(False, "discord", a["discord_url"])
        except Exception as e:
            print("Gecko-linkit:", e)
    if not (web and soc) and mint.endswith("pump"):
        try:
            j = get_json(f"https://frontend-api-v3.pump.fun/coins/{mint}", retries=1)
            add(True, "", j.get("website"))
            add(False, "twitter", j.get("twitter"))
            add(False, "telegram", j.get("telegram"))
        except Exception as e:
            print("pump.fun-linkit:", e)
    return {"web": web[:2], "soc": soc[:4]}


# ---------------------------------------------------------------- viestit
def age_txt(m):
    return f"{m:.0f} min" if m < 120 else (f"{m / 60:.1f} h" if m < 2880 else f"{m / 1440:.1f} pv")


def big(x):
    return f"{x / 1e6:.2f} milj. $" if x >= 1e6 else f"{x / 1000:.0f}k $"


def sg(x):
    return f"{'+' if x >= 0 else ''}{x:.0f} %"


def warnings(i, rc):
    w = []
    if i["fdv"] < 100000:
        w.append("Hyvin pieni kolikko: hinta heiluu helposti ja ulosmeno voi olla vaikea.")
    if i["liq"] < 20000:
        w.append(f"Ohut likviditeetti ({i['liq'] / 1000:.0f}k $): jo pieni myynti laskee hintaa paljon.")
    if i["ch1"] > 100:
        w.append(f"Noussut {i['ch1']:.0f} % tunnissa: sisäänmeno on jo myöhäinen.")
    if i["ch24"] > 500:
        w.append(f"Noussut {i['ch24']:.0f} % vuorokaudessa: iso osa noususta on jo tehty.")
    vl = i["vol1"] / i["liq"] if i["liq"] else 0
    if vl > 10:
        w.append(f"Tunnin kauppa {vl:.0f}-kertainen likviditeettiin nähden: vilkasta, voi olla botteja.")
    if i.get("vol24") and i["fdv"] and i["vol24"] / i["fdv"] > 20:
        w.append(f"24 h volyymi {big(i['vol24'])} on {i['vol24'] / i['fdv']:.0f}-kertainen arvoon nähden: epäilyttävän paljon kauppaa.")
    if i["buys"] < i["sells"]:
        w.append("Myyntejä on enemmän kuin ostoja viimeisen tunnin aikana.")
    if rc:
        for n in rc["warn"]:
            if any(k in n.lower() for k in ("holder", "owner", "creator", "insider", "unlocked")):
                w.append(f"RugCheck varoittaa: {n} (omistus keskittynyt tai likviditeetti irrotettavissa).")
    return w


def alert_text(i, rc, lk):
    if rc is None:
        sec = "⚠ Turvatarkistus (RugCheck) ei onnistunut: tarkista itse ennen ostoa."
    elif rc["warn"]:
        sec = "Turva (RugCheck): ei vakavia varoituksia. Huomioitavaa: " + ", ".join(rc["warn"][:4])
    else:
        sec = "Turva (RugCheck): ei vakavia varoituksia."
    has_x = bool(lk) and any("x.com" in u or "twitter.com" in u for _, u in lk["soc"])
    srch = f"X-haku osoitteella (näet kuka kolikosta puhuu): https://x.com/search?q={i['mint']}"
    if lk and (lk["web"] or lk["soc"]):
        links = "Projektin linkit (tarkista itse X-tilin ikä, seuraajat ja kommentit):\n" + "\n".join(
            ["Sivu: " + u for u in lk["web"]] + [f"{t}: {u}" for t, u in lk["soc"]])
        if not has_x:
            links += "\nX-tiliä ei ilmoitettu: " + srch
    else:
        links = ("⚠ Sivua tai X-tiliä ei löytynyt mistään lähteestä (ei välttämättä huono merkki tuoreessa kolikossa, mutta tarkista).\n"
                 + srch)
    trades = f"Ostoja/myyntejä 1h: {i['buys']:.0f}/{i['sells']:.0f}"
    if i["buyers"] is not None:
        trades += f" · ostajia {i['buyers']:.0f}, myyjiä {i['sellers']:.0f}"
    ws = warnings(i, rc)
    wtxt = ["⚠ Huomioitavaa:"] + [f"• {x}" for x in ws] + [""] if ws else []
    return "\n".join([
        f"🧪 MEEMITUTKA (Solana): {i['name']} · ikä {age_txt(i['age'])}", "Aikainen havainto, ei ostosuositus.", "", *wtxt,
        f"Likviditeetti {big(i['liq'])} · FDV {big(i['fdv'])} · volyymi 1h {big(i['vol1'])}", trades,
        f"Hinta: 1h {sg(i['ch1'])}, 6h {sg(i['ch6'])}, 24h {sg(i['ch24'])}", sec, links, "",
        "Osoite (kopioi fomon tai Phantomin hakuun):", i["mint"], "",
        f"Kaavio: https://dexscreener.com/solana/{i['pool']}", f"Turva: https://rugcheck.xyz/tokens/{i['mint']}", "",
        "Muista: suurin osa uusista meemikolikoista menee nollaan. Käytä vain summa, jonka voit menettää, ja päätä ulosmenosääntö etukäteen."])


def tg(text):
    token, chat = env("TELEGRAM_TOKEN"), env("TELEGRAM_CHAT_ID")
    post_json(f"https://api.telegram.org/bot{token}/sendMessage", {"chat_id": chat, "text": text[:4000], "disable_web_page_preview": True})


def reasons(i):
    """Palauttaa hylkäysperusteet lyhyinä, vakioituina tunnisteina."""
    c, r = CFG, []
    if not i["mint"] or not i["pool"]:
        r.append("tiedot")
    if i["age"] < c["min_age"]:
        r.append("liian uusi")
    if i["age"] > c["max_age"]:
        r.append("liian vanha")
    if i["liq"] < c["min_liq"]:
        r.append("likviditeetti liian pieni")
    if i["fdv"] < c["min_fdv"]:
        r.append("arvo (FDV) liian pieni")
    if i["fdv"] > c["max_fdv"]:
        r.append("arvo (FDV) liian suuri")
    n = i["buyers"] if i["buyers"] is not None else (i["buys"] + i["sells"]) / 3
    if n < c["min_buyers"]:
        r.append("liian vähän ostajia")
    if i["buys"] < i["sells"] * 0.8:
        r.append("myyntipainetta")
    vl = i["vol1"] / i["liq"] if i["liq"] else 0
    if vl < c["min_vol_liq"]:
        r.append("kauppaa liian vähän")
    if vl > c["max_vol_liq"]:
        r.append("kauppa epäilyttävän vilkasta")
    if i["ch1"] > c["max_h1"]:
        r.append("jo noussut liikaa")
    if i["ch1"] < -30:
        r.append("laskussa")
    return r


def one_line(i):
    n = f"{i['buyers']:.0f} ostajaa" if i["buyers"] is not None else f"{i['buys'] + i['sells']:.0f} kauppaa"
    return f"{i['name']} · {age_txt(i['age'])} · likv. {big(i['liq'])} · arvo {big(i['fdv'])} · {n} (1h)"


def detail(i):
    return [f"   Osoite: {i['mint']}", f"   Kaavio: https://dexscreener.com/solana/{i['pool']}"]


def report(allp, passed, sent, rej, errs, last):
    c = CFG
    lines = ["🧪 MEEMITUTKA – tilanne", f"Tarkistettu {len(allp)} uutta Solana-kolikkoa.",
             f"Hälytyksen arvoisia: {len(passed)}"]
    if errs:
        lines.append("⚠ Hakuvirheet: " + "; ".join(sorted(set(errs))[:3]))
    if sent:
        lines += ["", "✅ Hälytetty tällä ajolla:"] + sum([[f"• {one_line(i)}"] + detail(i) for i in sent], [])
    if rej:
        lines += ["", "🚫 Hylätty turvatarkistuksessa:"] + [f"• {i['name']}: {why}" for i, why in rej]
    cnt, near = {}, []
    for i in allp:
        r = reasons(i)
        for w in r:
            cnt[w] = cnt.get(w, 0) + 1
        if 0 < len(r) <= 2 and "liian uusi" not in r and "liian vanha" not in r:
            near.append((len(r), -i["liq"], i, r))
    if cnt:
        lines += ["", "Miksi kolikot putosivat pois (yksi kolikko voi olla useassa):"]
        lines += [f"• {k}: {n} kpl" for k, n in sorted(cnt.items(), key=lambda kv: -kv[1])[:6]]
    if near:
        near.sort(key=lambda x: (x[0], x[1]))
        lines += ["", "👀 Melkein läpi (puuttui vain tämä):"]
        for _, _, i, r in near[:4]:
            try:
                lk = dex_links(i["mint"])
            except Exception:
                lk = {"web": [], "soc": []}
            ext = [f"   Sivu: {u}" for u in lk["web"]] + [f"   {t}: {u}" for t, u in lk["soc"]]
            if not ext:
                ext = [f"   Linkkejä ei löytynyt. X-haku: https://x.com/search?q={i['mint']}"]
            lines += [f"• {one_line(i)}", f"   ✗ {', '.join(r)}"] + ext + detail(i)
    if last:
        lines += ["", "Viimeisimmät hälytykset:"] + [f"• {x['name']}" for x in last[:5]]
    lines += ["", "Nykyiset rajat:",
              f"• likviditeetti vähintään {c['min_liq'] / 1000:.0f}k $",
              f"• arvo (FDV) {c['min_fdv'] / 1000:.0f}k–{c['max_fdv'] / 1e6:.0f} milj. $",
              f"• ikä vähintään {c['min_age']:.0f} min, enintään {c['max_age'] / 60:.0f} h",
              f"• ostajia 1h vähintään {c['min_buyers']:.0f}",
              f"• nousu 1h enintään {c['max_h1']:.0f} %"]
    return "\n".join(lines)


def push_report(text):
    url, sec = env("WORKER_URL").rstrip("/"), env("WEBHOOK_SECRET")
    if not url or not sec:
        return
    try:
        post_json(url + "/memesnap", {"t": int(time.time()), "text": text}, {"x-secret": sec})
        print("Meemiraportti lähetetty Cloudflareen")
    except Exception as e:
        print("Meemiraportin lähetys epäonnistui:", e)


# ---------------------------------------------------------------- pääohjelma
def main():
    if env("MEME").lower() == "off":
        print("MEME=off, ei ajeta.")
        return
    if not env("TELEGRAM_TOKEN") or not env("TELEGRAM_CHAT_ID"):
        sys.exit("TELEGRAM_TOKEN ja TELEGRAM_CHAT_ID puuttuvat.")
    try:
        st = json.load(open(STATE_FILE))
    except (OSError, ValueError):
        st = {}
    before = json.dumps(st, sort_keys=True)
    seen, last, now = st.get("seen", {}), st.get("last", []), time.time()
    errs = []
    allp = discover(errs)
    print(f"Haettu {len(allp)} poolia, virheitä {len(errs)}: {errs[:3]}")
    passed = sorted([i for i in allp if not evaluate(i)], key=lambda i: -(i["buyers"] if i["buyers"] is not None else i["buys"] / 2.5))
    sent, rej = [], []
    for i in passed:
        if i["mint"] in seen or len(sent) >= CFG["max_alerts"]:
            continue
        try:
            rc = rugcheck(i["mint"])
        except Exception as e:
            print("RugCheck:", e)
            rc = None
        if rc and rc["danger"]:
            rej.append((i, "RugCheck: " + ", ".join(rc["danger"])))
            seen[i["mint"]] = now
            continue
        lk = i["links"]
        if lk is None or not (lk["web"] or lk["soc"]):
            try:
                lk = dex_links(i["mint"])
            except Exception as e:
                print("Linkit:", e)
        try:
            tg(alert_text(i, rc, lk))
            seen[i["mint"]] = now
            sent.append(i)
            last.insert(0, {"t": int(now), "name": i["name"], "mint": i["mint"]})
            print("Hälytys:", i["name"], i["mint"])
        except Exception as e:
            print("Telegram epäonnistui:", e)
    st = {"seen": {k: v for k, v in seen.items() if now - v < 72 * 3600}, "last": last[:8]}
    if json.dumps(st, sort_keys=True) != before:
        json.dump(st, open(STATE_FILE, "w"))
    push_report(report(allp, passed, sent, rej, errs, st["last"]))


if __name__ == "__main__":
    main()
