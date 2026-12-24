"""Run: python3 test_picker.py  (nothing leaves this computer, Radarr and the others are fakes)"""
import os, tempfile, time
os.environ.update(DATA_DIR=tempfile.mkdtemp(), DRY_RUN="0", RADARR_URL="http://radarr", SONARR_URL="http://sonarr", QBIT_URL="http://qbit/")
import fake_apps
import picker as p

p.time.sleep = lambda s: None
G, EN = 1e9, {"name": "English"}
calls, data = [], {}


def fake(app, method, path, params=None, body=None, timeout=0, only=None):
    calls.append((method, app, path, params, body))
    if method != "GET":
        return None
    v = data[(app, path)]
    v = v(params or {}) if callable(v) else v
    return p.json.loads(p.json.dumps(v), object_hook=lambda d: {k: d[k] for k in only if k in d}) if only else v


real_api, p.api = p.api, fake


def rel(title, seeders, gb, res=1080, langs=("English",), rejections=(), full=False, eps=()):
    return dict(title=title, guid=title, indexerId=1, infoHash=title, seeders=seeders, size=gb * G, protocol="torrent",
                rejected=bool(rejections), rejections=list(rejections), fullSeason=full, mappedEpisodeNumbers=list(eps),
                languages=[{"name": x} for x in langs], quality={"quality": {"resolution": res, "name": str(res)}})


def file(id=1, res=480, audio="eng", season=1, scene="old"):
    return dict(id=id, seasonNumber=season, sceneName=scene, mediaInfo={"audioLanguages": audio},
                quality={"quality": {"resolution": res}})


def reset(**kw):
    calls.clear(); p.recent.clear(); data.clear()
    p.save_state({"searched": {}, "downloads": {}, "checked": {}})
    while not p.jobs.empty():
        p.jobs.get()


def grabs(): return [c[4]["guid"] for c in calls if c[0] == "POST"]
def deletes(): return [c for c in calls if c[0] == "DELETE"]


# --- the original rule is unchanged
rows = [rel("a", 140, 2.1), rel("b", 114, 2.1), rel("c", 111, 2.8), rel("d", 99, 1.1), rel("f", 55, 24.9), rel("g", 54, 1.5)]
assert p.choose(rows, "median")[0]["title"] == "a"

# --- the median pick must not be worse on quality, seeders and size at once (real Dorian Gray list)
top = lambda *x: rel("top", *x)
dorian = [(15, 13.09, 1080), (7, 0.79, 480), (4, 5.75, 720), (4, 8.26, 1080), (3, 1.64, 720), (2, 4.7, 720), (1, 1.46, 480), (1, 4.69, 720), (1, 4.92, 720)]
rest = [rel("r%s" % g, n, g, q) for n, g, q in dorian]
pick, info = p.choose([top(25, 1.61, 1080)] + rest, "median")
assert pick["title"] == "top" and info["instead_of"]["gb"] == 4.7
healthy = [rel("mid", 40, 5, 720), rel("x", 30, 9, 1080), rel("y", 20, 4, 720)]
for other in ((90, 2, 720), (90, 9.5, 1080)):  # same quality, or bigger: a well-seeded median stands
    pick, info = p.choose([top(*other)] + healthy, "median")
    assert pick["title"] != "top" and "instead_of" not in info, (other, pick["title"])
two_better = [rel("best", 90, 2, 1080), rel("good", 50, 1, 1080), rel("mid", 5, 5, 720), rel("x", 4, 9, 720), rel("y", 3, 9, 720)]
assert p.choose(two_better, "median")[0]["title"] == "best", "the most seeded of those that beat it"

# --- few seeders: the closest-sized copy with 10+ takes over, never a less sharp one (real lists)
def real(*rows): return p.choose([rel("r%d" % i, n, g, q) for i, (n, g, q) in enumerate(rows)], "median")
def got(*rows): return real(*rows)[0]["seeders"], real(*rows)[0]["size"] / G
race = [(338, 4.16, 1080), (55, 1.76, 1080), (53, 4.16, 1080), (5, 1.76, 1080), (4, 4.16, 1080), (1, .95, 720), (1, 1.77, 1080), (1, 1.95, 1080), (1, 4.16, 1080)]
assert got(*race) == (55, 1.76)
sophie = [(17, 3.16, 720), (9, 18.56, 1080), (8, 2.8, 720), (8, 11.74, 1080), (8, 22.85, 1080), (8, 23.92, 1080), (6, 31.25, 1080), (5, 2.55, 720), (4, 7.33, 720), (4, 11.84, 1080)]
assert got(*sophie) == (8, 11.74), "17 seeders but only 720p"
cards = [(59, 51.43, 1080), (47, 5.5, 720), (41, 5.5, 720), (30, 10.91, 1080), (8, 51.43, 1080), (5, 30.97, 1080), (1, 2.81, 480), (1, 2.81, 480), (1, 11.71, 1080), (1, 13.81, 1080)]
assert got(*cards) == (30, 10.91), "a healthy pick is left alone"
assert got((8, 1.21, 720), (4, 9.38, 1080), (2, 17.17, 1080)) == (4, 9.38), "nothing well seeded"

# --- language
fr = rel("fr", 900, 2.1, langs=("French",))
assert p.choose([fr])[0] is None
assert p.choose([fr], item={"title": "x", "originalLanguage": {"name": "French"}})[0]["title"] == "fr"
assert not p.choose([rel("nl", 5, 2, langs=("Dutch",))])[0], "only English until somebody says otherwise"
p.change({"SPOKEN": ["English", "Dutch"]})
assert p.choose([rel("nl", 5, 2, langs=("Dutch",))])[0]
assert p.choose([rel("multi", 5, 2, langs=("French", "English"))])[0]
assert p.choose([rel("unk", 5, 2, langs=("Unknown",))])[0] and p.choose([rel("none", 5, 2, langs=())])[0]

# --- another show filed under the same ID (it happens)
ins = {"title": "Paradise Hotel", "alternateTitles": [{"title": "Hotel Paradis"}]}
wrong, right = dict(rel("w", 90, 1), seriesTitle="Life after Paradise"), dict(rel("r", 9, 1), seriesTitle="Paradise Hotel")
assert p.choose([wrong, right], item=ins)[0]["title"] == "r"
for a, b in (("That 70s Show", "That '70s Show"), ("The Agency", "The Agency (2024)"), ("Invincible 2021", "INVINCIBLE (2021)"),
             ("Key and Peele", "Key & Peele"), ("Les Miserables", "Les Misérables"), ("SWAT", "S.W.A.T. (2017)"), ("S W A T", "S.W.A.T."), ("MASH", "M*A*S*H"), ("The A Team", "The A-Team"), ("hotel paradis", "Hotel Paradis"), ("1923", "1923")):
    assert p.clean(a) == p.clean(b) != "", (a, b)

assert p.clean("Ходячие мертвецы") != p.clean("進撃の巨人")
t0 = time.time(); assert p.clean("Show" + " " * 60000 + "B") == "show" and time.time() - t0 < .5, "a very long release name must not stop everything"

# --- upgrade rejections
have = rel("x", 5, 2, rejections=["Existing file meets cutoff: Bluray-480p"])
assert p.choose([have])[0] is None and p.choose([have], fine="Existing file")[0]
assert p.choose([rel("y", 5, 2, rejections=["Existing file meets cutoff", "Release is blocklisted"])], fine="Existing file")[0] is None
assert p.better(rel("n", 1, 1, 720), file(res=480), "English")
assert not p.better(rel("n", 1, 1, 480), file(res=720, audio="fre"), "English")
assert p.better(rel("n", 1, 1, 480), file(res=480, audio="fre"), "English")
assert not p.better(rel("OLD", 1, 1, 480), file(res=480, audio="fre"), "English")  # same release again
assert not p.wrong_audio(file(audio="fre/eng"), "English") and not p.wrong_audio(file(audio=""), "English")
assert not p.wrong_audio(file(audio="dut"), "English") and p.wrong_audio(file(audio="ger"), "English")

# --- stalled downloads
def q(id, left, size=10 * G, status="downloading", **kw):
    return dict(id=id, downloadId="D%s" % id, size=size, sizeleft=left, status=status, title="t%s" % id, **kw)

fine = {"speed": 9e6, "limit": 0, "failed": set()}
real_client, qbit = p.client, fine
p.client = lambda busy=True: qbit
real_only, p.only_copy = p.only_copy, lambda *a: False  # there is another copy, except in the test about that
def stuck_round(downloads):
    data.update({(a, "/api/v3/queue"): {"records": [r for k, recs in downloads.items() if k[0] == a for r in recs]} for a in ("radarr", "sonarr")})
    p.replace_stuck(downloads)
    for j in [p.jobs.get() for _ in range(p.jobs.qsize())]: p.run_job(j) if j[2] == "stuck" else p.jobs.put(j)
def stuck_run(recs, marks, hours=1.1, checked=(), app="radarr", unseen=600):
    reset()
    old = time.time() - hours * 3600
    p.save_state({"searched": {"radarr:1": dict(last=old, n=1)}, "checked": {k: 5 for k in checked},
                  "downloads": {"%s:%s" % (app, k): {"left": l, "since": old, "seen": time.time() - unseen} for k, l in marks.items()}})
    stuck_round({(app, r["downloadId"]): [r] for r in recs})
def queued(): return [p.jobs.get()[2:5] for _ in range(p.jobs.qsize())]

both = [q(1, 5 * G, movieId=1), q(2, 5 * G, movieId=2)]
stuck_run(both, {"D1": 5 * G, "D2": 6 * G})
assert [d[2][-2:] for d in deletes()] == ["/1"] and deletes()[0][3]["removeFromClient"] == deletes()[0][3]["blocklist"] == "true"
assert queued() == [("movie", 1, None)] and "radarr:1" not in p.load_state()["searched"], "re-picked at once, no backoff"
stuck_run(both, {"D1": 5 * G, "D2": 5 * G}); assert len(deletes()) == 2, "all of them, not one at a time"
stuck_run(both, {"D1": 5 * G, "D2": 5 * G}, hours=0.9); assert not deletes(), "not before the hour is up"
stuck_run(both, {"D1": 5 * G, "D2": 5 * G}, hours=8, unseen=8 * 3600); assert not deletes(), "NAS was off: healthy downloads stay"
qbit = None
stuck_run(both, {"D1": 5 * G, "D2": 5 * G}); assert not deletes() and p.load_state()["downloads"] == {}, "VPN down"
qbit = fine
stuck_round({("radarr", r["downloadId"]): [r] for r in both}); assert not deletes(), "clocks restart after an outage"
stuck_run([q(1, 5 * G - 1e7, movieId=1)], {"D1": 5 * G}); assert deletes(), "10 MB in an hour is a stall"
stuck_run([q(1, 5 * G - 1.1e8, movieId=1)], {"D1": 5 * G}); assert not deletes(), "110 MB is slow, not stalled"
stuck_run([q(1, 6.8 * G, size=6.85 * G, movieId=1)], {"D1": 6.857 * G}); assert deletes(), "57 MB of 6.85 GB in an hour = 5 days (real Time Bandits)"
meta = dict(size=0, status="queued", movieId=1, errorMessage="qBittorrent is downloading metadata")
for words in (meta["errorMessage"], "qBittorrent lädt Metadaten herunter"):
    stuck_run([q(1, 0, **{**meta, "errorMessage": words})], {"D1": 0}); assert deletes(), "magnet without metadata, whatever language Sonarr speaks"
