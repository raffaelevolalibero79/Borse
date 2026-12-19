#!/usr/bin/env python3
"""
Aggiorna la pagina "Borse e materie prime da inizio anno" usando SOLO dati scaricati dalle fonti.

Per ogni strumento calcola:
  - prezzo attuale (ultima chiusura disponibile)
  - valore a inizio anno (ultima chiusura dell'anno precedente)
  - massimo dell'anno (massima chiusura giornaliera dell'anno in corso)
  - massimo storico (massima chiusura giornaliera di tutta la serie) con data
  - variazioni % da inizio anno e dai due massimi

Nessun dato di esempio, nessun valore inventato: se uno strumento non si riesce a scaricare,
la pagina lo dichiara tra gli "Non disponibili" e non lo mostra.

FONTI (ognuna facoltativa: il programma usa quelle che rispondono)
  Yahoo Finance   serie storica       nessuna chiave
  Stooq           serie storica       chiave gratuita -> variabile STOOQ_APIKEY
  FMP             serie 13 mesi       chiave gratuita -> variabile FMP_APIKEY
  MOEX ISS        serie 13 mesi       nessuna chiave (solo indice MOEX, fonte ufficiale)
  CNBC            solo prezzo attuale nessuna chiave

CONFRONTO
  Le fonti vengono confrontate sulla stessa data. Si tiene il valore su cui si trova il maggior
  numero di fonti entro una tolleranza (0,25% prezzo e inizio anno, 0,5% massimi; 3 volte tanto per
  le materie prime, perche' i contratti futures possono cambiare scadenza da una fonte all'altra).
  L'esito del confronto e le fonti che divergono sono scritti in dati.json e nel log, non nella pagina.

Usa solo la libreria standard di Python.

DUE PAGINE PARALLELE (stesso programma, stesse fonti, stessi controlli)
  docs/index.html       borse e materie prime        (+ docs/dati.json)
  docs/etf/index.html   ETF                          (+ docs/etf/dati.json)
  Gli ETF europei hanno in pratica solo Yahoo come fonte con storico: il confronto tra fonti
  resta, ma di solito si ferma a "una sola fonte".

TERZA PAGINA, ENERGIA E TASSI (PUN luce, PSV gas, Euribor 3 mesi)
  docs/energia/index.html   (+ docs/energia/dati.json)
  PUN e PSV: le pagine di Segugio.it, che riportano le medie MENSILI dei dati GME. Non esiste una serie
  giornaliera: la scheda usa l'ultimo mese completo.
  Euribor 3 mesi: serie GIORNALIERA della Banca di Finlandia (dati EMMI, pubblicati con un giorno di
  ritardo), confrontata con euribor-rates.eu sui giorni in comune.
  Se una pagina cambia struttura o i numeri non tornano tra loro, la scheda non compare (niente valori
  di ripiego).

Uso:
  python aggiorna_borse.py                      scrive docs/index.html, docs/etf/index.html e docs/energia/index.html
  python aggiorna_borse.py --out pagina.html    sceglie il file delle borse (gli ETF vanno in etf/index.html accanto)
  python aggiorna_borse.py --etf-out etf.html   sceglie anche il file degli ETF
  python aggiorna_borse.py --energia-out en.html   sceglie il file della pagina energia
"""
import argparse
import csv
import io
import json
import math
import html as htmlmod
import os
import re
import sys
import time
from datetime import date, datetime, timezone, timedelta
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

# Un simbolo None significa "questa fonte non ha lo strumento": la fonte viene saltata senza avvisi.
# dec = decimali mostrati; unita = unita' di misura; tol = moltiplicatore delle tolleranze.
INDICI = [
    dict(nome="S&P 500 (USA)", yahoo="^GSPC", stooq="^spx", fmp="^GSPC", cnbc=".SPX"),
    dict(nome="Nasdaq Comp. (USA)", yahoo="^IXIC", stooq="^ndq", fmp="^IXIC", cnbc=".IXIC"),
    dict(nome="Nasdaq 100 (USA)", yahoo="^NDX", stooq="^ndx", fmp="^NDX", cnbc=".NDX"),
    dict(nome="Dow Jones (USA)", yahoo="^DJI", stooq="^dji", fmp="^DJI", cnbc=".DJI"),
    dict(nome="FTSE 100 (UK)", yahoo="^FTSE", stooq="^ukx", fmp="^FTSE", cnbc=".FTSE"),
    dict(nome="DAX (Germania)", yahoo="^GDAXI", stooq="^dax", fmp="^GDAXI", cnbc=".GDAXI"),
    dict(nome="CAC 40 (Francia)", yahoo="^FCHI", stooq="^cac", fmp="^FCHI", cnbc=".FCHI"),
    dict(nome="Euro Stoxx 50 (Eurozona)", yahoo="^STOXX50E", stooq="^sx5e", fmp="^STOXX50E", cnbc=".STOXX50E"),
    dict(nome="FTSE MIB (Italia)", yahoo="FTSEMIB.MI", stooq="^fmib", fmp="FTSEMIB.MI", cnbc=".FTMIB"),
    dict(nome="Nikkei 225 (Giappone)", yahoo="^N225", stooq="^nkx", fmp="^N225", cnbc=".N225"),
    dict(nome="Hang Seng (Hong Kong)", yahoo="^HSI", stooq="^hsi", fmp="^HSI", cnbc=".HSI"),
    dict(nome="Shanghai Comp. (Cina)", yahoo="000001.SS", stooq="^shc", fmp="000001.SS", cnbc=".SSEC"),
    dict(nome="Nifty 50 (India, NSE)", yahoo="^NSEI", stooq=None, fmp="^NSEI", cnbc=None),
    dict(nome="MOEX (Russia)", yahoo="IMOEX.ME", stooq=None, fmp=None, cnbc=None, moex="IMOEX"),
    dict(nome="Nvidia (azioni)", yahoo="NVDA", stooq="nvda.us", fmp="NVDA", cnbc="NVDA", dec=2, unita="USD"),
    dict(nome="Anthropic (azioni)", yahoo="ANT", stooq="ant.us", fmp="ANT", cnbc="ANT", dec=2, unita="USD"),
    dict(nome="SpaceX (azioni)", yahoo="SPCX", stooq="spcx.us", fmp="SPCX", cnbc="SPCX", dec=2, unita="USD"),
    dict(nome="Oro", yahoo="GC=F", stooq="gc.f", fmp=None, cnbc="@GC.1", dec=0, unita="USD/oncia", tol=3),
    dict(nome="Argento", yahoo="SI=F", stooq="si.f", fmp=None, cnbc="@SI.1", dec=2, unita="USD/oncia", tol=3),
    dict(nome="Petrolio Brent", yahoo="BZ=F", stooq="cb.f", fmp=None, cnbc="@LCO.1", dec=2, unita="USD/barile", tol=3),
]

