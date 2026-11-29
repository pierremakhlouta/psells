# PSells runbook

What to do, step by step: everyday tasks, routine care, setting things up,
incidents, and rebuilding from nothing. ARCHITECTURE.md shows how the parts
fit together, README.md what each part is, and DECISIONS.md why.

Every command runs from the project folder on the Mac unless it says
otherwise. Each procedure says whether it has been tried and how: "tried on
the sample stack" means it was followed exactly, on the invented records,
before it was written down. Nothing here is ever tried on the real records
first.

Two rules apply everywhere:

- **Never `docker compose down -v` on the real stack**, and never
  `docker volume rm` or `prune`: the real records live in the `pgdata` volume
  and the items' photos in the `photos` volume.
  `-v` is only for a throwaway project named with `-p`.
- **Back up before anything that changes the real database**: `./backup.sh`.

## Everyday

### Is it running?

```
docker compose ps
curl -sS --cacert ~/PSells-CA/ca.crt -o /dev/null -w '%{http_code}\n' https://psells.localhost/login
```

proxy, app, db and warehouse healthy (and db-test, when the tests' database
is running), and `200`. If not, see "The site does not answer on the Mac"
below.

### Start or stop the stack

Start whatever is stopped, changing nothing that runs (what the login job
does):

```
./start-stack.sh
```

Stop it, keeping every record:

```
docker compose stop
```

### After changing the code

The app's image holds the pages and the code, so a change reaches the Mac
only when the app is rebuilt, alone, which takes a few seconds:

```
docker compose up -d --build --wait --no-deps app
```

If the change touched `templates/base.html`'s style block, nginx's headers
carry a new hash; reload nginx after the rebuild, or pages lose their styles:

```
docker compose exec proxy nginx -t && docker compose exec proxy nginx -s reload
```

nginx rereads its headers whenever its container starts, a restart of the
Mac for one, and `up --no-deps app` does not restart it. So when a style
change spans several commits before the real app is rebuilt, keep the
running app's hash in `nginx/snippets/headers.conf` too, second after the
new one, and let the style test allow it. At the rebuild, in this order:
a backup, the nginx reload above (both hashes, while the old app still
matches the second), the app's rebuild, a look at a page; then a commit
that removes the old hash and puts the test back to one, and a second
reload. No page is unstyled at any point. Tried on the real stack, 28
November 2026, for the Items page.

The cluster takes nginx's files from the repository but runs the app image
pinned in `k8s/app.yaml`, so a change to the style block also needs that pin
moved, in a commit after it, to the images CI published for it (their
digests from `docker buildx imagetools inspect`). Until then the Kubernetes
check fails on the style hash, which is what it is for.

A change to `nginx/` itself needs only that reload. A change to the analytics
code needs the analytics image rebuilt:

```
docker compose -f compose.yaml -f compose.analytics.yaml run --rm --build etl
```

The website sync runs the app's image as it was last built, separately, so a
change to `website.py`, `psells.py` or `photos.py` needs it rebuilt too, once
it is set up:

```
docker compose -f compose.yaml -f compose.website.yaml up -d --build website-sync
```

Tried: each of these on the real stack, 7 to 9 October 2026; the website
sync's on the sample stack, 27 November 2026.

### Rebuild the analytics now

It rebuilds every hour; to have it now:

```
./refresh-analytics.sh && tail -1 ~/Library/Logs/psells-etl.log
```

### Use the terminal application, or set the login password

```
docker compose exec app python psells.py
docker compose exec app python set_password.py
```

Changing the password logs every browser out.

### Ship a change to the demonstration

Commit and push to `main`; nothing else. The five checks run, and Deploy
waits for all five on that commit, then deploys it. Watch it:

```
gh run list --limit 10
```

A red check means nothing is deployed and the demonstration keeps running
the last good commit.

The deploy applies any migration the demo's database lacks before the new
app starts (`== migrations` in its log); see "Apply a migration". The first
push after 27 November 2026 runs that step on the server for the first time,
applying 0006. Watch that deploy to the end, then check it by hand:

```
gh run list --workflow deploy.yml --limit 1
```

```
gh run view --log $(gh run list --workflow deploy.yml --limit 1 --json databaseId --jq '.[0].databaseId') | grep -A3 "== migrations"
```

It should say `applied migrations/0006_website.sql`, or `already applied` on
any later deploy. Then open the demo's Home, which must load and show no
website line (the demo never syncs), and open any item, change nothing and
press Save changes, which must say Saved. A failed migration stops the deploy
with the old app serving and the database as it was.

