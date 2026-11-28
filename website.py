"""The public website: what PSells sends it.

The website shows what the last snapshot PSells sent it holds, and nothing
else. A snapshot is every item that should be on the website right now, each
made of ten fields and no others, ITEM_FIELDS. Nothing private (the partner's
share, notes, sales, profit, returns, payments, research prices, review dates)
can reach it: the query reads only the columns those ten fields come from, and
each item is built from ITEM_FIELDS alone. A new field is added there on
purpose or not at all.

An item goes on the website when Show on website is ticked, it is listed, it
has a unit available and it has at least one photo. Any other item is left
out, and the website removes it.

The site refuses a whole snapshot for one item that breaks its rules, which
would stop every other change reaching it, a sold item's removal included.
So an item the site would refuse is left out here instead, with the reason,
and the status line names it (decided 27 November 2026).
"""

import hashlib
import json
import os
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import photos
import psells

# The ten fields of a website item, in the order the site lists them. The only
# keys an item ever has; tests hold an item's keys equal to these.
ITEM_FIELDS = ("id", "name", "category", "condition", "listed_price",
               "retail_price", "discontinued", "details", "quantity", "photos")

# The site's limits, as its sync contract states them.
MAX_ITEMS = 500
MAX_PHOTOS = 12
MAX_PHOTO_BYTES = 3 * 1024 * 1024
MAX_QUANTITY = 99
TEXT_LIMITS = {"name": 120, "category": 60, "condition": 60}
MAX_DETAILS = 2000

# Only these columns are read, so nothing else about an item is ever in this
# process to leak. quantity_available is products_view's, sold and returned
# units already taken off.
WEBSITE_PRODUCTS = (
    "SELECT id, name, category, condition, listed_price_cents, "
    "retail_price_cents, retail_discontinued, details, quantity_available "
    "FROM products_view p "
    "WHERE on_website AND listed AND quantity_available > 0 "
    "AND EXISTS (SELECT 1 FROM photos WHERE product_id = p.id) "
    "ORDER BY id"
)

# Each item's photos in photos.product_photos' order, the order PSells shows
# them in: the first is the cover.
WEBSITE_PHOTOS = (
    "SELECT product_id, file_name FROM photos "
    "WHERE product_id = ANY(%s) ORDER BY product_id, added_at, id"
)


@dataclass
class Snapshot:
    """One snapshot ready to send.

    body is the JSON object the site receives. photo_paths maps each photo
    hash in it to the file whose bytes make that hash, for the photos the
    site asks for. left_out is (id, reason) for every item that should have
    been on the website and was not, for the status line. fingerprint is the
    hash of the items alone, so two snapshots of the same items match
    whenever they were made.
    """
    body: dict
    photo_paths: dict = field(default_factory=dict)
    left_out: list = field(default_factory=list)
    fingerprint: str = ""

    @property
    def sendable(self):
        """False for an empty snapshot the site would refuse: items that
        exist but were every one left out."""
        return bool(self.body["items"]) or self.body.get("confirm_empty", False)


# A photo file's SHA-256, by its name, size and modified time. An upload's
# name is new every time, but not every name is: the sample photos are
# sample-1.jpg to sample-5.jpg wherever they are copied in, and a seed made
# again copies new bytes under the same names. tar keeps each file's own
# modified time, so a file replaced that way has a new key and is read again;
# a file left alone is read once per process.
_hashes = {}


def photo_hash(file_name):
    """The size and lowercase hex SHA-256 of one stored photo file."""
    path = photos.path_of({"file_name": file_name})
    status = os.stat(path)
    key = (file_name, status.st_size, status.st_mtime_ns)
    if key not in _hashes:
        digest = hashlib.sha256()
        with open(path, "rb") as f:
            for block in iter(lambda: f.read(1024 * 1024), b""):
                digest.update(block)
        _hashes[key] = digest.hexdigest()
    return status.st_size, _hashes[key]


