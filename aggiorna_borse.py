#!/usr/bin/env python3
"""
Aggiorna la pagina "Borse mondiali da inizio anno" incrociando piu' fonti.

Per ogni indice calcola:
  - prezzo attuale (ultima chiusura disponibile)
  - valore a inizio anno (ultima chiusura dell'anno precedente)
  - massimo dell'anno (massima chiusura giornaliera dell'anno in corso)
  - massimo storico (massima chiusura giornaliera di tutta la serie) con data
  - variazioni % da inizio anno e dai due massimi

FONTI (ognuna e' facoltativa: il programma usa quelle che rispondono)
  Yahoo Finance   serie storica      nessuna chiave
  Stooq           serie storica      chiave gratuita  -> variabile STOOQ_APIKEY
  FMP             serie 13 mesi      chiave gratuita  -> variabile FMP_APIKEY
                  (Financial Modeling Prep; non entra nel massimo storico)
  CNBC            solo prezzo attuale, nessuna chiave

CONFRONTO
  Per ogni dato le fonti vengono confrontate sulla stessa data. Si tiene il valore su cui
  si trova il maggior numero di fonti entro una tolleranza (0,25% per prezzo e inizio anno,
  0,5% per i massimi). Le fonti che divergono vengono segnalate nella pagina e nel log.
  Fonti d'accordo non sono una prova assoluta: molti servizi ricevono i dati dagli stessi
  fornitori. Servono soprattutto a scoprire dati mancanti, vecchi o con errori.

Usa solo la libreria standard di Python (nessuna installazione necessaria).

Uso:
  python aggiorna_borse.py                      scrive docs/index.html e docs/dati.json
  python aggiorna_borse.py --out pagina.html    sceglie il file di uscita
  python aggiorna_borse.py --demo               usa dati di esempio (nessuna rete)
"""
import argparse
import csv
import io
import json
import os
import sys
import time
from datetime import date, datetime, timezone, timedelta
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

# nome, simbolo Yahoo, simbolo Stooq, simbolo FMP, simbolo CNBC
INDICI = [
    ("S&P 500 (USA)", "^GSPC", "^spx", "^GSPC", ".SPX"),
    ("Nasdaq Comp. (USA)", "^IXIC", "^ndq", "^IXIC", ".IXIC"),
    ("Dow Jones (USA)", "^DJI", "^dji", "^DJI", ".DJI"),
    ("FTSE 100 (UK)", "^FTSE", "^ukx", "^FTSE", ".FTSE"),
    ("DAX (Germania)", "^GDAXI", "^dax", "^GDAXI", ".GDAXI"),
    ("CAC 40 (Francia)", "^FCHI", "^cac", "^FCHI", ".FCHI"),
    ("FTSE MIB (Italia)", "FTSEMIB.MI", "^fmib", "FTSEMIB.MI", ".FTMIB"),
    ("Nikkei 225 (Giappone)", "^N225", "^nkx", "^N225", ".N225"),
    ("Kospi (Corea)", "^KS11", "^kospi", "^KS11", ".KS11"),
    ("Hang Seng (Hong Kong)", "^HSI", "^hsi", "^HSI", ".HSI"),
    ("Shanghai Comp. (Cina)", "000001.SS", "^shc", "000001.SS", ".SSEC"),
]

TOL_PREZZO = 0.0025   # prezzo attuale e inizio anno
TOL_MASSIMO = 0.005   # massimi

HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; borse-aggiorna/2.0)"}
YAHOO_HOSTS = ["query1.finance.yahoo.com", "query2.finance.yahoo.com"]
GRAVITA = {"concordi": 0, "singola": 1, "parziale": 2, "discordanti": 3}


# --------------------------------------------------------------------------- rete

def scarica_testo(urls, tentativi=3):
    """Prova gli indirizzi in ordine, con nuovi tentativi. Si ferma subito sugli errori 'definitivi'."""
    ultimo = None
    for t in range(tentativi):
        definitivi = 0
        for url in urls:
            try:
                with urlopen(Request(url, headers=HEADERS), timeout=25) as r:
                    return r.read().decode("utf-8", errors="replace")
            except HTTPError as e:
                ultimo = e
                if e.code in (400, 401, 403, 404):
                    definitivi += 1
            except (URLError, TimeoutError, ValueError) as e:
                ultimo = e
        if definitivi == len(urls):
            break
        if t < tentativi - 1:
            time.sleep(2 * (t + 1))
    raise RuntimeError("download fallito: %s" % ultimo)


