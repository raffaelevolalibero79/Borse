#!/usr/bin/env python3
"""
Aggiorna le pagine del sito (borse, azioni, ETF, materie prime ed Euribor) usando SOLO dati scaricati
dalle fonti.

Per ogni strumento calcola:
  - prezzo attuale (ultima chiusura disponibile)
  - valore a inizio anno (ultima chiusura dell'anno precedente)
  - massimo dell'anno (massima chiusura giornaliera dell'anno in corso)
  - massimo storico (massima chiusura giornaliera di tutta la serie) con data
  - variazioni % da inizio anno e dai due massimi

Nessun dato di esempio, nessun valore inventato: se uno strumento non si riesce a scaricare,
la pagina lo dichiara tra gli "Non disponibili" e non lo mostra.

FONTI (nessuna chiave o registrazione: il programma usa quelle che rispondono)
  Yahoo Finance    serie storica        tutti gli strumenti; per un fondo cerca il simbolo dall'ISIN
  CNBC             solo prezzo attuale  indici, azioni, materie prime
  MOEX ISS         serie 13 mesi        solo l'indice di Mosca. Il certificato di sicurezza del sito non e'
                   riconosciuto da GitHub: si prova il controllo normale, poi (se esiste) il file
                   certs/russian_trusted_root_ca.pem, poi senza controllo, e la scheda lo dichiara.
  Borsa Italiana   ultimo valore        solo il fondo Fineco Passive Underlyings 9 (valore del giorno)
  Banca di Finlandia ed euribor-rates.eu   solo l'Euribor 3 mesi
  Ogni scheda scrive da quante fonti e' confermato il dato e mostra avvisi arancioni se le fonti
  non concordano, se l'ultimo dato ha piu' di 5 giorni o se lo strumento si muove di oltre il 20%.

CONFRONTO
  Le fonti vengono confrontate sulla stessa data. Si tiene il valore su cui si trova il maggior
  numero di fonti entro una tolleranza (0,25% prezzo e inizio anno, 0,5% massimi; 3 volte tanto per
  le materie prime, perche' i contratti futures possono cambiare scadenza da una fonte all'altra).
  L'esito del confronto e le fonti che divergono sono scritti in dati.json e nel log, non nella pagina.

Usa solo la libreria standard di Python.

QUATTRO PAGINE (stesso programma, stesse fonti, stessi controlli)
  docs/index.html           indici di borsa                          (+ docs/dati.json)
  docs/azioni/index.html    azioni                                   (+ docs/azioni/dati.json)
  docs/etf/index.html       ETF                                      (+ docs/etf/dati.json)
  docs/materie/index.html   materie prime ed Euribor 3 mesi          (+ docs/materie/dati.json)
  In alto ogni pagina ha le schede per passare dall'una all'altra.
  Gli ETF europei hanno in pratica solo Yahoo come fonte con storico: il confronto tra fonti
  resta, ma di solito si ferma a "una sola fonte".

ORDINE DELLE SCHEDE
  In ogni pagina le schede sono ordinate per ORARIO DI APERTURA del mercato, dal primo che apre nella
  giornata (da mezzanotte, ora italiana): Tokyo, Hong Kong e Shanghai, India, Mosca, Europa, Stati Uniti.
  L'orario e' quello della sessione continua della borsa principale, in ora locale (tabella APERTURE).
  Per i futures (oro, argento, Brent) e' l'inizio della sessione giornaliera. A parita' di orario vale
  l'ordine degli elenchi. Ogni nuovo strumento DEVE avere una riga in APERTURE, altrimenti il programma
  si ferma e dice quale manca. UNICA ECCEZIONE: la pagina ETF, ordinata dal rendimento da inizio anno
  piu' alto al piu' basso.

GIORNO PRECEDENTE E VARIAZIONE GIORNALIERA
  Ogni fonte calcola la variazione con il PROPRIO prezzo attuale e la PROPRIA chiusura precedente dichiarata
  (Yahoo "Previous close", CNBC): cosi' non si mescolano contratti diversi (per esempio i futures del Brent
  quando scade il mese) ne' chiusure e prezzi di liquidazione (argento). Se le fonti concordano si usa la
  media; se no si usa quella della fonte del prezzo mostrato e compare un avviso. Le chiusure dichiarate
  "vecchie" (uguali a una barra piu' antica dell'ultima disponibile) si ignorano. La data del giorno
  precedente si scrive quando la chiusura dichiarata coincide con l'ultima della serie (anche nei festivi);
  altrimenti la scheda dice "Rispetto alla chiusura precedente". Senza chiusure dichiarate si usa la serie.
  In dati.json la sezione "diagnostica" riporta le ultime barre, le chiusure dichiarate e la variazione di
  ogni fonte.

EURIBOR 3 MESI: serie GIORNALIERA della Banca di Finlandia (dati EMMI, pubblicati con un giorno di
  ritardo), confrontata con euribor-rates.eu sui giorni in comune.
Prezzi di luce (PUN) e gas (PSV): non inclusi, perche' non ho trovato fonti automatiche affidabili.
Se una pagina cambia struttura o i numeri non tornano tra loro, la scheda non compare (niente valori
di ripiego).

Uso:
  python aggiorna_borse.py                      scrive tutte le pagine dentro la cartella docs
  python aggiorna_borse.py --out pagina.html    sceglie il file delle borse (le altre vanno nelle cartelle accanto)
  python aggiorna_borse.py --azioni-out a.html --etf-out e.html --materie-out m.html
"""
import argparse
import json
import math
import html as htmlmod
import os
import re
import ssl
import sys
import time
from datetime import date, datetime, timezone, timedelta
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

