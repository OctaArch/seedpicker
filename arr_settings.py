"""Connecting an app on the page already sets what SeedPicker relies on. This adds the recycle bin for swapped files,
which needs a path on your own server, or puts everything back as it was:
  docker exec seedpicker python arr_settings.py /path/to/recycle/folder | --undo"""
import sys
import picker as p

if len(sys.argv) != 2:
    sys.exit(__doc__)
before = p.load(p.BEFORE_FILE, {})
def had(app):  # of the server that is connected now, not of an earlier one
    return {k.split("/", 1)[1].rsplit(" ", 1)[0]: v for k, v in before.items() if k.startswith(app + "/") and k.endswith(" " + p.links[app]["url"])}
for app in p.connected():
    if sys.argv[1] != "--undo":
        cfg = p.api(app, "GET", "/api/v3/config/mediamanagement")
        p.keep_before(app, p.links[app], "mediamanagement", {k: cfg[k] for k in ("recycleBin", "recycleBinCleanupDays")}, False)
        want = {"mediamanagement": {"recycleBin": "%s/%s" % (sys.argv[1].rstrip("/"), app), "recycleBinCleanupDays": 14}}
    else:
        want = had(app)
    for section, values in want.items():
        path = "/api/v3/config/" + section
        cfg = p.api(app, "GET", path)
        p.api(app, "PUT", "%s/%s" % (path, cfg["id"]), body={**cfg, **values})
        now = p.api(app, "GET", path)
        print(app, section, values, "ok" if all(now[k] == v for k, v in values.items()) else "NOT SAVED")
if sys.argv[1] == "--undo":
    if had("qbit"):
        p.tell_qbit(p.links["qbit"], had("qbit")["preferences"])
        print("qbittorrent", had("qbit")["preferences"])
    if had("seerr"):
        p.api("seerr", "POST", p.HOOK, body=had("seerr")["webhook"])
        for kind in ("radarr", "sonarr"):
            for x in p.api("seerr", "GET", "/api/v1/settings/" + kind):
                if x["id"] in had("seerr").get(kind, []):
                    p.seerr_searches(kind, x, True)
        print("seerr webhook and searches put back")
