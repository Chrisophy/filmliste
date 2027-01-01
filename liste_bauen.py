# -*- coding: utf-8 -*-
# zusatzmetall | IT('s) Possible
# 2027.01.01

import gzip
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import types
import unicodedata
import urllib.parse
import urllib.request
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

MINDESTENS = 60 * 60
START_KANAELE = [
    "https://www.youtube.com/channel/UCMo_16a109pQo75cZOtNObg",
    "https://www.youtube.com/channel/UCh4JH8axA_jUjB8YoRnm0cg",
    "https://www.youtube.com/channel/UC40R8fSroyRd52QDEBf4Mqw",
    "https://www.youtube.com/channel/UCGkHFrwE8KEuOHPVsIOskAg",
    "https://www.youtube.com/@Planet_Movies",
    "https://www.youtube.com/@FilmeFurDich",
    "https://www.youtube.com/@SonyPicsAtHomeDE",
    "https://www.youtube.com/@Allefilmeaufdeutsch",
    "https://www.youtube.com/@studiocanalgermany",
    "https://www.youtube.com/@DEFA-Filmwelt",
]


class speicher:
    ordner = "daten"

    @staticmethod
    def lesen(name, standard):
        try:
            with open(os.path.join(speicher.ordner, name), encoding="utf-8") as datei:
                return json.load(datei)
        except (OSError, ValueError):
            return standard

    @staticmethod
    def schreiben(name, daten):
        pfad = os.path.join(speicher.ordner, name)
        with open(pfad + ".neu", "w", encoding="utf-8") as datei:
            json.dump(daten, datei, ensure_ascii=False)
        os.replace(pfad + ".neu", pfad)

    @staticmethod
    def protokoll(text):
        print("Hinweis: " + text)

ADRESSE = "https://www.youtube.com/youtubei/v1/%s?prettyPrint=false"
VERSION = "2.20261201.01.00"
AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0 Safari/537.36"
REITER_VIDEOS = "EgZ2aWRlb3PyBgQKAjoA"
KARTEN = ("videoRenderer", "gridVideoRenderer", "lockupViewModel")


def anfrage(endpunkt, daten, versuche=3):
    koerper = dict(daten, context={"client": {"clientName": "WEB", "clientVersion": VERSION,
                                              "hl": "de", "gl": "DE"}})
    kopf = {"Content-Type": "application/json", "User-Agent": AGENT, "Accept-Language": "de-DE,de;q=0.9",
            "Origin": "https://www.youtube.com", "X-YouTube-Client-Name": "1",
            "X-YouTube-Client-Version": VERSION}
    for versuch in range(versuche):
        try:
            bitte = urllib.request.Request(ADRESSE % endpunkt, json.dumps(koerper).encode("utf-8"), kopf)
            with urllib.request.urlopen(bitte, timeout=20) as antwort:
                return json.loads(antwort.read().decode("utf-8"))
        except (OSError, ValueError):
            if versuch == versuche - 1:
                raise
            time.sleep(1 + versuch)


def finde(knoten, namen):
    if isinstance(knoten, dict):
        for schluessel, wert in knoten.items():
            if schluessel in namen:
                yield schluessel, wert
            else:
                yield from finde(wert, namen)
    elif isinstance(knoten, list):
        for wert in knoten:
            yield from finde(wert, namen)


def erster(knoten, name):
    for _, wert in finde(knoten, (name,)):
        return wert
    return None


def normiere(eingabe):
    text = (eingabe or "").strip()
    if not text or " " in text:
        return ""
    if text.startswith("@"):
        return "https://www.youtube.com/" + text
    if re.fullmatch(r"UC[\w-]{22}", text):
        return "https://www.youtube.com/channel/" + text
    text = text.split("?")[0].split("#")[0].rstrip("/")
    treffer = re.match(r"(?i)^(?:https?://)?(?:www\.|m\.)?youtube\.com/(.+)$", text)
    if not treffer:
        return ""
    pfad = re.sub(r"/(videos|featured|streams|shorts|playlists|about)$", "", treffer.group(1))
    if not re.match(r"(@[^/]+|channel/UC[\w-]{22}|c/[^/]+|user/[^/]+)$", pfad):
        return ""
    return "https://www.youtube.com/" + pfad