stuck_run([q(1, 0, **{**meta, "errorMessage": None})], {"D1": 0}); assert not deletes(), "only waiting for a slot"
stuck_run([q(1, 5 * G, movieId=1)], {"D1": 0}); assert not deletes(), "metadata just arrived"
stuck_run([q(1, 9 * G, movieId=1)], {"D1": 0.2 * G}); assert not deletes(), "checked again and found damaged: it has a lot to do, that is not stuck"
stuck_run([q(1, 5 * G + 1.6e7, movieId=1)], {"D1": 5 * G}); assert deletes(), "one bad piece is no progress"
for state in ("paused", "queued", "completed", "downloadClientUnavailable"):
    stuck_run([q(1, 5 * G, status=state, movieId=1)], {"D1": 5 * G}); assert not deletes(), state
stuck_run([q(1, 0, status="warning", movieId=1)], {"D1": 0}); assert not deletes(), "finished but not imported"
stuck_run([q(1, 5 * G, seriesId=9, seasonNumber=1)], {"D1": 5 * G}, checked=["sonarr:9:1"], app="sonarr")
assert queued() == [("series", 9, [1]), ("up-series", 9, [1])], "a stalled upgrade gets another upgrade"

stuck_run([q(i, 5 * G, seriesId=9, seasonNumber=1) for i in (1, 2, 3)], {"D%d" % i: 5 * G for i in (1, 2, 3)}, app="sonarr")
assert len(deletes()) == 3 and queued() == [("series", 9, [1])], "one season, one job: a second one could grab everything twice"

stuck_run([q(1, 5 * G, movieId=1, protocol="usenet")], {"D1": 5 * G}); assert not deletes(), "not a torrent: nothing here can replace it"
stuck_run([], {"D1": 5 * G}); assert not p.load_state()["downloads"], "gone from the queue"
asked_, old_client = [], p.client; p.client = lambda busy: asked_.append(busy) or qbit; stuck_run([], {}); stuck_run(both, {}); p.client = old_client; assert asked_ == [False, True]

# --- the only copy there is may still finish: it stays, and is looked for again later and later
p.only_copy, waits = real_only, ["Release in queue is of equal or higher preference: WEBDL-1080p"]
def alone(film=(), hours=1.1, marks=None, **answers):
    reset(); old = time.time() - hours * 3600
    data.update({("radarr", "/api/v3/movie/1"): dict(title="M", year=2000, originalLanguage=EN, **dict(film)), **{("radarr", "/api/v3/release"): answers["found"]}})
    p.save_state({"searched": {}, "checked": {}, "downloads": {"radarr:D1": {"left": 5 * G, "since": old, "seen": time.time() - 600, **(marks or {})}}})
    stuck_round({("radarr", "D1"): [q(1, answers.get("left", 5 * G), movieId=1)]}); return bool(deletes())
itself = {**rel("T1", 90, 10, rejections=waits), "infoHash": None}
def no_answer(q): raise OSError("timed out")
for found in ([], [itself], [rel("d1", 90, 10, rejections=waits)], [rel("x", 9, 5, rejections=waits + ["Release is blocklisted"])], [rel("x", 9, 5, langs=("German",), rejections=waits)], no_answer):
    assert not alone(found=found) and p.recent[-1]["result"] == "stalled, but there is no other copy yet", found
assert (m_ := p.load_state()["downloads"]["radarr:D1"])["n"] == 1 and 0 <= time.time() - m_["last"] < 60 and p.now_page()["downloads"][0]["only"] and p.now_page()["downloads"][0]["still"] == 66, "still stuck, and the page can say why it stays"
assert alone(found=[itself, rel("x", 9, 5, rejections=waits)]) and queued() == [("movie", 1, None)], "everything is rejected while it is in the queue: that does not count"
assert alone(found=[], film={"hasFile": True}) and not [c for c in calls if c[2] == "/api/v3/release"], "an upgrade: the old file is still there"
for ago, want in ((5.9, 0), (6.1, 1)):
    alone(found=[], hours=30, marks={"n": 1, "last": time.time() - ago * 3600}); assert len([c for c in calls if c[2] == "/api/v3/release"]) == want, "not every round"
alone(found=[], left=4 * G, marks={"n": 3, "last": 5}); assert "n" not in p.load_state()["downloads"]["radarr:D1"], "it moves again"
def alone_season(found, episodes=4):
    reset(); data.update({("sonarr", "/api/v3/series/9"): dict(title="S", originalLanguage=EN), ("sonarr", "/api/v3/release"): found})
    return p.only_copy("sonarr", [q(1, 5 * G, seriesId=9, seasonNumber=1, episode=dict(id=n, seasonNumber=1, episodeNumber=n)) for n in range(1, episodes + 1)])
single = lambda n: rel("s%d" % n, 5, 1, eps=[n], rejections=waits)
assert alone_season([single(1)]) and not alone_season([single(1), single(2)]) and not alone_season([rel("pack", 5, 9, full=True)]), "a season goes when most of it can be found elsewhere"
assert alone_season([rel("pack", 5, 9, full=True)], 1) and not alone_season([single(1)], 1), "a whole season is not picked for one episode"
p.only_copy = lambda *a: False

# --- a full disk or a missing drive is not the copy's fault
qbit = {**fine, "failed": {"D1"}}
stuck_run([q(1, 5 * G, status="warning", errorMessage="qBittorrent is reporting an error", movieId=1), both[1]], {"D1": 5 * G, "D2": 5 * G})
assert [d[2][-2:] for d in deletes()] == ["/2"] and p.state_of(q(1, 5 * G, status="warning")) == "failed"
qbit = fine; stuck_round({("radarr", "D1"): [both[0]]}); assert not deletes()[1:], "its clock starts once it runs again"

# --- a slow line that many share is not a stall, a dead download on it still is
def line(mbit, n, mb, limit=0, hours=1.05):
    global qbit
    p.fastest, qbit = 0.0, {**fine, "speed": mbit * 125e3, "limit": limit}
    stuck_run([q(i, 2 * G - mb * 1e6, 12 * G, movieId=i) for i in range(n)] + [q(99, 2 * G, 12 * G, movieId=99)], {"D%d" % i: 2 * G for i in [*range(n), 99]}, hours)
    return len(deletes())
assert line(5, 24, 98) == 1 and line(5, 24, 5) == 25, "a full 5 Mbit/s line: 98 MB an hour is a fair part of it, 5 MB is not"
assert line(500, 24, 98) == 25 and line(500, 24, 98, limit=600000) == 1, "a fast line is as strict as ever, one with a limit in qBittorrent is not"
assert line(.1, 1, 10) == 2, "one weak download does not make the line slow"
line(50, 1, 500); qbit = {**fine, "speed": 1e4}; stuck_run([q(i, 2 * G, movieId=i) for i in range(9)], {"D%d" % i: 2 * G + 9e7 for i in range(9)}); assert len(deletes()) == 9, "a slow moment does not make it slow either"
qbit, p.fastest = fine, 0.0

# --- qBittorrent not connected: nothing to watch, and no note about it every round
stuck_run(both, {"D1": 5 * G}); calls.clear(); was_qbit, p.links["qbit"] = p.links["qbit"], {"url": "", "key": ""}
p.replace_stuck({("radarr", "D1"): [both[0]]}); assert not calls and not p.recent[1:]; p.links["qbit"] = was_qbit

class Resp:
    def __init__(self, d): self.d = d
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def read(self, most=None): return p.json.dumps(self.d).encode()
open_url = p.urllib.request.urlopen
for d, want in ((dict(connection_status="connected", dht_nodes=358, dl_info_speed=0), True), (dict(connection_status="firewalled", dht_nodes=0, dl_info_speed=9), True),
                (dict(connection_status="connected", dht_nodes=0, dl_info_speed=0), False), (dict(connection_status="disconnected", dht_nodes=5, dl_info_speed=0), False),
                (dict(connection_status="firewalled", dht_nodes=0, server_state={"total_peer_connections": 3}), True), (dict(connection_status="firewalled", dht_nodes=0, server_state={"total_peer_connections": 0}), False), ([], False)):
    p.urllib.request.urlopen = lambda r, d=d, **k: Resp([{"hash": "ab"}] if r.full_url.endswith("/torrents/info?filter=errored") else d)
    assert real_client() == (want and {"speed": d.get("dl_info_speed", 0), "limit": None, "failed": {"AB"}} or None), d
    assert bool(real_client(False)) == (d != []), "nothing to download: no connections means nothing, no answer still does"
p.urllib.request.urlopen = open_url

# --- packs: not for one missing episode, yes when most of the season is missing
def show(n_have, n_miss):
    reset()
    eps = [dict(id=i, seasonNumber=1, episodeNumber=i, monitored=True, hasFile=i <= n_have, episodeFileId=i if i <= n_have else 0,
                airDateUtc="2020-01-01T00:00:00Z") for i in range(1, n_have + n_miss + 1)]
    data.update({("sonarr", "/api/v3/series/9"): dict(title="S", path="/tv/S", originalLanguage=EN),
                 ("sonarr", "/api/v3/episode"): eps, ("sonarr", "/api/v3/queue/details"): [],
                 ("sonarr", "/api/v3/release"): lambda q: [rel("pack", 50, 20, full=True)] + [rel("ep%d" % i, 5, 1, eps=[i]) for i in range(1, 99)] if "seasonNumber" in q else [rel("ep%s" % q["episodeId"], 5, 1)]})

show(9, 1); p.do_series(9, "t", [1]); assert grabs() == ["ep10"]
show(0, 3); p.do_series(9, "t", [1]); assert grabs() == ["pack"]

# --- what was deleted here gets another copy, also a special or one Sonarr itself does not look for
def special(**kw):
    show(0, 1); data[("sonarr", "/api/v3/episode")][0].update(monitored=False, **kw); p.do_series(9, "t", [kw.get("seasonNumber", 1)]); return grabs()