# Un simbolo None significa "questa fonte non ha lo strumento": la fonte viene saltata senza avvisi.
# dec = decimali mostrati; unita = unita' di misura; tol = moltiplicatore delle tolleranze.
INDICI = [
    dict(nome="S&P 500 (USA)", yahoo="^GSPC", cnbc=".SPX"),
    dict(nome="Nasdaq Comp. (USA)", yahoo="^IXIC", cnbc=".IXIC"),
    dict(nome="Nasdaq 100 (USA)", yahoo="^NDX", cnbc=".NDX"),
    dict(nome="Dow Jones (USA)", yahoo="^DJI", cnbc=".DJI"),
    dict(nome="FTSE MIB (Italia)", yahoo="FTSEMIB.MI", cnbc=".FTMIB"),
    dict(nome="FTSE 100 (UK)", yahoo="^FTSE", cnbc=".FTSE"),
    dict(nome="DAX (Germania)", yahoo="^GDAXI", cnbc=".GDAXI"),
    dict(nome="CAC 40 (Francia)", yahoo="^FCHI", cnbc=".FCHI"),
    dict(nome="Euro Stoxx 50 (Eurozona)", yahoo="^STOXX50E", cnbc=".STOXX50E"),
    dict(nome="Nikkei 225 (Giappone)", yahoo="^N225", cnbc=".N225"),
    dict(nome="Hang Seng (Hong Kong)", yahoo="^HSI", cnbc=".HSI"),
    dict(nome="Shanghai Comp. (Cina)", yahoo="000001.SS", cnbc=".SSEC"),
    dict(nome="Nifty 50 (India, NSE)", yahoo="^NSEI", cnbc=None),
    dict(nome="MOEX (Russia)", yahoo="IMOEX.ME", cnbc=None, moex="IMOEX"),
]

MATERIE = [
    dict(nome="Oro", yahoo="GC=F", cnbc="@GC.1", dec=0, unita="USD/oncia", tol=3),
    dict(nome="Argento", yahoo="SI=F", cnbc="@SI.1", dec=2, unita="USD/oncia", tol=3),
    dict(nome="Petrolio Brent", yahoo="BZ=F", cnbc="@LCO.1", dec=2, unita="USD/barile", tol=3),
]

AZIONI = [
    dict(nome="Nvidia (azioni)", yahoo="NVDA", cnbc="NVDA", dec=2, unita="USD"),
    dict(nome="Anthropic (azioni)", yahoo="ANT", cnbc="ANT", dec=2, unita="USD"),
    dict(nome="SpaceX (azioni)", yahoo="SPCX", cnbc="SPCX", dec=2, unita="USD"),
]

# ETF. Solo Yahoo (le altre fonti non coprono bene le borse europee): cnbc assente = saltata.
# yahoo = simbolo Yahoo (.MI Milano, .PA Parigi, .DE Xetra, .F Francoforte). isin = se manca il simbolo,
# Yahoo lo cerca a partire dal codice ISIN.
ETF = [
    dict(nome="Fineco AM Passive Underlyings 9", isin="IE000D52GPT0", bi="2FADB957726", dec=2, unita="EUR"),
    dict(nome="iShares Nasdaq 100 (CSNDX)", yahoo="CSNDX.MI", dec=2, unita="EUR"),
    dict(nome="iShares Euro Govt 15-30 anni (IBGL)", yahoo="IBGL.MI", dec=2, unita="EUR"),
    dict(nome="iShares Core MSCI World (SWDA)", yahoo="SWDA.MI", dec=2, unita="EUR"),
    dict(nome="iShares Core MSCI EM IMI (EIMI)", yahoo="EIMI.MI", dec=2, unita="EUR"),
    dict(nome="Amundi Stoxx Europe 600 (MEUD)", yahoo="MEUD.MI", dec=2, unita="EUR"),
    dict(nome="Amundi Euro Govt 25+ anni (MTH)", yahoo="MTH.PA", dec=2, unita="EUR"),
    dict(nome="iShares MSCI World Small Cap (IUSN)", yahoo="IUSN.DE", dec=2, unita="EUR"),
]