def kanal_id(url):
    treffer = re.search(r"/channel/(UC[\w-]{22})", url)
    if treffer:
        return treffer.group(1)
    ziel = url
    for _ in range(3):
        daten = anfrage("navigation/resolve_url", {"url": ziel})
        punkt = daten.get("endpoint") or {}
        gefunden = (punkt.get("browseEndpoint") or {}).get("browseId", "")
        if gefunden.startswith("UC"):
            return gefunden
        ziel = (punkt.get("urlEndpoint") or {}).get("url")
        if not ziel:
            break
    raise RuntimeError("Kanal nicht gefunden")


def sekunden(text):
    if not isinstance(text, str) or not re.fullmatch(r"(\d{1,2}:)?\d{1,2}:\d{2}", text.strip()):
        return 0
    wert = 0
    for teil in text.strip().split(":"):
        wert = wert * 60 + int(teil)
    return wert


def nur_mitglieder(karte):
    roh = json.dumps(karte)
    return "MEMBERS_ONLY" in roh or "SPONSORS_ONLY" in roh


def aus_karte(art, karte):
    if nur_mitglieder(karte):
        return None
    if art == "lockupViewModel":
        if karte.get("contentType") not in (None, "LOCKUP_CONTENT_TYPE_VIDEO"):
            return None
        vid = karte.get("contentId", "")
        kopf = erster(karte.get("metadata"), "lockupMetadataViewModel") or {}
        titel = (kopf.get("title") or {}).get("content", "")
        dauer = 0
        for _, text in finde(karte.get("contentImage"), ("text",)):
            dauer = sekunden(text)
            if dauer:
                break
    else:
        vid = karte.get("videoId", "")
        feld = karte.get("title") or {}
        titel = feld.get("simpleText") or "".join(t.get("text", "") for t in feld.get("runs", []))
        dauer = sekunden((karte.get("lengthText") or {}).get("simpleText"))
    if not re.fullmatch(r"[\w-]{11}", vid):
        return None
    return {"id": vid, "titel": titel or vid, "dauer": dauer}


def naechste_seite(daten):
    for _, element in finde(daten, ("continuationItemRenderer", "continuationItemViewModel")):
        for _, befehl in finde(element, ("continuationCommand",)):
            innen = befehl if befehl.get("token") else erster(befehl, "continuationCommand")
            if innen and innen.get("token"):
                return innen["token"]
    return None


def kanal_videos(url, mindestens, abgebrochen=lambda: False):
    nummer = kanal_id(url)
    daten = anfrage("browse", {"browseId": nummer, "params": REITER_VIDEOS})
    kopf = erster(daten, "channelMetadataRenderer") or {}
    name = kopf.get("title") or url.rsplit("/", 1)[-1]
    videos, gesehen = [], set()
    for _ in range(400):
        neu = 0
        for art, karte in finde(daten, KARTEN):
            video = aus_karte(art, karte)
            if video and video["id"] not in gesehen:
                gesehen.add(video["id"])
                neu += 1
                if video["dauer"] >= mindestens:
                    videos.append(video)
        weiter = naechste_seite(daten)
        if not weiter or not neu:
            break
        if abgebrochen():
            raise InterruptedError()
        daten = anfrage("browse", {"continuation": weiter})
    if not gesehen:
        raise RuntimeError("Keine Videos gelesen")
    return name, videos


def beschreibung(video_id):
    daten = anfrage("next", {"videoId": video_id}, versuche=2)
    info = erster(daten, "videoSecondaryInfoRenderer")
    if info is None:
        return None
    text = (info.get("attributedDescription") or {}).get("content")
    if text is None:
        text = "".join(t.get("text", "") for t in (info.get("description") or {}).get("runs", []))
    return text

ROH_MINDESTENS = 30 * 60
OHNE_GENRE = "Ohne Genre"
BILDER = "https://image.tmdb.org/t/p/"

FUELLWOERTER = set("""der die das den dem ein eine einen und oder in im auf mit von zu zum zur the a of
film filme spielfilm ganzer ganze komplett komplette kostenlos gratis legal deutsch german hd full movie
voller laenge länge action actionfilm thriller drama dramafilm komödie komödienfilm horror horrorfilm
western scifi sci fi science fiction fantasy abenteuer abenteuerfilm kriegsfilm familienfilm kinderfilm
krimi liebesfilm romanze streamen anschauen neu nach wahrer wahren begebenheit""".split())