# ETF. Solo Yahoo (le altre fonti non coprono bene le borse europee): stooq/fmp/cnbc assenti = saltate.
# yahoo = simbolo Yahoo (.MI Milano, .PA Parigi, .DE Xetra, .F Francoforte). isin = se manca il simbolo,
# Yahoo lo cerca a partire dal codice ISIN.
ETF = [
    dict(nome="Fineco AM Passive Underlyings 9", isin="IE000D52GPT0", dec=2, unita="EUR"),
    dict(nome="iShares Nasdaq 100 (CSNDX)", yahoo="CSNDX.MI", dec=2, unita="EUR"),
    dict(nome="iShares Euro Govt 15-30 anni (IBGL)", yahoo="IBGL.MI", dec=2, unita="EUR"),
    dict(nome="iShares Core MSCI World (SWDA)", yahoo="SWDA.MI", dec=2, unita="EUR"),
    dict(nome="iShares Core MSCI EM IMI (EIMI)", yahoo="EIMI.MI", dec=2, unita="EUR"),
    dict(nome="Amundi Stoxx Europe 600 (MEUD)", yahoo="MEUD.MI", dec=2, unita="EUR"),
    dict(nome="Amundi Euro Govt 25+ anni (MTH)", yahoo="MTH.PA", dec=2, unita="EUR"),
    dict(nome="iShares MSCI World Small Cap (IUSN)", yahoo="IUSN.DE", dec=2, unita="EUR"),
]

TOL_PREZZO = 0.0025   # prezzo attuale e inizio anno
TOL_MASSIMO = 0.005   # massimi

HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; borse-aggiorna/3.0)"}
YAHOO_HOSTS = ["query1.finance.yahoo.com", "query2.finance.yahoo.com"]
GRAVITA = {"concordi": 0, "singola": 1, "parziale": 2, "discordanti": 3}


class Salta(Exception):
    """La fonte non copre questo strumento: nessun avviso."""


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
    # l'errore non deve mai contenere la chiave segreta
    raise RuntimeError("download fallito: %s" % str(ultimo).split("apikey")[0])


def valore_valido(v):
    return v is not None and isinstance(v, (int, float)) and math.isfinite(v) and v > 0


# ------------------------------------------------------------------------- fonti
# Ogni fonte restituisce un dizionario:
#   {"serie": [(data, chiusura), ...], "completo": True/False}   fonti con storico
#   {"ultimo": (data, valore)}                                   fonti con solo il prezzo

def estrai_serie_yahoo(js):
    r = js["chart"]["result"][0]
    scarto = r["meta"].get("gmtoffset", 0)
    chiusure = r["indicators"]["quote"][0]["close"]
    serie = []
    ultimo_giorno = None
    for t, c in zip(r["timestamp"], chiusure):
        giorno = datetime.fromtimestamp(t + scarto, tz=timezone.utc).date()
        ultimo_giorno = giorno
        if not valore_valido(c):
            continue
        serie.append((giorno, float(c)))
    # Se l'ultimo giorno ha la chiusura vuota, ma Yahoo indica per quello stesso giorno il prezzo
    # di mercato, si usa quello (dato di Yahoo, non una stima).
    prezzo, istante = r["meta"].get("regularMarketPrice"), r["meta"].get("regularMarketTime")
    if ultimo_giorno and valore_valido(prezzo) and istante and (not serie or serie[-1][0] < ultimo_giorno):
        if datetime.fromtimestamp(istante + scarto, tz=timezone.utc).date() == ultimo_giorno:
            serie.append((ultimo_giorno, float(prezzo)))
    return serie


def simbolo_da_isin(isin, ctx):
    """Chiede a Yahoo il simbolo che corrisponde a un codice ISIN."""
    cache = ctx.setdefault("isin", {})
    if isin not in cache:
        urls = ["https://%s/v1/finance/search?q=%s&quotesCount=10&newsCount=0" % (h, quote(isin))
                for h in YAHOO_HOSTS]
        # Solo fondi/ETF: un'azione o un altro strumento con lo stesso testo non e' il prodotto cercato.
        trovati = [q for q in json.loads(scarica_testo(urls)).get("quotes", [])
                   if q.get("symbol") and q.get("quoteType") in ("ETF", "MUTUALFUND")]
        if not trovati:
            raise RuntimeError("ISIN %s: nessun ETF o fondo trovato su Yahoo" % isin)
        cache[isin] = trovati[0]["symbol"]
        print("      ISIN %s -> Yahoo %s (%s): controlla che sia il prodotto giusto"
              % (isin, trovati[0]["symbol"], trovati[0].get("longname") or trovati[0].get("shortname") or "?"))
    return cache[isin]


def fonte_yahoo(voce, ctx):
    if not voce.get("yahoo") and not voce.get("isin"):
        raise Salta()
    simbolo = quote(voce.get("yahoo") or simbolo_da_isin(voce["isin"], ctx))
    fine = int(time.time()) + 86400
    completo = "period1=-2208988800&period2=%d&interval=1d" % fine
    breve = "range=2y&interval=1d"
    ultimo = RuntimeError("nessun dato")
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
    if not voce.get("stooq"):
        raise Salta()
    url = "https://stooq.com/q/d/l/?s=%s&i=d&apikey=%s" % (quote(voce["stooq"]), quote(ctx["stooq_key"]))
    testo = scarica_testo([url])
    if not testo.lstrip().startswith("Date"):
        raise RuntimeError("risposta non valida: %s" % testo[:80].replace("\n", " "))
    serie = []
    for riga in csv.DictReader(io.StringIO(testo)):
        try:
            v = float(riga["Close"])
            if valore_valido(v):
                serie.append((datetime.strptime(riga["Date"], "%Y-%m-%d").date(), v))
        except (ValueError, KeyError, TypeError):
            continue
    if not serie:
        raise RuntimeError("nessun dato")
    serie.sort()
    return {"serie": serie, "completo": True}


def fonte_fmp(voce, ctx):
    if not voce.get("fmp"):
        raise Salta()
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
        if valore_valido(v):
            serie.append((date.fromisoformat(str(r["date"])[:10]), float(v)))
    if not serie:
        raise RuntimeError("nessun dato")
    serie.sort()
    return {"serie": serie, "completo": False}


def fonte_moex(voce, ctx):
    """Borsa di Mosca, servizio ufficiale ISS (pubblico, senza chiave)."""
    sim = voce.get("moex")
    if not sim:
        raise Salta()
    oggi = date.today()
    da = date(oggi.year - 1, 12, 1).isoformat()
    per_data, inizio = {}, 0
    while inizio < 5000:
        url = (
            "https://iss.moex.com/iss/history/engines/stock/markets/index/securities/%s.json"
            "?from=%s&till=%s&start=%d&iss.meta=off" % (quote(sim), da, oggi.isoformat(), inizio)
        )
        h = json.loads(scarica_testo([url]))["history"]
        righe = h["data"]
        if not righe:
            break
        i_data, i_chiusura = h["columns"].index("TRADEDATE"), h["columns"].index("CLOSE")
        for r in righe:
            if valore_valido(r[i_chiusura]):
                per_data[date.fromisoformat(r[i_data])] = float(r[i_chiusura])
        inizio += len(righe)
    if not per_data:
        raise RuntimeError("nessun dato")
    return {"serie": sorted(per_data.items()), "completo": False}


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
            if valore_valido(valore):
                out[q["symbol"]] = (giorno, valore)
        except (KeyError, ValueError, TypeError):
            continue
    return out


