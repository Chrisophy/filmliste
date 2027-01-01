# -*- coding: utf-8 -*-
# zusatzmetall | IT('s) Possible
# 2027.01.01

import gzip
import json
import os
import re
import sys
import threading
import time
import types
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

LAND = "DE"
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


class ApiFehler(Exception):
    def __init__(self, code, grund, text):
        super().__init__("%s %s: %s" % (code, grund, text))
        self.code, self.grund = code, grund


BERICHT, BESCHREIBUNGEN = {}, {}


def api(pfad, **werte):
    adresse = "https://www.googleapis.com/youtube/v3/%s?%s" % (pfad, urllib.parse.urlencode(werte))
    for versuch in range(4):
        bitte = urllib.request.Request(adresse, headers={"X-Goog-Api-Key": os.environ["YOUTUBE_KEY"].strip()})
        try:
            with urllib.request.urlopen(bitte, timeout=30) as antwort:
                return json.loads(antwort.read().decode("utf-8"))
        except urllib.error.HTTPError as problem:
            if problem.code >= 500 and versuch < 3:
                time.sleep(2 + versuch * 3)
                continue
            try:
                fehler = json.loads(problem.read().decode("utf-8"))["error"]
                grund = (fehler.get("errors") or [{}])[0].get("reason", "")
                text = re.sub(r"<[^>]+>", "", fehler.get("message", ""))[:200]
            except (ValueError, KeyError, TypeError, AttributeError):
                grund, text = "", ""
            raise ApiFehler(problem.code, grund, text) from None
        except OSError:
            if versuch == 3:
                raise
            time.sleep(2 + versuch * 3)


def dauer_lesen(text):
    treffer = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", text or "")
    if not treffer:
        return 0
    tage, stunden, minuten, sekunden = (int(wert or 0) for wert in treffer.groups())
    return tage * 86400 + stunden * 3600 + minuten * 60 + sekunden


def hier_erlaubt(einzelheiten):
    sperre = einzelheiten.get("regionRestriction") or {}
    if "allowed" in sperre:
        return LAND in sperre["allowed"]
    return LAND not in sperre.get("blocked", [])


def kanal_finden(url):
    ende = url.rstrip("/").rsplit("/", 1)[-1]
    if "/channel/" in url:
        suche = {"id": ende}
    elif "/user/" in url:
        suche = {"forUsername": urllib.parse.unquote(ende)}
    else:
        suche = {"forHandle": "@" + urllib.parse.unquote(ende).lstrip("@")}
    funde = api("channels", part="snippet,contentDetails", **suche).get("items") or []
    if not funde:
        raise RuntimeError("Kanal nicht gefunden")
    return funde[0]


def playlist(nummer):
    ids, seite = [], ""
    while True:
        werte = {"part": "contentDetails", "playlistId": nummer, "maxResults": 50}
        if seite:
            werte["pageToken"] = seite
        daten = api("playlistItems", **werte)
        ids += [e["contentDetails"]["videoId"] for e in daten.get("items", [])]
        seite = daten.get("nextPageToken")
        if not seite:
            return list(dict.fromkeys(ids))


def nur_mitglieder(nummer):
    try:
        return set(playlist("UUMO" + nummer[2:]))
    except ApiFehler as problem:
        if problem.code == 404:
            return set()
        raise