Each deploy ends by removing the images no container uses. Before that
existed, 144 old images filled the server's 19 GB disk and every deploy
from 13 October 2026 failed while pulling, with "document process failed
unexpectedly" from Session Manager; `df -h /` on the server shows it. The
clean-up by hand, if it is ever needed again, is
`sudo docker image prune -a -f` in a session on the server: images only,
never volumes, and every one is still on GHCR. Tried: 22 October 2026,
11.8 GB back, then the deploy went through.

### Roll the demonstration back

Deploy an earlier commit of `main`, by its full hash:

List the recent commits, choose the one to go back to, and run the second
command with its full hash in place of `HASH`; Deploy refuses anything that
is not a full commit hash of `main` whose checks passed:

```
git log --format='%H %s' -10 origin/main
```

```
gh workflow run deploy.yml -f commit=HASH
```

Not rehearsed for this runbook; it is the same path every deploy takes.

## Routine care

### Backups

`backup.sh` runs once a day (launchd), at 09:00 or at the first login after
it, keeps 30 days in
`~/PSells-Backups/daily/`, and proves each dump restores before keeping it.
Its log is `~/PSells-Backups/backup.log`; the last line should be today's and
say ok. A backup by hand, before a risky change:

```
./backup.sh && tail -1 ~/PSells-Backups/backup.log
```

A backup run exactly as the 09:00 job runs it, with the job's own
permissions, then its result:

```
launchctl kickstart gui/$(id -u)/local.psells.backup && sleep 60 && tail -4 ~/PSells-Backups/backup.log
```

A Mac asleep at 09:00 runs the missed backup when it wakes, and one switched
off runs it at the next login; only a day the Mac is never started misses
one. The job runs `backup.sh --once-a-day`, which does nothing once a whole
run has finished that day (`~/PSells-Backups/last-finished-day`), so a
run that failed is tried again at the next login. `./backup.sh` by hand
always makes one.

Each backup is also encrypted and copied to iCloud Drive's `PSells-Backups`
folder, kept 30 days, and proved by decrypting it with the Keychain's key; the
log's second line for the day says `offsite ok`. Old copies there are removed
by name with the copy on the Mac they match; the scheduled job may not list
that folder, so nothing searches it. Nor may it remove a copy that a run by
hand made from the Terminal: that name goes on
`~/PSells-Backups/offsite-leftovers.txt`, the log says `left for the next run
by hand`, and the next `./backup.sh` removes it. It is never a failure. The private key is also in
your password manager, as "PSells backup key (age)". The demonstration's
backups go to S3 and hold invented records only.

The items' photos are in the same run (`backup-photos.sh`), after the
database: the photos volume is archived into `~/PSells-Backups/photos/`, and
every photo the database records must be in the archive or the backup fails.
A photo never changes once stored, so an archive is kept only when the photos
changed; the log's line says `photos ok  unchanged` otherwise. A new archive
is encrypted into the same iCloud folder as `photos-...tar.age` and proved the
same way. Both places keep 30 days, and the newest photos archive however old.

### Restore from the off-Mac copy

When the Mac and its backups are gone. On the new Mac, with age installed
(`brew install age`) and iCloud Drive signed in, copy the key from your
password manager to the clipboard, then unpack the newest copy into a folder
of its own:

```
mkdir -p ~/PSells-Restore && cd ~/PSells-Restore && ls -1t ~/Library/Mobile\ Documents/com~apple~CloudDocs/PSells-Backups/psells-*.tar.age | head -1 | xargs -I{} sh -c 'pbpaste | age -d -i - "{}" | tar -xf -' && ls -1t ~/Library/Mobile\ Documents/com~apple~CloudDocs/PSells-Backups/photos-*.tar.age | head -1 | xargs -I{} sh -c 'pbpaste | age -d -i - "{}" > photos.tar' && pbcopy < /dev/null && ls -1
```

It lists the dump, the configuration copy and `photos.tar`. Put the
configuration in place as `data/config.json`, restore the dump as in "Restore
a backup", with `dump=~/PSells-Restore/psells-...dump`, then the photos as in
"Restore the photos", with `archive=~/PSells-Restore/photos.tar`. Tried with invented files and a
throwaway key, 9 October 2026: the dump comes back identical.

### Restore a backup

Into a database that is truly empty. A new stack's database is not: its
first start builds the tables from `schema.sql`, and a restore on top of them
fails. So the database is emptied first, then the dump restored without its
grants (roles belong to the server, not to the dump) in one transaction, so
a failure leaves nothing half-restored. Then the ETL's role is made again.

This **replaces everything in the database**: on a stack that has records,
back up first and be sure. First list the dumps and choose one:

```
ls -1 ~/PSells-Backups/daily/
```

Then put its name in place of `psells-2026-10-09.dump` below and run it. It
is one chain: it does nothing unless that dump exists, stops the app and the
proxy so nothing writes meanwhile, and stops at the first step that fails, so
the database is never emptied without a dump to put in it:

```
dump=~/PSells-Backups/daily/psells-2026-10-09.dump && [ -s "$dump" ] && docker compose stop app proxy && docker compose exec -T db sh -c 'psql -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d postgres -c "DROP DATABASE \"$POSTGRES_DB\" WITH (FORCE)" -c "CREATE DATABASE \"$POSTGRES_DB\" OWNER \"$POSTGRES_USER\""' && docker compose exec -T db sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner --no-privileges --single-transaction --exit-on-error' < "$dump" && analytics/create-etl-role.sh && docker compose up -d --wait && ./refresh-analytics.sh && echo "restored from $dump"
```

Then log in and check the dashboard's figures. Tried on the sample stack, in
a throwaway project, 9 October 2026: the restore exits 0 and every row and the
corrections log's trigger come back.

### Restore the photos

Puts every photo in an archive back into the photos volume, beside whatever
is there; nothing is deleted. Restore the database first, so the rows that
point at the photos are there. List the archives and choose the newest:

```
ls -1 ~/PSells-Backups/photos/
```

Then put its name in place of `photos-2026-10-19_090000.tar` below:

```
archive=~/PSells-Backups/photos/photos-2026-10-19_090000.tar && [ -s "$archive" ] && docker compose exec -T app tar -xf - -C /photos < "$archive" && docker compose exec -T app sh -c 'ls /photos | wc -l'
```

It prints how many files the volume holds. Tried on the sample stack, 19
October 2026.

### The certificates

Each morning's backup checks them (`check-certificates.sh`, also safe by
hand) and logs one `certificate` line each. A certificate within 30 days of
its end shows "PSells certificate expires soon", every morning until it is
renewed, naming the command below.

```
./check-certificates.sh
```

- **The Mac's**, `data/tls/psells.localhost.crt`, lasts 397 days. Renew it and
  restart nginx:

  ```
  ./make-certificate.sh && docker compose restart proxy
  ```

- **The cluster's**, in `~/PSells-Kind/tls`, the same way with
  `PSELLS_TLS_DIR=~/PSells-Kind/tls ./make-certificate.sh`, then `k8s/up.sh`.
- **The Mac's CA**, in `~/PSells-CA`, lasts five years. `make-certificate.sh`
  refuses to sign a certificate that would outlive it, so it is warned about
  30 days before it has 397 days left. Renew it in this order: put the old CA
  aside, make a new one with a new certificate, trust it (macOS asks for your
  password), and restart nginx.

  ```
  mv ~/PSells-CA ~/PSells-CA.old && ./make-certificate.sh && security add-trusted-cert -r trustRoot -k ~/Library/Keychains/login.keychain-db ~/PSells-CA/ca.crt && docker compose restart proxy
  ```

  Then renew the cluster's certificate as above, if the cluster is used. Once
  `https://psells.localhost` opens without a warning, stop trusting the old
  CA and delete it:

  ```
  security remove-trusted-cert ~/PSells-CA.old/ca.crt && rm -r ~/PSells-CA.old
  ```

- **The demonstration's** is Let's Encrypt's, renewed by a timer twice a day.

### The demo's public login and its nightly reset

The demonstration's login is published, and its records are put back every
night at 07:00 UTC by `deploy/aws/reset-demo.sh`, which keeps the login and
deletes every photo visitors uploaded. Uploads there are smaller than on the
Mac: three photos of 8 MB each at a time. Set
or change the published password in a session on the server (the command
below, under "The demonstration's alert email arrives"), then:

```
cd /opt/psells && sudo docker compose -f compose.yaml -f compose.aws.yaml exec app python set_password.py
```

Give the existing username; given another, it names the one there is. To
put the records back now rather than tonight:

```
sudo systemctl start psells-reset.service && sudo journalctl -u psells-reset.service -n 5 --no-pager
```