def fonte_cnbc(voce, ctx):
    if not voce.get("cnbc"):
        raise Salta()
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
    # FMP_ORE (facoltativa) = ore italiane in cui usare FMP, es. "11,18,23": serve a restare dentro
    # il limite giornaliero di chiamate della chiave gratuita quando si aggiorna ogni ora.
    ore_fmp = [x.strip() for x in os.environ.get("FMP_ORE", "").split(",") if x.strip()]
    if not ctx["fmp_key"]:
        mancanti.append("FMP (manca FMP_APIKEY)")
    elif ore_fmp and str(adesso_italia().hour) not in ore_fmp:
        mancanti.append("FMP (usata solo alle ore %s)" % ", ".join(ore_fmp))
    else:
        attive.append(("FMP", fonte_fmp))
    attive.append(("MOEX", fonte_moex))
    simboli = [v["cnbc"] for v in INDICI if v.get("cnbc")]
    try:
        ctx["cnbc"] = scarica_cnbc(simboli)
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


def elabora(voce, fonti):
    """fonti: [(nome_fonte, risultato)] -> dizionario con i dati e l'esito della verifica."""
    f = voce.get("tol", 1)
    tol_prezzo, tol_massimo = TOL_PREZZO * f, TOL_MASSIMO * f
    controlli = {}  # etichetta -> esito del consenso
    note = []

    # prezzo attuale
    ultimi = []
    for fn, r in fonti:
        d, v = r["serie"][-1] if r.get("serie") else r["ultimo"]
        ultimi.append((fn, d, v))
    if not ultimi:
        raise RuntimeError("nessuna fonte ha risposto")
    data_rif = data_piu_comune([d for _, d, _ in ultimi])
    attuale = consenso([(fn, v) for fn, d, v in ultimi if d == data_rif], tol_prezzo)
    controlli["prezzo attuale"] = attuale
    for fn, d, _ in ultimi:
        if d != data_rif:
            note.append("%s ferma al %s (non confrontata)" % (fn, d.strftime("%d/%m")))
    anno = data_rif.year

    serie_fonti = [(fn, r["serie"], r.get("completo", False)) for fn, r in fonti if r.get("serie")]
    if not serie_fonti:
        raise RuntimeError("nessuna fonte con serie storica")

    # giorno precedente (ultima chiusura prima della data di riferimento)
    prec_giorno = []
    for fn, serie, _ in serie_fonti:
        p_ = [(d, c) for d, c in serie if d < data_rif]
        if p_:
            prec_giorno.append((fn, p_[-1][0], p_[-1][1]))
    precedente, data_precedente = None, None
    if prec_giorno:
        data_precedente = data_piu_comune([d for _, d, _ in prec_giorno])
        precedente = consenso([(fn, v) for fn, d, v in prec_giorno if d == data_precedente], tol_prezzo)
        controlli["giorno precedente"] = precedente

    # inizio anno
    inizi = []
    for fn, serie, _ in serie_fonti:
        prec = [(d, c) for d, c in serie if d.year < anno]
        if prec:
            inizi.append((fn, prec[-1][0], prec[-1][1]))
    da_quotazione = False
    if not inizi:
        # Titolo quotato nell'anno in corso: si parte dalla chiusura del primo giorno di quotazione.
        da_quotazione = True
        for fn, serie, _ in serie_fonti:
            if serie:
                inizi.append((fn, serie[0][0], serie[0][1]))
    if not inizi:
        raise RuntimeError("storico insufficiente")
    data_inizio = data_piu_comune([d for _, d, _ in inizi])
    inizio = consenso([(fn, v) for fn, d, v in inizi if d == data_inizio], tol_prezzo)
    controlli["inizio anno"] = inizio

    # massimo dell'anno
    massimi, date_max = [], {}
    for fn, serie, _ in serie_fonti:
        corr = [(c, d) for d, c in serie if d.year == anno]
        if corr:
            c, d = max(corr)
            massimi.append((fn, c))
            date_max[fn] = d
    if not massimi:
        raise RuntimeError("nessun dato dell'anno in corso")
    massimo = consenso(massimi, tol_massimo)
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
    storico = consenso(storici, tol_massimo)
    controlli["massimo storico"] = storico
    valore_storico, data_storico = storico["valore"], date_storico[storico["fonte"]]
    if massimo["valore"] > valore_storico:
        valore_storico, data_storico = massimo["valore"], data_massimo

    esito = "concordi"
    for etichetta, c in controlli.items():
        s = stato(c)
        if GRAVITA[s] > GRAVITA[esito]:
            esito = s
        if s == "singola" and len(fonti) == 1:
            if not any(n.startswith("una sola fonte") for n in note):
                note.append("una sola fonte (%s)" % c["fonte"])
        elif s == "singola":
            note.append("%s: una sola fonte (%s)" % (etichetta, c["fonte"]))
        elif s == "parziale":
            note.append("%s: %s diverge, usato %s" % (etichetta, ", ".join(c["discordi"]), c["fonte"]))
        elif s == "discordanti":
            note.append("%s: fonti discordanti, usato %s" % (etichetta, c["fonte"]))

    return {
        "nome": voce["nome"],
        "dec": voce.get("dec", 0),
        "unita": voce.get("unita", ""),
        "precedente": precedente["valore"] if precedente else None,
        "data_precedente": data_precedente.isoformat() if data_precedente else None,
        "inizio": inizio["valore"],
        "data_inizio": data_inizio.isoformat(),
        "da_quotazione": da_quotazione,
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


def raccogli(elenco, ctx, attive):
    risultati, errori = [], []
    for voce in elenco:
        nome = voce["nome"]
        ottenute, falliti = [], []
        for fn, funzione in attive:
            try:
                ottenute.append((fn, funzione(voce, ctx)))
            except Salta:
                continue
            except Exception as e:
                falliti.append("%s (%s)" % (fn, e))
        print("      ultimo dato:", "; ".join(
            "%s %s" % (fn, (r["serie"][-1] if r.get("serie") else r["ultimo"])[0].strftime("%d/%m"))
            for fn, r in ottenute))
        for x in falliti:
            print("AVVISO", nome, "- fonte senza dati:", x, file=sys.stderr)
        try:
            r = elabora(voce, ottenute)
            r["falliti"] = falliti
            risultati.append(r)
            print("ok   ", nome, "-", r["verifica"], "-", ", ".join(r["fonti"]))
            for n in r["note"]:
                print("      nota:", n, file=sys.stderr)
        except Exception as e:  # uno strumento che fallisce non ferma gli altri
            errori.append((nome, str(e)))
            print("ERRORE", nome, "-", e, file=sys.stderr)
    return risultati, errori


# ------------------------------------------------------------------------ pagina

def f_num(v, dec=0):
    s = "{:,.{d}f}".format(v, d=dec)
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def f_pct(v):
    s = "{:+.1f}".format(v).replace(".", ",")
    return s.replace("-", "\u2212")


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


def scheda(r):
    inizio, massimo, attuale, storico = r["inizio"], r["massimo"], r["attuale"], r["storico"]
    dec = r.get("dec", 0)
    ytd = (attuale / inizio - 1) * 100
    dal_max = (attuale / massimo - 1) * 100
    dal_storico = (attuale / storico - 1) * 100
    scala = max(inizio, massimo, attuale, storico)
    colore = "#257de0" if ytd >= 0 else "#ec4647"
    if r["completo"]:
        etichetta_storico, testo_storico = "Max storico", "Dal massimo storico"
    else:
        etichetta_storico, testo_storico = "Max periodo", "Dal massimo del periodo"

    def riga(etichetta, valore, col):
        return (
            '<div class="r"><span class="l">%s</span>'
            '<span class="b"><i style="width:%.1f%%;background:%s"></i></span>'
            '<span class="v">%s</span></div>' % (etichetta, valore / scala * 100, col, f_num(valore, dec))
        )

    unita = ' <small>%s</small>' % esc(r["unita"]) if r.get("unita") else ""
    nota_quot = ""
    if r.get("da_quotazione"):
        nota_quot = ('<div class="s">Quotata dal %s: la variazione e\' calcolata dalla chiusura del primo '
                     'giorno di quotazione</div>' % data_it(r["data_inizio"], True))
    if r.get("precedente"):
        giorno = (attuale / r["precedente"] - 1) * 100
        riga_giorno = '<div class="s">Rispetto al giorno precedente: <b>%s</b></div>' % f_pct(giorno)
    else:
        riga_giorno = ""
    return (
        '<section class="c"><div class="t"><span>%s%s</span><b style="color:%s">%s</b></div>%s%s%s%s'
        '%s<div class="s">Dal massimo annuale: <b>%s</b></div>'
        '<div class="s">%s (%s): <b>%s</b></div>'
        '<div class="s">Dati al %s</div>%s</section>'
        % (
            esc(r["nome"]), unita, colore, f_pct(ytd),
            riga("1° giorno" if r.get("da_quotazione") else "Inizio anno", inizio, "#9c9c9c"),
            riga("Max anno", massimo, "#c2c2c2"),
            riga(etichetta_storico, storico, "#b8a4f0"),
            riga("Attuale", attuale, colore), riga_giorno,
            f_pct(dal_max), testo_storico, data_it(r["data_storico"], True), f_pct(dal_storico),
            data_it(r["data"]), nota_quot,
        )
    )


# --------------------------------------------------------------------------- energia (PUN e PSV)

URL_PUN = "https://tariffe.segugio.it/guide-e-strumenti/domande-frequenti/pun-luce-oggi-qual-e-il-valore.aspx"
URL_PSV = "https://tariffe.segugio.it/guide-e-strumenti/domande-frequenti/psv-gas-oggi-qual-e-il-valore.aspx"
MESI_IT = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto",
           "settembre", "ottobre", "novembre", "dicembre"]