for kw in ({}, {"seasonNumber": 0, "airDateUtc": None}):
    assert special(**kw) == []; p.replace([("sonarr", [q(1, 5 * G, seriesId=9, episodeId=1, seasonNumber=kw.get("seasonNumber", 1))])], "stalled, deleted and blocked", p.REPLACE)
    assert special(**kw) == ["ep1"] and special(**kw) == [], "once, not forever"

# a season that was deleted: only the episodes Sonarr looks for come back, not the ones that came along
show(0, 10); eps = data[("sonarr", "/api/v3/episode")]
for e in eps: e["monitored"] = e["id"] > 4
p.replace([("sonarr", [q(1, 5 * G, seriesId=9, seasonNumber=1, episodeId=e["id"], episode=e) for e in eps])], "stalled, deleted and blocked", p.REPLACE); calls.clear()
data[("sonarr", "/api/v3/release")] = [rel("s%d" % n, 50, 1, eps=[n]) for n in range(1, 11)]; p.do_series(9, "stalled", [1], "seeders"); assert grabs() == ["s%d" % n for n in range(5, 11)]

# --- specials are searched like the rest when Sonarr looks for them
show(0, 1); data[("sonarr", "/api/v3/episode")][0]["seasonNumber"] = 0; p.do_series(9, "seerr request", [0]); assert grabs() == ["ep1"]

# --- a request for a film that is not out yet waits: what is shared before that is fake
for out, why, want in ((False, "seerr request", []), (True, "seerr request", ["fake"]), (False, "you asked", ["fake"])):
    reset(); data.update({("radarr", "/api/v3/movie/4"): dict(title="M", year=2027, isAvailable=out, originalLanguage=EN), ("radarr", "/api/v3/queue/details"): [], ("radarr", "/api/v3/release"): [rel("fake", 900, 2)]})
    p.do_movie(4, why); assert grabs() == want, (out, why)

# --- no answer at all says nothing about the title: the wait does not get longer
def waited(found, n=2):
    show(0, 2); data.update({(a, "/api/v3/release"): found for a in ("radarr", "sonarr")}); data.update({("radarr", "/api/v3/movie/4"): dict(title="M", year=2000), ("radarr", "/api/v3/queue/details"): []})
    p.save_state({"searched": {k: dict(last=0, n=n) for k in ("radarr:4", "sonarr:9:1") if n}, "downloads": {}, "checked": {}}); p.do_movie(4, "missing"); p.do_series(9, "missing", [1])
    assert all(time.time() - x["last"] < 60 for x in p.load_state()["searched"].values()); return [x["n"] for x in p.load_state()["searched"].values()]
assert waited([]) == [2, 2] and waited([rel("x", 0, 1)]) == [3, 3] and waited([], 0) == [1, 1]

# --- what only waits in a delay profile is picked, what really downloads is not picked twice
for ident, want in ((None, ["ep1"]), ("D", [])):
    show(0, 1); data[("sonarr", "/api/v3/queue/details")] = [dict(episodeId=1, downloadId=ident)]; p.do_series(9, "t", [1]); assert grabs() == want
    reset(); data.update({("radarr", "/api/v3/movie/4"): dict(title="M", year=2000, originalLanguage=EN), ("radarr", "/api/v3/queue/details"): [dict(movieId=4, downloadId=ident)],
                          ("radarr", "/api/v3/release"): [rel("ep1", 50, 5)]}); p.do_movie(4, "t"); assert grabs() == want

# --- few searches: the season search already lists the single episodes
def searches(): return [c[3] for c in calls if c[2] == "/api/v3/release" and c[0] == "GET"]
def season(n_have, n_miss, listed, reason="missing", single=lambda e: []):
    show(n_have, n_miss)
    data[("sonarr", "/api/v3/release")] = lambda q: listed if "seasonNumber" in q else single(q["episodeId"])
    p.do_series(9, reason, [1])
    return grabs()
one = lambda n, seeds, g=1: rel("s%d" % n, seeds, g, eps=[n])
weak, strong = rel("pack", 2, 16, full=True), rel("pack", 12, 16, full=True)
assert season(0, 3, [weak] + [one(n, 50) for n in (1, 2, 3)]) == ["s1", "s2", "s3"] and len(searches()) == 1, "weak pack, healthy episodes"
assert season(0, 3, [strong] + [one(n, 50) for n in (1, 2, 3)]) == ["pack"], "a healthy pack stays first"
assert season(0, 3, [weak, one(1, 50), one(2, 50), one(3, 4)]) == ["pack"], "one weak episode: keep the pack"
assert season(5, 2, [strong, one(6, 50), one(7, 50)]) == ["s6", "s7"] and len(searches()) == 1
assert season(0, 22, []) == [] and len(searches()) == 1 + p.EPISODE_SEARCHES
assert "22 of 22" in p.recent[-1]["result"] and len(p.recent) == 1
season(0, 22, [], "seerr request"); assert len(searches()) == 23, "somebody is waiting for a request: search everything"
show(0, 154); data[("sonarr", "/api/v3/release")] = []
for e in data[("sonarr", "/api/v3/episode")]: e["seasonNumber"] = 1 + e["id"] % 7
p.do_series(9, "seerr request"); assert len(searches()) == 7 + 7 * 4, "but not 161 times for a 7-season show"
def timeout(e): raise TimeoutError("timed out")
assert season(0, 3, [one(1, 50), one(2, 50)], single=timeout) == ["s1", "s2"], "a search that times out loses nothing else"
assert season(3, 1, [], single=lambda e: [one(4, 5)]) == ["s4"] and len(searches()) == 1
assert season(3, 2, [rel("e4e5", 50, 2, eps=[4, 5])]) == ["e4e5"], "a double episode is grabbed once"

# --- one failed grab does not cost the others their turn
def broken(app, method, path, params=None, body=None, timeout=0, only=None):
    r = fake(app, method, path, params, body)
    if method == "POST" and body["guid"] == "s6":
        raise p.urllib.error.HTTPError("u", 409, "Conflict", {}, None)
    return r
p.api = broken
assert season(5, 2, [one(6, 50), rel("s6b", 40, 1, eps=[6]), one(7, 50)]) == ["s6", "s6b", "s7"], "the next best is tried"
assert [r["result"][:11] for r in p.recent] == ["grab failed", "grabbed", "grabbed"]
p.api = fake

