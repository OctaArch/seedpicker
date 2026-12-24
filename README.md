<p align="center"><img src="icon-192.png" width="110" alt=""></p>
<h1 align="center">SeedPicker</h1>
<p align="center"><b>Radarr and Sonarr find your films and shows.<br>SeedPicker makes sure they actually arrive.</b></p>
<p align="center">One command, one password, one button. About 25 MB of memory.</p>
<p align="center"><a href="https://buymeacoffee.com/octaarch"><img src="pictures/coffee.png" width="360" alt="Buy me a coffee"></a></p>

You know how it goes. You ask for a film and get a 60 GB file. Or the download sits at 0% for three days because nobody shares it anymore, and you only find out on movie night.

SeedPicker takes care of that. It picks a copy that many people share, in a normal size. When a download gets stuck, it swaps it for another one. When something can't be found yet, it keeps looking. You set it up once and then forget it's there.

![The SeedPicker page with eight downloads on the way. One is marked as stuck.](pictures/now.png)

## Set it up

You need Docker, Radarr or Sonarr, and qBittorrent. Seerr is optional, but it makes this even easier.

**1. Start it.** Paste this on your server:

```bash
docker run -d --name seedpicker --restart unless-stopped -p 0.0.0.0:30360:8080 -v seedpicker:/data --add-host host.docker.internal:host-gateway ghcr.io/octaarch/seedpicker
```

**2. Open `http://your-server:30360`, choose a password and press "Connect my apps".** It finds them by itself.

**3. If it asks for a key, paste it.** There's a link next to the field that opens the page where the key is. With Seerr you paste one key and you're finished, because Seerr already knows the keys of Radarr and Sonarr.

![Setting it up: choose a password, press one button, paste one key, and all four apps are connected.](pictures/setup.gif)

That's all. Nothing to configure, no files to edit.

<details>
<summary><b>TrueNAS, Portainer, Dockge or anything else with a box for a compose file</b></summary>

Paste this instead of the command in step 1. On TrueNAS: Apps, Discover Apps, the three dots next to Custom App, Install via YAML.

```yaml
services:
  seedpicker:
    image: ghcr.io/octaarch/seedpicker
    container_name: seedpicker
    ports: ["0.0.0.0:30360:8080"]
    volumes: ["seedpicker:/data"]
    extra_hosts: ["host.docker.internal:host-gateway"]
    restart: unless-stopped
volumes:
  seedpicker:
```

</details>

## What it does for you

- **Picks a sensible copy.** Not the biggest, not the smallest, and not one that nobody shares.
- **Gets stuck downloads moving.** If one has hardly moved for an hour, it is removed and another copy is picked. If there is no other copy, it stays, because it may still finish.
- **Keeps looking.** What can't be found today is tried again later, by itself.
- **Checks the language.** You choose the languages you watch in. Copies in other languages are skipped.
- **Handles requests.** Someone asks for a film in Seerr, and SeedPicker picks the copy.
- **Tidies up, if you want.** Finished downloads can be shared for a few days and then deleted. The copy in your library always stays.
- **Talks like a person.** "8 downloads on the way. 1 is stuck and gets swapped on its own." You won't need to read logs.

## It hardly uses anything

| What | How much |
|---|---|
| **Memory** | About 25 MB |
| **Processor** | Nothing you can measure while it waits. It takes a quick look every 10 minutes |
| **Disk** | About 50 MB, plus a few small text files |
| **Very large library** | About 90 MB of memory in a test with 10,000 films and 1,500 shows |
| **Database** | None |
| **Cloud, account, tracking** | None. It only talks to your own apps |

It is one Python program that needs no extra packages. There are ready-made versions for normal PCs and servers, and for 64-bit ARM machines like a Raspberry Pi.

## Can't Radarr and Sonarr do this already?

Partly. They are great at finding things, and with good settings they pick decent copies. This is what they leave to you:

| | Radarr and Sonarr | With SeedPicker |
|---|---|---|
| **A download gets stuck** | You see a warning | It is swapped for another copy |
| **Something isn't found** | They wait for a new release to come by | It searches again on a schedule |
| **How many people share it** | A rough check: 40 and 300 count as the same | The real numbers |
| **Size** | One fixed size that you set per quality | The middle of what is on offer for that title |

## How it picks

1. It asks Radarr or Sonarr for every copy they can find and drops the ones they reject.
2. It takes the 10 that are shared by the most people.
3. It goes for the size in the middle of those 10. If another one on the list is sharper, smaller **and** shared by more people, that one wins.