MESI_BREVI = ["gen", "feb", "mar", "apr", "mag", "giu", "lug", "ago", "set", "ott", "nov", "dic"]
_RE_MESI = "(" + "|".join(m.capitalize() for m in MESI_IT) + ")"
_RE_NUM_MWH = r"(\d{1,3}(?:\.\d{3})*,\d{2})"      # 263,25   1.234,56
_RE_QUANTITA = r"(\d{1,3}(?:\.\d{3})+)"            # 8.268.594


class ErroreEnergia(Exception):
    pass


def testo_pagina(codice_html):
    """Toglie script, stile e tag e normalizza gli spazi: il confronto si fa sul testo che si legge."""
    t = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", codice_html)
    t = re.sub(r"(?s)<[^>]+>", " ", t)
    t = htmlmod.unescape(t).replace("\xa0", " ").replace("*", " ")
    t = re.sub(r"\s+", " ", t)
    return re.sub(r" ([,;:])", r"\1", t)   # i tag tolti lasciano uno spazio prima della virgola


def num_it(testo):
    return float(testo.replace(".", "").replace(",", "."))


def mese_da_nome(nome):
    return MESI_IT.index(nome.lower()) + 1


def leggi_pun(testo):
    """Ritorna (mesi_mwh, mesi_kwh, riga_oggi): mesi_* = {(anno, mese): valore}."""
    mwh = {}
    for m, a, v, q in re.findall(r"PUN " + _RE_MESI + r" (\d{4}) " + _RE_NUM_MWH + " " + _RE_QUANTITA, testo):
        mwh[(int(a), mese_da_nome(m))] = num_it(v)
    kwh = {}
    for m, a, v in re.findall(r"PUN " + _RE_MESI + r" (\d{4}) (\d,\d{3,5}) ?€/kWh", testo):
        kwh[(int(a), mese_da_nome(m))] = num_it(v)
    oggi = re.search(r"PUN luce oggi, (\d{1,2} \w+ \d{4}), \S+ (\d,\d{3,5}) ?€/kWh", testo)
    agg = re.search(r"aggiornato al (\d{2}/\d{2}/\d{4})", testo)
    return mwh, kwh, (num_it(oggi.group(2)) if oggi else None), (agg.group(1) if agg else None)


def leggi_psv(testo):
    smc = {}
    for m, a, v in re.findall(r"PSV " + _RE_MESI + r" (\d{4}) (\d,\d{3})(?!\d)", testo):
        smc[(int(a), mese_da_nome(m))] = num_it(v)
    oggi = re.search(r"prezzo del PSV oggi (\d{1,2}) (\w+) (\d{4}) \S+ (\d,\d{3,5}) ?€/Smc", testo)
    if oggi and oggi.group(2).lower() in MESI_IT:
        iso = "%s-%02d-%02d" % (oggi.group(3), mese_da_nome(oggi.group(2)), int(oggi.group(1)))
        return smc, (iso, num_it(oggi.group(4)))
    return smc, None


URL_PSV_INDICE = "https://tariffe.segugio.it/indice-psv-gas/"


def leggi_psv_giornaliero(testo):
    """Tabella 'Giorno / Media PSV / Variazione' della pagina indice: {'2026-12-18': 0.78512, ...}."""
    serie = {}
    for g, m, a, v in re.findall(r"(\d{2})/(\d{2})/(\d{4}) (\d,\d{5}) ?€/Smc", testo):
        serie["%s-%s-%s" % (a, m, g)] = num_it(v)
    return serie


def controlla_serie(nome, serie, minimo, vmin, vmax):
    if len(serie) < minimo:
        raise ErroreEnergia("%s: trovati solo %d mesi (ne servono almeno %d): la pagina e' cambiata?"
                            % (nome, len(serie), minimo))
    for k, v in serie.items():
        if not (vmin <= v <= vmax):
            raise ErroreEnergia("%s: valore fuori scala per %02d/%d: %s" % (nome, k[1], k[0], v))
    # niente buchi: ogni mese tra il primo e l'ultimo deve esserci
    ks = sorted(serie)
    n_attesi = (ks[-1][0] - ks[0][0]) * 12 + ks[-1][1] - ks[0][1] + 1
    if n_attesi != len(ks):
        raise ErroreEnergia("%s: mancano mesi nella serie (%d letti, %d attesi)" % (nome, len(ks), n_attesi))