# ORARIO DI APERTURA di ogni mercato (sessione continua della borsa principale, ora LOCALE della borsa):
# (fuso orario, ore, minuti, luogo, nota facoltativa). Le pagine sono ordinate in base a questi orari
# convertiti nell'ora italiana di oggi, dal primo che apre nella giornata (da mezzanotte). Per i futures
# (oro, argento, Brent) e' l'inizio della sessione giornaliera. A parita' di orario vale l'ordine degli elenchi.
APERTURE = {
    "S&P 500 (USA)": ("America/New_York", 9, 30, "New York"),
    "Nasdaq Comp. (USA)": ("America/New_York", 9, 30, "New York"),
    "Nasdaq 100 (USA)": ("America/New_York", 9, 30, "New York"),
    "Dow Jones (USA)": ("America/New_York", 9, 30, "New York"),
    "FTSE 100 (UK)": ("Europe/London", 8, 0, "Londra"),
    "DAX (Germania)": ("Europe/Berlin", 9, 0, "Francoforte"),
    "CAC 40 (Francia)": ("Europe/Paris", 9, 0, "Parigi"),
    "Euro Stoxx 50 (Eurozona)": ("Europe/Berlin", 9, 0, "Francoforte"),
    "FTSE MIB (Italia)": ("Europe/Rome", 9, 0, "Milano"),
    "Nikkei 225 (Giappone)": ("Asia/Tokyo", 9, 0, "Tokyo"),
    "Hang Seng (Hong Kong)": ("Asia/Hong_Kong", 9, 30, "Hong Kong"),
    "Shanghai Comp. (Cina)": ("Asia/Shanghai", 9, 30, "Shanghai"),
    "Nifty 50 (India, NSE)": ("Asia/Kolkata", 9, 15, "Mumbai"),
    "MOEX (Russia)": ("Europe/Moscow", 9, 50, "Mosca"),
    "Nvidia (azioni)": ("America/New_York", 9, 30, "New York"),
    "Anthropic (azioni)": ("America/New_York", 9, 30, "New York"),
    "SpaceX (azioni)": ("America/New_York", 9, 30, "New York"),
    "Oro": ("America/New_York", 18, 0, "New York", "inizio della sessione giornaliera dei futures"),
    "Argento": ("America/New_York", 18, 0, "New York", "inizio della sessione giornaliera dei futures"),
    "Petrolio Brent": ("Europe/London", 1, 0, "Londra", "inizio della sessione giornaliera dei futures"),
    "iShares Nasdaq 100 (CSNDX)": ("Europe/Rome", 9, 0, "Milano"),
    "iShares Euro Govt 15-30 anni (IBGL)": ("Europe/Rome", 9, 0, "Milano"),
    "iShares Core MSCI World (SWDA)": ("Europe/Rome", 9, 0, "Milano"),
    "iShares Core MSCI EM IMI (EIMI)": ("Europe/Rome", 9, 0, "Milano"),
    "Amundi Stoxx Europe 600 (MEUD)": ("Europe/Rome", 9, 0, "Milano"),
    "Amundi Euro Govt 25+ anni (MTH)": ("Europe/Paris", 9, 0, "Parigi"),
    "iShares MSCI World Small Cap (IUSN)": ("Europe/Berlin", 9, 0, "Francoforte (Xetra)"),
}
for _elenco in (INDICI, AZIONI, MATERIE, ETF):
    for _v in _elenco:
        if _v["nome"] in APERTURE:
            _v["apre"] = APERTURE[_v["nome"]]
        elif not _v.get("isin") or _v.get("yahoo"):
            raise SystemExit("Manca l'orario di apertura di: %s" % _v["nome"])
        else:
            _v["apertura_testo"] = "valore (NAV) pubblicato una volta al giorno, senza orario di apertura"

TOL_PREZZO = 0.0025   # prezzo attuale e inizio anno
TOL_MASSIMO = 0.005   # massimi

HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; borse-aggiorna/3.0)"}
YAHOO_HOSTS = ["query1.finance.yahoo.com", "query2.finance.yahoo.com"]
GRAVITA = {"concordi": 0, "singola": 1, "parziale": 2, "discordanti": 3}


class Salta(Exception):
    """La fonte non copre questo strumento: nessun avviso."""


# --------------------------------------------------------------------------- rete

def scarica_testo(urls, tentativi=3, contesto=None):
    """Prova gli indirizzi in ordine, con nuovi tentativi. Si ferma subito sugli errori 'definitivi'."""
    ultimo = None
    for t in range(tentativi):
        definitivi = 0
        for url in urls:
            try:
                with urlopen(Request(url, headers=HEADERS), timeout=25, context=contesto) as r:
                    return r.read().decode("utf-8", errors="replace")
            except HTTPError as e:
                ultimo = e
                if e.code in (400, 401, 403, 404):
                    definitivi += 1
            except (URLError, TimeoutError, ValueError) as e:
                ultimo = e
                if isinstance(getattr(e, "reason", None), ssl.SSLError):   # certificato non valido: inutile riprovare
                    definitivi += 1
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
                serie, prec = completa_con_ultimo_mese(serie, simbolo)
                return {"serie": serie, "completo": intero, "chiusura_precedente": prec}
        except Exception as e:
            ultimo = e
    raise ultimo


def completa_con_ultimo_mese(serie, simbolo):
    """Ritorna (serie, chiusura_precedente).
    - Le richieste su tutta la storia a volte hanno giorni recenti vuoti: si chiede anche l'ultimo mese e, per le
      date che contiene, si usano quei valori.
    - La chiusura precedente "dichiarata" da Yahoo (quella che mostra come "Previous close") si legge da una
      richiesta di un solo giorno: serve a calcolare la variazione giornaliera anche se mancano giorni nella serie.
    Se una richiesta fallisce, quella parte resta com'era."""
    def scarica(parametri):
        urls = ["https://%s/v8/finance/chart/%s?%s" % (h, simbolo, parametri) for h in YAHOO_HOSTS]
        return json.loads(scarica_testo(urls))
    try:
        recenti = estrai_serie_yahoo(scarica("range=1mo&interval=1d"))
        if recenti:
            per_data = dict(serie)
            per_data.update(dict(recenti))
            serie = sorted(per_data.items())
    except Exception as e:
        print("AVVISO Yahoo - ultimo mese non disponibile per %s: %s" % (simbolo, e), file=sys.stderr)
    precedente = None
    try:
        meta = scarica("range=1d&interval=15m")["chart"]["result"][0]["meta"]
        p = meta.get("chartPreviousClose")
        precedente = float(p) if valore_valido(p) else None
    except Exception as e:
        print("AVVISO Yahoo - chiusura precedente non disponibile per %s: %s" % (simbolo, e), file=sys.stderr)
    return serie, precedente