You would rather have the quickest download, whatever its size? That's one click in the settings.

## Good to know

- **It takes over the choosing.** Once connected, Radarr and Sonarr stop picking copies on their own. You can undo that at any time, see [Remove it](#remove-it).
- **Only for torrents,** with qBittorrent. If you also use Usenet: nothing new comes from it while SeedPicker is connected, because Radarr and Sonarr no longer pick by themselves. What is already downloading there is left alone.
- **qBittorrent gets more room.** It may run at least 24 downloads at once and share as many as it has. Your speed limits stay as they are.
- **Choose the password right after you start it.** Until then, whoever opens the page first can choose it.
- **Forgot the password?** Run `docker exec seedpicker rm /data/login.json && docker restart seedpicker`, open the page and choose a new one. Your settings stay.
- **Keep it at home.** It turns away visitors from the internet, and nobody gets in without the password. Still don't open its port to the internet.
- **On a rented server,** write `127.0.0.1` instead of `0.0.0.0` in step 1. Docker opens a port past most firewalls, and this keeps it shut. Then reach the page through an SSH tunnel. With a VPN, write the server's VPN address there instead.
- **An app wasn't found?** Open Settings, press **Connect** next to it and type the address you normally open it with, like `http://192.168.1.10:7878`. Don't use `localhost`: inside Docker, that means SeedPicker itself.
- **qBittorrent asks for a login?** From version 5.2 you can give SeedPicker its API key. With an older version, let your home network in without a login. Both are in qBittorrent's options, under WebUI.
- **You open the page with your own name for it,** like `seedpicker.example.com`? Add `-e PAGE_HOST=seedpicker.example.com` to the command, or the page stays empty there. If that name also works outside your home, use `https` and put a second login in front of it.
- **Only download what you're allowed to.** That part is up to you.

## Your keys are safe

SeedPicker needs the keys of your apps, so it treats them like keys:

- **They never come back out.** You can type a key in, but no page, answer or log ever shows it again, not even to you.
- **They only go to the app they belong to.** A saved key is never sent to a new address.
- **Everything is behind the password.** There are only two exceptions, for monitoring: `/status` and `/imports` tell whether all is well (200) or not (503), and nothing else. Seerr has a key of its own that can only start a search.
- **Your password isn't saved,** only a scrambled form that can't be turned back. After five wrong tries, everybody has to wait a minute, and the log says from which address they came.
- **It checks itself.** Every new version has to pass tests that try to get in without the password, before anybody can download it.

The keys are in a plain file in SeedPicker's own folder, because it needs them to work. Whoever can read your server's disk can read them, just like in Radarr and Sonarr.

## Update it

```bash
docker pull ghcr.io/octaarch/seedpicker && docker rm -f seedpicker
```

Then run the command from step 1 again. Your settings stay. With a compose file, it's `docker compose pull && docker compose up -d`.

Something broke after an update? Every version also has its date as a name. Write `ghcr.io/octaarch/seedpicker:2026-12-24` instead of `ghcr.io/octaarch/seedpicker` to go back to that one. [Here are all of them](https://github.com/OctaArch/seedpicker/pkgs/container/seedpicker).

## Remove it

First give your apps their old settings back. Don't skip this, or Radarr and Sonarr won't pick anything anymore:

```bash
docker exec seedpicker python arr_settings.py --undo
```

If one of them did not answer, it says so. Start that app and run it again.

Then remove SeedPicker and its settings:

```bash
docker rm -f seedpicker && docker volume rm seedpicker
```

With a compose file, it's `docker compose down -v`. The `-v` matters: without it, your saved keys stay on the disk. In TrueNAS or Portainer, delete its volume together with the app.

## Buy me a coffee

SeedPicker is free. If it saved your movie night, a coffee keeps it going.

<p align="center"><a href="https://buymeacoffee.com/octaarch"><img src="pictures/coffee.png" width="360" alt="Buy me a coffee"></a></p>

Found a bug, or have an idea? [Tell me here](https://github.com/OctaArch/seedpicker/issues). If it's about security, [tell me in private](https://github.com/OctaArch/seedpicker/security/advisories/new).

<details>
<summary>For developers</summary>

`python3 test_picker.py` runs all the tests, no installs needed. To try the page without a server, run `python3 fake_apps.py`: it pretends to be Radarr, Sonarr, Seerr and qBittorrent. Then start `DATA_DIR=/tmp/seedpicker PORT=8081 python3 picker.py` (the folder has to exist) and open `http://localhost:8081`.

</details>
