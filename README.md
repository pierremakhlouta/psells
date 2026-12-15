# PSells

[![Tests](https://github.com/pierremakhlouta/psells/actions/workflows/tests.yml/badge.svg)](https://github.com/pierremakhlouta/psells/actions/workflows/tests.yml)
[![Lint](https://github.com/pierremakhlouta/psells/actions/workflows/lint.yml/badge.svg)](https://github.com/pierremakhlouta/psells/actions/workflows/lint.yml)
[![Security](https://github.com/pierremakhlouta/psells/actions/workflows/security.yml/badge.svg)](https://github.com/pierremakhlouta/psells/actions/workflows/security.yml)
[![Image](https://github.com/pierremakhlouta/psells/actions/workflows/image.yml/badge.svg)](https://github.com/pierremakhlouta/psells/actions/workflows/image.yml)
[![Kubernetes](https://github.com/pierremakhlouta/psells/actions/workflows/kubernetes.yml/badge.svg)](https://github.com/pierremakhlouta/psells/actions/workflows/kubernetes.yml)

The inventory and profit system I run my reselling business on, used from a
browser or from the terminal, and built one layer at a time as a DevOps,
cloud and SRE portfolio: from a Python program that replaced a spreadsheet to
containers, HTTPS, CI that ships to AWS, monitoring against service level
objectives, Kubernetes, and an analytics warehouse.

The real business runs on a Mac. A copy holding invented records only runs on
AWS at `https://psells.lakeshorefreight.me` until about 27 March 2027,
when AWS's free plan ends: log in as `demo`, password `psells-demo-visitor`,
and change anything you like; it puts itself back every night.

## What it covers

- **The business.** Items held, sales, stock returned to the supplying
  partner and payments to that partner, each item's partner share from a
  rule of its own, and live figures for stock, revenue, profit and the
  balance owed. The web pages, the terminal application and the HTTP API call the
  same functions, so they always agree. A sale keeps its own figures, and a
  correction keeps the record as it was in a log that only grows.
- **Running it on the Mac.** nginx, the application and PostgreSQL in
  containers under Compose, served over HTTPS from a certificate authority of
  its own, behind a login. It starts at login, backs itself up every morning
  and proves each backup restores, keeps an encrypted copy off the Mac, and
  shows a notification when a job fails or a certificate nears its end.
- **CI and delivery.** Five workflows on every push: the tests against a real
  PostgreSQL, lint for the shell scripts, nginx and Terraform, a dependency
  audit and a secret scan of the whole history, the images built for two
  architectures and scanned, and the Kubernetes manifests deployed to a
  throwaway cluster. A push to `main` that passes them ships to AWS, with no
  stored keys. A sixth scans the demo's monitoring agent weekly, apart from
  the deploy.
- **The cloud.** The AWS server is described in Terraform and rebuilt from
  it, with a managed database and a load balancer behind a switch.
- **Reliability.** The demonstration is monitored from outside and inside
  against two service level objectives, with one alert and a dashboard, all
  in code, and a deliberate outage was written up as a
  [postmortem](postmortems/2026-10-05-demo-database-stopped.md).
- **Kubernetes.** The same images run on a local cluster from the manifests
  in `k8s/`.
- **Analytics.** An ETL builds a star-schema warehouse from the records, checked
  against the dashboard before it commits; SQL views answer the business
  questions, on a page with charts drawn on the server, refreshed hourly.
- **The public website.** A container beside the app pushes the items
  chosen for the website, ten named fields each and nothing private, as a
  full snapshot whenever they change, reading as a role that can see only
  those columns.

## How it fits together

The real business on the Mac, the pipeline on GitHub, and the demonstration
on AWS watched from Grafana Cloud. [ARCHITECTURE.md](ARCHITECTURE.md) has this
and seven more diagrams, each part in detail.

```mermaid
flowchart LR
    subgraph mac["The Mac (the real business)"]
        browser["Browser"] -->|"HTTPS, psells.localhost"| stack["Compose stack:<br/>nginx, app, PostgreSQL"]
        stack --- warehouse["Analytics warehouse<br/>rebuilt hourly"]
        stack --- sync["Website sync<br/>every 30 s"]
        jobs["launchd jobs:<br/>login start, 09:00 backup,<br/>hourly analytics"] --> stack
        jobs --> backups[("~/PSells-Backups")]
        backups -->|"encrypted with age"| icloud[("iCloud Drive")]
        kind["kind cluster<br/>(sample records)"]
    end

    subgraph github["GitHub"]
        repo["Repository"] --> ci["Workflows: Tests, Lint,<br/>Security, Image, Kubernetes"]
        ci -->|"scanned images"| ghcr[("Container registry")]
        ci --> deploy["Deploy"]
    end

    subgraph aws["AWS (invented records)"]
        server["EC2 server: nginx, app,<br/>PostgreSQL, warehouse, agent"]
        params[("Parameter Store")]
        s3[("S3 backups")]
    end

    subgraph grafana["Grafana Cloud"]
        checks["Synthetic checks,<br/>SLOs, alert, dashboard"]
    end

    deploy -->|"OIDC role, SSM Run Command"| server
    ghcr -->|"pulled by digest"| server
    params --> server
    server --> s3
    server -->|"metrics and nginx lines"| checks
    checks -->|"checks /login"| server
    checks -->|"alert email"| owner(["Owner"])
    sync -->|"HTTPS, ten fields per item"| site["The public website"]
```

## Where to read next

- [ARCHITECTURE.md](ARCHITECTURE.md): how the whole system fits together, with
  diagrams.
- [RUNBOOK.md](RUNBOOK.md): what to do, from everyday tasks to incidents and
  rebuilding from nothing.
- [DECISIONS.md](DECISIONS.md): why each part is the way it is, indexed by
  area.
- [DATA_MODEL.md](DATA_MODEL.md): what the data means.
- The rest of this file: running it, using it, each part in a few lines, the
  tests, and the known limitations.

Every figure that can be derived is computed when it is asked for, never
stored, so no total can drift from the records it came from. A sale keeps the
figures it was made with, so editing a product never rewrites history. Money
is a whole number of cents everywhere, the HTTP API included.

## Running it

Docker with Compose, and for the tests Python 3 with
`pip install -r requirements-dev.txt`. Settings, the database password
included, live in `.env`, which git and every image leave out:

    cp .env.example .env
    openssl rand -hex 24      # paste as POSTGRES_PASSWORD, and point PSELLS_CONFIG_FILE at the configuration

The first time, make the HTTPS certificate and trust its CA (see "The
certificate" below), then start the stack and create the one account; the
password is at least fifteen characters:

    ./make-certificate.sh
    docker compose up --build -d --wait
    docker compose exec app python set_password.py

Then `https://psells.localhost/`. The terminal application runs in the same
container, against the same database:

    docker compose exec app python psells.py

`docker compose down` stops the stack and keeps the records. The records are
in the `psells_pgdata` volume and the photos in `psells_photos`; never
`docker compose down -v` on the real stack, which deletes both. To try anything on invented records instead, use
the sample stack in [RUNBOOK.md](RUNBOOK.md), "Try something on the sample
stack". The sample business, about 80 products and a year of sales, then
seven items across the workflow with placeholder photos, is
written by `sample_data/generate_seed.py` with the application's own rules,
and a test fails if `seed.sql` is edited by hand.

## Using it

The menu stays at the top of the window. **PSells** opens **Home**: a search
box, what needs doing (items in progress, needing photos, ready to list),
what needs a look (listings not selling, items with room for a price drop),
the balance owed to the partner and the month to date, each count opening the
list it counts. **Items**, **Sales**, **Payments** and **Analytics** are in
the menu, **Add item** is a button, and the gear is **Settings**. The pages
say Items, Partner share and Price (the listed price); the database keeps
its own names. Each page leads with one line, and the rest of what it does
is under **How this works**.

**The web pages**, behind a login:

- **Items**: every item, in one table. With no search or filter it lists the
  items in stock; any search or filter shows every item that matches, sold
  ones too. An item whose every unit went back to the partner is in no
  view, search or count unless the stage Returned is picked; its ID still
  opens it. The search takes a name, a category or an ID: a
  bare ID, such as `42` or `#42`, opens that item, so an ID written on a
  shelf item is one number away. The filters are stage (In progress, Needs
  photos, Ready to list, Listed, Sold, Returned), stock (in, out, all),
  channel (on Instagram, on the website, on Instagram and not on the
  website, not on the website), category and condition, with a sort by newest, waiting longest,
  price, or partner share (highest or lowest first, unknown last). Quick views above the table, each with its count: Needs photos,
  Ready to list, Listed, **Price drops**, **Partner share review**,
  **On Instagram, not website** and **Not on website**. The
  filters are a plain form, so every view is an address that can be
  bookmarked. A row shows the item's stage in its own colour, what it still
  needs, its price and partner share and how long it has waited since it
  was listed (nothing for an item not listed yet), flagged
  when not worth listing and, once listed for the days set as
  `stale_listing_days` in `data/config.json`, when not selling. A click
  anywhere on a row opens the item, and whatever is done there (save,
  cancel, sell, return, delete) comes back to the same view, search,
  filters and sort included, at that item's row. The old addresses (`/`, `/pipeline`,
  `/out-of-stock`, `/price-drops`) open the matching view.
- **Price drops** (a view of Items): listed items that have sat at least
  `stale_listing_days`, or since before PSells recorded listing dates, whose
  price has room to come down above their break-even price, the partner
  share; most room first, and items with no more room than
  `price_drop_minimum_room_cents` in `data/config.json` are left out.
  **Mark reviewed**, or changing an item's price, takes it off the list until it
  has gone `stale_listing_days` again without selling.
  On a phone, and wherever the table scrolls sideways, a row's button is
  under the item's name.
- **Partner share review** (a view of Items): the listed items in stock
  with a known partner share, each with its partner share and the profit
  left at its current price, lowest profit first, to ask the partner about
  a lower share. With `partner_cut_review_profit_cents` set in
  `data/config.json`, only items whose profit is under it are listed;
  unset, every one is. **Mark reviewed**, or changing a listed item's
  partner share, takes it off the list for good.
- **Not on website** and **On Instagram, not website** (views of Items): the
  listed items in stock that the public website does not show, all of them
  or those on Instagram, each with why: not selected or no photo (the
  website sync also needs an item listed and in stock, which these views
  already are).
  An item off the site only for want of its tick has **Post on website**,
  which ticks it; the sync sends it within about 30 seconds.
- **An item's page**: **Sell** and **Return** while it has a unit left, its
  partner share and its profit at its price, flagged **Not worth listing**
  under the minimum in `data/config.json` (`minimum_listing_profit_cents`),
  and its form in sections: Basics, Pricing, Where it's listed (Listed,
  Instagram and Website together, with whether the item as saved is on the
  website and if not why), Listing text, Private notes and Photos. Photos
  are added up to ten at a time with Save changes, from a phone or a
  computer, and can be seen, downloaded one by one or as a zip, and
  deleted. A listed item's page shows its Facebook listing, and its
  Instagram one once **Posted on Instagram** is ticked, filled in from the
  templates in **Settings** and ready to copy, and every item's page links
  to a search for it on Amazon, Best Buy, Walmart and Facebook Marketplace.
  Delete is at the bottom, and asks first.
- **Add item**: the category, name and quantity, with the condition and price
  that almost every item gets; everything else is under **More details**,
  which opens by itself for a problem or a value in it. **Generate listing**,
  on Add and on an item's page, shows the listing what is typed would make,
  before saving. The new item's page opens once it is added.
- **Sales**, **Returns** and **Payments**: every record, newest first, dated
  like "Nov 26"; a click on a row opens it to correct a mistake, and Delete
  is on that page, after a question. A sale keeps its frozen figures, and
  every correction is kept, as the record was, in the `corrections` log.
  **Record payment** is in the Payments menu.
- **Analytics**: headline figures (revenue, profit, margin, units sold and
  units in stock), revenue and profit by month, revenue and profit to date,
  categories by profit and the most profitable products, leaving out any
  category or product that has not sold; charts drawn on the server, since
  no page runs a script. The all-time totals are here and in the API's
  `/dashboard`.
- **Settings**: the category and condition lists (add, rename, hide, or
  delete one no item has) and the Facebook and Instagram listing
  templates.

The pages call the same functions as the terminal application and the API
and do no arithmetic of their own; tests compare all three, and a test parses
every template to keep it so. A login lasts until two hours without a
request, or twelve in all; the password is stored as an Argon2id hash and
the session as a hash of the cookie's value. Every write carries a
per-session form token and is refused when the browser labels it as coming
from another site.

**The terminal application** has the same features as numbered menu items,
from the dashboard to fixing a sale, return or payment.

**The HTTP API**, `api.py`, serves the same data, in cents, behind the same
login. `/openapi.json` describes every endpoint:

    GET  /products, /products/in-stock, /products/out-of-stock, /dashboard
    GET  /sales, /returns, /payments          every record, newest first
    POST /sales                               record a sale
    PUT, DELETE /sales/{id}, /returns/{id}, /payments/{id}
    GET  /session                             the session's form token, for a write

A write sends the token in an `X-Form-Token` header.

## How it runs

**On the Mac.** Three containers under Compose: nginx, the only one that
publishes ports, on the loopback only; the application, FastAPI under uvicorn,
which publishes none; and PostgreSQL 18, which publishes none either. nginx
answers for `psells.localhost` alone, TLS 1.3 only, and sets the security
headers on every response: a content security policy allowing no script and
only the one style block, by its hash. The application believes forwarded
headers from nginx's fixed address alone. Every image and action is pinned
to its digest or commit, and Dependabot proposes each update. Other devices
(phones, a second laptop) reach it through [Tailscale](https://tailscale.com):
only the tailnet's members, with Tailscale's own certificate, while the Mac
is on, and nothing answers on any Wi-Fi; saved to a home screen, it shows
the PSells logo. Details:
[ARCHITECTURE.md](ARCHITECTURE.md), "The Mac's stack".

**Three background jobs** (launchd): the stack started at login; a backup at
09:00 that restores each dump into a throwaway database and counts it before
keeping it, copies it to iCloud Drive encrypted with
[age](https://age-encryption.org) and decrypts that copy to prove it,
archives the items' photos the same way when they have changed, and checks
the certificates; and the analytics rebuilt every hour. Each shows a
notification when it fails. Installing them, and every procedure, is in
[RUNBOOK.md](RUNBOOK.md).

**The certificate.** `make-certificate.sh` makes a certificate authority of
PSells' own, in `~/PSells-CA`, limited by a name constraint to
`psells.localhost` and no IP address, and signs a 397-day certificate with it
into `data/tls/`. The script prints the one command that makes macOS trust
the CA. Renewing is running it again; the morning backup warns a month ahead.

**The demonstration on AWS.** One small EC2 server in Montreal, on AWS's free
plan, with invented records only: no SSH (Session Manager instead), no
long-lived keys, secrets in Parameter Store, a Let's Encrypt certificate,
backups to S3 proved like the Mac's, and its records put back from the seed
every night, since its login is public. It is described in Terraform in
`infra/aws/` and rebuilt from it in about ten minutes. A managed database
(RDS) and a load balancer are in the same Terraform behind a switch, off
since Phase 09 to stay free.

**Shipping.** A push to `main` that passes all five checks deploys itself:
CI builds and scans the images on both architectures, publishes the scanned
ones, and deploys through AWS's OpenID Connect and one SSM document that can
do nothing else, then confirms the server runs that exact image. Rolling
back is the same workflow on an earlier commit.

**Monitoring.** The demo only, on Grafana Cloud's free tier, all in
Terraform in `infra/grafana/`: checks of the login page from three places
every two minutes, an agent sending the server's health and nginx's lines,
two service level objectives over seven days (99.5% of checks pass, 99% of
requests under 500 ms), one alert, and a dashboard. A deliberate outage is
written up in [postmortems/](postmortems/2026-10-05-demo-database-stopped.md).

**Kubernetes.** The same images on a local kind cluster from the manifests in
`k8s/`, with the invented records, at `https://psells.localhost:9443`:
`k8s/up.sh` builds or updates it, `k8s/down.sh` removes it. CI builds the
same cluster from nothing on every push and checks it from outside.

**Analytics.** An ETL, `analytics/etl.py`, rebuilds a star-schema warehouse,
a second PostgreSQL, from the business records every hour, reading as a
read-only role through psells' own functions and committing only if it adds
up to the dashboard. SQL views over it (`analytics/views.sql`) answer the
business questions, and the analytics page reads them as a role that can
read nothing else.

**The public website.** `website.py`, in the `website-sync` container of
`compose.website.yaml`, on the Mac only. Every 30 seconds it builds the
snapshot of the website items (Post on website ticked, listed, a unit
available, a photo) and sends it when it has changed, and every 15 minutes
anyway, by the sync contract kept outside this repository: on 409 it uploads
the photos the site lacks and sends again, backs off on 429 and 500, and
never repeats a 400 or a 401. It reads the database as `psells_website`,
granted only the columns the ten fields come from; the secret is in `.env`
and travels in one header. It is off unless `SITE_URL` and `SYNC_SECRET`
are both set, and never runs on the demo. Home shows how the last sync
went. Setting it up is in [RUNBOOK.md](RUNBOOK.md).

## Running the tests

Against a real PostgreSQL, `db-test`, which holds invented rows only:

    docker compose --profile test up -d --wait db-test
    pytest

The suite builds its tables from `schema.sql` on every run and rolls each
test back, so tests never share rows, and every warning is an error. A test
that has never been seen failing is not trusted: each was broken on purpose
first. The files, one concern each:

| File | Holds |
|---|---|
| `test_domain.py` | the calculations: partner share, stock, dashboard, money, every write's rules |
| `test_features.py` | the terminal application's menu functions, end to end |
| `test_history.py` | the stock lists and the histories |
| `test_corrections.py` | editing and deleting records, and the corrections log |
| `test_seed.py` | the sample records, against the rules and their generator |
| `test_api.py` | the HTTP API, and its answer without a database |
| `test_auth.py`, `test_login.py` | passwords, sessions, and the login on every route |
| `test_forms.py`, `test_cross_site.py` | the form token, and writes from another site |
| `test_web.py` | the pages, against the API, and templates that never compute |
| `test_photos.py` | what is kept of an upload, the photo files and rows, and the photo pages |
| `test_schema.py` | every rule in `schema.sql`, and the migrations building the same |
| `test_connect.py`, `test_migrate.py` | the database connection, and the move out of SQLite |
| `test_backup.py` | the backup, the off-Mac copy, the notifications, the certificate check, the launchd jobs |
| `test_tls.py` | the certificate authority's limit to one name |
| `test_container.py` | the images, Compose, nginx, the security headers, the workflows and the pins |
| `test_deploy.py` | the server's scripts, its timers, and the nightly reset |
| `test_infra.py`, `test_grafana.py` | the Terraform, and the monitoring as code |
| `test_kubernetes.py` | the cluster's manifests, scripts and workflow |
| `test_etl.py`, `test_views.py`, `test_analytics.py` | the warehouse, its views and its roles |
| `test_analytics_page.py`, `test_charts.py` | the analytics page and its charts |
| `test_docs.py` | the documents: files named, diagrams, the restore, the index |

CI runs them on every push, beside a dependency audit, a gitleaks scan of
every commit, shellcheck, `nginx -t`, Terraform's checks, Grype scans of every
image, and the Kubernetes cluster.

## Known limitations

- **The real records are reachable only while the Mac is on and awake**:
  from the Mac, and from the tailnet's devices through Tailscale. A closed
  lid sleeps it, unless it runs on an external display. A small always-on
  machine at home could run the same stack.
- **One account, a password and nothing else**, at least fifteen characters,
  with nginx limiting guesses, shared by the two people who use it, so the
  records do not say who changed what. The demo's is public, and a visitor's
  change is seen by the next until the nightly reset.
- **The terminal application lags the pages**: it prints the research and
  listing fields but does not ask for them, and has no photos or settings.
- **Photos are JPEG or PNG**, kept at 1600 pixels; a HEIC file picked on a
  Mac is refused (an iPhone converts its own when uploading).
- **Monitoring covers the demo only.** The Mac has its notifications, and the
  application's own errors are not in Grafana.
- **The demo is temporary**: it ends with AWS's free plan, about 27 March
  2027 (RUNBOOK.md, "End the demonstration"); the Terraform rebuilds it on a
  paid account.
- **In maintenance since 22 October 2026**: Dependabot proposes patch
  releases monthly; a new minor or major version is a change made on
  purpose.
- **The cluster runs the images it was pinned to**, moved by hand, so it can
  run older code than `main`; a pod being replaced can drop a request.
- **No intake date**, so no inventory ageing, and the sample business cannot
  restock.
- **The Mac's migrations are applied by hand**, after a backup; the demo's
  deploy applies them itself, before the new app starts.
- **The public website changes only while the Mac is on**: it keeps showing
  the last items it was sent, and a change reaches it within about 30
  seconds of the Mac being awake.
- **The API reads, sells and corrects**, and nothing else yet; corrections
  have no page of their own.
- **Two rules live in the application, not the database**: stock never below
  zero, and an intake never edited below what has sold and returned, since a
  `CHECK` sees one row.
- **The terminal application cannot clear a note**, and its partner-share
  question in edit needs an explicit yes or no.
- **Behind Docker Desktop every browser on the Mac shares one login
  allowance**, since nginx sees every connection from Docker's gateway.
- **On the server, nginx's user number is also a system account's** (101,
  `uuidd`), which could read the certificate's key; harmless while it holds
  invented records only.
- **`migrate_to_sqlite.py` no longer runs.** It moved the first JSON files
  once and is kept as the record; `migrate_to_postgres.py` is kept, and
  tested, for the move after it.