# --- background searches wait for one site, and only when its owner says so
stamp = lambda minutes: (p.datetime.now(p.timezone.utc) - p.timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
for who, ago, want in (("Site A (private)", 30, True), ("Site A", 61, False), ("TorrentDownload (Prowlarr)", 5, False)):
    data[("radarr", "/api/v3/log")] = {"records": [dict(message="API Request Limit reached for %s. Disabled for 01:00:00" % who, time=stamp(ago))]}
    data[("sonarr", "/api/v3/log")] = {"records": []}
    p.WAIT_FOR = "Site A"; assert p.site_resting([]) is want, who
    p.WAIT_FOR = ""; assert not p.site_resting([])

# --- upgrades
one_ = lambda n: rel("n%d" % n, 50, 1, eps=[n])
def upgrade(files, recycle="/bin", free=2000):
    show(len(files), 0)
    data.update({("sonarr", "/api/v3/episodefile"): files, ("sonarr", "/api/v3/config/mediamanagement"): {"recycleBin": recycle},
                 ("sonarr", "/api/v3/rootfolder"): [dict(path="/tv", freeSpace=free * G)]})
    p.upgrade_season(9, 1)

upgrade([file(1), file(2)]); assert grabs() == ["pack"]
upgrade([file(1), file(2, 1080)]); assert grabs() == ["ep1"] and len(searches()) == 1, "good episodes are left alone"
upgrade([file(1, 1080), file(2, 1080)]); assert not grabs()
upgrade([file(1), file(2)], recycle=""); assert not grabs()
def upgrade_these(files, found, off=()):
    real_show = globals()["show"]
    def shown(*a): real_show(*a); data[("sonarr", "/api/v3/release")] = found; [e.update(monitored=False) for e in data[("sonarr", "/api/v3/episode")] if e["id"] in off]
    globals()["show"] = shown; upgrade(files); globals()["show"] = real_show; return grabs()
pack_, both_ = rel("pack", 50, 20, full=True), rel("e1e2", 50, 3, res=720, eps=[1, 2])
assert upgrade_these([file(1), file(2)], [pack_], off=(1, 2)) == [] and "sonarr:9:1" in p.load_state()["checked"], "nobody follows it, and it does not hold up the others"
assert upgrade_these([file(1), file(2)], [pack_, one_(1), one_(2)], off=(2,)) == ["n1"], "half of it is followed: no whole season"
assert upgrade_these([file(1), file(2), file(3, 1080)], [both_]) == ["e1e2"], "a double episode is grabbed once"
assert upgrade_these([file(1), file(2, 1080)], [both_]) == [], "and not when it is worse for one of the two"
upgrade([file(1), file(2)], free=290); assert not grabs() and not searches() and not p.load_state()["checked"], "tried again once there is space"

assert p.UPGRADE_HOURS == 0, "upgrades are off until somebody switches them on"
tried, real_season, p.upgrade_season = [], p.upgrade_season, lambda *a: tried.append(a)
for hours, prio, want in ((0, p.REPLACE, 0), (0, p.BACKGROUND, 0), (0, p.HAND, 1), (6, p.REPLACE, 1)):
    tried.clear(); p.UPGRADE_HOURS = hours; p.run_job((prio, 0, "up-series", 9, [1], 0)); assert len(tried) == want, (hours, prio)
p.UPGRADE_HOURS, p.upgrade_season = 6, real_season  # on for the rest of these tests

# --- which upgrade is next: wrong audio first, nothing that is downloading or was checked lately
reset()
data[("radarr", "/api/v3/movie")] = [dict(id=i, path="/m/%d/M" % i, monitored=i != 5, originalLanguage=EN, movieFile=f) for i, f in
                                     ((1, file(res=480)), (2, file(audio="ger")), (3, file(audio="ger")), (4, file(res=1080)), (5, file(audio="ger")))]
data[("sonarr", "/api/v3/series")] = [dict(id=9, path="/tv/S", monitored=True, originalLanguage=EN)]
def ready(app, recycle="/bin", *full): data.update({(app, "/api/v3/config/mediamanagement"): {"recycleBin": recycle}, (app, "/api/v3/rootfolder"): [dict(path=x, freeSpace=None if x in full else 2000 * G) for x in ("/m/1", "/m", "/tv")]})
ready("radarr"); ready("sonarr")
data[("sonarr", "/api/v3/episodefile")] = [file(1, season=2), file(2, season=0)]
assert p.next_upgrade({("radarr", "D"): [dict(movieId=2)]}, [])[2:] == ("up-movie", 3, None)
st = p.load_state(); st["checked"] = {"radarr:%d" % i: time.time() for i in (1, 2, 3)}; p.save_state(st)
assert p.next_upgrade({}, [])[2:] == ("up-series", 9, [2])
assert p.next_upgrade({("sonarr", "D"): [dict(seriesId=9)]}, []) is None
data[("sonarr", "/api/v3/series")][0]["seasons"] = [dict(seasonNumber=2, monitored=False)]; assert p.next_upgrade({}, []) is None, "nobody follows that season"
data[("sonarr", "/api/v3/series")][0]["seasons"][0]["monitored"] = True; assert p.next_upgrade({}, [])[2:] == ("up-series", 9, [2])
st["checked"] = {}; p.save_state(st); data.update({(a, "/api/v3/queue"): {"records": []} for a in ("radarr", "sonarr")})
ready("radarr", "/bin", "/m"); assert p.next_upgrade({}, [])[2:] == ("up-movie", 1, None), "the wrong ones are on a full disk, this one is not"
ready("radarr", ""); assert p.next_upgrade({}, [])[2:] == ("up-series", 9, [2]) and p.now_page()["no_bin"] == ["radarr"], "Radarr has no recycle bin: Sonarr gets its turn, and the page says it"
ready("radarr", "/bin", "/m/1", "/m", "/tv"); p.next_upgrade({}, []); assert p.now_page()["no_bin"] == [] and p.now_page()["low_disk"]
data[("radarr", "/api/v3/movie")][1]["path"] = "/m4k/M"; ready("radarr", "/bin", "/m/1"); assert not p.now_page()["down"] and p.next_upgrade({}, [])[3] == 3, "/m has room, that says nothing about /m4k"
data.update({(a, x): {"records": []} for a in ("radarr", "sonarr") for x in ("/api/v3/wanted/missing", "/api/v3/log")}); p.last_upgrade = time.time(); p.replace_stuck({}); p.jobs.queue.clear()
ready("radarr", ""); p.next_upgrade({}, []); p.remember({"item": "x", "result": "y"}); told_ = len(p.recent); p.tick(); assert not queued() and p.now_page()["no_bin"] == ["radarr"] and len(p.recent) == told_, "said once, not every round"
p.UPGRADE_HOURS = 0; assert not p.now_page()["no_bin"]; p.UPGRADE_HOURS = 6
ready("radarr"); p.tick(); assert queued() and not p.now_page()["no_bin"], "a bin was set: the next round sees it, not only after six hours"

# --- after a stall the most-seeded copy wins, otherwise the median still does
packs = True
def two(q):  # median of 1, 5 and 9 GB is 5, most seeded is 9
    return [rel(n, s, g, full="seasonNumber" in q and packs, eps=[1]) for n, s, g in (("small", 20, 1), ("middle", 15, 5), ("big", 90, 9))]
movie = dict(title="M", year=2000, path="/m/M", originalLanguage=EN)
for prio, want in ((p.REPLACE, "big"), (p.BACKGROUND, "middle")):
    def run(kind, ident, seasons=None):
        calls.clear(); p.run_job((prio, 0, kind, ident, seasons, 0)); return grabs()
    conf = {"/api/v3/config/mediamanagement": {"recycleBin": "/bin"}, "/api/v3/rootfolder": [dict(path="/", freeSpace=2000 * G)]}
    show(0, 3); data[("sonarr", "/api/v3/release")] = two; assert run("series", 9, [1]) == [want]
    show(3, 1); data[("sonarr", "/api/v3/release")] = two; assert run("series", 9, [1]) == [want]
    show(2, 0); data.update({("sonarr", k): v for k, v in conf.items()}); data[("sonarr", "/api/v3/release")] = two
    data[("sonarr", "/api/v3/episodefile")] = [file(1), file(2)]; assert run("up-series", 9, [1]) == [want]
    packs = False
    data[("sonarr", "/api/v3/episodefile")] = [file(1), file(2, 1080)]; assert run("up-series", 9, [1]) == [want]
    packs = True
    data.update({("radarr", k): v for k, v in conf.items()}); data[("radarr", "/api/v3/release")] = two
    data[("radarr", "/api/v3/queue/details")] = []; data[("radarr", "/api/v3/movie/4")] = movie; assert run("movie", 4) == [want]
    data[("radarr", "/api/v3/movie/4")] = {**movie, "hasFile": True, "movieFile": file(1)}; assert run("up-movie", 4) == [want]

# --- missing: backoff, cap, new episodes first, queued ones skipped
assert [p.next_search(dict(last=0, n=n)) / 3600 for n in (1, 2, 3, 5000)] == [6, 12, 24, 24], "years of trying break nothing"
reset()
now = p.datetime.now(p.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
data[("radarr", "/api/v3/wanted/missing")] = {"records": [dict(id=i, isAvailable=i != 3) for i in range(1, 12)]}
data[("sonarr", "/api/v3/wanted/missing")] = {"records": [dict(id=70, seriesId=7, seasonNumber=2, airDateUtc=now), dict(id=71, seriesId=7, seasonNumber=0)]}
st = p.load_state(); st["searched"] = {"radarr:1": dict(last=time.time() - 3600, n=1), "gone": dict(last=0, n=1)}; p.save_state(st)
assert p.queue_missing({("radarr", "D"): [dict(movieId=2)]}, []) == 11
got = [p.jobs.get()[2:5] for _ in range(p.jobs.qsize())]
assert len(got) == p.ITEMS_PER_TICK and got[0] == ("series", 7, [2]) and not {1, 2, 3} & {g[1] for g in got[1:]}, got
assert "gone" not in p.load_state()["searched"]
data[("radarr", "/api/v3/wanted/missing")] = {"records": [dict(id=i, isAvailable=True) for i in (1, 2)]}
data[("sonarr", "/api/v3/wanted/missing")] = {"records": [dict(id=i, seriesId=i, seasonNumber=1, airDateUtc=now) for i in range(70, 90)]}
st = p.load_state(); st["searched"] = {"radarr:1": dict(last=9, n=1), "radarr:2": dict(last=5, n=1)}; p.save_state(st); p.queue_missing({}, [])
assert queued() == [("series", 70, [1]), ("movie", 2, None)], "many new episodes leave a place for the title that waits longest"
data[("sonarr", "/api/v3/wanted/missing")] = {"records": [dict(id=71, seriesId=7, seasonNumber=0)]}; data[("radarr", "/api/v3/wanted/missing")] = {"records": []}
p.queue_missing({}, []); assert queued() == [("series", 7, [0])], "a special"

# --- a Seerr request overtakes background work
reset(); p.put(p.BACKGROUND, "movie", 1); p.put(p.REQUEST, "seerr-movie", 2)
assert p.jobs.get()[2] == "seerr-movie"

# --- the Seerr webhook
def hook(ntype, media, extra=()):
    reset(); return p.handle_seerr(dict(notification_type=ntype, media=media, extra=list(extra))), queued()
assert hook("MEDIA_APPROVED", dict(media_type="tv", tvdbId="5"), [dict(name="Requested Seasons", value="1, 3")]) == ("queued", [("seerr-tv", "5", [1, 3])])
assert hook("MEDIA_AUTO_APPROVED", dict(media_type="movie", tmdbId="7")) == ("queued", [("seerr-movie", "7", None)])
assert hook("MEDIA_AVAILABLE", dict(media_type="movie", tmdbId="7"))[1] == [] and hook("MEDIA_APPROVED", dict(media_type="tv"))[1] == []

# --- /status turns red when no round has finished for two hours
class Page(p.Handler):
    client_address, headers = ("192.168.1.9", 1), {"Host": "192.168.1.5:30360"}
    def __init__(self): self.path = "/status"
    def _send(self, code, obj, *kind, key=""): self.code, self.obj, self.kind, self.key = code, obj, kind, key
ME_IN = {"Cookie": "seedpicker=" + p.sign_in("just a test")}
page = Page(); page.headers = {**page.headers, **ME_IN}; p.last_round = time.time(); page.do_GET(); assert page.code == 200
st = p.load_state(); st["searched"] = {"radarr:1": {}, "radarr:2": {}}; p.save_state(st); page.do_GET(); assert page.obj["retrying"] == 2, "a number, not thousands of titles"
p.last_round -= 7201; page.do_GET(); assert page.code == 503

# --- /imports turns red while a finished download waits for a human
p.WAIT_FOR = "Site A"
def imports(state, **more):
    reset()
    data[("radarr", "/api/v3/queue")] = {"records": []}
    data[("sonarr", "/api/v3/queue")] = {"records": [q(1, 0, status="completed", seriesId=9, seasonNumber=1, trackedDownloadState=state, **more)]}
    data[("radarr", "/api/v3/log")] = {"records": [dict(message="API Request Limit reached for Site A", time=stamp(5))]}
    p.tick(); page.path = "/imports"; page.do_GET(); return page.code, list(p.blocked)
assert imports("importBlocked") == (503, ["t1"]) and imports("importPending") == (200, [])
for state in ("importPending", "downloading"): assert imports(state, trackedDownloadStatus="warning") == (503, ["t1"]), "a fake, or a folder Sonarr cannot see: it never gets added by itself"
assert p.state_of(q(1, 5, trackedDownloadStatus="warning", status="warning")) == "downloading", "only a finished one"
def gone(e): raise OSError("refused")
imports("importBlocked"); data[("sonarr", "/api/v3/queue")] = gone; p.tick(); page.do_GET(); assert page.code == 503, "Sonarr being away solves nothing"
p.WAIT_FOR = ""

# --- the page: the queue in plain facts
reset()
ep = lambda s, n: dict(seasonNumber=s, episodeNumber=n)
sq = lambda id, left, s, n, **kw: q(id, left, seriesId=9, seasonNumber=s, episode=ep(s, n), **kw)
packs = [sq(5, 2 * G, 1, n) for n in (1, 2)]
for r in packs: r["downloadId"] = "PACK"
data.update({("radarr", "/api/v3/queue"): {"records": [q(1, 5 * G, movieId=7)]},
             ("sonarr", "/api/v3/queue"): {"records": packs + [sq(6, 0, 2, 3, status="completed", trackedDownloadState="importBlocked", statusMessages=[dict(title="t", messages=[]), dict(title="f", messages=["Sample"])]),
                                                               sq(7, 0, 2, 4, size=0, status="queued", errorMessage="downloading metadata")]},
             ("radarr", "/api/v3/movie/7"): dict(id=7, title="Dorian Gray", year=2009), ("sonarr", "/api/v3/series/9"): dict(id=9, title="Halo")})
p.names.clear()
t0 = time.time()
p.save_state({"downloads": {"radarr:%s" % data[("radarr", "/api/v3/queue")]["records"][0]["downloadId"]: {"left": 5 * G, "since": t0 - 2400, "seen": t0 - 60}},
              "searched": {"radarr:7": dict(title="Dorian Gray (2009)", last=t0, n=1), "sonarr:9:3": dict(title="Halo S03", last=t0, n=2)}, "checked": {}})
p.remember({"app": "sonarr", "item": "Halo S01 pack", "reason": "stalled", "result": "grabbed", "pick": {"title": "x"}})
v = p.now_page()
assert [(d["title"], d["state"], d["still"], d["why"]) for d in v["downloads"]] == [
    ("Dorian Gray (2009)", "downloading", 40, None), ("Halo", "downloading", 0, "stalled"), ("Halo", "blocked", 0, None), ("Halo", "starting", 0, None)]
assert v["downloads"][1]["episodes"] == [(1, 1), (1, 2)] and [d["says"] for d in v["downloads"]] == ["", "", "Sample", ""]
assert [(x["title"], x["season"], round((x["next"] - t0) / 3600)) for x in v["looking"]] == [("Halo", 3, 12)], "the film is downloading, so it is not looked for"
data[("sonarr", "/api/v3/queue")] = gone
v = p.now_page(); assert v["down"] == ["sonarr"] and len(v["downloads"]) == 1

# --- the page: past downloads and how each ended
ev = lambda did, kind, at, **kw: dict(id=hash((did, kind, at)), downloadId=did, eventType=kind, date="2026-12-%sZ" % at, sourceTitle="rel " + did, movieId=7, data={"size": "2000000000"}, **kw)
data[("sonarr", "/api/v3/queue")] = data[("radarr", "/api/v3/queue")] = {"records": []}
data[("sonarr", "/api/v3/history")] = {"records": []}
data[("radarr", "/api/v3/history")] = {"records": [ev("A", "downloadFolderImported", "20T11:00:00"), ev("B", "downloadFailed", "20T10:00:00"), ev("C", "downloadFailed", "20T09:00:00"),
    ev("D", "grabbed", "20T08:30:00"), ev("A", "grabbed", "20T08:00:00"), ev("B", "grabbed", "20T07:00:00"), ev("C", "grabbed", "20T06:00:00"), ev("A", "downloadFailed", "01T06:00:00")]}
data[("radarr", "/api/v3/history")]["records"].insert(0, dict(ev("E", "grabbed", ""), date=stamp(2)))  # not in the queue yet, and not removed either
p.remember({"app": "radarr", "item": "other name", "result": "stalled, deleted and blocked", "download": "B"})
assert [(d["result"], d["size"]) for d in p.earlier_page()["downloads"]] == [(r, 2000000000) for r in ("finished", "stalled", "failed", "gone")]
data[("radarr", "/api/v3/history/since")] = []
assert p.earlier_page()["downloads"][-1]["end"] is None, "nobody knows when it ended"
calls.clear(); data[("radarr", "/api/v3/history/since")] = [ev("D", "downloadFolderImported", "20T12:00:00")]
v = p.earlier_page()["downloads"]
assert [d["result"] for d in v] == ["finished", "finished", "stalled", "failed"], "what is new is added to what was kept"
asked = [c for c in calls if c[1] == "radarr" and "history" in c[2]]
assert len(asked) == 1 and asked[0][2].endswith("/since") and asked[0][3]["date"] > "2026-12-21", "old rows are never asked for again"

def deleted(e): raise p.urllib.error.HTTPError("u", 404, "Not Found", {}, None)
data[("radarr", "/api/v3/movie/8")] = deleted; calls.clear()
assert p.name("radarr", 8) == p.name("radarr", 8) == "" and len(calls) == 1, "deleted since: asked once"
data[("radarr", "/api/v3/movie/10")] = data[("radarr", "/api/v3/movie/11")] = gone; data[("radarr", "/api/v3/movie/12")] = dict(title="M", year=2000); calls.clear()
assert p.about("radarr", [q(1, 5, movieId=10)])["title"] == "t1" and p.name("radarr", 11) == "" and len(calls) == 1, "one it cannot name shows as the release, and a slow app is waited for once"
p.unnamed["radarr"] = 0; assert p.name("radarr", 10) == "" and p.name("radarr", 12) == "M (2000)" and len(calls) == 2, "the others get their turn first"
p.unnamed.clear(); data[("radarr", "/api/v3/movie/10")] = dict(title="N", year=2001); assert p.name("radarr", 10) == "N (2001)"
with p.past: kept_ = p.load(p.EVENTS_FILE, {}); kept_["radarr"][0]["date"] = "2026-01-01T00:00:00Z"; p.save(p.EVENTS_FILE, kept_)
calls.clear(); p.history("radarr"); assert calls[0][2].endswith("/since"), "a quiet server: asked an hour ago is enough"
p.asked.clear(); calls.clear(); p.history("radarr"); assert calls[0][2] == "/api/v3/history" and calls[0][3]["pageSize"] == 1000, "after a long time away: the newest 1000, not all that happened since"
real_save, p.save = p.save, gone
def full(path, value): raise OSError(28, "No space left on device")
p.save = full; data[("radarr", "/api/v3/history/since")] = [dict(ev("F", "grabbed", ""), date=stamp(1))]
assert p.earlier_page()["down"] == [] and p.now_page()["down"] == []; p.remember({"item": "x", "result": "y"})  # a full disk does not hide the page
p.save = real_save

# --- one app that is away does not stop the other, and what was known about it stays
reset(); data.update({(a, "/api/v3/log"): {"records": []} for a in ("radarr", "sonarr")})
data.update({("radarr", "/api/v3/queue"): {"records": []}, ("sonarr", "/api/v3/queue"): gone, ("sonarr", "/api/v3/wanted/missing"): gone, ("radarr", "/api/v3/wanted/missing"): {"records": [dict(id=5, isAvailable=True)]}})
about_sonarr = {"searched": {"sonarr:9:1": dict(title="Halo S01", last=1, n=3)}, "downloads": {"sonarr:D1": dict(left=5, since=1, seen=2)}, "checked": {}}
p.save_state(about_sonarr); p.last_round = 0; p.last_upgrade = time.time(); p.tick()
assert queued() == [("movie", 5, None)] and p.load_state() == about_sonarr and p.last_round
p.WAIT_FOR = "Site A"; ready("radarr"); ready("sonarr")
for half in ("/api/v3/wanted/missing", "/api/v3/log", "/api/v3/series", "/api/v3/episodefile"):  # the queue answers, this does not
    data.update({("sonarr", x): {"records": []} for x in ("/api/v3/queue", "/api/v3/wanted/missing", "/api/v3/log")})
    data.update({("sonarr", "/api/v3/series"): [dict(id=9, path="/tv/S", monitored=True)], ("sonarr", "/api/v3/episodefile"): [], ("sonarr", half): gone,
                 ("radarr", "/api/v3/movie"): [dict(id=6, path="/m/6/M", monitored=True, originalLanguage=EN, movieFile=file(1))]})
    p.last_upgrade = 0; p.save_state({"searched": {}, "downloads": {}, "checked": {}}); p.tick(); assert queued() == [("movie", 5, None), ("up-movie", 6, None)], half
data[("radarr", "/api/v3/queue")] = data[("sonarr", "/api/v3/queue")] = gone; p.last_round = 0; p.tick(); assert p.last_round == 0 and not queued(), "both away: /status has to turn red"
p.WAIT_FOR = ""

# --- a long list comes in pages
lots = [dict(id=i, isAvailable=True) for i in range(2500)]
data[("radarr", "/api/v3/wanted/missing")] = lambda q: {"records": lots[(q["page"] - 1) * q["pageSize"]:q["page"] * q["pageSize"]]}
reset_data = dict(data); reset(); data.update(reset_data); assert p.queue_missing({}, ["sonarr"]) == 2500 and len(calls) == 3
while not p.jobs.empty(): p.jobs.get()
p.save_state({"searched": {"radarr:%d" % i: dict(title="x", last=i, n=1) for i in range(1, 400)}, "downloads": {}, "checked": {}})
v = p.now_page(); assert len(v["looking"]) == 300 and v["later"] == 99 and v["looking"][0]["id"] == 1

# --- small things that go wrong on somebody else's server
for _ in range(5): p.put(p.HAND, "movie", 1)
p.put(p.BACKGROUND, "movie", 1); assert len(queued()) == 2, "clicking five times is one search"
os.environ["X1"], os.environ["X2"] = "", "0"; assert p.env("X1", 10) == 10 and p.env("X2", 10) == 0 and p.env("X3", 1.5) == 1.5
assert [p.with_http(x) for x in ("radarr:7878", " http://a/ ", "https://b/x", "")] == ["http://radarr:7878", "http://a", "https://b/x", ""]
p.threading.Thread(target=lambda: [p.keep(p.LINKS_FILE, {"a%d" % i: i}) for i in range(40)]).start(); [p.keep(p.LINKS_FILE, {"b%d" % i: i}) for i in range(40)]
for t in p.threading.enumerate(): t is p.threading.current_thread() or t.daemon or t.join()
assert len(p.load(p.LINKS_FILE, {})) == 80, "two clicks at once are both kept"; os.remove(p.LINKS_FILE)
os.chmod(p.STATE_FILE, 0)
try: p.load_state(); assert os.getuid() == 0, "a file it may not read is not an empty file"
except PermissionError: pass
os.chmod(p.STATE_FILE, 0o600)

# --- the login. Whatever is not on the short list is shut, and only the server decides when a first password may be chosen
import hashlib, io as p_io
def send(path, body, host="192.168.1.5:30360", mark="page", **more):
    page.path, raw = path, p.json.dumps(body).encode()
    page.headers = {"Content-Length": str(len(raw)), "Host": host, "X-SeedPicker": mark, **more}
    page.rfile = p_io.BytesIO(raw); page.do_POST(); return page.code
def visit(path, who="192.168.1.9", host="192.168.1.5", me=ME_IN): page.path, page.client_address, page.headers = path, (who, 1), {"Host": host, **me}; page.do_GET(); return page.code
def enter(password, **new): send("/login", {"password": password, **new}); return page.obj.get("why") or {"Cookie": "a=b c; seedpicker=%s; d=" % page.key}
def shut(new, me={}):
    for path in ("/now", "/earlier", "/poster/radarr/1", "/now?x=/status", "/status/../now", "/statuses", "/login", "/login.json", "/nothing"):
        assert visit(path, me=me) == 401 and page.obj == {"error": "sign in first", "new": new}, path
    for body in ({"do": "check"}, {"do": "settings", "set": {"PAUSED": True}, "setup_mode": True}, {"do": "connections"}, {"do": "signout"}, {"do": "connect", "app": "radarr", "url": "http://a", "key": "b"}):
        assert send("/do", body, **me) == 401 and list(page.obj) == ["error"], body
    assert [(visit(x, me=me), page.obj) for x in ("/status", "/imports")] == [(200, {}), (503, {})] and visit("/", me=me) == 200 and p.jobs.empty() and not p.PAUSED, "a monitor only learns whether all is well"
    return True
empty = {**{(a, "/api/v3/queue"): {"records": []} for a in ("radarr", "sonarr")}, **{(a, "/api/v3/history" + x): y for a in ("radarr", "sonarr") for x, y in (("", {"records": []}), ("/since", []))}}
reset(); data.update(empty); p.last_round = time.time(); p.blocked, was_login, p.login, real_save = ["t1"], p.login, {}, p.save
assert p.scramble("x", "") == hashlib.scrypt(b"x", salt=b"", n=16384, r=8, p=5).hex(), "slow and big on purpose"
slow, p.scramble = p.scramble, lambda word, salt: hashlib.sha256((word + salt).encode()).hexdigest()  # only here
def nowhere(*a): raise OSError("disk full")
assert shut(True) and "8 characters" in enter("1234567") and not p.login
p.save = nowhere; assert "may be full" in enter("first password") and not p.login and shut(True), "not kept, so not chosen"; p.save = real_save
assert send("/login", {"password": "first password"}, mark=None) == send("/login", {"password": "first password"}, host="evil.example.com") == 403 and send("/login", {}) == send("/login", {"password": 7}) == send("/login", [1]) == 400 and not p.login
deep = p.json.loads; p.json.loads = lambda t: deep("[" * 200000); assert send("/login", {}) == 400; p.json.loads = deep  # a message of nothing but brackets
phone = enter("first password"); text = open(p.LOGIN_FILE).read()
assert "first password" not in text and len(page.key) == 43 and page.key not in text and os.stat(p.LOGIN_FILE).st_mode & 0o777 == 0o600, "who reads the file is still not in"
assert shut(False) and shut(False, {"Cookie": "seedpicker="}) and shut(False, {"Cookie": "seedpicker=" + "A" * 43, "X-Forwarded-For": "127.0.0.1"}) and visit("/now", me=phone) == 200
assert visit("/status", me=phone) == 200 and "recent" in page.obj and visit("/imports", me=phone) == 503 and page.obj == {"blocked": ["t1"]}
said = []; ear = type("Ear", (p.logging.Handler,), {"emit": lambda self, r: said.append(r.getMessage())})(); p.log.addHandler(ear); p.log.setLevel("INFO")
assert "not the password" in enter("a stranger's", new="a stranger's", setup_mode=True) and open(p.LOGIN_FILE).read() == text, "nobody chooses a second first password"
assert [("not" in enter("guess"), "minute" in enter("guess")) for _ in range(4)][-1] == (False, True) and "minute" in enter("first password") and visit("/now", me=phone) == 200, "five tries, whoever is in stays in"
assert said == ["wrong password from 192.168.1.9"] * 5, "the log says where a guess came from, and a flood of guesses fills no log"
p.wrong[:] = [t - 61 for t in p.wrong]; p.save = nowhere; tv = enter("first password"); assert visit("/now", me=tv) == 200, "a full disk is a reason to look at the page"; p.save = real_save
assert "8 characters" in enter("first password", new="1234567") and visit("/now", me=tv) == 200
new = enter("first password", new="second password"); assert shut(False, tv) and shut(False, phone) and visit("/now", me=new) == 200 and "not" in enter("first password"), "a new password signs the others out"
assert {"signed in from 192.168.1.9", "new password chosen from 192.168.1.9"} <= set(said), "and who came in"; p.log.removeHandler(ear); p.log.setLevel(0)
p.login = p.read_login(); assert visit("/now", me=new) == 200, "a restart does not"
p.login["sessions"] = {k: 1 for k in p.login["sessions"]}; assert shut(False, new), "after a month"
all_ = [enter("second password") for _ in range(25)]; assert len(p.load(p.LOGIN_FILE, {})["sessions"]) == 20 and visit("/now", me=all_[-1]) == 200 != visit("/now", me=all_[0])
assert send("/do", {"do": "signout"}, **all_[-1]) == 200 and shut(False, all_[-1]); p.login = p.read_login(); assert shut(False, all_[-2]), "on every device, for good"
for bad in ("", "{broken", "[]", '{"salt": "", "sessions": {}}', '{"salt": "", "hash": "", "sessions": 7}'):
    open(p.LOGIN_FILE, "w").write(bad); p.login = p.read_login(); p.wrong.clear(); assert shut(False) and "not" in enter("a stranger's") and "not" in enter("", new="a stranger's"), "a damaged file lets nobody in: " + bad
os.remove(p.LOGIN_FILE); assert p.read_login() == {}, "how the owner starts over"
p.blocked, p.login, p.scramble = [], was_login, slow; p.wrong.clear()

# --- the page: clicks
def click(body, **more): return send("/do", body, **more, **ME_IN)
reset()
assert click({"do": "check"}, mark=None) == click({"do": "check"}, host="evil.example.com") == 403 and p.jobs.empty(), "another website"
assert p.at_home("localhost:1") and p.at_home("[::1]:1") and p.at_home("nas.local") and p.at_home("nas.home") and p.at_home("100.100.1.1") and not p.at_home("8.8.8.8:1") and not p.at_home("") and not p.at_home("a.b.com")
t0 = time.time(); assert not p.at_home("a" * 60000 + "!") and time.time() - t0 < .5, "a very long name costs nothing"
assert not any(map(p.at_home, ("134744072", "0x8080808", "8.8.2056", "a.com\\.local", "a.com%2f.lan", "a.com/.lan"))) and all(map(p.at_home, ("my-nas", "nas_2:80", "x.home.arpa", "[fd00::1]:80")))
data.update(empty)
real_raw, p.raw = p.raw, lambda *a, **kw: b"jpg"  # a poster
for path in ("/now", "/earlier", "/status", "/imports", "/poster/radarr/1", "/now?x", "/nothing"):
    assert visit(path) != 403 == visit(path, host="a.b.com") == visit(path, host="8.8.8.8") == visit(path, "8.8.8.8") == visit(path, host="") and page.obj == {"error": "only at home"}, path
    p.PAGE_HOST = "a.b.com"; assert visit(path, host="a.b.com") != 403 == visit(path, "8.8.8.8", "a.b.com"); p.PAGE_HOST = ""
assert visit("/poster/radarr/1") == 200 and page.kind[1].startswith("private"), "no proxy keeps it for the next visitor"
p.raw = real_raw; assert visit("/", "8.8.8.8", "a.b.com") == 200, "the page itself says why it is empty"
assert click({"do": "check"}) == 403 and p.jobs.empty(), "a button pressed from the internet"; page.client_address = ("192.168.1.9", 1)
for bad in ({"do": "x"}, {"do": "settings", "set": {"STUCK_HOURS": 0}}, {"do": "settings", "set": {"TOKEN": "x"}}, {"do": "settings", "set": {"SPOKEN": []}},
            {"do": "swap", "app": "qbit", "download": "a"}, {"do": "search", "app": "sonarr", "id": 9}, [1]):
    assert click(bad) == 400, bad
assert p.jobs.empty() and p.STUCK_HOURS == 1
was = {k: getattr(p, k) for k in [*p.SETTINGS, "SPOKEN"]}
assert click({"do": "settings", "set": {"STUCK_HOURS": 3, "SPOKEN": ["French"]}}) == 200
assert p.STUCK_HOURS == 3 and p.choose([fr])[0] and p.load(p.SETTINGS_FILE, {})["SPOKEN"] == ["French"]
p.save = full; assert click({"do": "settings", "set": {"STUCK_HOURS": 6}}) == 400 and p.STUCK_HOURS == 3, "a full disk: it did not work, so nothing has changed"; p.save = real_save

# --- paused: nothing is deleted, searched or replaced on its own, a click still works
assert click({"do": "settings", "set": {"PAUSED": True}}) == 200
data[("sonarr", "/api/v3/queue")] = data[("radarr", "/api/v3/queue")] = {"records": []}
p.tick(); assert p.jobs.empty() and not [c for c in calls if c[0] != "GET"]
p.run_job((p.BACKGROUND, 0, "movie", 7, None, 0)); assert not grabs()
data[("radarr", "/api/v3/queue")] = {"records": [q(3, 5 * G, movieId=7)]}
did = data[("radarr", "/api/v3/queue")]["records"][0]["downloadId"]
assert click({"do": "swap", "app": "radarr", "download": did}) == 200; p.run_job(p.jobs.get())
assert len(deletes()) == 1 and p.recent[-1]["result"] == "swapped by you" and p.jobs.get()[:1] == (p.HAND,)
assert click({"do": "swap", "app": "radarr", "download": "gone"}) == 200; p.run_job(p.jobs.get()); assert len(deletes()) == 1, "it finished in the meantime"
assert click({"do": "settings", "set": {"PAUSED": False}}) == 200 and p.jobs.get()[2] == "tick", "starts again at once"

# --- how long to share: qBittorrent hears it first, and only ever stops a download (the importing app deletes it)
sent, real = [], p.urllib.request.urlopen
def qbit(r, timeout):
    if not r.data: return p_io.BytesIO(b'{"max_seeding_time_enabled": true, "max_seeding_time": 20160, "max_ratio_act": 1}')
    sent.append((r.full_url, p.json.loads(p.urllib.parse.parse_qs(r.data.decode())["json"][0]))); return p_io.BytesIO()
p.urllib.request.urlopen = qbit
share = lambda days: click({"do": "settings", "set": {"SHARE_DAYS": days}})
assert p.SHARE_DAYS == 0 and share(3) == 200 and p.SHARE_DAYS == 3 == p.load(p.SETTINGS_FILE, {})["SHARE_DAYS"]
assert sent == [("http://qbit/api/v2/app/setPreferences", {"max_seeding_time_enabled": True, "max_seeding_time": 4320, "max_ratio_act": 0})]
assert share(1) == share([3]) == 400 and len(sent) == 1, "too short for a private site, or nonsense: nothing is sent"
p.save = full; assert share(7) == 400 and len(sent) == 1 and p.SHARE_DAYS == 3; p.save = real_save
assert share(0) == 200 and sent[-1][1]["max_seeding_time_enabled"] is False
def down(*a, **kw): raise OSError("refused")
p.urllib.request.urlopen = down
assert share(7) == 400 and p.SHARE_DAYS == 0, "qBittorrent is down: the page must not say it is set"
p.urllib.request.urlopen = lambda r, timeout: p_io.BytesIO(bytes(3 << 20))
assert len(p.raw("radarr", "GET", "/", link={"url": "http://tried", "key": ""})) == 1 << 20 < len(p.raw("radarr", "GET", "/")), "an address that is only tried may answer without end, a connected app may send a whole library"
p.urllib.request.urlopen = real
for k, x in was.items(): setattr(p, k, x)

# --- connections: tested and set up first, kept after, and a key never comes back out
reset(); p.api = real_api
fakes = {n: fake_apps.App(n) for n in fake_apps.START}
R, S, seerr, Q = fakes["radarr"], fakes["sonarr"], fakes["seerr"], fakes["qbit"]
me = p.Server(("127.0.0.1", 0), p.Handler); p.threading.Thread(target=me.serve_forever, daemon=True).start()
ME, KEY = "http://127.0.0.1:%s" % me.server_port, fake_apps.KEY
def connect(app, url, key=KEY, me=ME, **more):
    assert click({"do": "connect", "app": app, "url": url, "key": key, "me": me, **more}) == 200
    assert KEY not in p.json.dumps(page.obj)
    return page.obj.get("why", "ok")
def kept(): return p.load(p.LINKS_FILE, {})
was_links, p.links = p.links, {a: {"url": "", "key": ""} for a in p.NAMES}
page.path = "/now"; page.do_GET(); assert page.code == 200 and page.obj["connected"] == [] == page.obj["down"], "a first start shows a page, not an error"
p.tick(); assert p.jobs.empty()
def headers(path, body=None, **more): return p.urllib.request.urlopen(p.urllib.request.Request(ME + path, body, {**ME_IN, "X-SeedPicker": "page", **more})).headers
assert headers("/now")["Cross-Origin-Resource-Policy"] == "same-origin" and headers("/icon-192.png")["Cross-Origin-Resource-Policy"] is None, "other websites get no posters, a dashboard gets the icon"
rules = headers("/")["Content-Security-Policy"]; assert rules.count("'sha256-") == 2 and "script-src 'sha256-" in rules and "script-src 'none'" in headers("/now")["Content-Security-Policy"], "no script but the page's own ever runs"
for origin, end in (("http://a", "SameSite=Strict"), ("https://a", "SameSite=Strict; Secure")):
    made = headers("/login", b'{"password": "just a test"}', Origin=origin)["Set-Cookie"]; assert made.startswith("seedpicker=") and made.endswith("; Path=/; Max-Age=2592000; HttpOnly; " + end), made
# it finds them itself, by what they show and not only by their port, and looks nowhere but at home
import socket, contextlib, struct
# a flood of connections that say nothing: no more than 100 at once, and it answers again as soon as they are gone
many = [socket.create_connection(("127.0.0.1", me.server_port)) for _ in range(140)]; [s.send(b"G") for s in many]; time.sleep(.3); assert p.threading.active_count() <= 101
with contextlib.redirect_stderr(p_io.StringIO()) as noise:
    for s in many:
        with contextlib.suppress(OSError): s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))  # hangs up in the middle, not politely. The ones over 100 are shut already
        s.close()
    time.sleep(.3)