def kanal_videos(url, mindestens, abgebrochen=lambda: False):
    kanal = kanal_finden(url)
    name = kanal["snippet"]["title"]
    alle = playlist(kanal["contentDetails"]["relatedPlaylists"]["uploads"])
    gesperrt = nur_mitglieder(kanal["id"])
    ids = [vid for vid in alle if vid not in gesperrt]
    videos, lang, fremd = [], 0, 0
    for start in range(0, len(ids), 50):
        daten = api("videos", part="snippet,contentDetails", id=",".join(ids[start:start + 50]),
                    hl="de", maxResults=50)
        for eintrag in daten.get("items", []):
            dauer = dauer_lesen(eintrag["contentDetails"].get("duration"))
            if dauer < mindestens:
                continue
            lang += dauer >= MINDESTENS
            if not hier_erlaubt(eintrag["contentDetails"]):
                fremd += dauer >= MINDESTENS
                continue
            info = eintrag["snippet"]
            deutsch = info.get("localized") or {}
            titel = deutsch.get("title") or info.get("title") or eintrag["id"]
            BESCHREIBUNGEN[eintrag["id"]] = deutsch.get("description") or info.get("description") or ""
            videos.append({"id": eintrag["id"], "titel": titel, "dauer": dauer})
    BERICHT[url] = "%s: %d Videos im Kanal, %d davon Filme (ab %d Minuten)" % (
        name, len(alle), lang - fremd, MINDESTENS // 60)
    if fremd:
        BERICHT[url] += ", %d in Deutschland gesperrt" % fremd
    if gesperrt:
        BERICHT[url] += ", %d nur für Mitglieder" % len(gesperrt)
    print(BERICHT[url])
    return name, videos


youtube = types.SimpleNamespace(kanal_videos=kanal_videos, beschreibung=BESCHREIBUNGEN.get)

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


def melden(zeilen):
    ziel = os.environ.get("GITHUB_STEP_SUMMARY")
    if ziel:
        with open(ziel, "a", encoding="utf-8") as datei:
            datei.write("\n\n".join(zeilen) + "\n")


def ende(text):
    melden(["## Hat nicht geklappt", text])
    sys.exit("FEHLER: " + text)


def alte_anzahl():
    try:
        with open(os.path.join(speicher.ordner, "liste.json.gz"), "rb") as datei:
            return len(json.loads(gzip.decompress(datei.read()))["filme"])
    except (OSError, ValueError, KeyError, EOFError):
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


def schluessel_pruefen():
    for name in ("YOUTUBE_KEY", "TMDB_KEY"):
        if not os.environ.get(name, "").strip():
            ende("Das Secret %s fehlt. Anlegen unter Settings, Secrets and variables, Actions." % name)
    try:
        api("channels", part="id", id="UCGkHFrwE8KEuOHPVsIOskAg")
    except ApiFehler as problem:
        if problem.grund in ("quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded"):
            ende("Das kostenlose Tageskontingent von YouTube ist aufgebraucht. Morgen läuft es wieder.")
        if problem.grund == "accessNotConfigured":
            ende("Die YouTube Data API v3 ist im Google-Projekt noch nicht eingeschaltet (Anleitung Schritt 1). "
                 "Nach dem Einschalten ein paar Minuten warten.")
        ende("YouTube nimmt den Schlüssel im Secret YOUTUBE_KEY nicht an (%s)." % problem)
    except OSError as problem:
        ende("YouTube ist gerade nicht erreichbar (%s), die alte Liste bleibt." % problem)


def main():
    speicher.ordner = sys.argv[1] if len(sys.argv) > 1 else "daten"
    os.makedirs(speicher.ordner, exist_ok=True)
    schluessel_pruefen()
    kanaele = kanal_liste()
    filme, fehler, tmdb_ok = bauen(kanaele, kanaele, os.environ["TMDB_KEY"].strip(), MINDESTENS, True,
                                   lambda prozent, text: print("%3d %%  %s" % (prozent, text)),
                                   lambda: False)
    if not filme or len(fehler) == len(kanaele):
        ende("YouTube hat nichts geliefert, die alte Liste bleibt.")
    if not tmdb_ok:
        ende("TMDB ist nicht erreichbar oder das Secret TMDB_KEY ist falsch, die alte Liste bleibt.")
    vorher = alte_anzahl()
    if len(filme) * 10 < vorher * 7:
        ende("Nur %d statt %d Filme gefunden, die alte Liste bleibt." % (len(filme), vorher))
    zeilen = [BERICHT.get(url, "%s: konnte nicht gelesen werden" % url) for url in kanaele]
    with open(os.path.join(speicher.ordner, "bericht.txt"), "w", encoding="utf-8") as datei:
        datei.write("Filme: %d\n%s\n" % (len(filme), "\n".join(zeilen)))
    roh = speicher.lesen("videos.json", {})
    namen = {url: roh[url]["name"] if url in roh else url.rsplit("/", 1)[-1] for url in kanaele}
    inhalt = json.dumps({"stand": time.time(), "kanaele": namen, "filme": filme}, ensure_ascii=False)
    with open(os.path.join(speicher.ordner, "liste.json.gz"), "wb") as datei:
        datei.write(gzip.compress(inhalt.encode("utf-8")))
    melden(["## Fertig: %d Filme" % len(filme)] + zeilen)
    print("Fertig: %d Filme, %d Kanäle nicht erreichbar" % (len(filme), len(fehler)))


if __name__ == "__main__":
    main()