# ------------------------------------------------------------------------- fonti
# Ogni fonte restituisce un dizionario:
#   {"serie": [(data, chiusura), ...], "completo": True/False}   fonti con storico
#   {"ultimo": (data, valore)}                                   fonti con solo il prezzo

def estrai_serie_yahoo(js):
    r = js["chart"]["result"][0]
    scarto = r["meta"].get("gmtoffset", 0)
    chiusure = r["indicators"]["quote"][0]["close"]
    serie = []
    for t, c in zip(r["timestamp"], chiusure):
        if c is None:
            continue
        giorno = datetime.fromtimestamp(t + scarto, tz=timezone.utc).date()
        serie.append((giorno, float(c)))
    return serie


def fonte_yahoo(voce, ctx):
    simbolo = quote(voce["yahoo"])
    fine = int(time.time()) + 86400
    completo = "period1=-2208988800&period2=%d&interval=1d" % fine
    breve = "range=2y&interval=1d"
    for periodo, intero in ((completo, True), (breve, False)):
        urls = ["https://%s/v8/finance/chart/%s?%s" % (h, simbolo, periodo) for h in YAHOO_HOSTS]
        try:
            serie = estrai_serie_yahoo(json.loads(scarica_testo(urls)))
            if serie:
                return {"serie": serie, "completo": intero}
        except Exception as e:
            ultimo = e
    raise ultimo


def fonte_stooq(voce, ctx):
    url = "https://stooq.com/q/d/l/?s=%s&i=d&apikey=%s" % (quote(voce["stooq"]), quote(ctx["stooq_key"]))
    testo = scarica_testo([url])
    if not testo.lstrip().startswith("Date"):
        raise RuntimeError("risposta non valida: %s" % testo[:80].replace("\n", " "))
    serie = []
    for riga in csv.DictReader(io.StringIO(testo)):
        try:
            serie.append((datetime.strptime(riga["Date"], "%Y-%m-%d").date(), float(riga["Close"])))
        except (ValueError, KeyError, TypeError):
            continue
    if not serie:
        raise RuntimeError("nessun dato")
    serie.sort()
    return {"serie": serie, "completo": True}


def fonte_fmp(voce, ctx):
    oggi = date.today()
    url = (
        "https://financialmodelingprep.com/stable/historical-price-eod/light?symbol=%s&from=%s&to=%s&apikey=%s"
        % (quote(voce["fmp"]), date(oggi.year - 1, 12, 1).isoformat(), oggi.isoformat(), quote(ctx["fmp_key"]))
    )
    dati = json.loads(scarica_testo([url]))
    if not isinstance(dati, list) or not dati:
        raise RuntimeError("risposta non valida")
    serie = []
    for r in dati:
        v = r.get("price", r.get("close"))
        if v is None:
            continue
        serie.append((date.fromisoformat(str(r["date"])[:10]), float(v)))
    if not serie:
        raise RuntimeError("nessun dato")
    serie.sort()
    return {"serie": serie, "completo": False}


def scarica_cnbc(simboli):
    url = (
        "https://quote.cnbc.com/quote-html-webservice/restQuote/symbolType/symbol?symbols=%s"
        "&requestMethod=itv&noform=1&partnerId=2&fund=1&exthrs=0&output=json&events=1"
        % quote("|".join(simboli), safe="")
    )
    js = json.loads(scarica_testo([url]))
    voci = js["FormattedQuoteResult"]["FormattedQuote"]
    if isinstance(voci, dict):
        voci = [voci]
    out = {}
    for q in voci:
        try:
            valore = float(str(q["last"]).replace(",", ""))
            giorno = datetime.strptime(str(q["last_time"])[:10], "%Y-%m-%d").date()
            out[q["symbol"]] = (giorno, valore)
        except (KeyError, ValueError, TypeError):
            continue
    return out


def fonte_cnbc(voce, ctx):
    q = ctx["cnbc"].get(voce["cnbc"])
    if not q:
        raise RuntimeError("simbolo %s senza risposta" % voce["cnbc"])
    return {"ultimo": q}