assert headers("/status")["Content-Length"] and not noise.getvalue(), "and the ones that hang up fill no log"
def told(host=""): assert click({"do": "connections", "host": host}) == 200 and KEY not in p.json.dumps(page.obj); return page.obj["connections"]
def found(host="127.0.0.1"): return [c["found"] for c in told(host).values()]
names_asked = []
def lookup(name, *a, **kw):  # no question leaves this computer
    names_asked.append(name)
    if name not in ("127.0.0.1", "localhost"): raise socket.gaierror("no such name")
    return real_lookup(name, *a, **kw)
real_lookup, socket.getaddrinfo, usual = socket.getaddrinfo, lookup, p.USUAL
p.USUAL = {a: (*u[:2], 9, fakes[a].server_port) for a, u in usual.items()}
assert found() == [fakes[a].url for a in p.NAMES] and not {x[2] for f in fakes.values() for x in f.seen} - {None}
R.seen.clear(); assert found("evil.example.com") == [""] * 4 and not R.seen and "evil.example.com" not in names_asked
assert found("127.0.0.1:%s/login?" % R.server_port) == [""] * 4 and not R.seen, "a name or a number and nothing after it, or the search could be sent to any door at home"
p.USUAL = {a: (*u[:2], me.server_port, S.server_port) for a, u in usual.items()}; assert found() == ["", S.url, "", ""], "SeedPicker itself or another app is not taken for it"
p.USUAL = usual
assert connect("radarr", S.url) == "That is Sonarr, not Radarr."
assert "not accepted" in connect("radarr", R.url, "wrong") and "Fill in the API key" in connect("radarr", R.url, "") and "strange" in connect("radarr", R.url, "a\r\nHost: b")
for nonsense in ("", "ftp://x", "http://", "a b", "http://x:99999", "http://u:p@x", "http://x/?a=b"):
    assert "not an address" in connect("radarr", nonsense), nonsense