def costruisci_scheda_energia(nome, unita, dec, serie, oggi_anno_mese, note_extra, controllo=None):
    """serie: {(anno, mese): valore}. Il mese in corso e' parziale e non entra nei calcoli."""
    anno, mese = oggi_anno_mese
    complete = {k: v for k, v in serie.items() if k < (anno, mese)}
    if not complete:
        raise ErroreEnergia("%s: nessun mese completo" % nome)
    ultimo = max(complete)
    base = (anno - 1, 12)
    if base not in complete:
        raise ErroreEnergia("%s: manca dicembre %d, che serve come inizio anno" % (nome, anno - 1))
    dell_anno = {k: v for k, v in complete.items() if k[0] == anno}
    if not dell_anno:
        raise ErroreEnergia("%s: nessun mese completo del %d" % (nome, anno))
    k_max_anno = max(dell_anno, key=dell_anno.get)
    k_max = max(complete, key=complete.get)
    if controllo:
        for k in {base, ultimo, k_max_anno, k_max}:
            esito = controllo(k)
            if esito:
                raise ErroreEnergia("%s: %s" % (nome, esito))
    prec = (ultimo[0] - (1 if ultimo[1] == 1 else 0), 12 if ultimo[1] == 1 else ultimo[1] - 1)
    return dict(
        tipo="mensile", nome=nome, unita=unita, dec=dec, inizio=complete[base], k_inizio=base,
        massimo=dell_anno[k_max_anno], k_massimo=k_max_anno,
        storico=complete[k_max], k_storico=k_max, primo=min(complete),
        attuale=complete[ultimo], k_attuale=ultimo, mensile_attuale=complete[ultimo], anno=anno,
        precedente=complete.get(prec), k_precedente=prec, note=note_extra,
        etich_attuale=etichetta_mese(ultimo), etich_precedente=etichetta_mese(prec),
        riga_attuale="Media mensile: ultimo mese completo, %s %d" % (MESI_IT[ultimo[1] - 1], ultimo[0]),
        data_attuale=None,
    )


def passa_a_valore_giornaliero(r, data_iso, valore, prec=None):
    """L'attuale diventa il valore del giorno; inizio anno e massimi restano medie mensili."""
    r["data_attuale"] = data_iso
    r["dec_attuale"] = 5          # il valore del giorno ha 5 decimali, le medie mensili 3
    r["attuale"] = valore
    r["etich_attuale"] = data_it(data_iso)
    r["riga_attuale"] = "Valore giornaliero del %s. Inizio anno e massimi sono medie mensili." % data_it(data_iso, True)
    if prec:
        r["precedente"] = prec[1]
        r["etich_precedente"] = data_it(prec[0])
    else:
        r["precedente"] = r["mensile_attuale"]
        r["etich_precedente"] = "%s (media mensile)" % etichetta_mese(r["k_attuale"])


def etichetta_mese(k, con_anno=True):
    return "%s %d" % (MESI_BREVI[k[1] - 1], k[0]) if con_anno else MESI_BREVI[k[1] - 1]


def scheda_energia(r):
    inizio, massimo, attuale, storico = r["inizio"], r["massimo"], r["attuale"], r["storico"]
    dec = r["dec"]
    ytd = (attuale / inizio - 1) * 100
    colore = "#257de0" if ytd >= 0 else "#ec4647"
    scala = max(inizio, massimo, attuale, storico)

    def riga(etichetta, valore, col, d=dec):
        return ('<div class="r"><span class="l">%s</span>'
                '<span class="b"><i style="width:%.1f%%;background:%s"></i></span>'
                '<span class="v">%s</span></div>' % (esc(etichetta), valore / scala * 100, col, f_num(valore, d)))

    righe = (
        riga(etichetta_mese(r["k_inizio"]), inizio, "#9c9c9c"),
        riga("Max " + str(r["anno"]), massimo, "#c2c2c2"),
        riga("Max periodo", storico, "#b8a4f0"),
        riga(r["etich_attuale"], attuale, colore, r.get("dec_attuale", dec)),
    )
    testi = []
    if r.get("precedente"):
        testi.append("Rispetto a %s: <b>%s</b>" % (esc(r["etich_precedente"]),
                                                  f_pct((attuale / r["precedente"] - 1) * 100)))
    testi.append("Dal massimo del %d (%s): <b>%s</b>" % (r["anno"], esc(etichetta_mese(r["k_massimo"])),
                                                       f_pct((attuale / massimo - 1) * 100)))
    testi.append("Dal massimo del periodo (%s): <b>%s</b>" % (esc(etichetta_mese(r["k_storico"])),
                                                             f_pct((attuale / storico - 1) * 100)))
    testi.append(r["riga_attuale"])
    testi.extend(esc(n) for n in r["note"])
    return ('<section class="c"><div class="t"><span>%s <small>%s</small></span><b style="color:%s">%s</b></div>'
            '%s%s</section>' % (
                esc(r["nome"]), esc(r["unita"]), colore, f_pct(ytd), "".join(righe),
                "".join('<div class="s">%s</div>' % t for t in testi)))


def raccogli_energia():
    """Scarica le due pagine e costruisce le schede. Ritorna (schede, errori)."""
    ora = adesso_italia()
    anno_mese = (ora.year, ora.month)
    schede, errori = [], []

    try:
        testo = testo_pagina(scarica_testo([URL_PUN]))
        mwh, kwh, oggi_kwh, agg = leggi_pun(testo)
        controlla_serie("PUN", mwh, 24, 20, 1500)
        note = []
        parziale = mwh.get(anno_mese)
        mese_nome = MESI_IT[anno_mese[1] - 1].capitalize()
        if parziale is not None and oggi_kwh is not None:
            if abs(parziale / 1000 - oggi_kwh) > 0.0011:
                note.append("%s parziale%s: la pagina riporta due valori diversi, %s €/kWh (%s €/MWh) nella "
                            "tabella e %s €/kWh nel testo. Non li uso."
                            % (mese_nome, (" (al %s)" % agg) if agg else "",
                               f_num(parziale / 1000, 5), f_num(parziale, 2), f_num(oggi_kwh, 5)))
            else:
                note.append("%s parziale%s: %s €/kWh (non entra nei calcoli)."
                            % (mese_nome, (" (al %s)" % agg) if agg else "", f_num(parziale / 1000, 5)))

        def controllo_pun(k):
            if k in kwh and abs(mwh[k] / 1000 - kwh[k]) > 0.0011:
                return "per %s la pagina riporta valori diversi (%s €/MWh e %s €/kWh)" % (
                    etichetta_mese(k), f_num(mwh[k], 2), f_num(kwh[k], 3))
            return None

        # €/kWh = €/MWh / 1000: la tabella in €/MWh ha 2 decimali, quella in €/kWh solo 3
        serie_kwh = {k: v / 1000 for k, v in mwh.items()}
        schede.append(costruisci_scheda_energia("PUN Index GME (luce)", "€/kWh", 5, serie_kwh, anno_mese, note,
                                                controllo_pun))
    except (ErroreEnergia, RuntimeError) as e:
        errori.append(("PUN", str(e)))
        print("ERRORE PUN -", e, file=sys.stderr)

    try:
        testo = testo_pagina(scarica_testo([URL_PSV]))
        smc, oggi = leggi_psv(testo)
        controlla_serie("PSV", smc, 24, 0.05, 6)
        note = []
        r = costruisci_scheda_energia("PSV gas", "€/Smc", 3, smc, anno_mese, note)
        try:
            giorn = leggi_psv_giornaliero(testo_pagina(scarica_testo([URL_PSV_INDICE])))
        except RuntimeError as e:
            print("AVVISO PSV - tabella giornaliera non disponibile:", e, file=sys.stderr)
            giorn = {}
        oggi_iso = ora.strftime("%Y-%m-%d")

        def recente(d):
            return 0 <= (datetime.strptime(oggi_iso, "%Y-%m-%d") - datetime.strptime(d, "%Y-%m-%d")).days <= 7

        scelto = None
        if oggi and recente(oggi[0]):
            scelto = oggi
        elif giorn and recente(max(giorn)):
            scelto = (max(giorn), giorn[max(giorn)])
        if scelto:
            d, v = scelto
            if not (0.05 <= v <= 6):
                raise ErroreEnergia("PSV: valore giornaliero fuori scala (%s)" % v)
            if d in giorn and abs(giorn[d] - v) > 0.00002:
                raise ErroreEnergia("PSV: per il %s la pagina riporta %s e la tabella giornaliera %s" % (
                    data_it(d, True), f_num(v, 5), f_num(giorn[d], 5)))
            prec_d = max((x for x in giorn if x < d), default=None)
            passa_a_valore_giornaliero(r, d, v, (prec_d, giorn[prec_d]) if prec_d else None)
            if d in giorn:
                note.append("Valore del giorno confermato dalla tabella giornaliera.")
        else:
            note.append("Nessun valore giornaliero recente sulla pagina: uso l'ultimo mese completo.")
        schede.append(r)
    except (ErroreEnergia, RuntimeError) as e:
        errori.append(("PSV", str(e)))
        print("ERRORE PSV -", e, file=sys.stderr)

    try:
        serie_bof = leggi_euribor_bof(scarica_testo([URL_EURIBOR_BOF]))
        try:
            serie_sito = leggi_euribor_sito(testo_pagina(scarica_testo([URL_EURIBOR_SITO])))
        except RuntimeError as e:
            print("AVVISO Euribor - euribor-rates.eu non disponibile:", e, file=sys.stderr)
            serie_sito = {}
        schede.append(costruisci_scheda_tasso(serie_bof, serie_sito, ora.year, ora.strftime("%Y-%m-%d")))
    except (ErroreEnergia, RuntimeError) as e:
        errori.append(("Euribor 3 mesi", str(e)))
        print("ERRORE Euribor -", e, file=sys.stderr)
    return schede, errori