GENRES_IM_TITEL = {
    "action": "Action", "thriller": "Thriller", "drama": "Drama", "komödie": "Komödie",
    "comedy": "Komödie", "horror": "Horror", "western": "Western", "sci-fi": "Science Fiction",
    "science fiction": "Science Fiction", "scifi": "Science Fiction", "fantasy": "Fantasy",
    "abenteuer": "Abenteuer", "krimi": "Krimi", "kriegsfilm": "Kriegsfilm", "familien": "Familie",
    "liebes": "Liebesfilm", "romanze": "Liebesfilm", "weihnacht": "Weihnachtsfilm",
    "eastern": "Eastern", "animation": "Animation", "histori": "Historie", "history": "Historie",
    "mystery": "Mystery", "doku": "Dokumentarfilm", "musik": "Musik", "märchen": "Märchen",
}

ALLE_GENRES = sorted(set(GENRES_IM_TITEL.values()) | {"TV-Film"})

BEIWERK = re.compile(r"(?i)\b(film|filme|spielfilm|deutsch|german|hd|uhd|4k|kostenlos|trailer|netzkino)\b")

TITEL_JAHR = re.compile(r"^([A-Za-z0-9ÄÖÜäöü\"'„].{0,89}?)\s*\(((?:19|20)\d\d)\)$")


def woerter(text):
    return [w for w in re.findall(r"[a-z0-9äöüß]+", text.lower())
            if w not in FUELLWOERTER and not re.fullmatch(r"(19|20)\d\d", w)]


def kerne(titel):
    teile = re.split(r"\||–|—| - |\(|\[", titel)
    ergebnis = []
    for teil in teile:
        kern = " ".join(woerter(teil))
        if len(kern) >= 4:
            ergebnis.append(kern)
    return ergebnis[:3] or [" ".join(woerter(titel)) or titel.lower()]


def jahr(titel):
    for wert in re.findall(r"\b(?:19|20)\d\d\b", titel):
        if int(wert) <= time.localtime().tm_year + 1:
            return wert
    return ""


def merkmale(video):
    titel = video["titel"]
    return {"id": video["id"], "dauer": video["dauer"], "jahr": jahr(titel),
            "kerne": kerne(titel), "ganz": " %s " % " ".join(woerter(titel))}


def gleich(a, b):
    abstand = abs(a["dauer"] - b["dauer"])
    if a["id"] == b["id"]:
        return True
    if abstand > 180 or (a["jahr"] and b["jahr"] and a["jahr"] != b["jahr"]):
        return False
    ka, kb = a["kerne"], b["kerne"]
    if ka[0] == kb[0]:
        return True
    return abstand <= 90 and (any(len(k) >= 6 and " %s " % k in b["ganz"] for k in ka[:2])
                              or any(len(k) >= 6 and " %s " % k in a["ganz"] for k in kb[:2]))


def buendeln(videos):
    gruppen, koepfe, faecher = [], [], {}
    for video in videos:
        m = merkmale(video)
        fach = video["dauer"] // 180
        kandidaten = sorted(faecher.get(fach - 1, []) + faecher.get(fach, []) + faecher.get(fach + 1, []))
        for i in kandidaten:
            if gleich(koepfe[i], m):
                gruppen[i].append(video)
                break
        else:
            faecher.setdefault(fach, []).append(len(gruppen))
            gruppen.append([video])
            koepfe.append(m)
    return sorted(gruppen, key=lambda g: g[0]["titel"].lower())


def namen(titel):
    ergebnis = []
    for teil in re.split(r"\||–|—| - |\(|\[", titel):
        teil = re.sub(r"(?i)^\s*nach (einer )?wahren? (begebenheit|geschichte)\s*:\s*", "", teil)
        teil = teil.strip(" :!\"'")
        if teil and woerter(teil):
            ergebnis.append(teil)
    return ergebnis[:2] or [titel]


def schlicht(text):
    return " ".join(re.findall(r"[a-z0-9äöüß]+", text.lower().replace("&", " und ")))