assert "localhost is itself" in connect("radarr", "localhost:9")
for R.mode, words in (("broken", "starting"), ("html", "not Radarr"), ("moved", "leads on")):
    assert words in connect("radarr", R.url), R.mode
S.seen.clear(); R.to = S.url + "/api/v3/system/status"; connect("radarr", R.url); assert not S.seen, "a key does not follow a redirect"
R.mode = ""; assert kept() == {} and R.has["indexer"]["rssSyncInterval"] == 60, "nothing that failed is kept or changed"
p.save = full; assert "disk" in connect("radarr", R.url) and R.has["indexer"]["rssSyncInterval"] == 60, "what cannot be kept is not started"; p.save = real_save
assert connect("radarr", " " + R.url[7:] + "/ ", " " + KEY + "\n") == "ok" and kept() == {"radarr": {"url": R.url, "key": KEY}}
assert os.stat(p.LINKS_FILE).st_mode & 0o77 == 0, "only SeedPicker may read the keys"
assert R.has == {"indexer": {"id": 1, "rssSyncInterval": 0, "other": 5}, "downloadclient": {"id": 1, "autoRedownloadFailed": False}, "mediamanagement": fake_apps.BIN}
def before(app, section, url): return p.load(p.BEFORE_FILE, {}).get("%s/%s %s" % (app, section, url))
assert before("radarr", "indexer", R.url) == {"rssSyncInterval": 60} and before("radarr", "downloadclient", R.url) == {"autoRedownloadFailed": True}
p.run_job(p.jobs.get()); assert queued() == [("tick", None, None)] and p.connected() == ["radarr"]; p.tick()  # one of the two is enough
assert connect("sonarr", S.url) == "ok" and not [x for x in S.seen if x[0] == "PUT"], "nothing to change"
# the saved key stays with its address
other = fake_apps.App("radarr", key="f" * 32)
assert "never sent to a new address" in connect("radarr", other.url, "") and {x[2] for x in other.seen} == {None}
assert connect("radarr", R.url, "") == "ok" and p.links["radarr"]["key"] == KEY
# a new address is another library: nothing kept or queued for the old one is used
reset(); p.names[("radarr", 1)] = "x"; p.save(p.EVENTS_FILE, {"radarr": [1], "sonarr": [2]})
p.save_state({"searched": {"radarr:1": {}, "sonarr:1:1": {}}, "downloads": {}, "checked": {"radarr:1": 5}}); p.put(p.BACKGROUND, "movie", 1); p.put(p.REPLACE, "swap", ("radarr", "D"))
p.put(p.REPLACE, "swap", ("sonarr", "D")); p.put(p.BACKGROUND, "series", 9, [1]); p.put(p.REQUEST, "seerr-movie", 7)
assert connect("radarr", other.url, other.key) == "ok"; p.put(p.HAND, "moved", "sonarr"); p.run_job(p.jobs.get())
assert queued() == [("moved", "sonarr", None), ("seerr-movie", 7, None), ("tick", None, None), ("swap", ("sonarr", "D"), None), ("series", 9, [1])], "what the other app and a request wait for stays"
assert not p.names and p.load(p.EVENTS_FILE, {}) == {"sonarr": [2]}
assert p.load_state() == {"searched": {"sonarr:1:1": {}}, "downloads": {}, "checked": {}}
assert connect("radarr", R.url) == "ok"
# qBittorrent: more room, never less
Q.mode = "login"; assert "needs an API key" in connect("qbit", Q.url, "") and "not accepted" in connect("qbit", Q.url, "wrong"); Q.mode = "html"; assert "not qBittorrent" in connect("qbit", Q.url, ""); Q.mode = ""
own = {k: Q.has[k] for k in ("max_seeding_time_enabled", "max_seeding_time", "max_ratio_act")}
assert connect("qbit", Q.url, "") == "ok" and Q.has == {"max_active_downloads": 24, "max_active_uploads": -1, "max_active_torrents": -1, "save_path": "/x", **own}
for had in (50, -1): Q.has["max_active_downloads"] = had; assert connect("qbit", Q.url, "") == "ok" and Q.has["max_active_downloads"] == had
# or with a login: its own API key, which goes nowhere else either
Q.mode, Q.has["max_active_downloads"] = "login", 3; assert connect("qbit", Q.url) == connect("qbit", Q.url, "") == "ok" and Q.has["max_active_downloads"] == 24 and kept()["qbit"]["key"] == KEY
p.share(3, p.links["qbit"]); p.share(7, p.links["qbit"]); assert Q.has["max_seeding_time"] == 10080 and before("qbit", "sharing", Q.url) == own and p.client() is not None
p.SHARE_DAYS = 3; Q2 = fake_apps.App("qbit"); assert connect("qbit", Q2.url, "") == "ok" and {x[2] for x in Q2.seen} == {None} and Q2.has["max_seeding_time"] == 4320, "another qBittorrent hears it too"; p.SHARE_DAYS = 0; Q.mode = ""; assert connect("qbit", Q.url, "") == "ok"
# Seerr: it has to reach SeedPicker before anything is changed, and what it told somebody else is not lost by accident
p.TOKEN = ""
assert "cannot reach SeedPicker" in connect("seerr", seerr.url, me="http://127.0.0.1:9") and not seerr.has["webhook"]["enabled"] and "seerr" not in kept()
seerr.has["webhook"].update(enabled=True); seerr.has["webhook"]["options"]["webhookUrl"] = "http://other:8123/hook"
assert "tells other:8123" in connect("seerr", seerr.url) and page.obj["taken"] and "other" in seerr.has["webhook"]["options"]["webhookUrl"]
seerr.has["webhook"]["options"]["webhookUrl"] = "http://me:secret@other:8123/hook"; assert "tells other:8123" in connect("seerr", seerr.url) and "secret" not in page.obj["why"]
for out in ("http://8.8.8.8", "https://a.b.com"): seerr.seen.clear(); assert "at home" in connect("seerr", seerr.url, me=out, replace=True) and {x[0] for x in seerr.seen} == {"GET"}, "requests are not sent to the internet"
assert connect("seerr", seerr.url, replace=True) == "ok" and connect("seerr", seerr.url) == "ok", "the second time it is ours"
hook = seerr.has["webhook"]
assert hook["enabled"] and hook["types"] == 132 and hook["options"]["webhookUrl"] == ME + "/seerr" and hook["options"]["authHeader"] == p.TOKEN == kept()["token"] and len(p.TOKEN) == 32
assert "other" in before("seerr", "webhook", seerr.url)["options"]["webhookUrl"] and before("seerr", "radarr", seerr.url) == [0]
assert [x["preventSearch"] for x in seerr.has["radarr"]] == [True, False] and seerr.has["radarr"][0]["name"] == "Films", "the 4K server is not connected here, so Seerr goes on searching in it"
def request(token):  # what Seerr makes of the template when somebody asks for a film
    body = hook["options"]["jsonPayload"]
    for k, v in {"notification_type": "MEDIA_APPROVED", "media_type": "movie", "media_tmdbid": "7", "media_tvdbid": "", "media": "media", "extra": "extra"}.items(): body = body.replace("{{%s}}" % k, v)
    page.path, page.headers, page.rfile = "/seerr", {"Content-Length": str(len(body)), "Authorization": token}, p_io.BytesIO(body.encode()); page.do_POST(); return page.code