def _moex_percorso(prefisso, sim, da, a, contesto=None):
    """Legge la storia di un indice dal servizio ISS: {data: chiusura}. Se il file ha piu' sessioni
    per lo stesso giorno sceglie la principale (1), poi il giorno intero (3), poi la prima trovata."""
    per_data, inizio = {}, 0
    while inizio < 5000:
        url = ("https://iss.moex.com/iss/history/engines/stock/markets/index/%ssecurities/%s.json"
               "?from=%s&till=%s&start=%d&iss.meta=off&iss.only=history"
               % (prefisso, quote(sim), da, a, inizio))
        testo = scarica_testo([url], contesto=contesto) if contesto else scarica_testo([url])
        h = json.loads(testo)["history"]
        righe = h["data"]
        if not righe:
            break
        col = h["columns"]
        i_data, i_chiusura = col.index("TRADEDATE"), col.index("CLOSE")
        i_sess = col.index("TRADINGSESSION") if "TRADINGSESSION" in col else None
        for r in righe:
            if valore_valido(r[i_chiusura]):
                per_data.setdefault(date.fromisoformat(r[i_data]), {})[str(r[i_sess]) if i_sess is not None else "-"] = float(r[i_chiusura])
        inizio += len(righe)
    scelto = {}
    for d, sessioni in per_data.items():
        for s_ in ("1", "3", "-"):
            if s_ in sessioni:
                scelto[d] = sessioni[s_]
                break
        else:
            scelto[d] = next(iter(sessioni.values()))
    return scelto


def fonte_moex(voce, ctx):
    """Borsa di Mosca, servizio ufficiale ISS (pubblico, senza chiave).
    Il sito usa un certificato emesso dall'autorita' russa, che i computer di GitHub non riconoscono.
    Si prova nell'ordine: 1) controllo normale; 2) controllo con il certificato radice russo, se si e' messo
    il file certs/russian_trusted_root_ca.pem accanto al programma; 3) senza controllo del certificato, e in
    quel caso la scheda lo dichiara. Sono dati pubblici e nessuna credenziale viene inviata."""
    sim = voce.get("moex")
    if not sim:
        raise Salta()
    oggi = date.today()
    da = date(oggi.year - 1, 12, 1).isoformat()
    ca = os.path.join(os.path.dirname(os.path.abspath(__file__)), "certs", "russian_trusted_root_ca.pem")
    contesti = [("", None)]
    if os.path.exists(ca):
        contesti.append(("", ssl.create_default_context(cafile=ca)))
    contesti.append(("connessione a MOEX senza verifica del certificato di sicurezza", ssl._create_unverified_context()))
    motivi = []
    for avviso, contesto in contesti:
        for prefisso in ("", "sessions/1/", "sessions/3/"):
            try:
                per_data = _moex_percorso(prefisso, sim, da, oggi.isoformat(), contesto)
            except Exception as e:
                motivi.append("%s: %s" % (prefisso or "base", e))
                if "CERTIFICATE_VERIFY_FAILED" in str(e):
                    break                      # certificato: si passa al metodo successivo
                continue
            if per_data:
                return {"serie": sorted(per_data.items()), "completo": False, "avvisi": [avviso] if avviso else []}
            motivi.append("%s: nessun dato" % (prefisso or "base"))
    raise RuntimeError("; ".join(motivi))


def fonte_borsaitaliana(voce, ctx):
    """Fondi non quotati: ultimo valore (NAV) e data dalla scheda del fondo su Borsa Italiana.
    Controlla che la pagina sia quella del fondo giusto (ISIN) e che la valuta sia l'euro."""
    codice = voce.get("bi")
    if not codice:
        raise Salta()
    testo = testo_pagina(scarica_testo(["https://www.borsaitaliana.it/borsa/fondi/dettaglio/%s.html" % quote(codice)]))
    if voce.get("isin"):
        isin = re.search(r"Isin ([A-Z]{2}[A-Z0-9]{10})", testo)
        if not isin or isin.group(1) != voce["isin"]:
            raise RuntimeError("la pagina %s non e' del fondo %s" % (codice, voce["isin"]))
    m = re.search(r"Ultima Precedente Valuta Data Variazione\s+(\d[\d.]*,\d+)\s+(\d[\d.]*,\d+)\s+(\w{3})\s+"
                  r"(\d{2})/(\d{2})/(\d{2})", testo)
    if not m:
        raise RuntimeError("valore non trovato nella pagina (struttura cambiata?)")
    if m.group(3) != "EUR":
        raise RuntimeError("valuta %s invece di EUR" % m.group(3))
    giorno = date(2000 + int(m.group(6)), int(m.group(5)), int(m.group(4)))
    if giorno > date.today():
        raise RuntimeError("data nel futuro: %s" % giorno.isoformat())
    valore = float(m.group(1).replace(".", "").replace(",", "."))
    if not (0.5 <= valore <= 100000):
        raise RuntimeError("valore fuori scala: %s" % valore)
    return {"ultimo": (giorno, valore)}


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
            try:
                prec = float(str(q.get("previous_day_closing")).replace(",", ""))
            except (TypeError, ValueError):
                prec = None
            if valore_valido(valore):
                out[q["symbol"]] = (giorno, valore, prec if valore_valido(prec) else None)
        except (KeyError, ValueError, TypeError):
            continue
    return out