def voller_name(titel):
    teile = namen(titel)
    if len(teile) > 1 and not BEIWERK.search(teile[1]) and not jahr(teile[1]):
        return "%s - %s" % (teile[0], teile[1])
    return teile[0]


def aus_beschreibung(text):
    zeilen = [z.strip() for z in (text or "").splitlines()]
    gefunden, original, j, inhalt = "", "", "", ""
    for nummer, zeile in enumerate(zeilen):
        treffer = TITEL_JAHR.match(zeile)
        if treffer and not gefunden and "http" not in zeile and "|" not in zeile:
            gefunden, j = treffer.group(1).strip(" \"'„“"), treffer.group(2)
        treffer = re.match(r"(?i)original[ -]?titel\s*:\s*(.+)", zeile)
        if treffer and not original:
            original = re.sub(r"\s*\((19|20)\d\d\)$", "", treffer.group(1)).strip()
        treffer = re.match(r"(?i)(produktionsjahr|erscheinungsjahr|jahr)\s*:\s*((19|20)\d\d)", zeile)
        if treffer and not j:
            j = treffer.group(2)
        treffer = re.match(r"(?i)(inhaltsangabe|inhalt|handlung|story)\s*:\s*(.*)", zeile)
        if treffer and not inhalt:
            teile = [treffer.group(2)] if treffer.group(2) else []
            for weiter in zeilen[nummer + 1:]:
                if not weiter and teile:
                    break
                if weiter.startswith("#"):
                    break
                if weiter:
                    teile.append(weiter)
            inhalt = " ".join(teile)[:900]
    if gefunden.isupper():
        gefunden = " ".join(w.capitalize() for w in gefunden.split())
    return {"namen": [n for n in (gefunden, original) if n], "jahr": j, "inhalt": inhalt}


def tmdb(key, pfad, **werte):
    kopf = {"Accept": "application/json"}
    if len(key) > 40:
        kopf["Authorization"] = "Bearer " + key
    else:
        werte["api_key"] = key
    werte["language"] = "de-DE"
    adresse = "https://api.themoviedb.org/3/%s?%s" % (pfad, urllib.parse.urlencode(werte))
    with urllib.request.urlopen(urllib.request.Request(adresse, headers=kopf), timeout=15) as antwort:
        return json.loads(antwort.read().decode("utf-8"))


def bild(groesse, pfad):
    return BILDER + groesse + pfad if pfad else ""


def tmdb_suche(key, genres, titel, dauer, echte=None, echtes_jahr=""):
    j = echtes_jahr or jahr(titel)
    minuten = dauer / 60
    gesucht = list(dict.fromkeys(echte or ([voller_name(titel)] + namen(titel))))
    for name in gesucht:
        passend = []
        for film in tmdb(key, "search/movie", query=name).get("results", [])[:10]:
            if schlicht(name) not in (schlicht(film.get("title", "")), schlicht(film.get("original_title", ""))):
                continue
            erschienen = (film.get("release_date") or "")[:4]
            if j and erschienen and abs(int(j) - int(erschienen)) > 1:
                continue
            passend.append((film, erschienen))
        treffer = []
        for nummer, (film, erschienen) in enumerate(passend[:5]):
            details = tmdb(key, "movie/%d" % film["id"])
            film = dict(film, overview=details.get("overview") or film.get("overview") or "")
            laenge = details.get("runtime") or 0
            abstand = abs(laenge - minuten)
            if laenge and abstand <= max(8, laenge * 0.08):
                treffer.append((abstand, nummer, film, erschienen))
        if treffer:
            _, _, film, erschienen = min(treffer, key=lambda t: t[:2])
            return {"name": film.get("title") or name, "jahr": erschienen, "text": film["overview"],
                    "note": round(film.get("vote_average") or 0, 1) if film.get("vote_count", 0) >= 5 else 0,
                    "genres": [genres[g] for g in film.get("genre_ids", []) if g in genres],
                    "poster": bild("w500", film.get("poster_path")),
                    "fanart": bild("w1280", film.get("backdrop_path"))}
    return {"text": ""}