URL_EURIBOR_BOF = ("https://reports.suomenpankki.fi/WebForms/ReportViewerPage.aspx?report="
                   "/tilastot/markkina-_ja_hallinnolliset_korot/euribor_korot_xml_short_en&output=xml")
URL_EURIBOR_SITO = "https://www.euribor-rates.eu/it/tassi-euribor-aggiornati/2/euribor-tasso-3-mesi/"


def leggi_euribor_bof(xml):
    """{'2026-12-17': 2.932, ...} dal file XML della Banca di Finlandia (colonna 3 mesi)."""
    serie = {}
    for data, blocco in re.findall(r'<period value="(\d{4}-\d{2}-\d{2})">(.*?)</period>', xml, flags=re.S):
        m = re.search(r'<rate name="3 month[^"]*">\s*<intr value="(-?\d+\.\d+)"', blocco)
        if m:
            serie[data] = float(m.group(1))
    return serie


def leggi_euribor_sito(testo):
    """Ultimi giorni dalla tabella 'Di giorno' di euribor-rates.eu: {'2026-12-17': 2.932, ...}."""
    i = testo.find("Di giorno")
    j = testo.find("Per mese", i + 1)
    if i < 0 or j < 0:
        return {}
    serie = {}
    for g, m, a, v in re.findall(r"(\d{2})/(\d{2})/(\d{4}) (-?\d,\d{3}) ?%", testo[i:j]):
        serie["%s-%s-%s" % (a, m, g)] = num_it(v)
    return serie


def f_pp(v):
    s = "{:+.3f}".format(v).replace(".", ",")
    return s.replace("-", "\u2212")


def costruisci_scheda_tasso(serie_bof, serie_sito, anno, oggi_iso):
    if len(serie_bof) < 100:
        raise ErroreEnergia("Euribor: nella serie della Banca di Finlandia ci sono solo %d giorni" % len(serie_bof))
    for d, v in serie_bof.items():
        if not (-2 <= v <= 12):
            raise ErroreEnergia("Euribor: valore fuori scala il %s: %s" % (d, v))
    note = []
    comuni = [d for d in serie_sito if d in serie_bof]
    diversi = [d for d in comuni if abs(serie_sito[d] - serie_bof[d]) > 0.0015]
    if diversi:
        d = sorted(diversi)[-1]
        raise ErroreEnergia("Euribor: le due fonti non concordano il %s (%s e %s)" % (
            data_it(d, True), f_num(serie_bof[d], 3), f_num(serie_sito[d], 3)))
    serie = dict(serie_bof)
    ultimo_bof = max(serie_bof)
    nuovi = sorted(d for d in serie_sito if d > ultimo_bof and d <= oggi_iso)
    for d in nuovi:
        serie[d] = serie_sito[d]
    if serie_sito:
        if comuni:
            note.append("Confermato da due fonti (Banca di Finlandia ed euribor-rates.eu) su %d giorni in comune."
                        % len(comuni))
        else:
            note.append("Le due fonti non hanno giorni in comune: nessun confronto possibile.")
    else:
        note.append("Una sola fonte (Banca di Finlandia): euribor-rates.eu non e' disponibile.")
    date_ord = sorted(serie)
    ultimo = date_ord[-1]
    if nuovi:
        note.append("Il valore del %s e' solo su euribor-rates.eu: la Banca di Finlandia pubblica con un giorno di ritardo."
                    % data_it(ultimo, True))
    giorni_vecchio = (datetime.strptime(oggi_iso, "%Y-%m-%d") - datetime.strptime(ultimo, "%Y-%m-%d")).days
    if giorni_vecchio > 6:
        note.append("Attenzione: l'ultimo valore disponibile e' di %d giorni fa." % giorni_vecchio)
    precedente = date_ord[-2]
    prima_anno = [d for d in date_ord if d < "%d-01-01" % anno]
    if not prima_anno:
        raise ErroreEnergia("Euribor: nessun valore del %d, serve per l'inizio anno" % (anno - 1))
    d_inizio = prima_anno[-1]
    dell_anno = [d for d in date_ord if d >= "%d-01-01" % anno]
    if not dell_anno:
        raise ErroreEnergia("Euribor: nessun valore del %d" % anno)
    d_max_anno = max(dell_anno, key=lambda d: (serie[d], d))
    d_storico = max(date_ord, key=lambda d: (serie[d], d))
    return dict(
        tipo="tasso", nome="Euribor 3 mesi", unita="%", dec=3,
        inizio=serie[d_inizio], d_inizio=d_inizio,
        massimo=serie[d_max_anno], d_massimo=d_max_anno,
        storico=serie[d_storico], d_storico=d_storico, primo=date_ord[0],
        attuale=serie[ultimo], d_attuale=ultimo,
        precedente=serie[precedente], d_precedente=precedente, note=note,
    )