while not p.jobs.empty(): p.jobs.get()
tok, p.TOKEN = p.TOKEN, ""; assert request("") == request("no") == 401 and p.jobs.empty(), "before Seerr is connected nobody is let in"; p.TOKEN = tok
assert request("no") == 401 and p.jobs.empty() and request(p.TOKEN) == 200 and p.jobs.get()[2:4] == ("seerr-movie", "7")
# what the page is told
assert told() == {a: {"url": f.url, "key": a != "qbit", "found": ""} for a, f in fakes.items()}
hook["enabled"], R.mode = False, "broken"; t = told(); assert "no longer tells" in t["seerr"]["why"] and "error" in t["radarr"]["why"] and "why" not in t["sonarr"]
assert click({"do": "connect", "app": "plex", "url": "x"}) == click({"do": "connect", "app": "radarr", "url": 5}) == 400
R.mode, p.DRY_RUN, R.has["indexer"]["rssSyncInterval"] = "", True, 60
assert connect("radarr", R.url) == "ok" and R.has["indexer"]["rssSyncInterval"] == 60, "test mode leaves Radarr alone"
p.DRY_RUN = False
# undo: every server gets back what it had itself, also after it got another address
import runpy, sys, contextlib
def undo(arg="--undo"):
    sys.argv = ["arr_settings.py", arg]
    with contextlib.redirect_stdout(p_io.StringIO()) as said: runpy.run_path(os.path.join(p.HERE, "arr_settings.py"))
    assert "NOT" not in said.getvalue()