def fonte_cnbc(voce, ctx):
    if not voce.get("cnbc"):
        raise Salta()
    q = ctx["cnbc"].get(voce["cnbc"])
    if not q:
        raise RuntimeError("simbolo %s senza risposta" % voce["cnbc"])
    return {"ultimo": (q[0], q[1]), "chiusura_precedente": q[2] if len(q) > 2 else None}


def prepara_fonti():
    """Elenco delle fonti attive e di quelle non attivate (con il motivo)."""
    ctx = {"cnbc": {}}
    attive = [("Yahoo", fonte_yahoo)]
    mancanti = []
    attive.append(("MOEX", fonte_moex))
    attive.append(("Borsa Italiana", fonte_borsaitaliana))
    simboli = [v["cnbc"] for v in INDICI + AZIONI + MATERIE if v.get("cnbc")]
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
    d_serie = data_precedente
    v_serie = precedente["valore"] if precedente else None

    # VARIAZIONE GIORNALIERA. Ogni fonte la calcola con il PROPRIO prezzo attuale e la PROPRIA chiusura precedente
    # dichiarata (Yahoo "Previous close", CNBC): cosi' non si mescolano contratti diversi (per esempio i futures
    # del Brent quando scade il mese) ne' chiusure e prezzi di liquidazione. Si scartano le chiusure dichiarate
    # "vecchie" (uguali a una barra della serie piu' antica dell'ultima disponibile).
    prezzi_fonti = dict(attuale["valori"])
    dichiarate = [(fn, r["chiusura_precedente"]) for fn, r in fonti if valore_valido(r.get("chiusura_precedente"))]
    valide = []
    for fn, pv in dichiarate:
        serie_fn = next((sr for f_, sr, _ in serie_fonti if f_ == fn), None)
        if serie_fn:
            barre = [(d, c) for d, c in serie_fn if d < data_rif]
            if barre:
                uguali = [d for d, c in barre if abs(c / pv - 1) <= 0.0001]
                if uguali and max(uguali) < barre[-1][0]:
                    note.append("%s: chiusura precedente dichiarata vecchia (%s), ignorata" % (fn, max(uguali).strftime("%d/%m")))
                    continue
        valide.append((fn, pv))
    variazioni = [(fn, prezzi_fonti[fn] / pv - 1) for fn, pv in valide if fn in prezzi_fonti and pv > 0]
    buchi = (sum(1 for k in range(1, (data_rif - data_precedente).days)
                 if (data_precedente + timedelta(days=k)).weekday() < 5) if data_precedente else 99)
    if variazioni:
        gruppo = []
        for _, v in variazioni:
            g = [(m, w) for m, w in variazioni if abs(w - v) <= 0.002]
            if len(g) > len(gruppo):
                gruppo = g
        if len(gruppo) >= 2 or len(variazioni) == 1:
            var = sum(w for _, w in gruppo) / len(gruppo)
        else:
            var = next((w for m, w in variazioni if m == attuale["fonte"]), variazioni[0][1])
        controlli.pop("giorno precedente", None)
        controlli["variazione giornaliera"] = consenso([(m, 1 + w) for m, w in variazioni], 0.002)
        # La data si scrive solo se la chiusura dichiarata coincide con l'ultima della serie: i giorni "mancanti"
        # sono allora festivi (per esempio il 25 dicembre).
        confermata = v_serie and any(abs(pv / v_serie - 1) <= 0.0005 for _, pv in valide)
        data_precedente = d_serie if confermata else None
        precedente = {"valore": attuale["valore"] / (1 + var), "fonte": attuale["fonte"]}
        buchi = 0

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

    # riepilogo per la scheda: quante fonti concordano sul prezzo e sullo storico, e che cosa controllare
    c_prezzo = controlli["prezzo attuale"]
    c_storico = min((controlli[k] for k in ("inizio anno", "massimo annuale", "massimo storico")),
                    key=lambda c: len(c["concordi"]))
    fonti_txt = "prezzo %d (%s), storico %d (%s)" % (
        len(c_prezzo["concordi"]), ", ".join(c_prezzo["concordi"]),
        len(c_storico["concordi"]), ", ".join(c_storico["concordi"]))
    avvisi = []
    in_disaccordo = [k for k, c in controlli.items() if stato(c) in ("parziale", "discordanti")]
    if in_disaccordo:
        avvisi.append("le fonti non concordano su: %s" % ", ".join(in_disaccordo))
    for fn_, d_, _ in ultimi:
        if (data_rif - d_).days >= 3:
            avvisi.append("%s ferma al %s, uso il dato piu' recente" % (fn_, d_.strftime("%d/%m")))
    for _, r_ in fonti:
        for a_ in r_.get("avvisi", []):
            if a_ not in avvisi:
                avvisi.append(a_)
    if data_precedente and buchi >= 2:
        avvisi.append("la variazione e' sul %s: nei dati mancano %d giorni di borsa" % (data_precedente.strftime("%d/%m"), buchi))
    giorni_fermo = (adesso_italia().date() - data_rif).days
    if giorni_fermo > 5:
        avvisi.append("ultimo dato di %d giorni fa" % giorni_fermo)
    if precedente and abs(attuale["valore"] / precedente["valore"] - 1) > 0.20:
        avvisi.append("variazione di %s%% in un giorno: verifica" % f_pct((attuale["valore"] / precedente["valore"] - 1) * 100))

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
        "fonti_txt": fonti_txt,
        "avvisi": avvisi,
        "diagnostica": {
            "ultime_barre": {fn: [(d.isoformat(), round(c, 4)) for d, c in serie[-6:]] for fn, serie, _ in serie_fonti},
            "chiusura_precedente_dichiarata": {fn: v for fn, v in dichiarate},
            "variazione_giornaliera_per_fonte_pct": {fn: round(w * 100, 3) for fn, w in variazioni},
        },
        "note": note,
        "dettagli": {k: [{"fonte": m, "valore": w} for m, w in c["valori"]] for k, c in controlli.items()},
    }