Tried: the reset's statements against the test database, the script's
refusal beside `data/config.json`, and on the server on 9 October 2026 (the
seed's 80 products and 240 sales back, the warehouse rebuilt). The journal
needs sudo: without it, it says "No entries".

### Rotate a password

- **The ETL's or the page's read-only role**: change the line in `.env`
  (`PSELLS_ETL_PASSWORD` or `PSELLS_READER_PASSWORD`, and the reader's inside
  `PSELLS_WAREHOUSE_URL` too), run the role's script, and rebuild the
  warehouse at once, since the script takes the role's grants away until the
  next build:

  ```
  analytics/create-reader-role.sh && ./refresh-analytics.sh
  docker compose up -d --wait --no-deps app
  ```

  (`analytics/create-etl-role.sh` for the ETL's; the app needs recreating
  only for the reader's.) Tried on the sample stack, 9 October 2026: the old
  password refused, the new one reading the views.
- **The database's owner or the warehouse's** (`POSTGRES_PASSWORD`,
  `PSELLS_WAREHOUSE_PASSWORD`): a role's password lives in its database,
  and the image reads the variable only when the volume is first made, so
  changing `.env` alone changes nothing but what the clients send. After a
  backup, change the line in `.env`, recreate the container so it holds the
  new value, and set the role's password from inside it with `\getenv`, so
  the value is on no command line and never printed. Done between two
  analytics runs (they start on the hour), nothing uses the new `.env`
  before the role has it. The warehouse's, then a rebuild to prove it:

  ```
  docker compose -f compose.yaml -f compose.analytics.yaml up -d --wait warehouse && printf '%s\n' '\getenv pw POSTGRES_PASSWORD' "ALTER ROLE psells_warehouse PASSWORD :'pw';" | docker compose -f compose.yaml -f compose.analytics.yaml exec -T warehouse psql -q -v ON_ERROR_STOP=1 -U psells_warehouse -d psells_warehouse && ./refresh-analytics.sh
  ```

  The owner's, then the app recreated with its new address. The database
  restarts for a few seconds and its volume stays; the website sync logs one
  failed cycle and reconnects:

  ```
  docker compose up -d --wait db && printf '%s\n' '\getenv u POSTGRES_USER' '\getenv pw POSTGRES_PASSWORD' "ALTER ROLE :\"u\" PASSWORD :'pw';" | docker compose exec -T db sh -c 'psql -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' && docker compose up -d --wait --no-deps app
  ```

  The backup and the role scripts reach the database over its socket, with
  no password, and need nothing. Tried on the real stack, 28 November 2026,
  with all four of these roles' passwords: a short hash of each stored
  password and container value differed afterwards, the app logged in to
  both databases, and the analytics refresh, a backup and the website sync
  all went through.
- **The demonstration's**: change the parameter under `/psells/postgres` in
  Parameter Store, then deploy; the deploy writes `.env` and the roles again.
- **The login**: `set_password.py`, above.

### When something calls you back

PSells has been in maintenance since 22 October 2026: nothing needs doing on
a schedule. These are the only things that ask for attention, each by
itself:

- **A notification on the Mac**: see "A PSells notification appears" below.
  It covers the backup, the login start, the hourly analytics, a certificate
  a month before it ends, and the demo's end in March 2027.
- **An email from a failed GitHub check.** The weekly scans in security.yml,
  image.yml and agent.yml fail when a published flaw with a fix reaches a
  pinned package or image. Move that pin to the fixed version (by digest for
  an image, checked with `docker buildx imagetools inspect`) and push; the
  deploy follows when every check passes. Agent, Alloy's scan, is the
  exception: it holds back no deploy. A newer Alloy turns it green; check its
  release notes' breaking changes against monitoring/config.alloy, run
  `docker run --rm -v "$PWD/monitoring/config.alloy:/c.alloy:ro" IMAGE validate /c.alloy`,
  and pin it in compose.aws.yaml and agent.yml together. Dependabot proposes
  patch releases only, so a minor one (as v1.22.0 was) is moved by hand. A
  Python base image's fixable Debian flaw goes on the `--only-upgrade` line
  in both Dockerfiles until the image is rebuilt with it. A flaw in Python
  itself with no release yet is the one case for
  `.github/grype-exceptions.yaml` (see the file): one CVE, one version, and
  an expiry date after which the scan fails again. When Python 3.14.11 is
  out, move both Dockerfiles to it and delete that file and its `config:`
  line in image.yml in the same commit; a test fails until both go.
- **Dependabot's monthly pull requests**: patch releases only. Merge one
  whose checks pass. A minor or major version (a new Python, nginx's next
  stable line) is a change made on purpose, on a branch, not a pull request.

### End the demonstration

Before AWS's free plan closes the account, about 27 March 2027; the morning
backup reminds you from 1 March. In this order, so nothing fails or emails
afterwards. Stop the deploys, so a push no longer tries to reach the server:

```
gh workflow disable deploy.yml
```

Remove the outside checks, the service level objectives and the alert, so
Grafana does not report a server that is meant to be gone:

```
cd infra/grafana && AWS_PROFILE=psells GRAFANA_AUTH=$(security find-generic-password -s psells-grafana-terraform -w) GRAFANA_SM_ACCESS_TOKEN=$(security find-generic-password -s psells-grafana-sm -w) terraform destroy
```

Remove the server and everything with it, signed in first with
`aws login --profile psells --remote`:

```
cd infra/aws && AWS_PROFILE=psells terraform destroy
```

Then delete the `psells` record at the registrar (Namecheap), so the name no
longer points at an address AWS will give to someone else. The code stays,
so the same Terraform and `deploy/aws/` rebuild it on a paid account
("The demonstration server", under "Rebuilding from nothing"). Not tried.

## Setting things up

### Try something on the sample stack

A second copy of the stack, `psells-sample`, with its own volume, its own
address range and the invented records, never the real ones. Only one stack
can hold ports 443 and 80, so stop the real proxy first
(`docker compose stop proxy`), and start it again after.

```
PSELLS_NETWORK=10.213.48 PSELLS_CONFIG_FILE=./sample_data/config.json docker compose -p psells-sample up --build -d --wait
```

```
docker compose -p psells-sample exec -T db sh -c 'psql -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" "$POSTGRES_DB"' < sample_data/seed.sql
```

Then the placeholder photos the seed's photo rows name:

```
tar -cf - -C sample_data/photos . | docker compose -p psells-sample exec -T app tar -xf - -C /photos
```

```
docker compose -p psells-sample exec app python set_password.py
```

Then `https://psells.localhost`. Removed, with its volume and only its own:

```
docker compose -p psells-sample down -v
```

To check pages in a browser without stopping the real proxy, run the sample
stack's nginx on 127.0.0.1:8443 instead: a throwaway override replaces its
ports (`!override`, since Compose otherwise adds to a list of ports and would
still claim 443). Make the override, then start the stack with it, and load
the seed, photos and login as above:

```
printf 'services:\n  proxy:\n    ports: !override\n      - "127.0.0.1:8443:8443"\n' > "$TMPDIR/psells-sample-port.yaml"
```

```
PSELLS_NETWORK=10.213.48 PSELLS_CONFIG_FILE=./sample_data/config.json docker compose -p psells-sample -f compose.yaml -f "$TMPDIR/psells-sample-port.yaml" up --build -d --wait
```

Then `https://psells.localhost:8443`; the login's `__Host-` cookie works on
any HTTPS port. Removed the same way, with the override named too:

```
PSELLS_NETWORK=10.213.48 PSELLS_CONFIG_FILE=./sample_data/config.json docker compose -p psells-sample -f compose.yaml -f "$TMPDIR/psells-sample-port.yaml" down -v
```

Tried: on 8443 beside the running real stack, 27 November 2026.

Tried: on the sample stack throughout, last on 9 October 2026 for the
screenshots.

### Let another device in (Tailscale)

The Mac's other devices reach PSells at its private Tailscale name,
`https://<this Mac>.<tailnet>.ts.net`, only while the Mac is on and awake.
Once, on the Mac, with Tailscale installed and signed in, and MagicDNS and
HTTPS Certificates on in the admin console's DNS page: share nginx's
Tailscale port, in the background, kept across restarts.

```
/Applications/Tailscale.app/Contents/MacOS/Tailscale serve --bg --https=443 http://127.0.0.1:8444
```

A new person: invite them from the admin console's Users page. They accept
the invite from its email, in the browser, before signing in to the app:
someone who signs up first gets an empty network of their own, is signed in,
and sees no Mac. Then they install Tailscale on each device, sign in with the
same email (switching the app to the inviter's network if it lists two), open
the Mac's `ts.net` address, and log in to PSells. The Mac's own address is the
first line of `Tailscale serve status`. Removing them there removes their
access. To stop sharing altogether:

```
/Applications/Tailscale.app/Contents/MacOS/Tailscale serve reset
```

Tried: 17 October 2026, from the Mac and an iPhone, the forms posting to the
`ts.net` name; 23 October 2026, a second person on his MacBook, after
re-inviting him the way above.

### Install the background jobs

The three launchd jobs: the stack at login, the backup at 09:00, and the
analytics every hour. Each file in `launchd/` is a template whose paths are
filled in here; each runs once on installing, which on a running stack
changes nothing.

```
for job in start backup analytics; do sed -e "s|__PROJECT_DIR__|$PWD|" -e "s|__HOME__|$HOME|" launchd/local.psells.$job.plist > ~/Library/LaunchAgents/local.psells.$job.plist && launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/local.psells.$job.plist; done
```

Tried: each job when it was built (Phases 04 and 11, A5).

### Set up the analytics

Once, on a Mac with the stack running: put `PSELLS_WAREHOUSE_PASSWORD`,
`PSELLS_ETL_PASSWORD` and `PSELLS_READER_PASSWORD` in `.env`, each from
`openssl rand -hex 24`, and `PSELLS_WAREHOUSE_URL` with the reader's
(`.env.example` shows the forms). Then the ETL's read-only role, the
warehouse and its first build, the reader's role, a build that grants it the
views, and the app with the address:

```
analytics/create-etl-role.sh && docker compose -f compose.yaml -f compose.analytics.yaml up -d --wait warehouse && docker compose -f compose.yaml -f compose.analytics.yaml run --rm --build etl && analytics/create-reader-role.sh && docker compose -f compose.yaml -f compose.analytics.yaml run --rm etl && docker compose up -d --build --wait --no-deps app
```

Tried: on the real stack when it was built (A1, A3).

### Set up the website sync

Once, on the Mac with the stack running. It sends the public website the
items chosen for it; see README, "The public website". In order:

Migration 0006, after a backup (see "Apply a migration"), then the app
rebuilt, since the new code reads the new column:

```
./backup.sh && docker compose exec -T db sh -c 'psql -v ON_ERROR_STOP=1 --single-transaction -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < migrations/0006_website.sql && docker compose up -d --build --wait --no-deps app
```

The sync's role, `psells_website`, with a password of its own in `.env`:

```
printf 'PSELLS_WEBSITE_PASSWORD=%s\n' "$(openssl rand -hex 24)" >> .env && website-sync/create-role.sh
```

Then, in an editor and never on a command line, add to `.env` the website's
address and the secret it shares with PSells, the same value the website
holds:

```
SITE_URL=
SYNC_SECRET=
```

Build and start it, then read what it says:

```
docker compose -f compose.yaml -f compose.website.yaml up -d --build website-sync
```

```
docker compose -f compose.yaml -f compose.website.yaml logs --tail 5 website-sync
```

It says `website sync on, sending to` the address, then `applied` with the
item count. Home says the same. From then on `start-stack.sh` starts it at
login. Without `SITE_URL` and `SYNC_SECRET` it says `website sync is off` and
sends nothing. To stop it sending, leave either out and start it again with
the same `up` command.

Tried: on the sample stack, end to end against a local copy of the public
website, 27 November 2026: off, on, an untick, a sale, a wrong secret (one
401, no retry) and nothing left (confirmed empty). On the real stack, 28
November 2026: the first snapshot reached psells.ca, one item (#343) live
with its photos.

### Apply a migration

`schema.sql` builds the tables only when a database is first made, so a
change to an existing one is a file in `migrations/`, applied once, in
order, after a backup. One transaction, stopped at the first error, so a
second run stops at "already exists" and changes nothing. Name the file,
then apply it:

```
ls migrations/
```

```
./backup.sh && docker compose exec -T db sh -c 'psql -v ON_ERROR_STOP=1 --single-transaction -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < migrations/0005_price_review.sql
```

From 0006 on, the demo's deploy applies each migration itself, before the
new app starts: `deploy.sh` checks whether what the migration makes is there,
and applies the file in one transaction if not. A new migration needs its
line there, with its own check (a test fails without one), and must only
add, since the old app runs against it for a moment. Migrations up to 0005
were applied to the demo by hand, in a session on the server (the command
under "The demonstration's alert email arrives"), then its records put back
so it had the new seed:

```
cd /opt/psells && for m in migrations/0005_price_review.sql; do sudo docker compose -f compose.yaml -f compose.aws.yaml exec -T db sh -c 'psql -v ON_ERROR_STOP=1 --single-transaction -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < "$m" || break; done && sudo systemctl start psells-reset.service
```

Name every migration the demo still lacks, in order, after `for m in`
(on 22 October 2026 it had everything to 0004); it stops at the first that
fails, and on a database that already has one, at "already exists",
changing nothing. 0003, 0004 and 0005
drop and rebuild `products_view`, which takes the analytics' read-only
role's access with it; each gives it back where that role exists. It takes
the website sync's column grants too, which a migration does not give back:
after one that remakes `products_view`, run `website-sync/create-role.sh`
on the Mac.
Tried: 0001 in Phase 05b, 0002 after Phase 09 and 0003 in Phase 15, on the
real stack.

### Check the Terraform matches what runs

A plan that reports no changes is the proof. The AWS side, from
`infra/aws/`, signed in with `aws login`:

```
cd infra/aws && AWS_PROFILE=psells terraform plan
```

The Grafana side, from `infra/grafana/`, its two tokens read from the
Keychain for the command alone:

```
cd infra/grafana && AWS_PROFILE=psells GRAFANA_AUTH=$(security find-generic-password -s psells-grafana-terraform -w) GRAFANA_SM_ACCESS_TOKEN=$(security find-generic-password -s psells-grafana-sm -w) terraform plan
```

Tried: at the end of Phases 07 to 10.

### Switch the managed database and load balancer on or off

RDS and the load balancer cost about USD 50 a month, so they exist only while
`managed_services` is on; it is off. On, then the deploy that points the app
at RDS, then a CNAME at the registrar from `lb.psells` to the `lb_address`
output, and the demo's password set again, since RDS starts empty:

```
cd infra/aws && AWS_PROFILE=psells terraform apply -var managed_services=true && gh workflow run deploy.yml -f commit=$(git rev-parse origin/main)
```

Off, in this order, so the app leaves RDS before RDS goes; then remove the
CNAME:

```
cd infra/aws && AWS_PROFILE=psells terraform destroy -var managed_services=true -target='aws_ssm_parameter.postgres_host[0]' && gh workflow run deploy.yml -f commit=$(git rev-parse origin/main) && AWS_PROFILE=psells terraform apply
```

Tried: on and off in Phase 09.

## Incidents

Each is what you see, what to check, and what to do.

### A PSells notification appears

The Mac's three background jobs show a notification, with a sound, when they
fail, saying why, and the backup when a certificate nears its end:

- **"PSells backup failed"**: the local backup or its off-Mac copy. The log
  is `~/PSells-Backups/backup.log`. Fix the reason, then run the job as launchd
  runs it, not `./backup.sh` from the Terminal, which has permissions the job
  does not (iCloud Drive's, for one):

  ```
  launchctl kickstart gui/$(id -u)/local.psells.backup && sleep 60 && tail -4 ~/PSells-Backups/backup.log
  ```

  The last lines should say ok, offsite ok and photos ok.
- **"PSells did not start"**: the login job. See "The site does not answer on
  the Mac" below.
- **"PSells certificate expires soon"**, **"expired"** or **"unreadable"**:
  from the morning backup's check, which the backup itself never fails on. The
  notification names the certificate and its renewal; see "The certificates"
  above.
- **"PSells demo ends soon"**: each morning from 1 to 27 March 2027. Follow
  "End the demonstration" above; it stops by itself after the 27th.
- **"PSells analytics refresh failed"**: shown once, on the first failure
  after a run that worked, not every hour. See "The analytics page says the
  warehouse is more than two hours old" below.

A notification never carries a figure, only the job's reason.

### The site does not answer on the Mac

- **See**: the browser cannot reach `https://psells.localhost`.
- **Check**: Docker Desktop is running; `docker compose ps`;
  `tail ~/Library/Logs/psells-start.log`.
- **Do**: `./start-stack.sh`. If every container is healthy but the
  connection is reset, recreate nginx alone, which has fixed that before:
  `docker compose up -d --force-recreate --no-deps proxy`.

### Pages say the database cannot be reached (503)

- **See**: a page with a sentence that the database cannot be reached.
- **Check**: `docker compose ps db`; `docker compose logs --tail 50 db`.
- **Do**: `docker compose up -d --wait db`. The app reconnects by itself; it
  needs no restart.

### Another device cannot reach PSells

The Mac must be on and awake, and Tailscale connected on both devices: on
23 October 2026 the Mac's Tailscale was found Stopped and its share gone
("No serve config"). Connect it from the menu bar (or `Tailscale up`), share
again with the command under "Let another device in", and turn on its
"Launch at login" so a restart does not cut the others off. On the Mac, the
share and nginx's port:

```
/Applications/Tailscale.app/Contents/MacOS/Tailscale serve status && docker compose ps proxy
```

The share should name `http://127.0.0.1:8444`, and the proxy publish it. If
`psells.localhost` itself stops answering in a browser while curl's IPv4
works, check that the proxy still publishes `[::1]:443`: Tailscale listens
on 443 everywhere else.

### The analytics page says the warehouse is more than two hours old

- **See**: the warning above the figures.
- **Check**: `tail ~/Library/Logs/psells-etl.log` on the Mac, or on the
  server `sudo journalctl -u psells-analytics.service --since -3h`. Each line says
  ok or the reason.
- **Do**: fix the reason (Docker down, the database unhealthy, the warehouse
  down), then `./refresh-analytics.sh`. "does not add up" means the
  warehouse and the dashboard disagreed and nothing was changed: report it;
  never edit the warehouse by hand.

### Home says the website sync failed or has stopped

The red line on Home says what the last attempt came to. The public website
keeps showing what it last applied, so nothing is lost meanwhile.

- **"seems to have stopped"**: no attempt for over 20 minutes. Docker or the
  service is down. See whether it runs and what it last said:

  ```
  docker compose -f compose.yaml -f compose.website.yaml ps website-sync
  ```

  ```
  docker compose -f compose.yaml -f compose.website.yaml logs --tail 20 website-sync
  ```

  Not running: `./start-stack.sh`, which starts it once `.env` has its
  password. `cycle failed: OperationalError` in the log: the database went
  away; it connects again by itself.
- **"401 unauthorized"**: the secret in `.env` is not the website's. Set the
  same value on both sides, then start the sync again with the `up` command
  in "Set up the website sync". It tries again only every 15 minutes, never
  in a loop.
- **"no answer from the site"** or **"500 server_error"**: the website or the
  network. It retries by itself after 30 seconds, 2 and 10 minutes, then at
  each heartbeat.
- **"400 invalid_snapshot: items[N].field ..."**: the site refused the whole
  snapshot for one field. Correct that item; the changed snapshot is sent at
  once.
- **"Left out #ID: reason"** after "applied": everything else went; that item
  breaks one of the site's rules (a field too long or on two lines, over 99
  available, over 12 photos, a photo over 3 MB, a category spelt two ways).
  Correct it and it goes at the next poll.

### The demonstration's alert email arrives

- **See**: "site down" from Grafana: under half of the checks of `/login` are
  passing.
- **Check**: open the site; then a shell on the server, through Session
  Manager (no SSH exists):

  ```
  aws ssm start-session --profile psells --region ca-central-1 --target "$(cd infra/aws && AWS_PROFILE=psells terraform output -raw instance_id)"
  ```

  and there `cd /opt/psells && sudo docker compose -f compose.yaml -f
  compose.aws.yaml ps`, and the app's logs with `logs --tail 50 app` in place
  of `ps`.
- **Do**: as on the Mac, start what is stopped. The postmortem in
  `postmortems/` walks through one such outage. The resolved email follows
  by itself.

### A check is red for a reason outside the code

- **See**: a workflow failed on a commit that changed nothing near it, with
  an HTTP 500 or a download error in its log (GitHub has failed this way
  while the scanner downloaded itself).
- **Do**: rerun the failed jobs, by the run's number, which
  `gh run list --limit 10` shows; put it in place of `NUMBER`. Deploy follows
  when all five pass.

  ```
  gh run rerun NUMBER --failed
  ```

### A push is refused

- **See**: `ssh: connect to host github.com port 22`, often on a public
  network or a VPN.
- **Do**: push through GitHub's SSH on port 443 instead:

  ```
  git push ssh://git@ssh.github.com:443/pierremakhlouta/psells.git main
  ```

  A passphrase prompt after a restart means the key is not in the agent:
  `ssh-add --apple-use-keychain ~/.ssh/id_ed25519_2026`.

### The Kubernetes cluster misbehaves

It holds invented records only, so it is simply made again:

```
k8s/down.sh && k8s/up.sh
```

Tried: many times, 7 to 9 October 2026.

## Rebuilding from nothing

### A new Mac

1. Install Docker Desktop, Python 3.14, and from Homebrew OpenSSL, `gh`, the
   AWS CLI and its `session-manager-plugin`, Terraform, `kind` and `kubectl`;
   clone the repository; `python3 -m venv venv && venv/bin/pip install -r
   requirements-dev.txt`.
2. Put back what is not in the repository: `.env`, from `.env.example` with
   new passwords, and `data/config.json`, the real partner percentage, whose
   copy every backup carries beside its dump (`config-STAMP.json`; from the
   off-Mac copy, see "Restore from the off-Mac copy").
3. Make the CA and the certificate, `./make-certificate.sh`, and run the
   `security add-trusted-cert` command it prints, once, so macOS trusts the
   CA.
4. Start the database alone, restore the latest dump as in "Restore a
   backup", then start the rest: `docker compose up -d --wait`.
5. "Install the background jobs" and "Set up the analytics", above, and
   log in.

### The demonstration server

Terraform makes a new server, which sets itself up from `first-boot.sh` and
deploys the head of `main` with the invented records:

```
cd infra/aws && AWS_PROFILE=psells terraform apply -replace=aws_instance.server
```

It takes about ten minutes. The address and the certificate's name survive
it; the login does not, and is set again through Session Manager. Tried in
Phase 07, twice.

### The cluster

`k8s/down.sh && k8s/up.sh`, above.