def parallel(funktion, aufgaben, anzahl, abgebrochen, fertig):
    pool = ThreadPoolExecutor(anzahl)
    offen = {pool.submit(funktion, aufgabe): aufgabe for aufgabe in aufgaben}
    nummer = 0
    try:
        while offen and not abgebrochen():
            erledigt, _ = wait(list(offen), timeout=0.5, return_when=FIRST_COMPLETED)
            for zukunft in erledigt:
                aufgabe = offen.pop(zukunft)
                nummer += 1
                fehler = zukunft.exception()
                fertig(nummer, aufgabe, None if fehler else zukunft.result(), fehler)
    finally:
        for zukunft in offen:
            zukunft.cancel()
        pool.shutdown(wait=True)


def kanaele_lesen(urls, melde, abgebrochen):
    roh = speicher.lesen("videos.json", {})
    fehler = []
    stopp = threading.Event()

    def pruefen():
        if abgebrochen():
            stopp.set()
        return stopp.is_set()

    def holen(url):
        return youtube.kanal_videos(url, ROH_MINDESTENS, stopp.is_set)

    def fertig(nummer, url, ergebnis, problem):
        if problem:
            fehler.append(url)
            speicher.protokoll("Kanal %s: %s" % (url, problem))
        else:
            name, videos = ergebnis
            alt = roh.get(url, {}).get("videos", [])
            if len(videos) <= 30 and len(alt) >= 90:
                fehler.append(url)
                speicher.protokoll("Kanal %s: nur %d statt %d Videos, alter Stand bleibt"
                                   % (url, len(videos), len(alt)))
            else:
                roh[url] = {"name": name, "videos": videos}
        melde(int(nummer * 40 / len(urls)), "Kanäle lesen: %d von %d" % (nummer, len(urls)))

    melde(0, "Kanäle lesen ...")
    parallel(holen, urls, 3, pruefen, fertig)
    speicher.schreiben("videos.json", roh)
    return roh, fehler


def bekannt_in(cache, gruppe):
    erstes = None
    for video in gruppe:
        info = cache.get(video["id"])
        if info and info.get("name"):
            return info
        if info is not None and erstes is None:
            erstes = info
    return erstes


def tmdb_ergaenzen(gruppen, key, cache, melde, abgebrochen):
    try:
        genres = {g["id"]: g["name"] for g in tmdb(key, "genre/movie/list")["genres"]}
    except Exception as problem:
        speicher.protokoll("TMDB: %s" % type(problem).__name__)
        return None
    offen = [g[0] for g in gruppen if bekannt_in(cache, g) is None]

    def holen(video):
        return tmdb_suche(key, genres, video["titel"], video["dauer"])

    def fertig(nummer, video, info, problem):
        if not problem:
            cache[video["id"]] = info
        if nummer % 10 == 0 or nummer == len(offen):
            melde(40 + int(nummer * 35 / len(offen)), "Filminfos holen: %d von %d" % (nummer, len(offen)))
        if nummer % 100 == 0:
            speicher.schreiben("tmdb.json", cache)

    if offen:
        parallel(holen, offen, 6, abgebrochen, fertig)
        speicher.schreiben("tmdb.json", cache)
    return genres


def beschreibungen_holen(videos, bekannt, melde, abgebrochen):
    offen = [v["id"] for v in videos if v["id"] not in bekannt]
    leer = 0
    for start in range(0, len(offen), 20):
        if abgebrochen() or leer >= 2:
            break
        paket = offen[start:start + 20]
        gelesen = []

        def fertig(nummer, vid, text, problem):
            if text is not None and not problem:
                bekannt[vid] = aus_beschreibung(text)
                gelesen.append(vid)

        melde(75 + int(start * 15 / len(offen)), "Beschreibungen lesen: %d von %d" % (start, len(offen)))
        parallel(youtube.beschreibung, paket, 4, abgebrochen, fertig)
        speicher.schreiben("beschreibungen.json", bekannt)
        leer = 0 if gelesen else leer + 1


def nochmal_suchen(videos, key, genres, cache, beschreibungen, melde, abgebrochen):
    def holen(video):
        b = beschreibungen[video["id"]]
        return tmdb_suche(key, genres, video["titel"], video["dauer"], b["namen"], b["jahr"])

    def fertig(nummer, video, info, problem):
        if not problem:
            cache[video["id"]] = dict(info, geprueft=1)
        if nummer % 10 == 0 or nummer == len(videos):
            melde(90 + int(nummer * 9 / len(videos)), "Zweite Suche: %d von %d" % (nummer, len(videos)))

    if videos:
        parallel(holen, videos, 6, abgebrochen, fertig)
        speicher.schreiben("tmdb.json", cache)