def scheda_tasso(r):
    inizio, massimo, attuale, storico = r["inizio"], r["massimo"], r["attuale"], r["storico"]
    dec = r["dec"]
    delta = attuale - inizio
    colore = "#257de0" if delta >= 0 else "#ec4647"
    scala = max(inizio, massimo, attuale, storico, 0.001)

    def riga(etichetta, valore, col):
        return ('<div class="r"><span class="l">%s</span>'
                '<span class="b"><i style="width:%.1f%%;background:%s"></i></span>'
                '<span class="v">%s</span></div>' % (esc(etichetta), max(valore, 0) / scala * 100, col, f_num(valore, dec)))

    testi = [
        "Rispetto al %s: <b>%s pp</b>" % (data_it(r["d_precedente"]), f_pp(attuale - r["precedente"])),
        "Dal massimo del %s (%s): <b>%s pp</b>" % (r["d_attuale"][:4], data_it(r["d_massimo"], True), f_pp(attuale - massimo)),
        "Dal massimo del periodo (%s, serie dal %s): <b>%s pp</b>" % (
            data_it(r["d_storico"], True), data_it(r["primo"], True), f_pp(attuale - storico)),
        "Inizio anno = ultimo valore del %d (%s). Variazioni in punti percentuali (pp)." % (
            int(r["d_attuale"][:4]) - 1, data_it(r["d_inizio"], True)),
        "Dati al %s" % data_it(r["d_attuale"], True),
    ]
    testi.extend(esc(n) for n in r["note"])
    return ('<section class="c"><div class="t"><span>%s <small>%s</small></span><b style="color:%s">%s pp</b></div>'
            '%s%s%s%s%s</section>' % (
                esc(r["nome"]), esc(r["unita"]), colore, f_pp(delta),
                riga("Inizio anno", inizio, "#9c9c9c"), riga("Max anno", massimo, "#c2c2c2"),
                riga("Max periodo", storico, "#b8a4f0"), riga("Attuale", attuale, colore),
                "".join('<div class="s">%s</div>' % t for t in testi)))


def pagina_energia(schede, errori):
    ora = adesso_italia().strftime("%d/%m/%Y %H:%M")
    avvisi = ""
    if errori:
        avvisi += '<p class="n">Non disponibili oggi: %s.</p>' % esc(
            "; ".join("%s (%s)" % (nome, str(motivo)[:200]) for nome, motivo in errori))
    avvisi += ('<p class="n">PUN: medie mensili dei dati GME, riportate da Segugio.it; i valori in €/kWh sono la tabella '
               'in €/MWh divisa per 1000 (piu\' precisa di quella in €/kWh, che ha solo 3 decimali). '
               'PSV: inizio anno e massimi sono medie mensili, l\'attuale e\' il valore del giorno. '
               'Inizio anno = dicembre dell\'anno prima. Il mese in corso e\' parziale e non e\' usato. Serie '
               'mensile da agosto 2022: il massimo e\' quello del periodo. Un controllo confronta i valori mostrati '
               'con la seconda tabella della pagina e, se non coincidono, la scheda non compare. '
               'Euribor 3 mesi: serie giornaliera della Banca di Finlandia (dati EMMI, pubblicati con un giorno di '
               'ritardo), confrontata con euribor-rates.eu. Dati EMMI: solo uso personale e informativo. '
               'Solo a scopo informativo.</p>')
    return (
        '<!doctype html><html lang="it"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>Energia e tassi</title><style>%s</style></head><body><main>"
        "<h1>Energia e tassi</h1>"
        '<p class="sub">Aggiornato il %s (ora italiana). PUN: media mensile; PSV ed Euribor: dato giornaliero. '
        '<a href="../index.html">Borse</a> \u00b7 <a href="../etf/index.html">ETF</a></p>'
        "%s%s</main></body></html>" % (CSS, ora, "".join(scheda_energia(r) if r["tipo"] == "mensile" else scheda_tasso(r) for r in schede), avvisi)
    )


def scrivi_energia(percorso, schede, errori):
    cartella = os.path.dirname(os.path.abspath(percorso))
    os.makedirs(cartella, exist_ok=True)
    with open(percorso, "w", encoding="utf-8") as fh:
        fh.write(pagina_energia(schede, errori))
    dati = []
    for r in schede:
        if r["tipo"] == "mensile":
            dati.append({
                "nome": r["nome"], "unita": r["unita"], "frequenza": "media mensile (Segugio.it, dati GME)",
                "inizio_anno": {"mese": "%d-%02d" % r["k_inizio"], "valore": r["inizio"]},
                "massimo_anno": {"mese": "%d-%02d" % r["k_massimo"], "valore": r["massimo"]},
                "massimo_periodo": {"mese": "%d-%02d" % r["k_storico"], "valore": r["storico"]},
                "ultimo_mese_completo": {"mese": "%d-%02d" % r["k_attuale"], "valore": r["mensile_attuale"]},
                "attuale_giornaliero": ({"data": r["data_attuale"], "valore": r["attuale"]}
                                        if r.get("data_attuale") else None),
                "da_inizio_anno_pct": round((r["attuale"] / r["inizio"] - 1) * 100, 2),
                "note": r["note"],
            })
        else:
            dati.append({
                "nome": r["nome"], "unita": r["unita"], "frequenza": "giornaliera (Banca di Finlandia, dati EMMI)",
                "inizio_anno": {"data": r["d_inizio"], "valore": r["inizio"]},
                "massimo_anno": {"data": r["d_massimo"], "valore": r["massimo"]},
                "massimo_periodo": {"data": r["d_storico"], "valore": r["storico"], "serie_dal": r["primo"]},
                "attuale": {"data": r["d_attuale"], "valore": r["attuale"]},
                "da_inizio_anno_pp": round(r["attuale"] - r["inizio"], 3),
                "note": r["note"],
            })
    with open(os.path.join(cartella, "dati.json"), "w", encoding="utf-8") as fh:
        json.dump({"fonti": "Segugio.it (dati GME); Banca di Finlandia (dati EMMI) ed euribor-rates.eu",
                   "non_disponibili": [n for n, _ in errori], "indici": dati}, fh, ensure_ascii=False, indent=2)
    print("Scritto", percorso)


CSS = """
:root{--bg:#fff;--card:#fff;--ink:#1a1a1a;--ink2:#666;--line:rgba(11,11,11,.1)}
@media(prefers-color-scheme:dark){:root{--bg:#191919;--card:#222;--ink:#efefef;--ink2:#9c9c9c;--line:rgba(255,255,255,.1)}}
*{box-sizing:border-box}
body{margin:0;padding:16px;background:var(--bg);color:var(--ink);font:16px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
main{max-width:520px;margin:0 auto}
h1{font-size:20px;font-weight:500;margin:0 0 4px}
.sub{font-size:13px;color:var(--ink2);margin:0 0 16px}
.c{background:var(--card);border:.5px solid var(--line);border-radius:12px;padding:12px 14px;margin-bottom:10px}
.t{display:flex;justify-content:space-between;align-items:baseline;font-size:14px;font-weight:500}
.t small{font-size:11px;font-weight:400;color:var(--ink2)}
.t b{font-size:16px;font-weight:500;font-variant-numeric:tabular-nums}
.r{display:flex;align-items:center;gap:8px;margin-top:5px}
.l{width:72px;font-size:12px;color:var(--ink2)}
.b{flex:1;height:14px}
.b i{display:block;height:14px;border-radius:0 4px 4px 0}
.v{width:64px;text-align:right;font-size:12px;font-variant-numeric:tabular-nums}
.s{font-size:12px;color:var(--ink2);margin-top:6px}
.s b{font-weight:500;color:var(--ink);font-variant-numeric:tabular-nums}
.n{font-size:12px;color:var(--ink2);margin-top:16px}
a{color:#257de0}
"""