def raccogli(elenco, ctx, attive):
    risultati, errori = [], []
    for posizione, voce in enumerate(elenco):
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
            r["ordine_apertura"] = (minuti_apertura(voce), posizione)
            r["apertura_txt"] = testo_apertura(voce)
            risultati.append(r)
            print("ok   ", nome, "-", r["verifica"], "-", ", ".join(r["fonti"]))
            for n in r["note"]:
                print("      nota:", n, file=sys.stderr)
        except Exception as e:  # uno strumento che fallisce non ferma gli altri
            dettaglio = ("%s: %s" % (e, "; ".join(falliti))) if falliti else str(e)
            errori.append((nome, dettaglio))
            print("ERRORE", nome, "-", dettaglio, file=sys.stderr)
    return risultati, errori


def minuti_apertura(voce):
    """Minuti dalla mezzanotte italiana (ora di oggi) a cui apre il mercato. Senza orario: in fondo."""
    a = voce.get("apre")
    if not a:
        return 24 * 60 + 1
    oggi = adesso_italia().date()
    t = datetime(oggi.year, oggi.month, oggi.day, a[1], a[2], tzinfo=ZoneInfo(a[0])).astimezone(ZoneInfo("Europe/Rome"))
    minuti = t.hour * 60 + t.minute
    return minuti - 24 * 60 if minuti >= 20 * 60 else minuti   # sessioni che aprono la sera prima: in testa


def testo_apertura(voce):
    a = voce.get("apre")
    if not a:
        return voce.get("apertura_testo", "")
    t = "%02d:%02d ora di %s" % (a[1], a[2], a[3])
    return t + (", " + a[4]) if len(a) > 4 else t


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
        if r.get("data_precedente"):
            etichetta = "Rispetto al giorno precedente (%s)" % data_it(r["data_precedente"])
        else:
            etichetta = "Rispetto alla chiusura precedente"
        riga_giorno = '<div class="s">%s: <b>%s</b></div>' % (etichetta, f_pct(giorno))
    else:
        riga_giorno = ""
    extra = ""
    if r.get("apertura_txt"):
        extra += '<div class="s">Apertura: %s</div>' % esc(r["apertura_txt"])
    if r.get("fonti_txt"):
        extra += '<div class="s">Fonti: %s</div>' % esc(r["fonti_txt"])
    extra += "".join('<div class="s w">Attenzione: %s</div>' % esc(a) for a in r.get("avvisi", []))
    return (
        '<section class="c"><div class="t"><span>%s%s</span><b style="color:%s">%s</b></div>%s%s%s%s'
        '%s<div class="s">Dal massimo annuale: <b>%s</b></div>'
        '<div class="s">%s (%s): <b>%s</b></div>'
        '<div class="s">Dati al %s</div>%s%s</section>'
        % (
            esc(r["nome"]), unita, colore, f_pct(ytd),
            riga("1° giorno" if r.get("da_quotazione") else "Inizio anno", inizio, "#9c9c9c"),
            riga("Max anno", massimo, "#c2c2c2"),
            riga(etichetta_storico, storico, "#b8a4f0"),
            riga("Attuale", attuale, colore), riga_giorno,
            f_pct(dal_max), testo_storico, data_it(r["data_storico"], True), f_pct(dal_storico),
            data_it(r["data"]), nota_quot, extra,
        )
    )


# --------------------------------------------------------------------------- euribor (aiuti)

MESI_BREVI = ["gen", "feb", "mar", "apr", "mag", "giu", "lug", "ago", "set", "ott", "nov", "dic"]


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
        "Rilevazione quotidiana alle 11:00 (ora dell'Europa centrale)",
    ]
    testi.extend(esc(n) for n in r["note"])
    return ('<section class="c"><div class="t"><span>%s <small>%s</small></span><b style="color:%s">%s pp</b></div>'
            '%s%s%s%s%s</section>' % (
                esc(r["nome"]), esc(r["unita"]), colore, f_pp(delta),
                riga("Inizio anno", inizio, "#9c9c9c"), riga("Max anno", massimo, "#c2c2c2"),
                riga("Max periodo", storico, "#b8a4f0"), riga("Attuale", attuale, colore),
                "".join('<div class="s">%s</div>' % t for t in testi)))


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



# --------------------------------------------------------------------------- euribor (raccolta)