def prepara_fonti():
    """Elenco delle fonti attive e di quelle non attivate (con il motivo)."""
    ctx = {"cnbc": {}}
    attive = [("Yahoo", fonte_yahoo)]
    mancanti = []
    ctx["stooq_key"] = os.environ.get("STOOQ_APIKEY", "").strip()
    if ctx["stooq_key"]:
        attive.append(("Stooq", fonte_stooq))
    else:
        mancanti.append("Stooq (manca STOOQ_APIKEY)")
    ctx["fmp_key"] = os.environ.get("FMP_APIKEY", "").strip()
    if ctx["fmp_key"]:
        attive.append(("FMP", fonte_fmp))
    else:
        mancanti.append("FMP (manca FMP_APIKEY)")
    try:
        ctx["cnbc"] = scarica_cnbc([v[4] for v in INDICI])
        attive.append(("CNBC", fonte_cnbc))
    except Exception as e:
        mancanti.append("CNBC (%s)" % e)
    return ctx, attive, mancanti


# --------------------------------------------------------------------- confronto

def consenso(candidati, tolleranza):
    """candidati: [(fonte, valore)] in ordine di priorita'.
    Sceglie il gruppo piu' numeroso di valori vicini; a parita' vince la fonte con priorita' maggiore."""
    migliore = None
    for _, v in candidati:
        gruppo = [(m, w) for m, w in candidati if abs(w / v - 1) <= tolleranza]
        if migliore is None or len(gruppo) > len(migliore):
            migliore = gruppo
    concordi = [m for m, _ in migliore]
    return {
        "valore": migliore[0][1],
        "fonte": migliore[0][0],
        "concordi": concordi,
        "discordi": [m for m, _ in candidati if m not in concordi],
        "totale": len(candidati),
        "valori": [(m, w) for m, w in candidati],
    }


def stato(c):
    if c["totale"] == 1:
        return "singola"
    if not c["discordi"]:
        return "concordi"
    if len(c["concordi"]) >= 2:
        return "parziale"
    return "discordanti"


def data_piu_comune(date_lista):
    """Data piu' frequente tra le fonti; a parita' la piu' recente."""
    conta = {}
    for d in date_lista:
        conta[d] = conta.get(d, 0) + 1
    return max(conta, key=lambda d: (conta[d], d))


def elabora(nome, fonti):
    """fonti: [(nome_fonte, risultato)] -> dizionario con i dati e l'esito della verifica."""
    controlli = {}  # etichetta -> esito del consenso
    note = []

    # prezzo attuale
    ultimi = []
    for fn, r in fonti:
        d, v = r["serie"][-1] if r.get("serie") else r["ultimo"]
        ultimi.append((fn, d, v))
    data_rif = data_piu_comune([d for _, d, _ in ultimi])
    attuale = consenso([(fn, v) for fn, d, v in ultimi if d == data_rif], TOL_PREZZO)
    controlli["prezzo attuale"] = attuale
    for fn, d, _ in ultimi:
        if d != data_rif:
            note.append("%s ferma al %s (non confrontata)" % (fn, d.strftime("%d/%m")))
    anno = data_rif.year

    serie_fonti = [(fn, r["serie"], r.get("completo", False)) for fn, r in fonti if r.get("serie")]
    if not serie_fonti:
        raise RuntimeError("nessuna fonte con serie storica")

    # inizio anno
    inizi = []
    for fn, serie, _ in serie_fonti:
        prec = [(d, c) for d, c in serie if d.year < anno]
        if prec:
            inizi.append((fn, prec[-1][0], prec[-1][1]))
    if not inizi:
        raise RuntimeError("storico insufficiente")
    data_inizio = data_piu_comune([d for _, d, _ in inizi])
    inizio = consenso([(fn, v) for fn, d, v in inizi if d == data_inizio], TOL_PREZZO)
    controlli["inizio anno"] = inizio

    # massimo dell'anno
    massimi, date_max = [], {}
    for fn, serie, _ in serie_fonti:
        corr = [(c, d) for d, c in serie if d.year == anno]
        if corr:
            c, d = max(corr)
            massimi.append((fn, c))
            date_max[fn] = d
    massimo = consenso(massimi, TOL_MASSIMO)
    controlli["massimo annuale"] = massimo
    data_massimo = date_max[massimo["fonte"]]

    # massimo storico: solo fonti con serie completa (se non ce ne sono, ripiego sulle altre)
    complete = [x for x in serie_fonti if x[2]]
    completo = bool(complete)
    storici, date_storico = [], {}
    for fn, serie, _ in (complete or serie_fonti):
        c, d = max((c, d) for d, c in serie)
        storici.append((fn, c))
        date_storico[fn] = d
    storico = consenso(storici, TOL_MASSIMO)
    controlli["massimo storico"] = storico
    valore_storico, data_storico = storico["valore"], date_storico[storico["fonte"]]
    if massimo["valore"] > valore_storico:
        valore_storico, data_storico = massimo["valore"], data_massimo

    esito = "concordi"
    for etichetta, c in controlli.items():
        s = stato(c)
        if GRAVITA[s] > GRAVITA[esito]:
            esito = s
        if s == "singola":
            note.append("%s: una sola fonte (%s)" % (etichetta, c["fonte"]))
        elif s == "parziale":
            note.append("%s: %s diverge, usato %s" % (etichetta, ", ".join(c["discordi"]), c["fonte"]))
        elif s == "discordanti":
            note.append("%s: fonti discordanti, usato %s" % (etichetta, c["fonte"]))

    return {
        "nome": nome,
        "inizio": inizio["valore"],
        "massimo": massimo["valore"],
        "attuale": attuale["valore"],
        "data": data_rif.isoformat(),
        "storico": valore_storico,
        "data_storico": data_storico.isoformat(),
        "completo": completo,
        "fonti": [fn for fn, _ in fonti],
        "verifica": esito,
        "note": note,
        "dettagli": {k: [{"fonte": m, "valore": w} for m, w in c["valori"]] for k, c in controlli.items()},
    }


