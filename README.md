# Gymcraft

Gymcraft is a private workout planner and tracker for CasaOS. Open it on your
laptop to plan a week and on your phone to log sets at the gym.

- Set your available weekdays, time, and equipment. Preview four weeks with
  up to one workout per available day. The preview updates as you edit and
  shows planned time alongside available time. Move, skip, edit, or extend
  the saved sessions in Plan.
- Search the bundled library of more than 200 exercises. Every entry includes
  setup cues and a short video or images. The library covers machines, cables,
  dumbbells, barbells, kettlebells, bands, pull-up bars, and bodyweight exercises.
- Log weight, reps, time, band level, or machine assistance. Dumbbell loads are
  per dumbbell. Add personal machine settings in the exercise’s setup note.
- Use Flow State to open any day's workouts. Progress also shows strength by
  exercise, body weight, and CSV export.

## Install on CasaOS

1. In CasaOS, open **Custom Install** → **Import** and use
   [compose.yaml](https://raw.githubusercontent.com/Zer0-Dayy/Gymcraft/main/compose.yaml).
   The container publishes port **3004** on your home network and maps
   `/DATA/AppData/gymcraft` on the server to `/data` in the container.
2. Open the Gymcraft tile or visit `http://YOUR_CASAOS_IP:3004` from your
   home network. On the first visit, enter and confirm any nonempty password,
   then select **Set password**. Gymcraft signs you in immediately.

Use the HTTP address on your trusted home network and keep port 3004 off your
router's port-forwarding list.

### Access Gymcraft outside your home with Tailscale

Join the CasaOS server, phone, and laptop to your private Tailscale network.
Enable HTTPS on the tailnet if prompted, then run this on the server.

```sh
sudo tailscale serve --bg --https=8443 http://127.0.0.1:3004
tailscale serve status
```

On your phone or laptop, connect to Tailscale and open the HTTPS URL printed
by `tailscale serve status`. Gymcraft uses secure cookies through Tailscale
Serve. For a Tailscale-only installation, add `host_ip: 127.0.0.1` to the
port mapping and set `GYMCRAFT_SECURE_COOKIE` to `"1"` in Compose.

### Upgrade an existing installation

In the Gymcraft tile's settings, set the image tag to `v1.0.4` and save. Keep
the same host directory mapped to `/data` to retain your password and workouts.
An installation awaiting its first password will show the setup form.

### Enable home network access on an existing install

Update the installed Compose configuration and keep the same host folder
mapped to `/data`. To find the Compose file and project name on your server,
find Gymcraft in `docker ps -a` and inspect that container.

```sh
sudo docker ps -a --format '{{.Names}}\t{{.Image}}'
sudo docker inspect --format '{{index .Config.Labels "com.docker.compose.project"}} {{index .Config.Labels "com.docker.compose.project.config_files"}}' YOUR_GYMCRAFT_CONTAINER
```

In that file, set the image to `ghcr.io/zer0-dayy/gymcraft:v1.0.4`, remove
`host_ip: 127.0.0.1` from the port mapping, and add `GYMCRAFT_SECURE_COOKIE: "0"`
under `environment`. If the port is written as `127.0.0.1:3004:3004`, change
it to `3004:3004`. Apply the updated file using the existing Compose project.

```sh
sudo docker compose -p YOUR_PROJECT -f /path/to/installed/compose.yaml up -d --pull always
```

Reload Gymcraft from your laptop. Your owner password and saved workouts
are stored in the `/data` mount.

### Install with Docker Compose

To install directly with Docker Compose, download the repository and run
`docker compose up -d`. Open the app in your browser to set up your login.

You can also build the checked-out source on your CasaOS host.

```sh
docker build -t ghcr.io/zer0-dayy/gymcraft:v1.0.4 .
docker compose up -d --pull never
```

### Reset the owner password

Run the owner command on your CasaOS server. Find the Gymcraft container name
and use it in the second command.

```sh
sudo docker ps --format '{{.Names}}\t{{.Image}}'
sudo docker exec -it --user 10001:10001 YOUR_GYMCRAFT_CONTAINER \
  flask --app gymcraft owner-password
```

## Data and backup

The server time zone defaults to `Africa/Tunis`. Set `GYMCRAFT_TZ` to another
IANA time zone in Compose if needed. Calendar dates already stored in your log
retain their dates.

For a backup, stop the container and copy the complete
`/DATA/AppData/gymcraft` directory to a dated backup location. Start the
container again. To restore, stop the container, retain the current directory
as a separate copy, and restore the backed-up directory at the mounted path.
Preserve file ownership so UID 10001 can read and write the database. Start
the container and check a known workout and weigh-in.

CSV exports in **Progress** cover logged sets and weigh-ins. The SQLite
backup also contains plans, notes, and the owner login.

## Develop

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python -m unittest discover -s tests -v
GYMCRAFT_REQUIRE_LOGIN=0 flask --app gymcraft run
```

The development command serves a local test instance. The production image
uses the owner login and secure cookies by default. The GitHub release
workflow builds AMD64 and ARM64 images when a version tag is pushed.

Exercise media and source credits are stored alongside the catalog. Each
demo links to its creator's source and applicable license. Media is resized
or transcoded for local delivery. Gymcraft's original technique illustrations
are offered under CC0. The catalog refresh scripts require Pillow and FFmpeg.