def raccogli_euribor():
    """Ritorna (scheda, errore): una delle due e' None."""
    ora = adesso_italia()
    try:
        serie_bof = leggi_euribor_bof(scarica_testo([URL_EURIBOR_BOF]))
        try:
            serie_sito = leggi_euribor_sito(testo_pagina(scarica_testo([URL_EURIBOR_SITO])))
        except RuntimeError as e:
            print("AVVISO Euribor - euribor-rates.eu non disponibile:", e, file=sys.stderr)
            serie_sito = {}
        return costruisci_scheda_tasso(serie_bof, serie_sito, ora.year, ora.strftime("%Y-%m-%d")), None
    except (ErroreEnergia, RuntimeError) as e:
        print("ERRORE Euribor -", e, file=sys.stderr)
        return None, ("Euribor 3 mesi", str(e))


# --------------------------------------------------------------------------- pagine

TABS = [("borse", "Borse", "index.html"), ("azioni", "Azioni", "azioni/index.html"),
        ("etf", "ETF", "etf/index.html"), ("materie", "Materie prime", "materie/index.html")]

CSS_TABS = """
.tabs{display:flex;overflow-x:auto;white-space:nowrap;background:var(--card);border-bottom:.5px solid var(--line);
margin:-16px -16px 16px;padding:0 8px;position:sticky;top:0;z-index:5;-webkit-overflow-scrolling:touch}
.tabs a{color:var(--ink2);text-decoration:none;font-size:15px;padding:14px 14px 11px;border-bottom:3px solid transparent}
.tabs a.on{color:var(--ink);font-weight:600;border-bottom-color:#f5c518}
.w{color:#e0a030}
"""


def tabs_html(attiva, prefisso):
    voci = "".join('<a href="%s%s"%s>%s</a>' % (prefisso, url, ' class="on"' if k == attiva else "", esc(nome))
                   for k, nome, url in TABS)
    return '<nav class="tabs">%s</nav>' % voci


def guscio(titolo, sottotitolo, corpo, nota, attiva, prefisso):
    ora = adesso_italia().strftime("%d/%m/%Y %H:%M")
    return (
        '<!doctype html><html lang="it"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>%s</title><style>%s%s</style></head><body>%s<main>"
        "<h1>%s</h1>"
        '<p class="sub">Aggiornato il %s (ora italiana). %s</p>'
        "%s"
        '<p class="n">%s</p>'
        "</main></body></html>" % (esc(titolo), CSS, CSS_TABS, tabs_html(attiva, prefisso), esc(titolo), ora,
                                   esc(sottotitolo), corpo, esc(nota))
    )


NOTA_ORDINE = ("Ordine delle schede: dal mercato che apre per primo nella giornata (mezzanotte in ora italiana). "
              "L'orario e' quello della sessione continua della borsa principale, in ora locale, e vale per tutto l'anno; "
              "a parita' di orario si segue l'ordine dell'elenco. ")
NOTA_COMUNE = (NOTA_ORDINE + "Inizio anno = ultima chiusura dell'anno precedente. Massimo annuale = massima chiusura "
               "giornaliera dell'anno. Massimo storico = massima chiusura giornaliera di tutta la serie disponibile "
               "(dove la serie e' piu' corta si parla di massimo del periodo). Durante la seduta il prezzo attuale "
               "e' l'ultimo disponibile, non ancora la chiusura. ")
NOTA_BORSE = (NOTA_COMUNE + "Variazioni sul prezzo, senza dividendi. Solo a scopo informativo.")
NOTA_MATERIE = (NOTA_COMUNE + "Oro, argento e Brent sono contratti futures a scadenza piu' vicina. Euribor 3 mesi: serie "
                "giornaliera della Banca di Finlandia (dati EMMI, pubblicati con un giorno di ritardo), confrontata con "
                "euribor-rates.eu; variazioni in punti percentuali; dati EMMI: solo uso personale e informativo. "
                "Solo a scopo informativo.")
NOTA_AZIONI = (NOTA_COMUNE + "Per le societa' quotate da meno di un anno la variazione parte dalla chiusura del primo "
               "giorno di quotazione. Variazioni sul prezzo, senza dividendi. Solo a scopo informativo.")
NOTA_ETF = (NOTA_COMUNE.replace(NOTA_ORDINE, "") + "Ordine delle schede: dal rendimento da inizio anno piu' alto al piu' basso. Prezzi di borsa nella valuta di quotazione, sulla borsa indicata dal simbolo. Variazioni sul "
            "prezzo: negli ETF a distribuzione non comprendono i proventi incassati, in quelli ad accumulazione sono "
            "gia' nel prezzo. Solo a scopo informativo.")
PAGINE = dict(
    borse=dict(titolo="Borse e materie prime da inizio anno", nota=NOTA_BORSE, prefisso="",
               sotto="Ordinati per orario di apertura del mercato (dal primo che apre nella giornata, ora italiana)."),
    azioni=dict(titolo="Azioni da inizio anno", nota=NOTA_AZIONI, prefisso="../",
                sotto="Ordinate per orario di apertura del mercato (ora italiana)."),
    etf=dict(titolo="ETF da inizio anno", nota=NOTA_ETF, prefisso="../",
             sotto="Ordinati dal rendimento da inizio anno piu' alto al piu' basso."),
    materie=dict(titolo="Materie prime ed Euribor", nota=NOTA_MATERIE, prefisso="../",
                 sotto="Ordinate per orario di apertura della sessione (ora italiana); Euribor in fondo."),
)