def raccogli():
    ctx, attive, mancanti = prepara_fonti()
    print("Fonti attive:", ", ".join(n for n, _ in attive))
    for m in mancanti:
        print("Fonte non attiva:", m, file=sys.stderr)
    risultati, errori = [], []
    for nome, y, s, f, c in INDICI:
        voce = {"yahoo": y, "stooq": s, "fmp": f, "cnbc": c}
        ottenute, falliti = [], []
        for fn, funzione in attive:
            try:
                ottenute.append((fn, funzione(voce, ctx)))
            except Exception as e:
                falliti.append("%s (%s)" % (fn, e))
        for x in falliti:
            print("AVVISO", nome, "- fonte senza dati:", x, file=sys.stderr)
        try:
            r = elabora(nome, ottenute)
            r["falliti"] = falliti
            risultati.append(r)
            print("ok   ", nome, "-", r["verifica"], "-", ", ".join(r["fonti"]))
            for n in r["note"]:
                print("      nota:", n, file=sys.stderr)
        except Exception as e:  # un indice che fallisce non ferma gli altri
            errori.append((nome, str(e)))
            print("ERRORE", nome, "-", e, file=sys.stderr)
    return risultati, errori, {"attive": [n for n, _ in attive], "mancanti": mancanti}


# ------------------------------------------------------------------------- demo

_DEMO = [
    ("Kospi (Corea)", 4214.17, 8801.49, 4911.69, "2026-12-15", 8801.49, "2026-06-01"),
    ("Nikkei 225 (Giappone)", 50339.48, 68703.00, 58061.26, "2026-12-15", 68703.00, "2026-06-03"),
    ("FTSE MIB (Italia)", 44944.54, 53682.00, 49257.77, "2026-12-14", 53682.00, "2026-08-06"),
    ("FTSE 100 (UK)", 9931.38, 10926.53, 10757.71, "2026-12-14", 10926.53, "2026-12-03"),
    ("DAX (Germania)", 24490.41, 26900.00, 25358.32, "2026-12-14", 26900.00, "2026-11-12"),
    ("S&P 500 (USA)", 6845.50, 7820.47, 6984.58, "2026-12-14", 7820.47, "2026-10-06"),
    ("Dow Jones (USA)", 48063.29, 54085.88, 48499.55, "2026-12-14", 54085.88, "2026-08-04"),
    ("CAC 40 (Francia)", 8149.50, 8666.63, 8216.08, "2026-12-14", 8666.63, "2026-08-04"),
    ("Nasdaq Comp. (USA)", 23241.99, 27477.31, 23308.75, "2026-12-14", 27477.31, "2026-10-05"),
    ("Shanghai Comp. (Cina)", 3968.84, 4203.00, 3626.04, "2026-12-15", 6092.06, "2007-10-16"),
    ("Hang Seng (Hong Kong)", 25630.54, 28056.00, 22058.13, "2026-12-15", 33154.12, "2018-01-26"),
]