def slug(name):
    """A category's web address, made as the site makes it: accents removed,
    lowercase, every run of other characters one dash, none at either end,
    80 characters at most. Two names with the same slug break a snapshot."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", name)
                    if not "̀" <= c <= "ͯ")
    return re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")[:80].rstrip("-")


def _length(text):
    """Characters as the site counts them, in UTF-16 units, so an emoji
    counts two, as it does there."""
    return len(text.encode("utf-16-le")) // 2


def item_problem(item, category_owners):
    """Why the site would refuse this item, or None.

    category_owners maps each slug to the first category name that made it
    in this snapshot, and is filled in here as items pass.
    """
    for key, limit in TEXT_LIMITS.items():
        value = item[key]
        if not value:
            return f"no {key}"
        if "\n" in value or "\r" in value:
            return f"{key} is more than one line"
        if _length(value) > limit:
            return f"{key} over {limit} characters"
    if _length(item["details"]) > MAX_DETAILS:
        return f"details over {MAX_DETAILS} characters"
    if item["listed_price"] is None or item["listed_price"] < 1:
        return "no listed price"
    if item["quantity"] > MAX_QUANTITY:
        return f"more than {MAX_QUANTITY} available"
    if len(item["photos"]) > MAX_PHOTOS:
        return f"more than {MAX_PHOTOS} photos"

    category_slug = slug(item["category"])
    if not category_slug:
        return "category has no letter or digit"
    owner = category_owners.setdefault(category_slug, item["category"])
    if owner != item["category"]:
        return f'category "{item["category"]}" makes the same web address as "{owner}"'
    return None


def snapshot_item(product, photo_hashes):
    """One website item from a row of WEBSITE_PRODUCTS and its photos' hashes,
    in order. Built from ITEM_FIELDS and nothing else.

    Money stays in cents. A retail price is sent only when there is one: not
    yet researched is None, and a product discontinued at retail stores 0,
    which means it has none, so both go as null (decided 27 November 2026).
    """
    retail = product["retail_price_cents"]
    values = {
        "id": str(product["id"]),
        "name": product["name"].strip(),
        "category": product["category"].strip(),
        "condition": (product["condition"] or "").strip(),
        "listed_price": product["listed_price_cents"],
        "retail_price": retail if retail else None,
        "discontinued": bool(product["retail_discontinued"]),
        "details": product["details"],
        "quantity": product["quantity_available"],
        "photos": list(photo_hashes),
    }
    return {key: values[key] for key in ITEM_FIELDS}


def build_snapshot(connection, now=None):
    """The snapshot of every website item as the database holds them now.

    confirm_empty is set only when the query found no website item at all,
    which is the one time the site is told to show nothing. An item left out
    for breaking a rule still counts as a website item: if every one were
    left out, items would be empty without confirm_empty, and such a
    snapshot is never sent (see sendable), so a mistake cannot empty the
    site.
    """
    now = now or datetime.now(timezone.utc)
    products = connection.execute(WEBSITE_PRODUCTS).fetchall()

    files = {}
    if products:
        for row in connection.execute(
                WEBSITE_PHOTOS, ([p["id"] for p in products],)).fetchall():
            files.setdefault(row["product_id"], []).append(row["file_name"])

    items, left_out, photo_paths, category_owners = [], [], {}, {}
    for product in products:
        hashes, paths, too_big = [], {}, False
        for file_name in files.get(product["id"], []):
            size, digest = photo_hash(file_name)
            too_big = too_big or size > MAX_PHOTO_BYTES
            # The same picture uploaded twice is one photo to the site, which
            # refuses a hash repeated within an item. Kept where it first is.
            if digest not in paths:
                hashes.append(digest)
                paths[digest] = photos.path_of({"file_name": file_name})

        item = snapshot_item(product, hashes)
        problem = ("a photo over 3 MB" if too_big
                   else item_problem(item, category_owners))
        if problem is None and len(items) == MAX_ITEMS:
            problem = f"more than {MAX_ITEMS} website items"
        if problem is not None:
            left_out.append((item["id"], problem))
            continue

        items.append(item)
        photo_paths.update(paths)

    fingerprint = hashlib.sha256(json.dumps(
        items, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    generated_at = now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    body = {"snapshot_id": f"{generated_at}-{fingerprint[:8]}",
            "generated_at": generated_at,
            "items": items}
    if not products:
        body["confirm_empty"] = True

    return Snapshot(body=body, photo_paths=photo_paths, left_out=left_out,
                    fingerprint=fingerprint)


# Sending it ----------------------------------------------------------------------
#
# The flow is the sync contract's: POST the snapshot; on 409 photos_missing,
# PUT each photo it names and POST the same snapshot again. Every step is
# safe to repeat. The shared secret goes in the Authorization header and
# nowhere else: never in an address, a log line, an error or the status row.

HEARTBEAT = timedelta(minutes=15)
# A 500, or no answer at all, is tried again after each of these, then left
# until the next heartbeat.
BACKOFF_SECONDS = (30, 120, 600)
# A 429 is waited out as the site asks, within reason, this many times.
RATE_LIMIT_TRIES = 3
RETRY_AFTER_DEFAULT = 60
RETRY_AFTER_MAX = 600
# The snapshot is sent at most this many times in one attempt: once, and
# again after each round of photos the site asked for.
POSTS_PER_ATTEMPT = 3
TIMEOUT_SECONDS = 30
MIN_SECRET_LENGTH = 32
# Plain http only to this machine, for testing against a local copy of the
# site.
LOCAL_HOSTS = {"localhost", "127.0.0.1", "host.docker.internal"}
ERROR_CODE = re.compile(r"[a-z_]{1,40}")
MESSAGE_LIMIT = 500


class SettingsError(ValueError):
    """SITE_URL or SYNC_SECRET set, but not to something usable."""


@dataclass(frozen=True)
class Settings:
    site_url: str
    # Kept out of repr, so printing the settings never prints the secret.
    secret: str = field(repr=False)


def load_settings(environ):
    """The sync's settings, or None when it is off.

    Off unless SITE_URL and SYNC_SECRET are both set, and always off on the
    public demo (PSELLS_DEMO=1), which must never push anything, whatever
    its environment holds. Raises SettingsError for a value that is set but
    unusable; the message never repeats the secret.
    """
    if environ.get("PSELLS_DEMO", "") == "1":
        return None
    url = environ.get("SITE_URL", "").strip()
    secret = environ.get("SYNC_SECRET", "").strip()
    if not url or not secret:
        return None

    parts = urllib.parse.urlsplit(url)
    local = parts.hostname in LOCAL_HOSTS
    if parts.scheme != "https" and not (parts.scheme == "http" and local):
        raise SettingsError("SITE_URL must start with https:// "
                            "(http:// only for this machine)")
    if (parts.username or parts.password or parts.query or parts.fragment
            or parts.path not in ("", "/")):
        raise SettingsError("SITE_URL must be the site's address alone, "
                            "like https://example.com")
    if len(secret) < MIN_SECRET_LENGTH:
        raise SettingsError(f"SYNC_SECRET must be at least "
                            f"{MIN_SECRET_LENGTH} characters")
    return Settings(site_url=f"{parts.scheme}://{parts.netloc}", secret=secret)


@dataclass
class Reply:
    status: int
    headers: dict
    data: dict


class SiteUnreachable(OSError):
    """No HTTP answer at all: refused, timed out, or the name not found."""


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    # A redirect would carry the Authorization header to wherever it points,
    # so none is followed; it comes back as the reply it is.
    def redirect_request(self, *args, **kwargs):
        return None


class Site:
    """The website, over HTTP. Tests use a stand-in with the same request."""

    def __init__(self, settings):
        self.settings = settings
        self.opener = urllib.request.build_opener(_NoRedirects)

    def request(self, method, path, body, content_type):
        req = urllib.request.Request(
            self.settings.site_url + path, data=body, method=method,
            headers={"Authorization": f"Bearer {self.settings.secret}",
                     "Content-Type": content_type,
                     "Accept": "application/json",
                     "User-Agent": "psells-website-sync"})
        try:
            with self.opener.open(req, timeout=TIMEOUT_SECONDS) as response:
                return _reply(response.status, response.headers, response.read())
        except urllib.error.HTTPError as error:
            with error:
                return _reply(error.code, error.headers, error.read())
        except (urllib.error.URLError, OSError) as error:
            reason = getattr(error, "reason", error)
            raise SiteUnreachable(f"no answer from the site ({type(reason).__name__})") from None


def _reply(status, headers, raw):
    try:
        data = json.loads(raw) if raw else {}
    except ValueError:
        data = {}
    return Reply(status, dict(headers or {}),
                 data if isinstance(data, dict) else {})


@dataclass
class Outcome:
    """What one attempt came to.

    result is "applied" or "failed". wait says what may trigger the next
    attempt: "change" (a different snapshot, or the heartbeat), "heartbeat"
    only (a 401, or a site that kept failing: never a loop), or "new
    snapshot" only (a 400: the same snapshot would be refused again).
    fingerprint is that of the last snapshot built in the attempt, the one
    the next cycle's snapshot is compared with.
    """
    result: str
    message: str
    item_count: int | None = None
    wait: str = "change"
    fingerprint: str | None = None


def _error_code(reply):
    code = reply.data.get("error")
    return code if isinstance(code, str) and ERROR_CODE.fullmatch(code) else "error"


def _describe(reply):
    """A failed reply as one short line: the status, the site's error code,
    and for invalid_snapshot its first problem. Never a header."""
    text = f"{reply.status} {_error_code(reply)}"
    details = reply.data.get("details")
    if isinstance(details, list) and details and isinstance(details[0], dict):
        first = details[0]
        text += f": {first.get('path', '')} {first.get('problem', '')}".rstrip()
    return text[:MESSAGE_LIMIT]


def _retry_after(reply):
    value = str(reply.headers.get("Retry-After", reply.headers.get("retry-after", "")))
    return min(int(value), RETRY_AFTER_MAX) if value.isdigit() else RETRY_AFTER_DEFAULT


class _Ended(Exception):
    """Ends an attempt early with its Outcome."""

    def __init__(self, outcome):
        super().__init__(outcome.message)
        self.outcome = outcome


def _send(site, sleep, method, path, content_type, body_for):
    """One request, waited out through 429s and tried again through 500s and
    silences. Any other reply is returned as it is.

    body_for is called for every try, so a snapshot sent again after a wait
    is built again first: an item sold during a ten-minute backoff is not
    put back on the site by the retry.
    """
    backoff = list(BACKOFF_SECONDS)
    rate_limited = 0
    while True:
        try:
            reply = site.request(method, path, body_for(), content_type)
        except SiteUnreachable as error:
            if not backoff:
                raise _Ended(Outcome("failed", str(error), wait="heartbeat")) from None
            sleep(backoff.pop(0))
            continue
        if reply.status == 429:
            rate_limited += 1
            if rate_limited > RATE_LIMIT_TRIES:
                raise _Ended(Outcome("failed", _describe(reply), wait="heartbeat"))
            sleep(_retry_after(reply))
        elif reply.status >= 500:
            if not backoff:
                raise _Ended(Outcome("failed", _describe(reply), wait="heartbeat"))
            sleep(backoff.pop(0))
        else:
            return reply


def _upload(site, sleep, snapshot, missing):
    """PUT each photo the site asked for, the stored JPEG's bytes as they
    are. Raises _Ended with the Outcome that ends the attempt, if one does."""
    for digest in missing:
        path = snapshot.photo_paths.get(digest) if isinstance(digest, str) else None
        if path is None:
            raise _Ended(Outcome("failed", "409 photos_missing: the site asked "
                                 "for a photo not in this snapshot",
                                 wait="new snapshot"))
        with open(path, "rb") as f:
            data = f.read()
        if hashlib.sha256(data).hexdigest() != digest:
            # Replaced since it was hashed: the next snapshot hashes it again.
            _hashes.clear()
            raise _Ended(Outcome("failed", "a photo changed while it was being sent"))
        reply = _send(site, sleep, "PUT", f"/api/sync/photos/{digest}",
                      "image/jpeg", lambda: data)
        if reply.status not in (200, 201):
            raise _Ended(Outcome("failed", f"photo upload: {_describe(reply)}",
                                 wait="heartbeat" if reply.status == 401
                                 else "new snapshot"))


def _left_out_text(snapshot):
    return "; ".join(f"left out #{item_id}: {reason}"
                     for item_id, reason in snapshot.left_out)


def sync_once(site, build, sleep=time.sleep, first=None):
    """Send the website items through the whole flow and say what it came to.

    build() makes a snapshot from the database as it is at that moment, and
    is called before every POST, the first excepted when first is given:
    after a wait, and after the photos a 409 asked for, which may themselves
    have waited. So what reaches the site is never older than the last wait.
    The site changes nothing on a 409, so the snapshot sent after one may be
    newer than the one it answered; any photo it lacks is asked for again.
    """
    latest = None

    def snapshot_body():
        nonlocal latest, first
        latest, first = (first or build()), None
        if not latest.sendable:
            raise _Ended(Outcome("failed",
                                 "not sent: every website item was left out. "
                                 + _left_out_text(latest),
                                 wait="new snapshot"))
        return json.dumps(latest.body, ensure_ascii=False).encode()

    def ended(outcome):
        outcome.fingerprint = latest.fingerprint if latest else None
        return outcome

    try:
        for _ in range(POSTS_PER_ATTEMPT):
            reply = _send(site, sleep, "POST", "/api/sync", "application/json",
                          snapshot_body)
            if reply.status == 200 and reply.data.get("status") == "applied":
                count = reply.data.get("item_count")
                return ended(Outcome("applied", _left_out_text(latest),
                                     count if isinstance(count, int) else
                                     len(latest.body["items"])))
            if reply.status == 409 and reply.data.get("error") == "photos_missing":
                missing = reply.data.get("missing")
                if not isinstance(missing, list) or not missing:
                    return ended(Outcome("failed", _describe(reply),
                                         wait="new snapshot"))
                _upload(site, sleep, latest, missing)
                continue
            # 400, 401, 413 and the rest: sending it again unchanged would
            # be refused the same way.
            return ended(Outcome("failed", _describe(reply),
                                 wait="heartbeat" if reply.status == 401
                                 else "new snapshot"))
        return ended(Outcome("failed", "409 photos_missing: still missing "
                             "after uploading them", wait="heartbeat"))
    except _Ended as stop:
        return ended(stop.outcome)


@dataclass
class State:
    """What the running sync remembers between cycles."""
    fingerprint: str | None = None
    attempted_at: datetime | None = None
    wait: str = "change"


def due(state, snapshot, now):
    """Whether this cycle sends: on a change, and every HEARTBEAT anyway.
    After a 400 only a different snapshot is sent; after a 401, or a site
    that kept failing, nothing until the heartbeat, whatever changes."""
    if state.attempted_at is None:
        return True
    changed = snapshot.fingerprint != state.fingerprint
    heartbeat = now - state.attempted_at >= HEARTBEAT
    if state.wait == "new snapshot":
        return changed
    if state.wait == "heartbeat":
        return heartbeat
    return changed or heartbeat


def record_status(connection, outcome, now):
    """Keep this attempt in website_sync_status's one row, for the home page.
    applied_at moves only when the site applied a snapshot."""
    with connection.transaction():
        connection.execute(
            "INSERT INTO website_sync_status "
            "(id, attempted_at, applied_at, result, message, item_count) "
            "VALUES (true, %s, CASE WHEN %s = 'applied' THEN %s::timestamptz END, "
            "%s, %s, %s) "
            "ON CONFLICT (id) DO UPDATE SET "
            "attempted_at = EXCLUDED.attempted_at, "
            "applied_at = COALESCE(EXCLUDED.applied_at, "
            "website_sync_status.applied_at), "
            "result = EXCLUDED.result, message = EXCLUDED.message, "
            "item_count = EXCLUDED.item_count",
            (now, outcome.result, now, outcome.result,
             outcome.message[:MESSAGE_LIMIT], outcome.item_count))


# Only one sync runs at a time: this lock within the process, and a
# PostgreSQL advisory lock across processes, so a second container, or a run
# by hand beside the service, waits its turn rather than sending too. A cycle
# that finds either taken sends nothing; the next one uses the latest data.
_running = threading.Lock()
LOCK_KEY = 0x7053656C6C735765   # "pSellsWe": any fixed number, PSells' own


def run_cycle(connection, site, state, now=None, sleep=time.sleep):
    """One cycle: build the snapshot, and send it if it is due. Returns the
    Outcome, or None when nothing was sent, a sync already running included."""
    if not _running.acquire(blocking=False):
        return None
    try:
        if not connection.execute("SELECT pg_try_advisory_lock(%s) AS got",
                                  (LOCK_KEY,)).fetchone()["got"]:
            return None
        try:
            return _cycle(connection, site, state, now, sleep)
        finally:
            connection.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))
    finally:
        _running.release()


def _cycle(connection, site, state, now, sleep):
    now = now or datetime.now(timezone.utc)
    snapshot = build_snapshot(connection, now)
    if not due(state, snapshot, now):
        return None
    outcome = sync_once(site, lambda: build_snapshot(connection), sleep,
                        first=snapshot)
    record_status(connection, outcome, now)
    state.fingerprint = outcome.fingerprint
    state.attempted_at = now
    state.wait = outcome.wait
    print(f"{now:%Y-%m-%d %H:%M:%S}  {outcome.result}"
          + (f"  {outcome.item_count} items" if outcome.item_count is not None else "")
          + (f"  {outcome.message}" if outcome.message else ""), flush=True)
    return outcome


# The job ---------------------------------------------------------------------------
#
# Run by the website-sync service of compose.website.yaml: python website.py.

POLL_SECONDS = 30


def _say(text):
    print(f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S}  {text}", flush=True)


def main(environ=os.environ, connect=None, sleep=time.sleep, cycles=None):
    """Poll the database every POLL_SECONDS and send when a cycle is due,
    for ever, or for cycles cycles in a test.

    Off, it sends nothing, ever, and sits idle rather than exiting, since
    the service is restarted whenever it stops. A lost database is connected
    to again on the next cycle; any other failure in a cycle is reported by
    its kind, never its text, which could hold an address, and the next
    cycle tries afresh.
    """
    connect = connect or psells.connect

    try:
        settings = load_settings(environ)
    except SettingsError as error:
        _say(f"website sync is off: {error}")
        settings = None
    else:
        if settings is None:
            _say("website sync is off: SITE_URL and SYNC_SECRET are not both set")
    if settings is None:
        while cycles is None or cycles > 0:
            sleep(POLL_SECONDS * 60)
            cycles = None if cycles is None else cycles - 1
        return

    _say(f"website sync on, sending to {settings.site_url}")
    site, state, connection = Site(settings), State(), None
    while cycles is None or cycles > 0:
        try:
            if connection is None:
                connection = connect()
            run_cycle(connection, site, state)
        except Exception as error:
            _say(f"cycle failed: {type(error).__name__}")
            if connection is not None:
                connection.close()
            connection = None
        cycles = None if cycles is None else cycles - 1
        sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