def filme_bauen(gruppen, cache, beschreibungen):
    filme = []
    for gruppe in gruppen:
        v = gruppe[0]
        info = bekannt_in(cache, gruppe) or {}
        b = beschreibungen.get(v["id"], {})
        echt = (b.get("namen") or [""])[0]
        titel = " | ".join(x["titel"] for x in gruppe).lower()
        aus_titel = sorted({wert for wort, wert in GENRES_IM_TITEL.items() if wort in titel})
        filme.append({"name": info.get("name") or echt or voller_name(v["titel"]),
                      "jahr": info.get("jahr") or b.get("jahr") or jahr(v["titel"]),
                      "note": info.get("note") or 0,
                      "genres": info.get("genres") or aus_titel,
                      "text": info.get("text") or b.get("inhalt") or "",
                      "poster": info.get("poster") or "",
                      "fanart": info.get("fanart") or "",
                      "quellen": gruppe})
    einmalig, bekannt = [], {}
    for film in filme:
        merkmal = (schlicht(film["name"]), film["jahr"])
        erster = bekannt.get(merkmal)
        if film["note"] and erster and abs(erster["quellen"][0]["dauer"] - film["quellen"][0]["dauer"]) <= 600:
            erster["quellen"] = erster["quellen"] + film["quellen"]
            continue
        bekannt[merkmal] = film
        einmalig.append(film)
    einmalig.sort(key=lambda f: unicodedata.normalize("NFKD", f["name"].lower()))
    return einmalig


def bauen(alle, aktive, key, mindestens, mit_beschreibung, melde, abgebrochen):
    roh, fehler = kanaele_lesen(aktive, melde, abgebrochen) if aktive else (speicher.lesen("videos.json", {}), [])
    videos = []
    for url in alle:
        eintrag = roh.get(url)
        if eintrag:
            videos += [dict(v, k=url, kanal=eintrag["name"]) for v in eintrag["videos"]
                       if v["dauer"] >= mindestens]
    if not videos:
        return [], fehler, True
    melde(40, "Doppelte zusammenfassen ...")
    gruppen = buendeln(videos)
    cache = speicher.lesen("tmdb.json", {})
    beschreibungen = speicher.lesen("beschreibungen.json", {})
    genres = None
    tmdb_ok = True
    if key and not abgebrochen():
        genres = tmdb_ergaenzen(gruppen, key, cache, melde, abgebrochen)
        tmdb_ok = genres is not None
    if mit_beschreibung:
        ohne = [g[0] for g in gruppen if not (bekannt_in(cache, g) or {}).get("name")]
        beschreibungen_holen(ohne, beschreibungen, melde, abgebrochen)
        if genres is not None and not abgebrochen():
            neu = [v for v in ohne if beschreibungen.get(v["id"], {}).get("namen")
                   and not cache.get(v["id"], {}).get("geprueft")]
            nochmal_suchen(neu, key, genres, cache, beschreibungen, melde, abgebrochen)
    melde(99, "Liste speichern ...")
    return filme_bauen(gruppen, cache, beschreibungen), fehler, tmdb_ok

BERICHT = {}


def ytdlp_holen():
    try:
        import yt_dlp
        return
    except ImportError:
        pass
    ziel = tempfile.mkdtemp()
    try:
        subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--break-system-packages",
                        "--target", ziel, "yt-dlp"], check=True, timeout=600)
        sys.path.insert(0, ziel)
    except (OSError, subprocess.SubprocessError) as problem:
        print("Hinweis: yt-dlp nicht installiert: %s" % problem)