def dati_demo():
    return [
        {"nome": n, "inizio": i, "massimo": m, "attuale": a, "data": d, "storico": s, "data_storico": ds,
         "completo": True, "fonti": [], "verifica": "demo", "note": [], "dettagli": {}, "falliti": []}
        for n, i, m, a, d, s, ds in _DEMO
    ]


# ------------------------------------------------------------------------ pagina

def f_int(v):
    return "{:,.0f}".format(v).replace(",", ".")


def f_pct(v):
    s = "{:+.1f}".format(v).replace(".", ",")
    return s.replace("-", "−")


def data_it(iso, con_anno=False):
    return datetime.strptime(iso, "%Y-%m-%d").strftime("%d/%m/%Y" if con_anno else "%d/%m")


def adesso_italia():
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Europe/Rome"))
    except Exception:
        return datetime.now(timezone(timedelta(hours=1)))


def esc(testo):
    return str(testo).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def riga_verifica(r):
    v = r["verifica"]
    if v == "demo":
        return '<div class="s">Verifica fonti: non eseguita (dati di esempio)</div>'
    elenco = ", ".join(r["fonti"])
    if v == "concordi":
        testo = "tutte le fonti concordi (%s)" % esc(elenco)
        classe = "s"
    elif v == "singola":
        testo = "alcuni dati da una sola fonte (%s)" % esc(elenco)
        classe = "s w"
    elif v == "parziale":
        testo = "una fonte diverge (%s)" % esc(elenco)
        classe = "s w"
    else:
        testo = "fonti discordanti (%s)" % esc(elenco)
        classe = "s w"
    html = '<div class="%s">Verifica fonti: <b>%s</b></div>' % (classe, testo)
    if v != "concordi":
        html += "".join('<div class="s w">&middot; %s</div>' % esc(n) for n in r["note"])
    return html


def scheda(r):
    inizio, massimo, attuale, storico = r["inizio"], r["massimo"], r["attuale"], r["storico"]
    ytd = (attuale / inizio - 1) * 100
    dal_max = (attuale / massimo - 1) * 100
    dal_storico = (attuale / storico - 1) * 100
    scala = max(inizio, massimo, attuale, storico)
    colore = "#257de0" if ytd >= 0 else "#ec4647"
    etichetta_storico = "Max storico" if r["completo"] else "Max 2 anni"

    def riga(etichetta, valore, col):
        return (
            '<div class="r"><span class="l">%s</span>'
            '<span class="b"><i style="width:%.1f%%;background:%s"></i></span>'
            '<span class="v">%s</span></div>' % (etichetta, valore / scala * 100, col, f_int(valore))
        )

    return (
        '<section class="c"><div class="t"><span>%s</span><b style="color:%s">%s</b></div>%s%s%s%s'
        '<div class="s">Dal massimo annuale: <b>%s</b></div>'
        '<div class="s">Dal massimo storico (%s): <b>%s</b></div>'
        '<div class="s">Dati al %s</div>%s</section>'
        % (
            esc(r["nome"]), colore, f_pct(ytd),
            riga("Inizio anno", inizio, "#9c9c9c"),
            riga("Max anno", massimo, "#c2c2c2"),
            riga(etichetta_storico, storico, "#b8a4f0"),
            riga("Attuale", attuale, colore),
            f_pct(dal_max), data_it(r["data_storico"], True), f_pct(dal_storico),
            data_it(r["data"]), riga_verifica(r),
        )
    )