def every_(app): return app.has["indexer"]["rssSyncInterval"]
other.has["indexer"]["rssSyncInterval"] = 15; other.has["downloadclient"]["autoRedownloadFailed"] = True; os.remove(p.BEFORE_FILE); R.has["indexer"]["rssSyncInterval"] = 60
assert connect("radarr", R.url) == connect("radarr", other.url, other.key) == "ok" and every_(other) == 0; undo(); assert every_(other) == 15 and every_(R) == 0
renamed = R.url.replace("127.0.0.1", "localhost"); assert connect("radarr", R.url) == "ok"
undo("/data/old/"); assert R.has["mediamanagement"] == {"id": 1, "recycleBin": "/data/old/radarr", "recycleBinCleanupDays": 14}
assert connect("radarr", renamed) == "ok"; undo(); assert every_(R) == 60 and R.has["mediamanagement"] == fake_apps.BIN, "the recycle bin too, though it was set at the old address"
hook.update(enabled=True); hook["options"]["webhookUrl"] = "http://other:8123/hook"; Q.has.update(max_active_downloads=3, max_active_uploads=3, **own)
seerr.has["radarr"][0]["preventSearch"] = False
assert connect("seerr", seerr.url, replace=True) == connect("qbit", Q.url, "") == "ok" and seerr.has["radarr"][0]["preventSearch"] and Q.has["max_active_downloads"] == 24
p.share(3, p.links["qbit"]); assert {k: Q.has[k] for k in own} != own
undo(); assert {k: Q.has[k] for k in own} == own; assert "other" in seerr.has["webhook"]["options"]["webhookUrl"] and [x["preventSearch"] for x in seerr.has["radarr"]] == [False, False] and Q.has["max_active_downloads"] == 3
# a server added to Seerr later is noted down too, and one app that is off does not keep the others from getting theirs back
assert connect("seerr", seerr.url, replace=True) == "ok"; seerr.has["radarr"][1]["apiKey"] = KEY; assert connect("seerr", seerr.url) == "ok"
assert before("seerr", "radarr", seerr.url) == [0, 1] and [x["preventSearch"] for x in seerr.has["radarr"]] == [True, True]
R.mode = "broken"
try: undo(); assert False, "it has to say that something is left"
except SystemExit as e: assert "Radarr" in str(e) and "Seerr" not in str(e) and "before you remove SeedPicker" in str(e)
R.mode = ""; assert [x["preventSearch"] for x in seerr.has["radarr"]] == [False, False]; undo(); seerr.has["radarr"][1]["apiKey"] = "4k"
# one button connects whatever needs no key, and one key the rest
def fresh(*still): p.links = {a: p.links[a] if a in still else {"url": "", "key": ""} for a in p.NAMES}; [f.seen.clear() for f in fakes.values()]
def rest(host="127.0.0.1", **more): assert click({"do": "connect", "rest": True, "host": host, "me": ME, **more}) == 200 and page.obj["ok"] and KEY not in p.json.dumps(page.obj); return [a for a in p.NAMES if p.links[a]["url"]]
p.USUAL = {a: (*u[:2], fakes[a].server_port) for a, u in usual.items()}
films, shows = seerr.has["radarr"][0], seerr.has["sonarr"][0]; films["port"], shows["port"] = R.server_port, S.server_port; seerr.has["radarr"].reverse()
fresh(); assert rest() == ["qbit"] and not {x[2] for f in fakes.values() for x in f.seen} - {None}, "with a login they keep their keys"
fresh(); R.mode = "open"; assert rest() == ["radarr", "qbit"] and p.links["radarr"] == kept()["radarr"] == {"url": R.url, "key": KEY}; R.mode = ""
typed = {"app": "seerr", "url": seerr.url, "key": KEY, "replace": True}
fresh(); assert rest(**typed) == list(p.NAMES) and p.links["radarr"]["url"] == R.url and p.links["sonarr"] == {"url": S.url, "key": KEY}, "by the address Seerr has, or where it was found"
assert every_(R) == every_(S) == 0 and Q.has["max_active_downloads"] == 24
fresh(); assert connect("radarr", other.url, other.key) == "ok" and rest(**typed) == list(p.NAMES) and p.links["radarr"]["url"] == other.url, "what is connected stays as it is"
fresh("seerr"); assert rest(**{**typed, "key": ""}) == ["qbit", "seerr"] and {x[2] for x in R.seen + S.seen} == {None}, "a saved key opens nothing else"
fresh(); names_asked.clear(); assert rest("evil.example.com") == [] and "evil.example.com" not in names_asked
fresh(); assert connect("sonarr", S.url) == "ok" and click({"do": "connect", **typed, "me": ME, "host": "127.0.0.1"}) == 200 and not p.links["radarr"]["url"], "only when asked to"
S.has["clients"] = [{"implementation": "Sabnzbd", "fields": []}, {"implementation": "QBittorrent", "fields": [{"name": "host", "value": "127.0.0.1"}, {"name": "port", "value": Q.server_port}, {"name": "useSsl"}, {"name": "urlBase"}]}]
fresh("sonarr"); assert rest("") == ["sonarr", "qbit"] and p.links["qbit"]["url"] == Q.url, "Sonarr knows where qBittorrent is"
S.has["clients"] = [{"implementation": "QBittorrent", "fields": []}]; fresh("sonarr"); assert rest() == ["sonarr", "qbit"], "an odd answer stops nothing"
# a proxy that Docker is set up with gets nothing, a line break in a key neither breaks nor shows it, and the page's own name may be a whole address
code = "import picker as p; print([p.PAGE_HOST, p.links['radarr']['key']] + [x.proxies for x in p.urllib.request._opener.handlers if hasattr(x, 'proxies')])"
import subprocess
assert subprocess.run([sys.executable, "-B", "-c", code], cwd=p.HERE, capture_output=True, text=True, env={**os.environ, "DATA_DIR": "/nowhere", "http_proxy": "http://127.0.0.1:9", "RADARR_KEY": "abc\n", "PAGE_HOST": "https://Seed.Example.com:443/"}).stdout == "['seed.example.com', 'abc']\n"
p.api, p.links, p.USUAL, socket.getaddrinfo = fake, was_links, usual, real_lookup

# --- answers that are cut off, or a page instead of data
for reply, why in ((b"HTTP/1.1 200 OK\r\nContent-Length: 99\r\n\r\n{", "halfway"), (b"", "halfway"), (b"HTTP/1.1 200 OK\r\nContent-Length: 6\r\n\r\n<html>", "else than data")):
    s = socket.create_server(("127.0.0.1", 0))
    def answer(s=s, reply=reply):
        c = s.accept()[0]; c.recv(9999); c.sendall(reply); c.close()
    p.threading.Thread(target=answer).start()
    p.links["radarr"], was = {"url": "http://127.0.0.1:%d" % s.getsockname()[1], "key": ""}, p.links["radarr"]  # connected: only then is the whole answer read
    try: real_api("radarr", "GET", "/x"); assert False
    except OSError as exc: assert why in str(exc), exc
    p.links["radarr"] = was
page.path, page.headers = "/seerr", {"Content-Length": "3", "Authorization": p.TOKEN}
page.rfile = p_io.BytesIO(b"[1]"); page.do_POST(); assert page.code == 400

# --- history survives a restart, and a repeated notice is one line
reset()
for _ in range(3): p.remember({"item": "Site A", "result": "hourly limit reached"})
assert len(p.recent) == 1 == len(p.load(p.HISTORY_FILE, []))
# --- every file the page links to is there to be served (the icons come from icons/make.sh)
for path in p.FILES:
    assert os.path.isfile(os.path.join(p.HERE, path[1:] or "page.html")), "run icons/make.sh: no %s" % path
    page.path = path; page.do_GET(); assert page.code == 200 and len(page.obj) > 100
page_html = open(os.path.join(p.HERE, "page.html")).read()
import re, json
assert set(re.findall(r'(?:href|src)="(/[^"?]+)[^"]*"', page_html)) <= set(p.FILES)
assert all(i["src"].split("?")[0] in p.FILES for i in json.load(open(os.path.join(p.HERE, "site.webmanifest")))["icons"])
print("all good")
