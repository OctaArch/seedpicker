#!/usr/bin/env python3
"""SeedPicker: grab the release whose size sits at the average of the most-seeded ones.

Seerr sends a webhook when a request is approved. SeedPicker finds the item in
Radarr/Sonarr, runs an interactive search, drops releases the *arr rejects,
merges duplicates of the same torrent, takes the TOP_N most-seeded, averages
their sizes (mean or median) and grabs the release closest to that average.
Ties go to more seeders. A pick with few seeders gives way to the closest-sized
well-seeded one that is at least as sharp. If another release in that list has a higher resolution,
more seeders and a smaller size, the average pick loses to it. Skipped: releases labelled only in a language that is
neither the title's original one nor one you welcome (SPOKEN), and releases of
another show that an indexer filed under the same ID.

Every TICK_MINUTES it also, on its own:
  - deletes and blocks downloads stalled for STUCK_HOURS and grabs the most-seeded other one, if there is one
  - searches monitored titles that are missing in Radarr/Sonarr
  - only if you switch it on: every UPGRADE_HOURS, checks one movie or season below 720p or with the wrong audio

With SHARE_DAYS set, qBittorrent stops a finished download after that many days of sharing. Radarr and Sonarr
then delete it, only when they have imported it ("Remove Completed" in their download client), so the library keeps its copy.

It also serves a page (page.html) that shows the downloads and changes the settings, to whoever knows its password.

Stdlib only. Config via environment variables; what is changed on the page is kept in settings.json, or connections.json
for the addresses and API keys, and wins.
"""
import base64
import hashlib
import hmac
import http.client
import ipaddress
import itertools
import json
import logging
import os
import queue
import random
import re
import secrets
import signal
import statistics
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def env(name, default):  # an app form that is left empty sends "", not nothing
    return type(default)(os.environ.get(name) or default)


def with_http(text):  # "radarr:7878" is how people write it
    text = text.strip()
    return (text if "://" in text or not text else "http://" + text).rstrip("/")


NAMES = {"radarr": "Radarr", "sonarr": "Sonarr", "qbit": "qBittorrent", "seerr": "Seerr"}
links = {a: {"url": with_http(os.environ.get(a.upper() + "_URL", "")), "key": "".join(os.environ.get(a.upper() + "_KEY", "").split())} for a in NAMES}  # a line break in a key would show it in an error
TOKEN = os.environ.get("PICKER_TOKEN", "")
TOP_N = env("TOP_N", 10)
AVG_MODE = env("AVG_MODE", "median")  # mean | median
MIN_SEEDERS = env("MIN_SEEDERS", 1)
DRY_RUN = os.environ.get("DRY_RUN", "0") == "1"
SWEEP_HOURS = env("SWEEP_HOURS", 6.0)
TICK_MINUTES = env("TICK_MINUTES", 10.0) or 10.0  # 0 would mean rounds without a pause
ITEMS_PER_TICK = env("ITEMS_PER_TICK", 2)  # keeps a big backlog from hammering the indexers
STUCK_HOURS = env("STUCK_HOURS", 1.0)
UPGRADE_HOURS = env("UPGRADE_HOURS", 0.0)  # 0 = no upgrades
SHARE_DAYS = env("SHARE_DAYS", 0.0)  # 0 = finished downloads are never deleted
POOR_BELOW = env("POOR_BELOW", 720)  # the rule itself may pick 720p, so do not redo those
RECHECK_DAYS = env("RECHECK_DAYS", 30.0)
MIN_FREE_GB = env("MIN_FREE_GB", 300.0)
ADD_DELAY = env("ADD_DELAY", 45)
DATA = env("DATA_DIR", "/data")
PORT = env("PORT", 8080)
PAGE_HOST = urllib.parse.urlsplit(with_http(os.environ.get("PAGE_HOST", ""))).hostname or ""  # only when the page has a name of its own, like seedpicker.example.com
WAIT_FOR = os.environ.get("WAIT_FOR", "")  # a search site, as Radarr and Sonarr name it: background searches wait while its hourly limit is reached
PAUSED = False

STATE_FILE = os.path.join(DATA, "state.json")
HISTORY_FILE = os.path.join(DATA, "history.json")
EVENTS_FILE = os.path.join(DATA, "events.json")
SETTINGS_FILE = os.path.join(DATA, "settings.json")
LINKS_FILE = os.path.join(DATA, "connections.json")
LOGIN_FILE = os.path.join(DATA, "login.json")
BEFORE_FILE = os.path.join(DATA, "arr-settings-before.json")  # what Radarr, Sonarr and qBittorrent had before SeedPicker changed it
HERE = os.path.dirname(os.path.abspath(__file__))
GB = 1e9
WELL_SEEDED = 10  # from here on nearly every download finishes, and fast
EPISODE_SEARCHES = 3  # per season and round, on top of the season search: many sites only allow so many calls an hour
LANGS = {  # as Radarr and Sonarr name them, with the audio tags files carry
    "Arabic": {"ara"}, "Chinese": {"chi", "zho"}, "Czech": {"cze", "ces"}, "Danish": {"dan"}, "Dutch": {"dut", "nld"},
    "English": {"eng"}, "Finnish": {"fin"}, "French": {"fre", "fra"}, "German": {"ger", "deu"}, "Greek": {"gre", "ell"},
    "Hebrew": {"heb"}, "Hindi": {"hin"}, "Hungarian": {"hun"}, "Italian": {"ita"}, "Japanese": {"jpn"}, "Korean": {"kor"},
    "Norwegian": {"nor", "nob"}, "Polish": {"pol"}, "Portuguese": {"por"}, "Romanian": {"rum", "ron"}, "Russian": {"rus"},
    "Spanish": {"spa"}, "Swedish": {"swe"}, "Turkish": {"tur"}, "Ukrainian": {"ukr"}}
SPOKEN = {n: LANGS[n] for n in ("English",)}  # always welcome
SETTINGS = {  # what the page may change, and to what
    "PAUSED": (False, True), "AVG_MODE": ("median", "seeders"), "TOP_N": (5, 10, 15, 20, 30),
    "STUCK_HOURS": (0.5, 1, 2, 3, 6, 12, 24), "SWEEP_HOURS": (3, 6, 12, 24), "UPGRADE_HOURS": (0, 6),
    "SHARE_DAYS": (0, 3, 7, 14, 30),  # not below 3: private sites often want 48 hours
    "POOR_BELOW": (480, 720, 1080), "MIN_FREE_GB": (50, 100, 200, 300, 500, 1000)}

log = logging.getLogger("seedpicker")
jobs: "queue.PriorityQueue[tuple]" = queue.PriorityQueue()
seq = itertools.count()
HAND, REQUEST, TICK, REPLACE, BACKGROUND = -1, 0, 1, 2, 3  # a click or a Seerr request never waits behind a sweep
recent: list = []  # last decisions, kept in HISTORY_FILE


# ---------------------------------------------------------------- helpers
class Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None  # an API key is only for the address it was given for


urllib.request.install_opener(urllib.request.build_opener(Stay, urllib.request.ProxyHandler({})))  # nor for a proxy that Docker is set up with


def connected():
    return [app for app in ("radarr", "sonarr") if links[app]["url"]]


class Odd(OSError):
    """An answer, but not a usable one: a login page, or one that was cut off."""


def raw(app, method, path, params=None, body=None, timeout=60, link=None):
    most = (1 << 20) if link else None  # an address that is only tried may answer without end. A connected app may send a list as long as the library
    link = link or links[app]
    if not link["url"]:
        raise OSError("%s is not connected" % NAMES[app])
    url = link["url"] + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    qbit = app == "qbit"
    data = (urllib.parse.urlencode(body) if qbit else json.dumps(body)).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if link["key"]:
        req.add_header(*(("Authorization", "Bearer " + link["key"]) if qbit else ("X-Api-Key", link["key"])))
    if data is not None and not qbit:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read(most)
    except (http.client.HTTPException, ConnectionError) as exc:
        raise Odd("%s stopped halfway: %r" % (NAMES[app], exc))


def api(app, method, path, params=None, body=None, timeout=60, link=None, only=None):
    """only: the fields to keep, for a list as long as the library."""
    text = raw(app, method, path, params, body, timeout, link)
    try:
        return json.loads(text, object_hook=only and (lambda d: {k: d[k] for k in only if k in d})) if text else None
    except ValueError:
        raise Odd("%s sent something else than data" % NAMES[app])


def every(app, path, params, timeout=60):
    """All of a long list, a page at a time."""
    for n in itertools.count(1):
        records = api(app, "GET", path, {**params, "page": n, "pageSize": 1000}, timeout=timeout)["records"]
        yield from records
        if len(records) < 1000:
            return


def ask(app, down, what, *args, **kw):
    """The rows of what(app, ...). An app that fails counts as away for the rest of the round: one must not stop the other."""
    if app in connected() and app not in down:
        try:
            yield from what(app, *args, **kw)
        except OSError as exc:
            log.warning("%s does not answer: %s", NAMES[app], exc)
            down.append(app)


def put(prio, kind, ident=None, seasons=None, not_before=0):
    if any((j[0], *j[2:5]) == (prio, kind, ident, seasons) for j in list(jobs.queue)):
        return  # an impatient second click
    jobs.put((prio, next(seq), kind, ident, seasons, not_before))


def load(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):  # not every OSError: a file it may not read must not be replaced by an empty one
        return default


def save(path, value):
    tmp = path + ".tmp"
    with open(tmp, "w", opener=lambda p, flags: os.open(p, flags, 0o600)) as f:  # connections.json holds keys
        f.write(json.dumps(value))  # not json.dump or indent: those take the slow path, 8 times the CPU
        f.flush()
        os.fsync(f.fileno())  # else a power cut can leave an empty file on some disks
    os.replace(tmp, path)


def try_save(path, value):
    """For what is only nice to have: a full disk must not stop a grab halfway, or hide the page."""
    try:
        save(path, value)
    except OSError as exc:
        log.warning("%s not saved: %s", path, exc)