CSS = """
:root{--bg:#fff;--card:#fff;--ink:#1a1a1a;--ink2:#666;--line:rgba(11,11,11,.1);--warn:#b45309}
@media(prefers-color-scheme:dark){:root{--bg:#191919;--card:#222;--ink:#efefef;--ink2:#9c9c9c;--line:rgba(255,255,255,.1);--warn:#f2a600}}
*{box-sizing:border-box}
body{margin:0;padding:16px;background:var(--bg);color:var(--ink);font:16px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
main{max-width:520px;margin:0 auto}
h1{font-size:20px;font-weight:500;margin:0 0 4px}
.sub{font-size:13px;color:var(--ink2);margin:0 0 16px}
.c{background:var(--card);border:.5px solid var(--line);border-radius:12px;padding:12px 14px;margin-bottom:10px}
.t{display:flex;justify-content:space-between;align-items:baseline;font-size:14px;font-weight:500}
.t b{font-size:16px;font-weight:500;font-variant-numeric:tabular-nums}
.r{display:flex;align-items:center;gap:8px;margin-top:5px}
.l{width:66px;font-size:12px;color:var(--ink2)}
.b{flex:1;height:14px}
.b i{display:block;height:14px;border-radius:0 4px 4px 0}
.v{width:60px;text-align:right;font-size:12px;font-variant-numeric:tabular-nums}
.s{font-size:12px;color:var(--ink2);margin-top:6px}
.s b{font-weight:500;color:var(--ink);font-variant-numeric:tabular-nums}
.w,.w b{color:var(--warn)}
.n{font-size:12px;color:var(--ink2);margin-top:16px}
"""


def pagina(risultati, errori, info, demo):
    ordinati = sorted(risultati, key=lambda r: r["attuale"] / r["inizio"], reverse=True)
    ora = adesso_italia().strftime("%d/%m/%Y %H:%M")
    schede = "".join(scheda(r) for r in ordinati)
    avvisi = ""
    if errori:
        avvisi += '<p class="n">Non disponibili oggi: %s.</p>' % esc(", ".join(n for n, _ in errori))
    if demo:
        avvisi += '<p class="n">Dati di esempio, non aggiornati.</p>'
    else:
        avvisi += '<p class="n">Fonti usate: %s.</p>' % esc(", ".join(info["attive"]))
        if info["mancanti"]:
            avvisi += '<p class="n">Fonti non attive: %s.</p>' % esc("; ".join(info["mancanti"]))
    return (
        '<!doctype html><html lang="it"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>Borse mondiali da inizio anno</title><style>%s</style></head><body><main>"
        "<h1>Borse mondiali da inizio anno</h1>"
        '<p class="sub">Aggiornato il %s (ora italiana). Ordinate dalla performance migliore alla peggiore.</p>'
        "%s%s"
        '<p class="n">Inizio anno = ultima chiusura dell\'anno precedente. Massimo annuale = massima chiusura '
        "giornaliera dell'anno. Massimo storico = massima chiusura giornaliera di tutta la serie disponibile. "
        "Variazioni sul prezzo, senza dividendi. I dati sono confrontati tra piu' fonti, ma restano a solo "
        "scopo informativo.</p></main></body></html>" % (CSS, ora, schede, avvisi)
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join("docs", "index.html"))
    ap.add_argument("--demo", action="store_true")
    a = ap.parse_args()

    if a.demo:
        risultati, errori, info = dati_demo(), [], {"attive": [], "mancanti": []}
    else:
        risultati, errori, info = raccogli()
        if not risultati:
            print("Nessun dato scaricato: pagina non aggiornata.", file=sys.stderr)
            sys.exit(1)

    cartella = os.path.dirname(os.path.abspath(a.out))
    os.makedirs(cartella, exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write(pagina(risultati, errori, info, a.demo))
    dati = []
    for r in risultati:
        dati.append({
            "indice": r["nome"], "data": r["data"],
            "inizio_anno": r["inizio"], "massimo_anno": r["massimo"], "attuale": r["attuale"],
            "massimo_storico": r["storico"], "data_massimo_storico": r["data_storico"],
            "serie_completa": r["completo"],
            "da_inizio_anno_pct": round((r["attuale"] / r["inizio"] - 1) * 100, 2),
            "dal_massimo_anno_pct": round((r["attuale"] / r["massimo"] - 1) * 100, 2),
            "dal_massimo_storico_pct": round((r["attuale"] / r["storico"] - 1) * 100, 2),
            "verifica": r["verifica"], "fonti": r["fonti"], "note": r["note"],
            "fonti_senza_dati": r.get("falliti", []), "dettagli": r["dettagli"],
        })
    with open(os.path.join(cartella, "dati.json"), "w", encoding="utf-8") as fh:
        json.dump({"fonti_attive": info["attive"], "fonti_non_attive": info["mancanti"], "indici": dati},
                  fh, ensure_ascii=False, indent=2)
    print("Scritto", a.out)


if __name__ == "__main__":
    main()