def pagina(risultati, errori, info, chiave, extra_html=""):
    cfg = PAGINE[chiave]
    if chiave == "etf":      # solo gli ETF: dal rendimento da inizio anno piu' alto al piu' basso
        ordinati = sorted(risultati, key=lambda r: r["attuale"] / r["inizio"], reverse=True)
    else:
        ordinati = sorted(risultati, key=lambda r: r["ordine_apertura"])
    corpo = "".join(scheda(r) for r in ordinati) + extra_html
    if errori:
        corpo += '<p class="n">Non disponibili oggi: %s.</p>' % esc(
            "; ".join("%s (%s)" % (n, str(m)[:200]) for n, m in errori))
    corpo += '<p class="n">Fonti usate: %s.</p>' % esc(", ".join(info["attive"]))
    if info["mancanti"]:
        corpo += '<p class="n">Fonti non attive: %s.</p>' % esc("; ".join(info["mancanti"]))
    return guscio(cfg["titolo"], cfg["sotto"], corpo, cfg["nota"], chiave, cfg["prefisso"])


def dati_tasso(r):
    return {
        "nome": r["nome"], "unita": r["unita"], "frequenza": "giornaliera (Banca di Finlandia, dati EMMI)",
        "inizio_anno": {"data": r["d_inizio"], "valore": r["inizio"]},
        "massimo_anno": {"data": r["d_massimo"], "valore": r["massimo"]},
        "massimo_periodo": {"data": r["d_storico"], "valore": r["storico"], "serie_dal": r["primo"]},
        "attuale": {"data": r["d_attuale"], "valore": r["attuale"]},
        "da_inizio_anno_pp": round(r["attuale"] - r["inizio"], 3), "note": r["note"],
    }


def scrivi_pagina(percorso, risultati, errori, info, chiave, extra_html="", extra_json=None):
    """Scrive la pagina HTML e, nella stessa cartella, dati.json."""
    cartella = os.path.dirname(os.path.abspath(percorso))
    os.makedirs(cartella, exist_ok=True)
    with open(percorso, "w", encoding="utf-8") as fh:
        fh.write(pagina(risultati, errori, info, chiave, extra_html))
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
            "apertura": r.get("apertura_txt"), "diagnostica": r.get("diagnostica"), "verifica": r["verifica"], "fonti": r["fonti"], "fonti_usate": r["fonti_txt"],
            "avvisi": r["avvisi"], "note": r["note"],
            "fonti_senza_dati": r.get("falliti", []), "dettagli": r["dettagli"],
        })
    contenuto = {"fonti_attive": info["attive"], "fonti_non_attive": info["mancanti"],
                 "non_disponibili": [n for n, _ in errori], "indici": dati}
    contenuto.update(extra_json or {})
    with open(os.path.join(cartella, "dati.json"), "w", encoding="utf-8") as fh:
        json.dump(contenuto, fh, ensure_ascii=False, indent=2)
    print("Scritto", percorso)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join("docs", "index.html"), help="pagina delle borse")
    ap.add_argument("--azioni-out", default=None, help="pagina delle azioni (default: azioni/index.html accanto a --out)")
    ap.add_argument("--etf-out", default=None, help="pagina degli ETF (default: etf/index.html accanto a --out)")
    ap.add_argument("--materie-out", default=None,
                    help="pagina materie prime ed Euribor (default: materie/index.html accanto a --out)")
    a = ap.parse_args()
    base = os.path.dirname(os.path.abspath(a.out))
    azioni_out = a.azioni_out or os.path.join(base, "azioni", "index.html")
    etf_out = a.etf_out or os.path.join(base, "etf", "index.html")
    materie_out = a.materie_out or os.path.join(base, "materie", "index.html")

    ctx, attive, mancanti = prepara_fonti()
    info = {"attive": [n for n, _ in attive], "mancanti": mancanti}
    print("Fonti attive:", ", ".join(info["attive"]))
    for m in mancanti:
        print("Fonte non attiva:", m, file=sys.stderr)

    print("=== Indici di borsa ===")
    risultati, errori = raccogli(INDICI, ctx, attive)
    print("=== Azioni ===")
    risultati_az, errori_az = raccogli(AZIONI, ctx, attive)
    print("=== ETF ===")
    risultati_etf, errori_etf = raccogli(ETF, ctx, attive)
    print("=== Materie prime ===")
    risultati_mat, errori_mat = raccogli(MATERIE, ctx, attive)
    print("=== Euribor 3 mesi ===")
    scheda_eur, errore_eur = raccogli_euribor()
    if errore_eur:
        errori_mat = errori_mat + [errore_eur]

    # Una pagina senza dati non sovrascrive la precedente; si esce con errore solo se manca tutto.
    scritte = 0
    for nome, ris, err, out, chiave, extra_html, extra_json in (
            ("le borse", risultati, errori, a.out, "borse", "", None),
            ("le azioni", risultati_az, errori_az, azioni_out, "azioni", "", None),
            ("gli ETF", risultati_etf, errori_etf, etf_out, "etf", "", None),
            ("le materie prime", risultati_mat, errori_mat, materie_out, "materie",
             scheda_tasso(scheda_eur) if scheda_eur else "",
             {"tassi": [dati_tasso(scheda_eur)]} if scheda_eur else None)):
        if ris or extra_html:
            scrivi_pagina(out, ris, err, info, chiave, extra_html, extra_json)
            scritte += 1
        else:
            print("Nessun dato per %s: pagina non aggiornata." % nome, file=sys.stderr)
    if not scritte:
        sys.exit(1)


if __name__ == "__main__":
    main()
