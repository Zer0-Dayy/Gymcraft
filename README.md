# Gymcraft

Gymcraft is a private workout planner and tracker for CasaOS. Open it on your
laptop to plan a week and on your phone to log sets at the gym.

- Set your available weekdays, time, and equipment. Preview four weeks of
  full-body sessions, then move, skip, edit, or extend them.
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
   The container listens on host loopback port **3004** and maps
   `/DATA/AppData/gymcraft` on the server to `/data` in the container.
2. In a terminal on your CasaOS server, find the running container name and set
   a single-owner password. Use at least 12 characters.

   ```sh
   sudo docker ps --format '{{.Names}}\t{{.Image}}'
   sudo docker exec -it --user 10001:10001 YOUR_GYMCRAFT_CONTAINER \
     flask --app gymcraft owner-password
   ```

3. Join the CasaOS server, phone, and laptop to your private Tailscale network.
   Enable HTTPS on the tailnet if prompted, then run this on the server.

   ```sh
   sudo tailscale serve --bg --https=8443 http://127.0.0.1:3004
   tailscale serve status
   ```

4. Connect your phone or laptop to Tailscale, open the HTTPS URL printed by
   Tailscale, and sign in. Use this URL as your bookmark. The CasaOS tile
   manages the container, while Tailscale serves the browser interface over
   HTTPS.

To install directly with Docker Compose, download the repository and run
`docker compose up -d`. You can run the owner command using Compose:

```sh
docker compose exec --user 10001:10001 gymcraft flask --app gymcraft owner-password
```

For a GHCR package with private visibility, sign in to GHCR on the CasaOS host
as the package owner before importing. You can also build the checked-out source on
your CasaOS host:

```sh
docker build -t ghcr.io/zer0-dayy/gymcraft:v1.0.1 .
docker compose up -d --pull never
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
