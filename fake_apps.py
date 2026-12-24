"""Pretend Radarr, Sonarr, Seerr and qBittorrent on this computer, for test_picker.py and for trying the page without a server:
  python3 -B fake_apps.py [open: no login at home]   then start picker.py with an empty DATA_DIR and connect them on its page, which finds them"""
import json
import sys
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

KEY = "0123456789abcdef0123456789abcdef"
FRONT = {"radarr": b"<title>Login - Radarr</title>", "sonarr": b"<title>Login - Sonarr</title>", "qbit": b"<title>qBittorrent WebUI</title>"}
BIN = {"id": 1, "recycleBin": "", "recycleBinCleanupDays": 7}
START = {
    "radarr": {"mediamanagement": BIN, "indexer": {"id": 1, "rssSyncInterval": 60, "other": 5}, "downloadclient": {"id": 1, "autoRedownloadFailed": True}},
    "sonarr": {"mediamanagement": BIN, "indexer": {"id": 1, "rssSyncInterval": 0}, "downloadclient": {"id": 1, "autoRedownloadFailed": False, "autoRedownloadFailedFromInteractiveSearch": False}},
    "seerr": {"webhook": {"enabled": False, "embedPoster": True, "types": 0, "options": {"webhookUrl": "", "jsonPayload": "{}", "customHeaders": [], "supportVariables": False}},
              "radarr": [{"id": 0, "name": "Films", "is4k": False, "isDefault": True, "hostname": "127.0.0.1", "port": 7878, "apiKey": KEY, "preventSearch": False},
                         {"id": 1, "name": "4K", "is4k": True, "isDefault": True, "hostname": "127.0.0.1", "port": 7879, "apiKey": "4k", "preventSearch": False}],
              "sonarr": [{"id": 0, "name": "Shows", "is4k": False, "isDefault": True, "hostname": "sonarr", "port": 8989, "apiKey": KEY, "preventSearch": True}]},
    "qbit": {"max_active_downloads": 3, "max_active_uploads": 3, "max_active_torrents": 5, "max_seeding_time_enabled": True, "max_seeding_time": 20160, "max_ratio_act": 1, "save_path": "/x"}}


class App(ThreadingHTTPServer):
    """What it was asked is in .seen, what it holds in .has. mode: '', 'moved' (sends everybody on), 'login' (qBittorrent wants its key), 'open' (no login at home), 'broken' or 'html'."""
    daemon_threads = True

    def __init__(self, name, port=0, key=KEY):
        super().__init__(("127.0.0.1", port), Answer)
        self.name, self.key, self.has, self.seen, self.mode = name, key, json.loads(json.dumps(START[name])), [], ""
        self.url = "http://127.0.0.1:%s" % self.server_port
        threading.Thread(target=self.serve_forever, daemon=True).start()


class Answer(BaseHTTPRequestHandler):
    def out(self, code, obj=None, **headers):
        body = obj if isinstance(obj, bytes) else b"" if obj is None else json.dumps(obj).encode()
        self.send_response(code)
        for k, v in {"Content-Length": len(body), **headers}.items():
            self.send_header(k, str(v))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        app, path = self.server, self.path.split("?")[0]
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        app.seen.append((self.command, path, self.headers.get("X-Api-Key") or self.headers.get("Authorization")))
        if path in ("/", "/login") and app.name in FRONT:
            return self.out(200, FRONT[app.name])
        if path == "/api/v1/settings/public" and app.name == "seerr":
            return self.out(200, {"applicationTitle": "Seerr"})
        if path == "/initialize.json" and app.name in ("radarr", "sonarr"):
            return self.out(200, {"apiKey": app.key}) if app.mode == "open" else self.out(302, Location="/login")
        if app.mode not in ("", "open") and not (app.mode == "login" and self.headers.get("Authorization") == "Bearer " + app.key):
            return {"moved": lambda: self.out(302, Location=getattr(app, "to", "/login")), "login": lambda: self.out(403, b"Forbidden"),
                    "broken": lambda: self.out(503, b"starting"), "html": lambda: self.out(200, b"<html>hello</html>")}[app.mode]()
        if app.name != "qbit" and self.headers.get("X-Api-Key") != app.key:
            return self.out(403 if app.name == "seerr" else 401, {"error": "Unauthorized"})
        new, last = (json.loads(body) if body[:1] == b"{" else None), path.rsplit("/", 1)[-1]
        if app.name == "qbit":
            if last == "version":
                return self.out(200, b"v5.1.4")
            if last == "setPreferences":
                app.has.update(json.loads(urllib.parse.parse_qs(body.decode())["json"][0]))
            return self.out(200, app.has if last == "preferences" else [] if "/torrents/" in path else {"dl_info_speed": 5})
        if app.name == "seerr":
            if path.endswith("/webhook/test"):
                try:  # as the real one: it calls the address and only then says yes
                    urllib.request.build_opener().open(urllib.request.Request(new["options"]["webhookUrl"], b'{"notification_type":"TEST_NOTIFICATION"}',
                                                       {"Authorization": new["options"]["authHeader"]}), timeout=5).close()
                except OSError:
                    return self.out(500, {"message": "Failed to send webhook notification."})
                return self.out(204)
            if path.endswith("/webhook"):
                app.has["webhook"] = new or app.has["webhook"]
                return self.out(200, app.has["webhook"])
            if new is not None:
                if "id" in new:
                    return self.out(400, {"message": "id is read-only"})
                kind = path.split("/")[-2]
                app.has[kind] = [{**new, "id": x["id"]} if x["id"] == int(last) else x for x in app.has[kind]]
            return self.out(200, app.has.get(last, {}))
        if last == "status":
            return self.out(200, {"appName": app.name.title(), "version": "5"})
        if path == "/api/v3/downloadclient":
            return self.out(200, app.has.get("clients", []))
        for section in ("indexer", "downloadclient", "mediamanagement"):
            if "/config/" + section in path:
                app.has[section] = new or app.has[section]
                return self.out(200, app.has[section])
        if last in ("queue", "history", "missing", "log"):
            return self.out(200, {"records": []})
        self.out(200, [])

    do_POST = do_PUT = do_GET

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    for port, name in zip((7878, 8989, 5055, 8080), START):
        app = App(name, port)
        app.mode = "".join(sys.argv[1:])
        print(name, app.url, "" if name == "qbit" else "key " + KEY)
    threading.Event().wait()