keeping = threading.Lock()


def keep(path, new):
    """Add to a file. One at a time: two quick clicks must not undo each other."""
    with keeping:
        save(path, {**load(path, {}), **new})


def load_state():
    st = load(STATE_FILE, {})
    # searched: missing items, downloads: progress marks, checked: upgrade checks
    return {k: st.get(k, {}) for k in ("searched", "downloads", "checked")}


def save_state(st):
    save(STATE_FILE, st)


def searched(key, title, more=1):
    """-1 takes a try back when the sites sent nothing at all: maybe the internet is down, so the wait must not get longer."""
    st = load_state()
    old = st["searched"].get(key, {})
    st["searched"][key] = {**old, "title": title, "last": time.time(), "n": max(1, old.get("n", 0) + more)}
    save_state(st)


def remember(entry):
    entry["at"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
    same = lambda e: {k: v for k, v in e.items() if k != "at"} == {k: v for k, v in entry.items() if k != "at"}
    if recent and same(recent[-1]):  # "hourly limit reached" every round is one line
        recent.pop()
    recent.append(entry)
    del recent[:-1000]
    log.info(json.dumps(entry))
    try_save(HISTORY_FILE, recent)


def fmt(r):
    return {
        "title": r.get("title"),
        "gb": round(r.get("size", 0) / GB, 2),
        "seeders": r.get("seeders"),
        "quality": ((r.get("quality") or {}).get("quality") or {}).get("name"),
        "indexer": r.get("indexer"),
    }


# ---------------------------------------------------------------- the rule
def original_language(item):
    return (item.get("originalLanguage") or {}).get("name")


def language_ok(r, original):
    names = {x.get("name") for x in r.get("languages") or []} - {"Unknown", "Original"}
    return not names or bool(names & {*SPOKEN, original})


def clean(title):
    title = title[:300]  # shortcut: longer names count by their first 300 characters, raise it if a real one is ever longer. Strangers write them, and the year check takes the square of the length
    t = unicodedata.normalize("NFKD", title.lower().replace("&", " and ")).encode("ascii", "ignore").decode()
    t = re.sub(r"\W*\b(19|20)\d\d\W*$", "", t) or t  # "The Agency (2024)" = "The Agency"
    t = re.sub(r"\b(\w)[.* ]+(?=\w\b)", r"\1", t)  # "S.W.A.T." = "SWAT", before its "a" is dropped
    return re.sub(r"\b(a|an|and|of|or|the)\b|\W|_", "", t) or title  # nothing left of a Cyrillic or Japanese one


def same_show(r, item):
    """Sonarr accepts a match by ID alone, then refuses to import it."""
    if not item or not r.get("seriesTitle"):
        return True
    names = [item.get("title") or ""] + [x.get("title") or "" for x in item.get("alternateTitles") or []]
    return clean(r["seriesTitle"]) in {clean(n) for n in names}


def refused(r, fine):
    """fine: words in a rejection that does not count, like "Existing file" for an upgrade: better() decides that one."""
    why = r.get("rejections") or []
    return bool(r.get("rejected")) and not (fine and why and all(fine in x for x in why))


def beats(a, b):
    """Better on all three. Resolution only: a tiny "Bluray" encode is not better than a good WEB-DL."""
    return resolution(a) > resolution(b) and a["seeders"] > b["seeders"] and a["size"] < b["size"]


def choose(releases, mode=None, item=None, fine=""):
    """Return (pick, details). Pick is None when nothing usable."""
    mode = mode or AVG_MODE
    usable = {}
    for r in releases or []:
        if refused(r, fine) or r.get("protocol") != "torrent":
            continue
        if not language_ok(r, original_language(item or {})) or not same_show(r, item):
            continue
        if (r.get("seeders") or 0) < MIN_SEEDERS or not r.get("size"):
            continue
        # same torrent listed by several indexers: keep the best-seeded copy
        k = (r.get("infoHash") or "").lower() or "%s|%s" % (r.get("title"), r.get("size"))
        if k not in usable or r["seeders"] > usable[k]["seeders"]:
            usable[k] = r
    if not usable:
        return None, {"usable": 0, "total": len(releases or [])}
    top = sorted(usable.values(), key=lambda r: (-r["seeders"], r["size"]))[:TOP_N]
    sizes = [r["size"] for r in top]
    target = statistics.median(sizes) if mode == "median" else statistics.mean(sizes)
    near = lambda r: (abs(r["size"] - target), -r["seeders"])
    first = pick = min(top, key=near)
    if mode == "seeders":  # after a stall: whatever is most likely to finish
        first = pick = top[0]
    elif pick["seeders"] < WELL_SEEDED:
        pick = min((r for r in top if r["seeders"] >= WELL_SEEDED and resolution(r) >= resolution(pick)), key=near, default=pick)
    # top is sorted by seeders, so the first one that beats the pick is not beaten itself
    pick = next((r for r in top if beats(r, pick)), pick)
    return pick, {
        "mode": mode,
        "target_gb": round(target / GB, 2),
        "top": [[r["seeders"], round(r["size"] / GB, 2)] for r in top],
        "usable": len(usable),
        "total": len(releases),
        **({"instead_of": fmt(first)} if pick is not first else {}),
    }


def search(app, **params):
    """One indexer timeout must not cost what was already found."""
    try:
        return api(app, "GET", "/api/v3/release", params, timeout=240) or []
    except OSError as exc:
        log.warning("search %s %s failed: %s", app, params, exc)
        return []


def take(app, entry, releases, mode, item, fine=""):
    """Grab the pick, or the next best when its indexer cannot deliver it. Returns what was grabbed, or None."""
    for _ in range(3):
        pick, info = choose(releases, mode, item, fine)
        if not pick:
            return None
        failed = None
        try:
            if not DRY_RUN:
                api(app, "POST", "/api/v3/release", body={"guid": pick["guid"], "indexerId": pick["indexerId"]}, timeout=240)
        except OSError as exc:
            failed = "grab failed: %s" % exc
        remember({"app": app, **entry, "result": failed or ("dry-run" if DRY_RUN else "grabbed"), "pick": fmt(pick), **info})
        if not failed:
            return pick
        releases = [r for r in releases if r is not pick]


# ---------------------------------------------------------------- movies
def do_movie(movie_id, reason, mode=None):
    key = "radarr:%s" % movie_id
    m = api("radarr", "GET", "/api/v3/movie/%s" % movie_id)
    title = "%s (%s)" % (m.get("title"), m.get("year"))
    if m.get("hasFile"):
        return remember({"app": "radarr", "item": title, "result": "has file", "reason": reason})
    if reason == "seerr request" and not m.get("isAvailable", True):  # what is shared before that is nearly always fake
        return remember({"app": "radarr", "item": title, "result": "not out yet, will be searched when it is", "reason": reason})
    # without an id it only waits in a delay profile, and with their own searching off nobody else would ever pick it
    if any(q.get("downloadId") for q in api("radarr", "GET", "/api/v3/queue/details", {"movieId": movie_id}) or []):
        return remember({"app": "radarr", "item": title, "result": "already downloading", "reason": reason})
    searched(key, title)
    releases = search("radarr", movieId=movie_id)
    if not releases:
        searched(key, title, -1)
    if not take("radarr", {"item": title, "reason": reason}, releases, mode, m):
        remember({"app": "radarr", "item": title, "result": "no usable release, will retry", "reason": reason, "total": len(releases)})


# ---------------------------------------------------------------- series
lost: set = set()  # episodes whose download was deleted here: those get another copy even when Sonarr itself would not look for one


def for_episode(releases, e):
    return [r for r in releases if not r.get("fullSeason") and e["episodeNumber"] in (r.get("mappedEpisodeNumbers") or [])]


def do_series(series_id, reason, seasons=None, mode=None):
    s = api("sonarr", "GET", "/api/v3/series/%s" % series_id)
    title = s.get("title")
    eps = api("sonarr", "GET", "/api/v3/episode", {"seriesId": series_id})
    queued = {q.get("episodeId") for q in api("sonarr", "GET", "/api/v3/queue/details", {"seriesId": series_id}) or [] if q.get("downloadId")}
    again = lost & {e["id"] for e in eps if not seasons or e["seasonNumber"] in seasons}
    lost.difference_update(again)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    missing, have = {}, {}
    for e in eps:
        if e.get("hasFile") or e["id"] in queued:
            have[e["seasonNumber"]] = have.get(e["seasonNumber"], 0) + 1
        if e.get("hasFile") or e["id"] in queued or (seasons and e["seasonNumber"] not in seasons):
            continue
        if e["id"] in again or (e.get("monitored") and e.get("airDateUtc") and e["airDateUtc"] <= now):
            missing.setdefault(e["seasonNumber"], []).append(e)
    if not missing:
        return remember({"app": "sonarr", "item": title, "result": "nothing missing", "reason": reason})
    for season in sorted(missing):
        label, eps = "%s S%02d" % (title, season), missing[season]
        searched("sonarr:%s:%s" % (series_id, season), label)
        # one season search also lists most single episodes
        releases = search("sonarr", seriesId=series_id, seasonNumber=season) if len(eps) > 1 else []
        found = {e["id"]: for_episode(releases, e) for e in eps}
        seeds = {i: (choose(rs, mode, s)[0] or {"seeders": 0})["seeders"] for i, rs in found.items()}
        if len(eps) > have.get(season, 0):  # a pack for one missing episode would re-download the rest
            packs = [r for r in releases if r.get("fullSeason")]
            pack = choose(packs, mode, s)[0]
            # a weak pack only when the episodes on their own are not all well seeded
            if pack and (pack["seeders"] >= WELL_SEEDED or min(seeds.values()) < WELL_SEEDED):
                if take("sonarr", {"item": label + " pack", "reason": reason}, packs, mode, s):
                    continue
        left = [e for e in eps if not seeds[e["id"]]]
        # somebody waits for a request, but a long show must not use up a site's hour either
        limit = max(EPISODE_SEARCHES, 30 // len(missing)) if reason in ("seerr request", "you asked") else EPISODE_SEARCHES
        for e in random.sample(left, min(len(left), limit)):
            found[e["id"]] = [r for r in search("sonarr", episodeId=e["id"]) if not r.get("fullSeason")]
            time.sleep(3)
        if not any([releases, *found.values()]):
            searched("sonarr:%s:%s" % (series_id, season), label, -1)
        grabbed, none = set(), 0
        for e in eps:
            if grabbed & {r["guid"] for r in found[e["id"]]}:  # came along in a double episode
                continue
            pick = take("sonarr", {"item": "%sE%02d" % (label, e["episodeNumber"]), "reason": reason}, found[e["id"]], mode, s)
            if pick:
                grabbed.add(pick["guid"])
            else:
                none += 1
        if none:
            remember({"app": "sonarr", "item": label, "result": "%d of %d episodes not found, will retry" % (none, len(eps)), "reason": reason})


# ---------------------------------------------------------------- stuck downloads
def fetch_queue(app):
    """{(app, downloadId): [records]}; a season pack has one record per episode."""
    out = {}
    for q in every(app, "/api/v3/queue", {"includeEpisode": "true"}, 20):
        if q.get("downloadId"):
            out.setdefault((app, q["downloadId"]), []).append(q)
    return out


def queues():
    """Everything that is downloading, and the apps that do not answer."""
    downloads, down = {}, []
    for app in connected():
        downloads.update(ask(app, down, lambda a: fetch_queue(a).items()))
    return downloads, down


def client(busy=True):
    """How fast qBittorrent is, and what failed in it. None when it or its VPN is down: then everything stalls and no release is to blame.
    busy: it has something to download. Without that, no connections means nothing."""
    get = lambda path, params=None: json.loads(raw("qbit", "GET", path, params, timeout=15))
    try:
        t = get("/api/v2/transfer/info")
        speed = t.get("dl_info_speed", 0)
        # a dead VPN shows as 0 DHT nodes long before the status changes. With DHT switched off (private sites), any peer will do
        # shortcut: with DHT off and nothing but dead torrents there is no peer either, so those are left alone
        if busy and not speed and (t.get("connection_status") == "disconnected"
                          or not t.get("dht_nodes") and not get("/api/v2/sync/maindata")["server_state"]["total_peer_connections"]):
            return None
        return {"speed": speed, "limit": t.get("dl_rate_limit"), "failed": {x["hash"].upper() for x in get("/api/v2/torrents/info", {"filter": "errored"})}}
    except (OSError, *ODD) as exc:
        log.warning("qBittorrent does not answer: %s", exc)
        return None


def no_metadata(q):  # reported as "queued", but one that only waits for its turn has no message (which is in the app's own language)
    return not q.get("size") and bool(q.get("errorMessage"))


def can_stall(q):
    """It should be downloading right now, and qBittorrent is able to."""
    size, status = q.get("size"), q.get("status")
    return not (status in ("paused", "completed", "delay", "downloadClientUnavailable") or (status == "queued" and not no_metadata(q))
                or (size and not q.get("sizeleft"))
                or q.get("protocol") == "usenet"  # not in qBittorrent, and there is no other copy to pick by seeders
                or q["downloadId"].upper() in failed)  # a full disk or a missing drive: the next copy would fail there too


def replace_stuck(downloads, down=()):
    global offline, failed, fastest
    if not links["qbit"]["url"]:
        return  # the page says so
    st, now, qbit = load_state(), time.time(), client(bool(downloads))
    offline = qbit is None
    if offline:
        st["downloads"] = {}  # every clock starts over once it is back
        save_state(st)
        return remember({"item": "qBittorrent", "result": "offline, stalled downloads left alone"})
    failed = qbit["failed"]
    marks, stuck = {k: v for k, v in st["downloads"].items() if k.split(":")[0] in down}, []
    watched = {k: recs for k, recs in downloads.items() if can_stall(recs[0])}
    fastest = max(qbit["speed"], fastest * 0.99 if watched else fastest)  # forgotten slowly: a line can get slower
    # many on a slow line: a quarter of an equal share is enough. A line counts as 2 Mbit/s or more, unless qBittorrent has a lower limit,
    # because one weak download does not make a line slow. shortcut: kept in memory, so it is learned again after a restart
    fair = min(max(fastest, 250e3), qbit["limit"] or 1e12) * STUCK_HOURS * 3600 / max(1, len(watched)) / 4
    for (app, did), recs in watched.items():
        size, left = recs[0].get("size") or 0, recs[0].get("sizeleft") or 0
        key = "%s:%s" % (app, did)
        mark = st["downloads"].get(key)
        # a trickle is a stall too: 1% or 100 MB (28 KB/s over an hour) counts as progress. So does more left than before: a file that was
        # checked again and found damaged starts from there
        moved = mark and size and (not mark["left"] or abs(mark["left"] - left) >= min(0.01 * size, 1e8, fair))
        # not watched for 3 rounds (NAS or SeedPicker was off): the clock starts over
        if not mark or moved or now - mark.get("seen", 0) > 3 * TICK_MINUTES * 60:
            mark = {"left": left, "since": now}
        marks[key] = {**mark, "seen": now}
        if now - mark["since"] >= STUCK_HOURS * 3600 and now >= (next_search(mark) if mark.get("n") else 0):
            stuck.append((app, did))
    st["downloads"] = marks
    save_state(st)
    for ident in stuck:
        put(REPLACE, "stuck", ident)


def only_copy(app, recs):
    """Whether nothing else can be picked instead of this download. For a season: instead of most of its episodes."""
    q, release = recs[0], lambda t: clean(re.sub(r"\.\w{3}$", "", t or ""))
    # shortcut: a site that shows no hash and has another name for it makes it look like another copy, then it is swapped like any other
    other = lambda r: (r.get("infoHash") or "").upper() != q["downloadId"].upper() and release(r.get("title")) != release(q.get("title"))
    if app == "radarr":
        item = api(app, "GET", "/api/v3/movie/%s" % q["movieId"])
        found = [] if item.get("hasFile") else [search(app, movieId=q["movieId"])]
    else:
        item, eps = api(app, "GET", "/api/v3/series/%s" % q["seriesId"]), [r["episode"] for r in recs if r.get("episode") and not r["episode"].get("hasFile")]
        if len(eps) > 1:
            releases = search(app, seriesId=q["seriesId"], seasonNumber=q["seasonNumber"])
            found = [[r for r in releases if r.get("fullSeason")] + for_episode(releases, e) for e in eps]
        else:
            found = [[r for r in search(app, episodeId=e["id"]) if not r.get("fullSeason")] for e in eps]
    # while it is in the queue, everything else is rejected because of it. An upgrade (nothing found here) may go: the old file is still there
    there = [rs for rs in found if choose([r for r in rs if other(r)], item=item, fine="in queue")[0]]
    return len(there) * 2 < len(found)


def unstick(ident):
    app, did = ident
    recs = fetch_queue(app).get(ident)
    if not recs:
        return  # it finished in the meantime
    if not only_copy(app, recs):
        return replace([(app, recs)], "stalled, deleted and blocked", REPLACE)
    st = load_state()
    mark = st["downloads"].get("%s:%s" % ident)
    if mark:  # looked for again later, as for a missing title
        mark.update(last=time.time(), n=mark.get("n", 0) + 1)
        save_state(st)
    remember({"app": app, "item": recs[0].get("title"), "result": "stalled, but there is no other copy yet"})


def replace(unwanted, why, prio):
    """Delete and block these downloads, then look for another copy of each."""
    st, todo = load_state(), {}  # one job per film or season, however many of its downloads go
    for app, recs in unwanted:
        q = recs[0]
        try:
            if not DRY_RUN:
                api(app, "DELETE", "/api/v3/queue/%s" % q["id"],
                    {"removeFromClient": "true", "blocklist": "true", "skipRedownload": "true"})
        except OSError as exc:  # the others still get their turn, this one is tried again next round
            log.warning("could not remove %r: %s", q.get("title"), exc)  # %r: a name with a line break in it must not start a line of its own in the log
            continue
        remember({"app": app, "item": q.get("title"), "result": why, "download": q.get("downloadId")})
        if app == "radarr":
            todo["radarr:%s" % q.get("movieId")] = ("movie", q.get("movieId"), None)
        else:
            if not any((r.get("episode") or {}).get("monitored") for r in recs):  # else Sonarr looks for those, and the others only came along
                lost.update(r.get("episodeId") for r in recs)
            for n in sorted({r["seasonNumber"] for r in recs if r.get("seasonNumber") is not None}):
                todo["sonarr:%s:%s" % (q.get("seriesId"), n)] = ("series", q.get("seriesId"), [n])
    soon = time.time() + 20  # let the *arr drop them from its queue first
    for key, (kind, ident, season) in todo.items():
        st["searched"].pop(key, None)
        put(prio, kind, ident, season, soon)
        if st["checked"].pop(key, None):  # it was an upgrade: the old file is still there, so pick another upgrade
            put(prio, "up-" + kind, ident, season, soon)
    save_state(st)


# ---------------------------------------------------------------- missing titles
def next_search(s):
    """An hour for a new episode, otherwise a longer wait after each try."""
    return s["last"] + (1 if s.get("new") else min(SWEEP_HOURS * 2 ** min(s["n"] - 1, 9), 24)) * 3600 if s else 0


def queue_missing(downloads, down):
    queued = {(app, r.get("movieId") or r.get("episodeId")) for (app, _), recs in downloads.items() for r in recs}
    fresh = (datetime.now(timezone.utc) - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    want = {}  # key -> (kind, id, seasons, aired in the last 3 days)
    wanted = lambda app: ask(app, down, every, "/api/v3/wanted/missing", {"monitored": "true"})
    for m in wanted("radarr"):
        if m.get("isAvailable") and ("radarr", m["id"]) not in queued:
            want["radarr:%s" % m["id"]] = ("movie", m["id"], None, False)
    for e in wanted("sonarr"):
        if ("sonarr", e["id"]) not in queued:
            key = "sonarr:%s:%s" % (e["seriesId"], e["seasonNumber"])
            new = (e.get("airDateUtc") or "") > fresh or (key in want and want[key][3])
            want[key] = ("series", e["seriesId"], [e["seasonNumber"]], new)
    st = load_state()
    st["searched"] = {k: {**v, "new": want[k][3]} if k in want else v for k, v in st["searched"].items() if k in want or k.split(":")[0] in down}
    save_state(st)
    due = lambda k: next_search(st["searched"].get(k))
    ready = sorted((k for k in want if due(k) <= time.time()), key=lambda k: (not want[k][3], due(k)))
    turn = ready[:ITEMS_PER_TICK]
    old = [k for k in ready if not want[k][3]]
    if len(turn) > 1 and old and old[0] not in turn:  # many new episodes must not keep the rest waiting for days
        turn[-1] = old[0]
    for k in turn:
        put(BACKGROUND, *want[k][:3])
    return len(want)


# ---------------------------------------------------------------- upgrades
def resolution(x):
    return ((x.get("quality") or {}).get("quality") or {}).get("resolution") or 0


def wrong_audio(f, original):
    # shortcut: only checked for originals in a SPOKEN language, others need a language-name to code table
    tags = {t for t in ((f.get("mediaInfo") or {}).get("audioLanguages") or "").split("/") if t}
    return original in SPOKEN and bool(tags) and not tags & {"und", "zxx", "mul"}.union(*SPOKEN.values())


def poor(f, original):
    return 0 < resolution(f) < POOR_BELOW or wrong_audio(f, original)


def better(pick, f, original):
    if (pick.get("title") or "").lower() == (f.get("sceneName") or "-").lower():
        return False
    return resolution(pick) > resolution(f) or (wrong_audio(f, original) and resolution(pick) >= resolution(f))


cannot: dict = {}  # app: why no better copy may land there now


def may_upgrade(app):
    """The folders where a better copy may land: with room for it, and in an app with a recycle bin for the old one."""
    room, why = (), "no upgrade: set a recycle bin in %s first" % NAMES[app]
    if api(app, "GET", "/api/v3/config/mediamanagement").get("recycleBin"):
        roomy = [d["path"].rstrip("/\\") for d in api(app, "GET", "/api/v3/rootfolder") if (d.get("freeSpace") or 0) >= MIN_FREE_GB * GB]
        room, why = tuple(x + slash for x in roomy for slash in "/\\"), "no upgrade: low disk space"  # /movies is not /movies4k
    if room:
        cannot.pop(app, None)
    elif cannot.get(app) != why:
        cannot[app] = why
        remember({"app": app, "item": NAMES[app], "reason": "upgrade", "result": why})
    return room


def next_upgrade(downloads, down):
    """The poor movie or season that was checked longest ago, or None."""
    st = load_state()
    busy = {("radarr", r.get("movieId")) for (a, _), rs in downloads.items() if a == "radarr" for r in rs}
    busy |= {("sonarr", r.get("seriesId")) for (a, _), rs in downloads.items() if a == "sonarr" for r in rs}
    found = []  # (last check, audio is fine, key, kind, id, seasons)
    fields = ("id", "path", "monitored", "originalLanguage", "name", "movieFile", "quality", "resolution", "mediaInfo", "audioLanguages", "seasons", "seasonNumber")
    def library(app, path):
        room = tuple(ask(app, down, may_upgrade))
        return (x for x in (ask(app, down, api, "GET", path, only=fields) if room else ()) if x["path"].startswith(room))
    for m in library("radarr", "/api/v3/movie"):
        f, lang = m.get("movieFile"), original_language(m)
        if f and m.get("monitored") and ("radarr", m["id"]) not in busy and poor(f, lang):
            found.append(("radarr:%s" % m["id"], not wrong_audio(f, lang), "up-movie", m["id"], None))
    for s in library("sonarr", "/api/v3/series"):
        if not s.get("monitored") or ("sonarr", s["id"]) in busy:
            continue
        lang, seasons, off = original_language(s), {}, {x["seasonNumber"] for x in s.get("seasons") or [] if not x.get("monitored")}
        for f in ask("sonarr", down, api, "GET", "/api/v3/episodefile", {"seriesId": s["id"]}):
            if f["seasonNumber"] and f["seasonNumber"] not in off and poor(f, lang):
                seasons[f["seasonNumber"]] = seasons.get(f["seasonNumber"], False) or wrong_audio(f, lang)
        for n, wrong in seasons.items():
            found.append(("sonarr:%s:%s" % (s["id"], n), not wrong, "up-series", s["id"], [n]))
    due = [x for x in found if time.time() - st["checked"].get(x[0], 0) > RECHECK_DAYS * 86400]
    return min(due, key=lambda x: (x[1], st["checked"].get(x[0], 0)), default=None)


def swap(app, label, item, releases, files, mode):
    """Apply the rule to the releases that beat every file they would replace."""
    releases = [r for r in releases if all(better(r, f, original_language(item)) for f in files)]
    entry = {"item": label, "reason": "upgrade", "have": sorted({resolution(f) for f in files})}
    return take(app, entry, releases, mode, item, "Existing file")


def checked(key):
    st = load_state()
    st["checked"][key] = time.time()
    save_state(st)


def upgrade_movie(movie_id, mode=None):
    m = api("radarr", "GET", "/api/v3/movie/%s" % movie_id)
    label = "%s (%s)" % (m.get("title"), m.get("year"))
    if not m.get("movieFile") or not m["path"].startswith(may_upgrade("radarr")):  # before the search: a full disk must not cost one
        return
    checked("radarr:%s" % movie_id)
    if not swap("radarr", label, m, search("radarr", movieId=movie_id), [m["movieFile"]], mode):
        remember({"app": "radarr", "item": label, "reason": "upgrade", "result": "nothing better"})


def upgrade_season(series_id, season, mode=None):
    s = api("sonarr", "GET", "/api/v3/series/%s" % series_id)
    lang, label = original_language(s), "%s S%02d" % (s.get("title"), season)
    files = {f["id"]: f for f in api("sonarr", "GET", "/api/v3/episodefile", {"seriesId": series_id})
             if f["seasonNumber"] == season}
    eps = [e for e in api("sonarr", "GET", "/api/v3/episode", {"seriesId": series_id}) if e.get("episodeFileId") in files]
    bad = {e["episodeFileId"] for e in eps if e.get("monitored") and poor(files[e["episodeFileId"]], lang)}
    if bad and not s["path"].startswith(may_upgrade("sonarr")):
        return
    checked("sonarr:%s:%s" % (series_id, season))
    if not bad:
        return
    rel = search("sonarr", seriesId=series_id, seasonNumber=season)
    if len(bad) == len(files):  # a pack only when every file in the season is poor
        if swap("sonarr", label + " pack", s, [r for r in rel if r.get("fullSeason")], files.values(), mode):
            return
    grabbed = set()
    for e in eps:
        if not e.get("monitored") or e["episodeFileId"] not in bad:
            continue
        # a double episode has to be better than both files it replaces
        good = [r for r in for_episode(rel, e) if all(better(r, files[x["episodeFileId"]], lang) for x in eps if x["episodeNumber"] in r["mappedEpisodeNumbers"])]
        if grabbed & {r["guid"] for r in good}:  # came along in a double episode
            continue
        pick = swap("sonarr", "%sE%02d" % (label, e["episodeNumber"]), s, good, [files[e["episodeFileId"]]], mode)
        if pick:
            grabbed.add(pick["guid"])
    if not grabbed:
        remember({"app": "sonarr", "item": label, "reason": "upgrade", "result": "nothing better"})


# ---------------------------------------------------------------- the regular round
last_upgrade = 0.0
last_round = time.time()
next_round = 0.0
working = offline = resting = False  # what the page says about right now
failed: set = set()  # ids of downloads that stopped with an error in qBittorrent
fastest = 0.0  # bytes a second, the most qBittorrent was seen doing
missing = 0
blocked: list = []  # finished, but Sonarr/Radarr wants a human to import them; their episodes are never searched


def site_resting(down):
    """The hourly limit of WAIT_FOR was hit: rather wait than pick from a shorter list."""
    since = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    page = {"pageSize": 200, "level": "warn", "sortKey": "time", "sortDirection": "descending"}
    return bool(WAIT_FOR) and any("Request Limit" in r["message"] and WAIT_FOR in r["message"] and r["time"] > since
               for app in connected() for r in ask(app, down, lambda a: api(a, "GET", "/api/v3/log", page)["records"]))


def tick():
    global last_upgrade, last_round, blocked, resting, missing
    if not connected():
        last_round = time.time()
        return
    downloads, down = queues()
    if len(down) == len(connected()):
        return  # last_round stays, so /status turns red when this goes on
    if not down:  # else what waits in the one that is away would look solved
        blocked = [r[0]["title"] for r in downloads.values() if not_added(r[0])]
    if PAUSED:
        last_round = time.time()
        return
    replace_stuck(downloads, down)
    last_round = time.time()
    if not jobs.empty():
        return  # still working through the last round
    resting = site_resting(down)
    if resting:
        return remember({"item": WAIT_FOR, "result": "hourly limit reached, background searches wait"})
    missing = queue_missing(downloads, down)
    # an app that could not take a better copy is asked again every round, so setting its recycle bin helps right away
    if UPGRADE_HOURS and (time.time() - last_upgrade > UPGRADE_HOURS * 3600 or [a for a in list(cannot) if any(ask(a, down, may_upgrade))]):
        last_upgrade = time.time()
        item = next_upgrade(downloads, down)
        if item:
            put(BACKGROUND, *item[2:])


# ---------------------------------------------------------------- Seerr webhook
def handle_seerr(payload):
    ntype = payload.get("notification_type", "")
    if ntype not in ("MEDIA_AUTO_APPROVED", "MEDIA_APPROVED"):
        return "ignored %s" % ntype
    media = payload.get("media") or {}
    mtype = media.get("media_type")
    seasons = None
    for ex in payload.get("extra") or []:
        if (ex.get("name") or "").lower().startswith("requested season"):
            seasons = [int(x) for x in str(ex.get("value", "")).replace(" ", "").split(",") if x.isdecimal()]
    if mtype == "movie" and media.get("tmdbId"):
        put(REQUEST, "seerr-movie", media["tmdbId"], None, time.time() + ADD_DELAY)
    elif mtype == "tv" and media.get("tvdbId"):
        put(REQUEST, "seerr-tv", media["tvdbId"], seasons, time.time() + ADD_DELAY)
    else:
        return "no ids"
    return "queued"


def run_job(job):
    prio, _, kind, ident, seasons, _ = job
    if PAUSED and prio != HAND and kind != "tick":
        return  # nothing is lost: what is still missing is found again after the pause
    if kind.startswith("up-") and not UPGRADE_HOURS and prio != HAND:
        return  # switched off since it was queued, or a stalled upgrade: the file you have stays
    reason, mode = {HAND: ("you asked", None), REPLACE: ("stalled", "seeders")}.get(prio, ("missing", None))
    if kind == "seerr-movie":
        found = api("radarr", "GET", "/api/v3/movie", {"tmdbId": ident})
        if not found:
            return remember({"app": "radarr", "item": "tmdb %s" % ident, "result": "not in Radarr yet"})
        do_movie(found[0]["id"], "seerr request")
    elif kind == "seerr-tv":
        found = api("sonarr", "GET", "/api/v3/series", {"tvdbId": ident})
        if not found:
            return remember({"app": "sonarr", "item": "tvdb %s" % ident, "result": "not in Sonarr yet"})
        do_series(found[0]["id"], "seerr request", seasons)
    elif kind == "movie":
        do_movie(ident, reason, mode)
    elif kind == "series":
        do_series(ident, reason, seasons, mode)
    elif kind == "up-movie":
        upgrade_movie(ident, mode)
    elif kind == "up-series":
        upgrade_season(ident, seasons[0], mode)
    elif kind == "swap":
        recs = fetch_queue(ident[0]).get(ident)
        if recs:  # it may have finished since the click
            replace([(ident[0], recs)], "swapped by you", HAND)
    elif kind == "stuck":
        unstick(ident)
    elif kind == "moved":
        moved(ident)
    elif kind == "tick":
        tick()


def worker():
    global working
    while True:
        job = jobs.get()
        working = True
        wait = job[5] - time.time()
        if wait > 0:
            time.sleep(wait)
        try:
            run_job(job)
        except OSError as exc:  # an app is away or the disk is full: the next round tries again
            log.warning("job %s failed: %s", job[2:5], exc)
        except Exception as exc:
            log.exception("job %s failed: %s", job[2:5], exc)
        working = not jobs.empty()


def ticker():
    global next_round
    while True:
        next_round = time.time() + TICK_MINUTES * 60
        put(TICK, "tick")
        time.sleep(TICK_MINUTES * 60)


# ---------------------------------------------------------------- connections
for _app, _link in load(LINKS_FILE, {}).items():
    if _app == "token":
        TOKEN = TOKEN or _link
    elif _app in links:
        links[_app] = _link
WANT = {"indexer": {"rssSyncInterval": 0},  # else Radarr and Sonarr pick new episodes first, by their own rule
        "downloadclient": {"autoRedownloadFailed": False, "autoRedownloadFailedFromInteractiveSearch": False}}
APPROVED = 4 | 128  # Seerr's numbers for "request approved" and "request approved automatically"
HOOK = "/api/v1/settings/notifications/webhook"
PAYLOAD = json.dumps({"notification_type": "{{notification_type}}", "{{extra}}": [],
                      "{{media}}": {"media_type": "{{media_type}}", "tmdbId": "{{media_tmdbid}}", "tvdbId": "{{media_tvdbid}}"}})


ODD = (Odd, ValueError, LookupError, TypeError, AttributeError)  # an answer, but not one of ours


class Trouble(Exception):
    """Why a connection does not work, in words for the page."""


class Taken(Trouble):
    """It can work, but only by replacing something the owner set up."""


def address(text):
    url = with_http(text)
    try:
        parts = urllib.parse.urlsplit(url)
        fine = parts.scheme in ("http", "https") and parts.hostname and (parts.port or 1) and not (parts.query or parts.fragment or parts.username)
    except ValueError:
        fine = False
    if not fine or re.search(r"[^!-~]", url):
        raise Trouble("That is not an address. It looks like http://192.168.1.10:7878.")
    return url


# what each app shows without a key, and its usual ports, also in the TrueNAS apps
USUAL = {"radarr": ("/login", b"radarr</title>", 7878, 30025), "sonarr": ("/login", b"sonarr</title>", 8989, 30113),
         "qbit": ("/", b"<title>qbittorrent", 8080, 30024), "seerr": ("/api/v1/settings/public", b'"applicationtitle"', 5055, 30357)}


def find(app, host):
    """Where an app answers that is not connected yet: on the server the page was opened with, or next to SeedPicker in Docker."""
    host = host if at_home(host) and re.fullmatch(r"[\w.-]+|\[[\w:.]+\]", host, re.A) else ""  # a name or a number and nothing after it: it becomes part of an address
    path, sign, *ports = USUAL[app]
    spots = ["http://%s:%s" % (h, port) for h in (host, "host.docker.internal", NAMES[app].lower()) if h for port in ports]
    def there(url):
        try:
            return sign in raw(app, "GET", path, timeout=3, link={"url": url, "key": ""}).lower()
        except (OSError, ValueError):
            return False
    with ThreadPoolExecutor(len(spots)) as pool:
        return next((url for url, yes in zip(spots, pool.map(there, spots)) if yes), "")


def check(app, link):
    """Trouble when this is not the app, or it does not let SeedPicker in."""
    wrong = Trouble("Something answers there, but it is not %s." % NAMES[app])
    try:
        if app == "qbit":
            if not re.fullmatch(rb"v\d[\w.]{,20}", raw(app, "GET", "/api/v2/app/version", timeout=10, link=link)):
                raise wrong
        elif app == "seerr":
            hook = api(app, "GET", HOOK, timeout=10, link=link)
            return hook["enabled"] and hook["options"].get("webhookUrl") or ""  # whom it tells about requests
        else:
            is_ = api(app, "GET", "/api/v3/system/status", timeout=10, link=link)["appName"]
            if is_ != NAMES[app]:
                raise Trouble("That is %s, not %s." % (is_, NAMES[app])) if is_ in NAMES.values() else wrong
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise Trouble("qBittorrent asks for a login, so it needs an API key: make one in its options, under WebUI. "
                          "Before version 5.2 there is none. Then let your home network in without a login, in the same place." if app == "qbit" and not link["key"] else
                          "This API key is not accepted there. Check that it and the address are both from %s." % NAMES[app])
        if exc.code >= 500:
            raise Trouble("%s answers with an error. It may still be starting." % NAMES[app])
        raise Trouble("That address leads on to another one, maybe a login page. Use the address inside your home network.") if 300 <= exc.code < 400 else wrong
    except ODD:
        raise wrong
    except OSError as exc:
        if "CERTIFICATE" in str(exc):
            raise Trouble("Its certificate is not trusted. Use the address that starts with http://.")
        here = urllib.parse.urlsplit(link["url"]).hostname in ("localhost", "127.0.0.1", "::1")
        raise Trouble("Nothing answers at this address." + (" For SeedPicker, localhost is itself, so use the address of your server." if here else ""))


def keep_before(app, link, section, was, want=None):
    """What a server had, kept once. The same server at a new address (it has the same key, or without one already what SeedPicker wants) takes everything along."""
    kept, new, old = load(BEFORE_FILE, {}), " " + link["url"], " " + links[app]["url"]
    same = link["key"] == links[app]["key"] if link["key"] else was == want
    along = {k[:-len(old)] + new: v for k, v in kept.items() if same and k.startswith(app + "/") and k.endswith(old)}
    keep(BEFORE_FILE, {"%s/%s%s" % (app, section, new): was, **along, **kept})


def seerr_searches(kind, server, yes, link=None):
    """Whether Seerr has this Radarr or Sonarr search for a request by itself."""
    api("seerr", "PUT", "/api/v1/settings/%s/%s" % (kind, server["id"]), link=link,
        body={**{k: v for k, v in server.items() if k != "id" and v is not None}, "preventSearch": not yes})


def quiet_seerr(seerr):
    """Seerr leaves the searching to SeedPicker, but only in the servers it is connected to (they have the same key): a second one for 4K is not its job."""
    for kind in () if DRY_RUN else connected():
        for x in api("seerr", "GET", "/api/v1/settings/" + kind, link=seerr):
            if x["apiKey"] == links[kind]["key"] and not x.get("preventSearch"):
                off = "seerr/%s %s" % (kind, seerr["url"])
                keep(BEFORE_FILE, {off: sorted({*load(BEFORE_FILE, {}).get(off, []), x["id"]})})
                seerr_searches(kind, x, False, seerr)


def prepare(app, link, me, replace):
    """The settings SeedPicker relies on in each app. What was there is kept in BEFORE_FILE."""
    if app == "seerr":
        if not at_home(urllib.parse.urlsplit(address(me)).netloc):  # else anybody on the network could have every request sent to the internet
            raise Trouble("Seerr can only tell SeedPicker at an address at home. Open this page with your server's address and connect again.")
        now = api(app, "GET", HOOK, link=link)
        there = now["options"].get("webhookUrl") or ""
        if now.get("enabled") and there and not there.endswith("/seerr") and not replace:
            raise Taken("Seerr already tells %s about requests, and it can only tell one place." % (urllib.parse.urlsplit(there).netloc.rpartition("@")[2] or "another place"))  # without a password in it
        hook = {"enabled": True, "embedPoster": False, "types": APPROVED, "options": {
            "webhookUrl": address(me) + "/seerr", "authHeader": TOKEN, "jsonPayload": PAYLOAD, "customHeaders": [], "supportVariables": False}}
        try:
            api(app, "POST", HOOK + "/test", body=hook, timeout=30, link=link)
        except OSError:
            raise Trouble("Seerr cannot reach SeedPicker at %s. Open this page with your server's address and connect again." % address(me))
        keep_before(app, link, "webhook", now)
        api(app, "POST", HOOK, body=hook, link=link)
        quiet_seerr(link)
    elif DRY_RUN:
        return
    elif app == "qbit":
        now = json.loads(raw(app, "GET", "/api/v2/app/preferences", timeout=15, link=link))
        # dead downloads fill the slots while healthy ones wait, and a finished one that waits in line is not shared
        want = {"max_active_downloads": max(24, now["max_active_downloads"]) if now["max_active_downloads"] > 0 else -1, "max_active_uploads": -1, "max_active_torrents": -1}
        was = {k: now[k] for k in want}
        keep_before(app, link, "preferences", was, want)
        tell_qbit(link, want)
        if SHARE_DAYS:  # chosen earlier, and this may be another qBittorrent
            share(SHARE_DAYS, link)
    else:
        for section, want in WANT.items():
            path = "/api/v3/config/" + section
            now = api(app, "GET", path, link=link)
            want = {k: v for k, v in want.items() if k in now}
            was = {k: now[k] for k in want}
            keep_before(app, link, section, was)
            if was != want:
                api(app, "PUT", "%s/%s" % (path, now["id"]), body={**now, **want}, link=link)


def own_key(app, url):
    """Radarr and Sonarr give their key to everybody at home when their owner turned the login off there: their own page needs it too."""
    try:
        return json.loads(raw(app, "GET", "/initialize.json", timeout=10, link={"url": url, "key": ""}))["apiKey"]
    except (OSError, *ODD):
        return ""


def connect(app, url, key, me, replace=False):
    """Test an address and key, set the app up, and only then keep them."""
    global TOKEN
    url, key, old = address(url), key.strip(), links[app]
    if not key and url == old["url"]:  # else anybody on the network could have the saved key sent to themselves
        key = old["key"]
    if not key and app in ("radarr", "sonarr"):
        key = own_key(app, url)
    if not key and app != "qbit":  # that one may let the home network in without
        raise Trouble("Fill in the API key again: a saved key is never sent to a new address." if old["key"] else "Fill in the API key too.")
    if re.search(r"[^!-~]", key):
        raise Trouble("That is not an API key: it has a space or a strange character in it.")
    link = {"url": url, "key": key}
    check(app, link)
    try:
        keep(LINKS_FILE, {})  # before anything is changed in the app
    except OSError:
        raise Trouble("SeedPicker cannot save anything right now. The disk it is on may be full.")
    if app == "seerr" and not TOKEN:
        TOKEN = secrets.token_hex(16)
        keep(LINKS_FILE, {"token": TOKEN})
    try:
        prepare(app, link, me, replace)
    except (OSError, *ODD) as exc:
        log.warning("could not set up %s: %s", app, exc)
        raise Trouble("%s answers, but did not accept the settings SeedPicker needs. Try again." % NAMES[app])
    links[app] = link
    keep(LINKS_FILE, {app: link})
    if app in connected() and links["seerr"]["url"]:
        try:
            quiet_seerr(links["seerr"])
        except (OSError, *ODD) as exc:  # it is connected all the same. Seerr's page entry shows what is wrong there
            log.warning("Seerr still has %s search by itself: %s", NAMES[app], exc)
    if app != "seerr":
        put(HAND, "moved", app if app != "qbit" and url != old["url"] else None)


def introduced(app, seerr):
    """Where another app says this one is, and its key: Seerr knows both of Radarr and Sonarr, and they know where qBittorrent is."""
    if app == "qbit":
        fields = [{f["name"]: f.get("value") for f in c["fields"]} for a in ("radarr", "sonarr") if a in connected()
                  for c in api(a, "GET", "/api/v3/downloadclient", timeout=10) if c["implementation"] == "QBittorrent"]
        them = [(f.get("useSsl"), f["host"], f["port"], f.get("urlBase"), "") for f in fields]
    else:
        them = [(x.get("useSsl"), x["hostname"], x["port"], x.get("baseUrl"), x["apiKey"])
                for x in sorted(seerr and api("seerr", "GET", "/api/v1/settings/" + app, timeout=10) or [], key=lambda x: (bool(x.get("is4k")), not x.get("isDefault")))]
    return [("http%s://%s:%s/%s" % ("s" if ssl else "", host, port, (base or "").strip("/")), key) for ssl, host, port, base, key in them[:1]]


def connect_rest(host, me, seerr):
    """Connect every app that is still missing and needs nothing more from the owner. seerr: whether its keys may be used."""
    for app in ("radarr", "sonarr", "qbit"):
        if links[app]["url"]:
            continue
        try:
            spots = introduced(app, seerr)
        except (OSError, *ODD) as exc:
            log.warning("nobody knows where %s is: %s", NAMES[app], exc)
            spots = []
        found = find(app, host)  # those two may know each other by a name that works nowhere else
        for url, key in spots + [(found, spots[0][1] if spots else "")] * bool(found):
            try:
                connect(app, url, key, me)
                break
            except Trouble as exc:
                log.info("%s is not connected yet: %s", NAMES[app], exc)


def moved(app):
    """Another Radarr or Sonarr has other numbers for the same titles: what was kept or queued for the old one is worthless."""
    if app:
        theirs = ("movie", "up-movie") if app == "radarr" else ("series", "up-series")
        for j in [jobs.get() for _ in range(jobs.qsize())]:
            if j[2] not in theirs and not (j[2] in ("swap", "stuck") and j[3][0] == app):  # what the other app or a request waits for stays
                jobs.put(j)
        names.clear()
        with past:
            save(EVENTS_FILE, {k: v for k, v in load(EVENTS_FILE, {}).items() if k != app})
        save_state({part: {k: v for k, v in marks.items() if not k.startswith(app + ":")} for part, marks in load_state().items()})
    put(TICK, "tick")


def connections(host):
    """Every connection as it is right now, and where the missing ones seem to be. The page never gets a key, only whether there is one."""
    def one(app):
        link = links[app]
        out = {"url": link["url"], "key": bool(link["key"]), "found": "" if link["url"] else find(app, host)}
        if app == "seerr" and not link["url"]:  # set up by hand in Seerr
            out["arrives"] = any(r.get("reason") == "seerr request" for r in recent)
        try:
            there = link["url"] and check(app, link)
            if app == "seerr" and link["url"] and not there.endswith("/seerr"):
                raise Trouble("Seerr no longer tells SeedPicker about requests. Connect it again.")
        except Trouble as exc:
            out["why"] = str(exc)
        return out
    with ThreadPoolExecutor(len(NAMES)) as pool:
        return dict(zip(NAMES, pool.map(one, NAMES)))


# ---------------------------------------------------------------- the page
names = {}  # (app, id) -> title
unnamed = {}  # app, or (app, id) -> not asked again before


def name(app, ident):
    key, now = (app, ident), time.time()
    if key not in names and now > max(unnamed.get(app, 0), unnamed.get(key, 0)):  # one at a time: the whole list is 50 MB in a library of 10,000 films
        try:
            x = api(app, "GET", "/api/v3/%s/%s" % ("movie" if app == "radarr" else "series", ident), timeout=20)
            names[key] = "%s (%s)" % (x.get("title"), x.get("year")) if app == "radarr" else x.get("title")
        except OSError as exc:
            if getattr(exc, "code", 0) == 404:
                names[key] = ""  # deleted since
            else:  # the page goes on without it, and does not wait for a slow app once per title
                unnamed[app], unnamed[key] = time.time() + 10, time.time() + 600
    return names.get(key, "")


def about(app, recs):
    """What a download is, from its queue or history records."""
    ident = recs[0].get("movieId") or recs[0].get("seriesId")
    eps = [r.get("episode") or {} for r in recs] if app == "sonarr" else []
    return {"app": app, "id": ident, "title": name(app, ident) or recs[0].get("title") or recs[0].get("sourceTitle") or "",
            "episodes": sorted({(e["seasonNumber"], e["episodeNumber"]) for e in eps if "episodeNumber" in e}),
            "quality": (((recs[0].get("quality") or {}).get("quality")) or {}).get("name")}


def not_added(q):
    """Finished, but Radarr or Sonarr could not add it: a fake, a folder they cannot see, a name they do not know."""
    return q.get("trackedDownloadState") == "importBlocked" or (q.get("status") == "completed" and q.get("trackedDownloadStatus") in ("warning", "error"))


def state_of(q):
    status = q.get("status")
    if not_added(q):
        return "blocked"
    if (q.get("downloadId") or "").upper() in failed:
        return "failed"
    if status == "completed" or (q.get("size") and not q.get("sizeleft")):
        return "finishing"
    if no_metadata(q):
        return "starting"
    return {"paused": "paused", "queued": "waiting", "delay": "waiting", "downloadClientUnavailable": "offline"}.get(status, "downloading")


def now_page():
    st, t, (downloads, down), log_ = load_state(), time.time(), queues(), list(recent)
    why = {(r.get("app"), r.get("item")): r.get("reason") for r in log_ if r["result"] == "grabbed"}
    last = {(r.get("app"), r.get("item")): r["result"] for r in log_}
    rows, busy = [], set()
    for (app, did), recs in downloads.items():
        q, row = recs[0], about(app, recs)
        label, eps = row["title"], row["episodes"]
        if eps:
            label += " S%02d" % eps[0][0] + ("E%02d" % eps[0][1] if len(eps) == 1 else " pack")
        busy |= {(app, row["id"], n) for n in {n for n, _ in eps} or {None}}
        mark = st["downloads"].get("%s:%s" % (app, did)) or {}
        watched = t - mark.get("seen", 0) < 3 * TICK_MINUTES * 60
        rows.append({**row, "download": did, "release": q.get("title"), "size": q.get("size") or 0, "left": q.get("sizeleft") or 0,
                     "ready": q.get("estimatedCompletionTime"), "state": state_of(q), "why": why.get((app, label)),
                     "still": round((t - mark["since"]) / 60) if watched and not PAUSED else 0,
                     "only": bool(mark.get("n")), "says": next((m for x in q.get("statusMessages") or [] for m in x.get("messages") or []), "")[:200]})
    looking = []
    for key, s in st["searched"].items():
        app, ident, *season = key.split(":")
        season = int(season[0]) if season else None
        if (app, int(ident), season) in busy and "will retry" not in last.get((app, s["title"]), ""):
            continue  # found in the meantime
        looking.append({"app": app, "id": int(ident), "season": season, "next": next_search(s), "tries": s["n"],
                        "title": s["title"][:-4] if season is not None and season < 100 else s["title"]})
    looking.sort(key=lambda x: x["next"])
    stops = {**cannot} if UPGRADE_HOURS else {}
    return {"time": t, "decided": log_[-1]["at"] if log_ else "", "next_round": next_round, "working": working, "down": down, "offline": offline, "resting": resting,
            "connected": [a for a in NAMES if links[a]["url"]], "dry_run": DRY_RUN, "round_minutes": TICK_MINUTES, "downloads": rows, "looking": looking[:300], "later": len(looking[300:]),
            "unsearched": max(0, missing - len(st["searched"])), "low_disk": any("low disk" in x for x in stops.values()), "no_bin": [a for a, x in stops.items() if "recycle bin" in x],
            "settings": {**{k: globals()[k] for k in SETTINGS}, "SPOKEN": [*SPOKEN]}, "choices": {**SETTINGS, "SPOKEN": [*LANGS]}}


asked = {}  # app -> when it last gave its events
past = threading.Lock()  # two open pages must not ask, or write the file, at the same time


def history(app):
    """The newest 1000 events, newest first. A row costs Radarr or Sonarr 2 ms of CPU, so each is asked for once and kept."""
    kept = load(EVENTS_FILE, {})
    old = kept.get(app) or []
    ago = lambda days: (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    if old and max(old[0]["date"], asked.get(app, "")) > ago(1):  # after months away "since" is a flood
        new = api(app, "GET", "/api/v3/history/since", {"date": old[0]["date"], "includeEpisode": "true"})
    else:
        new = api(app, "GET", "/api/v3/history", {"pageSize": 1000, "sortKey": "date", "sortDirection": "descending", "includeEpisode": "true"})["records"]
    asked[app] = ago(0)
    slim = [{**{k: e.get(k) for k in ("id", "date", "eventType", "downloadId", "sourceTitle", "movieId", "seriesId", "quality")},
             "episode": {k: v for k, v in (e.get("episode") or {}).items() if k in ("seasonNumber", "episodeNumber")},
             "data": {"size": (e.get("data") or {}).get("size")}} for e in new]
    # shortcut: 1000 events per app (weeks of episodes, years of films), keep more if that gets short
    rows = sorted({e["id"]: e for e in old + slim}.values(), key=lambda e: (e["date"], e["id"]), reverse=True)[:1000]
    if rows != old:
        try_save(EVENTS_FILE, {**kept, app: rows})
    return rows


def earlier_page():
    """Past downloads as Radarr and Sonarr remember them, plus why SeedPicker took or dropped each."""
    log_, out, down = list(recent), [], []
    why = {(r.get("app"), r["pick"]["title"]): r.get("reason") for r in log_ if r["result"] == "grabbed"}
    dropped = {k: r["result"].split(",")[0] for r in log_ if r["result"] in ("stalled, deleted and blocked", "swapped by you")
               for k in (r.get("download"), r["item"])}
    ends = {"downloadFolderImported": "finished", "downloadFailed": "failed", "downloadIgnored": "removed"}
    fresh = (datetime.now(timezone.utc) - timedelta(minutes=15)).strftime("%Y-%m-%dT%H:%M:%SZ")
    for app in connected():
        try:
            active = {did for _, did in fetch_queue(app)}
            events = history(app)
        except OSError as exc:
            log.warning("page: %s does not answer: %s", app, exc)
            down.append(app)
            continue
        by_id = {}
        for e in events:
            if e.get("downloadId") and e["downloadId"] not in active:
                by_id.setdefault(e["downloadId"], []).append(e)
        for did, es in by_id.items():
            grab = next((e for e in es if e["eventType"] == "grabbed"), None)  # newest first
            if not grab:
                continue
            over = [e for e in es if e["eventType"] in ends and e["date"] >= grab["date"]]
            end = next((e for e in over if ends[e["eventType"]] == "finished"), over[0] if over else None)
            if not end and grab["date"] > fresh:
                continue  # picked a moment ago, the queue does not list it yet
            result = ends[end["eventType"]] if end else "gone"
            if result != "finished":
                result = {"stalled": "stalled", "swapped by you": "swapped"}.get(dropped.get(did) or dropped.get(grab["sourceTitle"]), result)
            size = str((grab.get("data") or {}).get("size") or "0")
            out.append((app, [e for e in es if e["eventType"] == "grabbed" and e["date"] >= grab["date"][:16]], {
                        "release": grab["sourceTitle"], "size": int(size) if size.isdecimal() else 0, "result": result,
                        "start": grab["date"], "end": end and end["date"], "at": (end or grab)["date"], "why": why.get((app, grab["sourceTitle"]))}))
    out = sorted(out, key=lambda x: x[2]["at"], reverse=True)[:300]
    return {"down": down, "downloads": [{**about(app, grabs), **row} for app, grabs, row in out]}


def change(new):
    """Apply settings. ValueError on anything the page does not offer."""
    for k, v in new.items():
        if k == "SPOKEN":
            ok = isinstance(v, list) and v and all(isinstance(x, str) and x in LANGS for x in v)
        else:
            ok = v in SETTINGS.get(k, ())
        if not ok:
            raise ValueError("%s cannot be %r" % (k, v))
    globals().update({k: {n: LANGS[n] for n in v} if k == "SPOKEN" else v for k, v in new.items()})


def share(days, link):
    """How long qBittorrent shares a finished download. It only stops it (0): deleting is left to the app that imported it."""
    # shortcut: written when the setting is changed, a limit changed in qBittorrent itself does not show on the page
    want = {"max_seeding_time_enabled": days > 0, "max_seeding_time": days * 1440 if days else -1, "max_ratio_act": 0}
    if not DRY_RUN:
        now = json.loads(raw("qbit", "GET", "/api/v2/app/preferences", timeout=15, link=link))
        was = {k: now[k] for k in want}
        keep_before("qbit", link, "sharing", was, want)
        tell_qbit(link, want)


def tell_qbit(link, prefs):
    raw("qbit", "POST", "/api/v2/app/setPreferences", body={"json": json.dumps(prefs)}, timeout=15, link=link)


def act(b):
    """One click on the page."""
    what, app = b.get("do"), b.get("app")
    if what == "settings" and isinstance(b.get("set"), dict):
        was = PAUSED
        keep(SETTINGS_FILE, {})  # a full disk has to say no before anything is changed
        if b["set"].get("SHARE_DAYS") in SETTINGS["SHARE_DAYS"]:
            share(b["set"]["SHARE_DAYS"], links["qbit"])  # first: when qBittorrent does not answer, the setting stays as it was
        change(b["set"])
        keep(SETTINGS_FILE, b["set"])
        if was and not PAUSED:
            put(TICK, "tick")
    elif what == "check":
        put(TICK, "tick")
    elif what == "signout":
        sign_out()
    elif what == "swap" and app in ("radarr", "sonarr") and isinstance(b.get("download"), str):
        put(HAND, "swap", (app, b["download"]))
    elif what == "search" and app in ("radarr", "sonarr") and isinstance(b.get("id"), int):
        put(HAND, "movie" if app == "radarr" else "series", b["id"], [int(b["season"])] if app == "sonarr" else None)
    elif what == "connections":
        return {"connections": connections(b.get("host") or "")}
    elif what == "connect" and app in (None, *NAMES) and all(isinstance(b.get(k, ""), str) for k in ("url", "key", "me", "host")):
        try:
            if app:
                connect(app, b.get("url", ""), b.get("key", ""), b.get("me", ""), b.get("replace") is True)
        except Trouble as exc:
            return {"ok": False, "why": str(exc), "taken": isinstance(exc, Taken)}
        if b.get("rest") is True:  # Seerr gives away the others' keys only for its own, not for a saved one
            connect_rest(b.get("host", ""), b.get("me", ""), app == "seerr" and bool(b.get("key", "").strip()))
    else:
        raise ValueError("unknown request")


def at_home(host):
    """Whether this is an address inside a home network, and not a name that a website points at one."""
    try:
        host = urllib.parse.urlsplit("//" + host).hostname or ""
        return not ipaddress.ip_address(host).is_global
    except ValueError:
        # one word with a letter in it (134744072 is an address on the internet too, and so is 0x8080808), or a name that only exists at home
        return host == PAGE_HOST != "" or bool(re.fullmatch(r"(?!0x)(?=[\w-]*[a-z])[\w-]+|[\w.-]+\.(local|lan|home|home\.arpa|internal|localdomain)", host, re.A))


# ---------------------------------------------------------------- the login
login = {}  # empty: nobody chose a password yet
guard = threading.Lock()  # one password at a time: each takes 16 MB and a tenth of a second
wrong: list = []  # when the last wrong passwords came. Not by whom: behind Docker everybody can have the same address


def read_login():
    try:
        with open(LOGIN_FILE) as f:
            d = json.load(f)
            return {"salt": d["salt"], "hash": d["hash"], "sessions": dict(d["sessions"])}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, LookupError, TypeError) as exc:  # this must never let a stranger choose a new password
        log.error("nobody can sign in, %s cannot be read: %s. Delete it and restart SeedPicker to choose a new password.", LOGIN_FILE, exc)
        return {"salt": "", "hash": "", "sessions": {}}


def scramble(password, salt):
    return hashlib.scrypt(unicodedata.normalize("NFKC", password).encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=5).hex()


def seal(key):  # the file only holds this, so it lets nobody in
    return hashlib.sha256(key.encode()).hexdigest()


def sign_in(password, new=None, who="?"):
    """A key for the browser that sent the right password. Whether a first one may be chosen is decided here, never by what a browser says."""
    global login
    with guard:
        now = time.time()
        wrong[:] = [t for t in wrong if t > now - 60]
        if len(wrong) >= 5:  # shortcut: this also holds up the owner while somebody at home keeps guessing, count per address if that ever happens
            raise Trouble("Too many wrong passwords. Wait a minute, then try again.")
        if not login:
            new = password
        elif not hmac.compare_digest(scramble(password, login["salt"]), login["hash"]):
            wrong.append(now)
            log.warning("wrong password from %s", who)  # behind Docker that can be its own address. Five lines a minute at most
            raise Trouble("That is not the password.")
        there = login
        if new is not None:
            if len(new) < 8:
                raise Trouble("Use at least 8 characters.")
            salt = secrets.token_hex(16)
            there = {"salt": salt, "hash": scramble(new, salt), "sessions": {}}  # signs everybody else out
        key = secrets.token_urlsafe(32)
        alive = sorted((x for x in there["sessions"].items() if x[1] > now), key=lambda x: x[1])[-19:]
        there = {**there, "sessions": {**dict(alive), seal(key): now + SIGNED_IN}}
        try:
            save(LOGIN_FILE, there)
        except OSError as exc:
            log.warning("%s not saved: %s", LOGIN_FILE, exc)
            if new is not None:
                raise Trouble("SeedPicker cannot save anything right now. The disk it is on may be full.")
        login = there
        log.info("%s from %s", "signed in" if new is None else "new password chosen", who)
        return key


def sign_out():
    """On every device. At once, also when it cannot be saved."""
    global login
    with guard:
        login = {**login, "sessions": {}}
        save(LOGIN_FILE, login)


SIGNED_IN = 30 * 86400
OPEN = ("/status", "/imports")  # for a monitor, which only learns whether all is well. Everything that is not in here or in FILES needs the password
FILES = {"/": ("text/html; charset=utf-8", "no-cache"),          # the icon in every size a browser, phone or an apps list asks for
         "/favicon.ico": ("image/x-icon", "max-age=86400"),
         "/apple-touch-icon.png": ("image/png", "max-age=86400"), "/icon-192.png": ("image/png", "max-age=86400"),
         "/icon-512.png": ("image/png", "max-age=86400"), "/site.webmanifest": ("application/manifest+json", "max-age=86400")}


class Handler(BaseHTTPRequestHandler):
    timeout = 30  # seconds of silence, else a visitor that says nothing keeps a thread forever

    def _send(self, code, obj, kind="application/json", cache="no-store", key=""):
        body = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if self.path.split("?")[0] not in FILES:  # other websites get no posters. A dashboard at home may show the icon
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        own = re.findall(rb"<script>(.*?)</script>", body, re.S) if kind.startswith("text/html") else []  # the page's own scripts, and no other ever runs
        own = " ".join("'sha256-%s'" % base64.b64encode(hashlib.sha256(x).digest()).decode() for x in own) or "'none'"
        self.send_header("Content-Security-Policy", "default-src 'none'; img-src 'self' data:; connect-src 'self'; manifest-src 'self'; "
                         "style-src 'unsafe-inline'; script-src %s; frame-ancestors 'none'; base-uri 'none'; form-action 'none'" % own)
        if key:  # no script can read it, no other website can use it
            self.send_header("Set-Cookie", "seedpicker=%s; Path=/; Max-Age=%d; HttpOnly; SameSite=Strict%s" % (
                key, SIGNED_IN, "; Secure" if (self.headers.get("Origin") or "").startswith("https:") else ""))
        self.end_headers()
        self.wfile.write(body)

    def stranger(self):
        """Not even the login is for somebody from the internet, or for a website open in the same browser."""
        return ipaddress.ip_address(self.client_address[0]).is_global or not at_home(self.headers.get("Host", ""))

    def inside(self):
        """Whether this browser is signed in. It sends the cookies of every app on the same server."""
        keys = re.findall(r"(?:^|;)\s*seedpicker=([\w-]+)", self.headers.get("Cookie") or "")
        return any(login.get("sessions", {}).get(seal(k), 0) > time.time() for k in keys)

    def page(self):
        """The page and what it reads. False when the path is something else."""
        path = self.path.split("?")[0]
        poster = re.fullmatch(r"/poster/(radarr|sonarr)/(\d+)", path)
        kind, cache = FILES.get(path, (None, None))
        if kind:
            with open(os.path.join(HERE, path[1:] or "page.html"), "rb") as f:
                self._send(200, f.read(), kind, cache)
        elif path == "/now":
            self._send(200, now_page())
        elif path == "/earlier":
            with past:
                body = earlier_page()
            self._send(200, body)
        elif poster:
            self._send(200, raw(poster[1], "GET", "/api/v3/mediacover/%s/poster-250.jpg" % poster[2], timeout=20), "image/jpeg", "private, max-age=86400")
        else:
            return False
        return True

    def do_GET(self):
        path = self.path.split("?")[0]
        if path not in FILES:  # the page itself is the same for everybody, and says why it stays empty
            if self.stranger():
                return self._send(403, {"error": "only at home"})
            if path not in OPEN and not self.inside():
                return self._send(401, {"error": "sign in first", "new": not login})
        try:
            if self.page():
                return
        except ConnectionError:
            return  # the browser left before the answer
        except OSError as exc:  # a missing poster, or Radarr/Sonarr is down
            return self._send(404, {"error": str(exc)})
        if path == "/status":
            # it is the only thing that grabs (the *arrs' own RSS is off), so a monitor must see it stop
            return self._send(200 if time.time() - last_round < 7200 else 503, {"mode": AVG_MODE, "top_n": TOP_N, "dry_run": DRY_RUN,
                                    "queued": jobs.qsize(), "retrying": len(load_state()["searched"]), "recent": recent[-30:]} if self.inside() else {})
        if path == "/imports":  # its own page, so a monitor can tell this from SeedPicker being down
            return self._send(503 if blocked else 200, {"blocked": blocked} if self.inside() else {})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        click = self.path == "/do"
        if click or self.path == "/login":
            if self.headers.get("X-SeedPicker") != "page" or self.stranger():  # a website open in the same browser must not be able to click
                return self._send(403, {"error": "only from the SeedPicker page"})
            if click and not self.inside():
                return self._send(401, {"error": "sign in first"})
        elif not TOKEN or not hmac.compare_digest(self.headers.get("Authorization", "").encode(), TOKEN.encode()):  # none set: nobody was let in yet
            return self._send(401, {"error": "bad token"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(max(0, min(length, 10000 if self.path == "/login" else 1000000))) or b"{}")
            if self.path == "/login":
                try:
                    return self._send(200, {"ok": True}, key=sign_in(payload["password"], payload.get("new"), self.client_address[0]))
                except Trouble as exc:
                    return self._send(200, {"ok": False, "why": str(exc)})
            if click:
                return self._send(200, {"ok": True, **(act(payload) or {})})
            if self.path.startswith("/seerr"):
                return self._send(200, {"result": handle_seerr(payload)})
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError, OSError) as exc:
            return self._send(400, {"error": "bad request: %s" % exc})
        if self.path.startswith("/sweep"):
            put(TICK, "tick")
            return self._send(200, {"result": "sweep queued"})
        self._send(404, {"error": "not found"})

    def log_message(self, fmt_, *args):
        log.debug(fmt_, *args)


class Server(ThreadingHTTPServer):
    def process_request(self, request, address):
        if threading.active_count() > 100:  # shortcut: somebody at home who opens this many can block the page, but not the picking
            return self.shutdown_request(request)
        super().process_request(request, address)

    def handle_error(self, request, address):
        if not isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):  # a visitor who hangs up is no news, and Docker keeps every line of it forever
            super().handle_error(request, address)


def main():
    global login
    threading.stack_size(16 << 20)  # in the image a thread gets 1 MB, and a message of nothing but brackets would crash everything. Only what is used takes memory
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    signal.signal(signal.SIGTERM, lambda *_: os._exit(0))  # as the only program in a container it would not hear "stop" otherwise
    recent[:] = load(HISTORY_FILE, [])
    try:
        os.makedirs(DATA, exist_ok=True)
        save(HISTORY_FILE, recent)
    except PermissionError:
        sys.exit("SeedPicker may not write in %s. Give that folder to user %s, or start SeedPicker as the user that owns it." % (DATA, os.getuid()))
    except OSError as exc:
        log.error("SeedPicker cannot save anything: %s", exc)
    login = read_login()
    for k, v in load(SETTINGS_FILE, {}).items():
        try:
            change({k: v})
        except ValueError as exc:  # left over from another version
            log.warning("setting ignored: %s", exc)
    threading.Thread(target=worker, daemon=True).start()
    threading.Thread(target=ticker, daemon=True).start()
    log.info("SeedPicker on :%s mode=%s top_n=%s dry_run=%s", PORT, AVG_MODE, TOP_N, DRY_RUN)
    Server(("0.0.0.0", PORT), Handler).serve_forever(poll_interval=None)  # None: sleep until somebody knocks, not wake up twice a second


if __name__ == "__main__":
    main()
