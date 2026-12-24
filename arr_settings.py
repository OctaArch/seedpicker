"""Connecting an app on the page already sets what SeedPicker relies on. This adds the recycle bin for swapped files,
which needs a path on your own server, or puts everything back as it was:
  docker exec seedpicker python arr_settings.py /path/to/recycle/folder | --undo"""
import sys
import picker as p

if len(sys.argv) != 2:
    sys.exit(__doc__)
undo = sys.argv[1] == "--undo"


def had(app):  # of the server that is connected now, not of an earlier one
    return {k.split("/", 1)[1].rsplit(" ", 1)[0]: v for k, v in p.load(p.BEFORE_FILE, {}).items() if k.startswith(app + "/") and k.endswith(" " + p.links[app]["url"])}


def put_back(app):
    if app == "qbit":
        for prefs in had(app).values():
            p.tell_qbit(p.links[app], prefs)
    elif app == "seerr" and had(app):
        p.api(app, "POST", p.HOOK, body=had(app)["webhook"])
        for kind in ("radarr", "sonarr"):
            for x in p.api(app, "GET", "/api/v1/settings/" + kind):
                if x["id"] in had(app).get(kind, []):
                    p.seerr_searches(kind, x, True)
    elif app in p.connected():
        change(app, had(app))


def change(app, want):
    for section, values in want.items():
        path = "/api/v3/config/" + section
        cfg = p.api(app, "GET", path)
        p.api(app, "PUT", "%s/%s" % (path, cfg["id"]), body={**cfg, **values})
        now = p.api(app, "GET", path)
        if any(now[k] != v for k, v in values.items()):
            raise OSError("it did not keep %s" % values)


def recycle(app):
    cfg = p.api(app, "GET", "/api/v3/config/mediamanagement")
    p.keep_before(app, p.links[app], "mediamanagement", {k: cfg[k] for k in ("recycleBin", "recycleBinCleanupDays")})
    change(app, {"mediamanagement": {"recycleBin": "%s/%s" % (sys.argv[1].rstrip("/"), app), "recycleBinCleanupDays": 14}})


left = []
for app in [a for a in p.NAMES if p.links[a]["url"]] if undo else p.connected():
    try:
        put_back(app) if undo else recycle(app)
        print(p.NAMES[app], "is as it was before" if undo else "has a recycle bin")
    except (OSError, *p.ODD) as exc:  # the others still get their turn
        print(p.NAMES[app], "was NOT changed:", exc)
        left.append(p.NAMES[app])
if left:
    sys.exit("Not done: %s. Start it and run this again%s." % (" and ".join(left), " before you remove SeedPicker, else its old settings are lost" if undo else ""))