NOTA_BORSE = (
    "Inizio anno = ultima chiusura dell'anno precedente. Massimo annuale = massima chiusura "
    "giornaliera dell'anno. Massimo storico = massima chiusura giornaliera di tutta la serie disponibile "
    "(dove la serie e' piu' corta si parla di massimo del periodo). Oro, argento e Brent sono contratti "
    "futures a scadenza piu' vicina. Durante la seduta il prezzo attuale e' l'ultimo disponibile, non "
    "ancora la chiusura. Variazioni sul prezzo, senza dividendi. Solo a scopo informativo."
)
NOTA_ETF = (
    "Inizio anno = ultima chiusura dell'anno precedente. Massimo annuale = massima chiusura "
    "giornaliera dell'anno. Massimo storico = massima chiusura giornaliera di tutta la serie disponibile "
    "(dove la serie e' piu' corta si parla di massimo del periodo). Prezzi di borsa nella valuta di "
    "quotazione, sulla borsa indicata dal simbolo. Durante la seduta il prezzo attuale e' l'ultimo "
    "disponibile, non ancora la chiusura. Variazioni sul prezzo: negli ETF a distribuzione non "
    "comprendono i proventi incassati, in quelli ad accumulazione sono gia' nel prezzo. "
    "Solo a scopo informativo."
)
PAGINA_BORSE = dict(titolo="Borse e materie prime da inizio anno", nota=NOTA_BORSE,
                    link=('etf/index.html', "ETF"), link2=('energia/index.html', "Energia"))
PAGINA_ETF = dict(titolo="ETF da inizio anno", nota=NOTA_ETF,
                  link=('../index.html', "Borse"), link2=('../energia/index.html', "Energia"))


def pagina(risultati, errori, info, cfg):
    ordinati = sorted(risultati, key=lambda r: r["attuale"] / r["inizio"], reverse=True)
    ora = adesso_italia().strftime("%d/%m/%Y %H:%M")
    schede = "".join(scheda(r) for r in ordinati)
    avvisi = ""
    if errori:
        avvisi += '<p class="n">Non disponibili oggi: %s.</p>' % esc(", ".join(n for n, _ in errori))
    avvisi += '<p class="n">Fonti usate: %s.</p>' % esc(", ".join(info["attive"]))
    if info["mancanti"]:
        avvisi += '<p class="n">Fonti non attive: %s.</p>' % esc("; ".join(info["mancanti"]))
    return (
        '<!doctype html><html lang="it"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>%s</title><style>%s</style></head><body><main>"
        "<h1>%s</h1>"
        '<p class="sub">Aggiornato il %s (ora italiana). Ordinati dalla performance migliore alla peggiore. '
        '<a href="%s">%s</a> \u00b7 <a href="%s">%s</a></p>'
        "%s%s"
        '<p class="n">%s</p>'
        "</main></body></html>" % (
            esc(cfg["titolo"]), CSS, esc(cfg["titolo"]), ora, cfg["link"][0], esc(cfg["link"][1]), cfg["link2"][0], esc(cfg["link2"][1]),
            schede, avvisi, esc(cfg["nota"]))
    )


def scrivi_pagina(percorso, risultati, errori, info, cfg):
    """Scrive la pagina HTML e, nella stessa cartella, dati.json."""
    cartella = os.path.dirname(os.path.abspath(percorso))
    os.makedirs(cartella, exist_ok=True)
    with open(percorso, "w", encoding="utf-8") as fh:
        fh.write(pagina(risultati, errori, info, cfg))
    dati = []
    for r in risultati:
        dati.append({
            "indice": r["nome"], "data": r["data"], "da_quotazione": r.get("da_quotazione", False),
            "inizio_anno": r["inizio"], "massimo_anno": r["massimo"], "attuale": r["attuale"],
            "massimo_storico": r["storico"], "data_massimo_storico": r["data_storico"],
            "serie_completa": r["completo"],
            "giorno_precedente": r.get("precedente"), "data_giorno_precedente": r.get("data_precedente"),
            "da_giorno_precedente_pct": (round((r["attuale"] / r["precedente"] - 1) * 100, 2)
                                         if r.get("precedente") else None),
            "da_inizio_anno_pct": round((r["attuale"] / r["inizio"] - 1) * 100, 2),
            "dal_massimo_anno_pct": round((r["attuale"] / r["massimo"] - 1) * 100, 2),
            "dal_massimo_storico_pct": round((r["attuale"] / r["storico"] - 1) * 100, 2),
            "verifica": r["verifica"], "fonti": r["fonti"], "note": r["note"],
            "fonti_senza_dati": r.get("falliti", []), "dettagli": r["dettagli"],
        })
    with open(os.path.join(cartella, "dati.json"), "w", encoding="utf-8") as fh:
        json.dump({"fonti_attive": info["attive"], "fonti_non_attive": info["mancanti"],
                   "non_disponibili": [n for n, _ in errori], "indici": dati},
                  fh, ensure_ascii=False, indent=2)
    print("Scritto", percorso)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join("docs", "index.html"), help="pagina delle borse")
    ap.add_argument("--etf-out", default=None, help="pagina degli ETF (default: etf/index.html accanto a --out)")
    ap.add_argument("--energia-out", default=None,
                    help="pagina energia (default: energia/index.html accanto a --out)")
    a = ap.parse_args()
    energia_out = a.energia_out or os.path.join(os.path.dirname(os.path.abspath(a.out)), "energia", "index.html")
    etf_out = a.etf_out or os.path.join(os.path.dirname(os.path.abspath(a.out)), "etf", "index.html")

    ctx, attive, mancanti = prepara_fonti()
    info = {"attive": [n for n, _ in attive], "mancanti": mancanti}
    print("Fonti attive:", ", ".join(info["attive"]))
    for m in mancanti:
        print("Fonte non attiva:", m, file=sys.stderr)

    print("=== Borse e materie prime ===")
    risultati, errori = raccogli(INDICI, ctx, attive)
    print("=== ETF ===")
    risultati_etf, errori_etf = raccogli(ETF, ctx, attive)
    print("=== Energia (PUN e PSV) ===")
    schede_en, errori_en = raccogli_energia()

    # Una pagina senza dati non sovrascrive la precedente; si esce con errore solo se mancano entrambe.
    if risultati:
        scrivi_pagina(a.out, risultati, errori, info, PAGINA_BORSE)
    else:
        print("Nessun dato per le borse: pagina non aggiornata.", file=sys.stderr)
    if risultati_etf:
        scrivi_pagina(etf_out, risultati_etf, errori_etf, info, PAGINA_ETF)
    else:
        print("Nessun dato per gli ETF: pagina non aggiornata.", file=sys.stderr)
    if schede_en:
        scrivi_energia(energia_out, schede_en, errori_en)
    else:
        print("Nessun dato per l'energia: pagina non aggiornata.", file=sys.stderr)
    if not risultati and not risultati_etf and not schede_en:
        sys.exit(1)


if __name__ == "__main__":
    main()