def mit_ytdlp(url, mindestens):
    import yt_dlp
    optionen = {"quiet": True, "no_warnings": True, "extract_flat": True,
                "extractor_args": {"youtube": {"lang": ["de"]}}}
    with yt_dlp.YoutubeDL(optionen) as ydl:
        info = ydl.extract_info(url + "/videos", download=False)
    eintraege = list(info.get("entries") or [])
    if not eintraege:
        raise RuntimeError("Keine Videos gelesen")
    videos = []
    for e in eintraege:
        dauer = int(e.get("duration") or 0)
        gesperrt = e.get("availability") in ("subscriber_only", "premium_only", "needs_auth")
        if e.get("id") and dauer >= mindestens and not gesperrt:
            videos.append({"id": e["id"], "titel": e.get("title") or e["id"], "dauer": dauer})
    return info.get("channel") or info.get("title") or url, videos


def beide_leser(url, mindestens, abgebrochen=lambda: False):
    namen, videos, teile = [], {}, []
    for art, leser in (("yt-dlp", lambda: mit_ytdlp(url, mindestens)),
                       ("eigener Leser", lambda: kanal_videos(url, mindestens, abgebrochen))):
        try:
            name, gefunden = leser()
        except Exception as problem:
            teile.append("%s: Fehler %s" % (art, " ".join(str(problem).split())[:200]))
            continue
        namen.append(name)
        teile.append("%s: %d" % (art, len(gefunden)))
        for video in gefunden:
            videos.setdefault(video["id"], video)
    BERICHT[url] = "%s | zusammen: %d | %s" % (namen[0] if namen else url, len(videos), " | ".join(teile))
    print(BERICHT[url])
    if not namen:
        raise RuntimeError(" | ".join(teile))
    return namen[0], list(videos.values())


youtube = types.SimpleNamespace(kanal_videos=beide_leser, beschreibung=beschreibung)


def alte_anzahl():
    try:
        with open(os.path.join(speicher.ordner, "liste.json.gz"), "rb") as datei:
            return len(json.loads(gzip.decompress(datei.read()))["filme"])
    except (OSError, ValueError, KeyError):
        return 0


def kanal_liste():
    kanaele = list(START_KANAELE)
    if os.path.exists("kanaele.txt"):
        with open("kanaele.txt", encoding="utf-8-sig") as datei:
            for zeile in datei:
                url = normiere(zeile)
                if url:
                    kanaele.append(url)
                elif zeile.strip() and not zeile.startswith("#"):
                    print("Hinweis: keine Kanal-Adresse: " + zeile.strip())
    return list(dict.fromkeys(kanaele))


def main():
    speicher.ordner = sys.argv[1] if len(sys.argv) > 1 else "daten"
    os.makedirs(speicher.ordner, exist_ok=True)
    key = os.environ.get("TMDB_KEY", "").strip()
    if not key:
        sys.exit("FEHLER: Das Secret TMDB_KEY fehlt (Settings, Secrets and variables, Actions)")
    ytdlp_holen()
    kanaele = kanal_liste()
    filme, fehler, tmdb_ok = bauen(kanaele, kanaele, key, MINDESTENS, True,
                                   lambda prozent, text: print("%3d %%  %s" % (prozent, text)),
                                   lambda: False)
    if not filme or len(fehler) == len(kanaele):
        sys.exit("FEHLER: YouTube hat nichts geliefert, die alte Liste bleibt")
    if not tmdb_ok:
        sys.exit("FEHLER: TMDB nicht erreichbar oder Schluessel falsch, die alte Liste bleibt")
    vorher = alte_anzahl()
    if len(filme) * 10 < vorher * 7:
        sys.exit("FEHLER: nur %d statt %d Filme, die alte Liste bleibt" % (len(filme), vorher))
    with open(os.path.join(speicher.ordner, "bericht.txt"), "w", encoding="utf-8") as datei:
        datei.write("Filme: %d\n" % len(filme))
        datei.write("".join("%s\n%s\n" % (url, BERICHT.get(url, "nicht gelesen")) for url in kanaele))
    roh = speicher.lesen("videos.json", {})
    namen = {url: roh[url]["name"] if url in roh else url.rsplit("/", 1)[-1] for url in kanaele}
    inhalt = json.dumps({"stand": time.time(), "kanaele": namen, "filme": filme}, ensure_ascii=False)
    with open(os.path.join(speicher.ordner, "liste.json.gz"), "wb") as datei:
        datei.write(gzip.compress(inhalt.encode("utf-8")))
    print("Fertig: %d Filme, %d Kanaele nicht erreichbar" % (len(filme), len(fehler)))


if __name__ == "__main__":
    main()
