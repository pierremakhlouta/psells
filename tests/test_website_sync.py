"""Sending the website snapshot: the flow, the retries and the off switch.

A fake site stands in for the public website, so nothing here touches a network.
Every value is invented, the secret included.
"""

import hashlib
import io
import json
import urllib.error
from datetime import datetime, timedelta, timezone

import pytest

import website
import psycopg

from helpers import TEST_DATABASE_URL, add_product, add_sale
from test_website import add_photo, fresh_hashes, website_item  # noqa: F401

NOW = datetime(2026, 11, 27, 18, 0, tzinfo=timezone.utc)
SECRET = "test-secret-" + "0123456789abcdef" * 3
ENV = {"SITE_URL": "https://psells.example", "SYNC_SECRET": SECRET}


class FakeSite:
    """Answers as the contract says the site does, unless told otherwise:
    replies queued in script are given first, in order, one per request."""

    def __init__(self, *script, known=()):
        self.script = list(script)
        self.photos = set(known)
        self.requests = []

    def request(self, method, path, body, content_type):
        self.requests.append((method, path, body, content_type))
        if self.script:
            reply = self.script.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply
        if method == "POST" and path == "/api/sync":
            snap = json.loads(body)
            missing = sorted({h for item in snap["items"] for h in item["photos"]}
                             - self.photos)
            if missing:
                return website.Reply(409, {}, {"error": "photos_missing",
                                               "missing": missing})
            return website.Reply(200, {}, {"status": "applied",
                                           "item_count": len(snap["items"])})
        if method == "PUT" and path.startswith("/api/sync/photos/"):
            digest = path.rsplit("/", 1)[1]
            if hashlib.sha256(body).hexdigest() != digest:
                return website.Reply(400, {}, {"error": "hash_mismatch"})
            new = digest not in self.photos
            self.photos.add(digest)
            return website.Reply(201 if new else 200, {}, {"status": "stored"})
        return website.Reply(405, {}, {"error": "method_not_allowed"})

    def posts(self):
        return [r for r in self.requests if r[0] == "POST"]

    def puts(self):
        return [r for r in self.requests if r[0] == "PUT"]


def reply(code, error=None, headers=None, **data):
    return website.Reply(code, headers or {},
                         {**({"error": error} if error else {}), **data})


class Sleeps(list):
    def __call__(self, seconds):
        self.append(seconds)


@pytest.fixture
def sleeps():
    return Sleeps()


def send(db, site, sleeps):
    return website.sync_once(site, lambda: website.build_snapshot(db, NOW),
                             sleeps)


# The settings: off unless both are set -----------------------------------------

@pytest.mark.parametrize("environ", [
    {},
    {"SITE_URL": "https://psells.example"},
    {"SYNC_SECRET": SECRET},
    {"SITE_URL": "", "SYNC_SECRET": SECRET},
    {"SITE_URL": "https://psells.example", "SYNC_SECRET": "  "},
    # The public demo, whatever its environment holds.
    {**ENV, "PSELLS_DEMO": "1"},
])
def test_the_sync_is_off_unless_both_values_are_set(environ):
    assert website.load_settings(environ) is None


def test_with_both_set_the_sync_is_on():
    settings = website.load_settings(ENV)

    assert settings.site_url == "https://psells.example"
    assert settings.secret == SECRET
    assert SECRET not in repr(settings)


@pytest.mark.parametrize("url, expected", [
    ("https://psells.example/", "https://psells.example"),
    ("http://host.docker.internal:8080", "http://host.docker.internal:8080"),
    ("http://localhost:8080", "http://localhost:8080"),
])
def test_an_address_is_used_as_the_site_alone(url, expected):
    assert website.load_settings({**ENV, "SITE_URL": url}).site_url == expected


@pytest.mark.parametrize("url", [
    "http://psells.example",              # plain http beyond this machine
    "ftp://psells.example",
    "https://psells.example/api/sync",
    "https://psells.example/?key=1",
    "https://someone:pw@psells.example",
])
def test_an_unusable_address_is_refused(url):
    with pytest.raises(website.SettingsError):
        website.load_settings({**ENV, "SITE_URL": url})


def test_a_short_secret_is_refused_without_repeating_it():
    with pytest.raises(website.SettingsError) as caught:
        website.load_settings({**ENV, "SYNC_SECRET": "short-secret-value"})

    assert "short-secret-value" not in str(caught.value)


# The secret travels in the header only ------------------------------------------

class FakeResponse(io.BytesIO):
    def __init__(self, status, body):
        super().__init__(json.dumps(body).encode())
        self.status = status
        self.headers = {}


def test_the_secret_is_sent_in_the_authorization_header_and_not_the_address(
        monkeypatch):
    site = website.Site(website.load_settings(ENV))
    sent = []
    monkeypatch.setattr(site.opener, "open", lambda req, timeout: (
        sent.append(req) or FakeResponse(200, {"status": "applied"})))

    got = site.request("POST", "/api/sync", b"{}", "application/json")

    (req,) = sent
    assert got.status == 200
    assert req.full_url == "https://psells.example/api/sync"
    assert SECRET not in req.full_url
    assert req.get_header("Authorization") == f"Bearer {SECRET}"
    assert req.get_header("Content-type") == "application/json"


def test_an_error_reply_is_read_and_no_answer_says_so_without_the_secret(
        monkeypatch):
    site = website.Site(website.load_settings(ENV))

    def refused(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {},
                                     io.BytesIO(b'{"error": "unauthorized"}'))
    monkeypatch.setattr(site.opener, "open", refused)
    assert site.request("GET", "/api/sync/status", None, "application/json") \
        == website.Reply(401, {}, {"error": "unauthorized"})

    def silent(req, timeout):
        raise urllib.error.URLError(ConnectionRefusedError(SECRET))
    monkeypatch.setattr(site.opener, "open", silent)
    with pytest.raises(website.SiteUnreachable) as caught:
        site.request("POST", "/api/sync", b"{}", "application/json")
    assert SECRET not in str(caught.value)


def test_a_redirect_is_never_followed():
    # Following one would carry the Authorization header to wherever it led.
    assert website._NoRedirects().redirect_request(
        None, None, 302, "Found", {}, "https://elsewhere.example/") is None


# The flow ---------------------------------------------------------------------

def test_a_site_with_every_photo_applies_the_snapshot_at_once(db, sleeps):
    photo = website_item(db, 1)
    site = FakeSite(known={photo})

    outcome = send(db, site, sleeps)

    assert (outcome.result, outcome.item_count) == ("applied", 1)
    assert [r[:2] for r in site.requests] == [("POST", "/api/sync")]
    assert site.requests[0][3] == "application/json"
    assert sleeps == []


def test_missing_photos_are_put_then_the_same_snapshot_is_sent_again(
        db, sleeps):
    known = website_item(db, 1)
    second = add_photo(db, 1)
    third = website_item(db, 2)
    site = FakeSite(known={known})

    outcome = send(db, site, sleeps)

    assert outcome.result == "applied"
    # Each one the site named, in the order it named them, and no other.
    assert [r[:2] for r in site.requests] == [
        ("POST", "/api/sync"),
        *[("PUT", f"/api/sync/photos/{h}") for h in sorted([second, third])],
        ("POST", "/api/sync")]
    first_post, second_post = site.posts()
    assert first_post[2] == second_post[2]
    snap = website.build_snapshot(db, NOW)
    for _, path, body, content_type in site.puts():
        with open(snap.photo_paths[path.rsplit("/", 1)[1]], "rb") as f:
            assert body == f.read()
        assert content_type == "image/jpeg"


def test_a_photo_the_snapshot_does_not_hold_is_never_sent(db, sleeps):
    website_item(db, 1)
    site = FakeSite(reply(409, "photos_missing", missing=["ab" * 32]))

    outcome = send(db, site, sleeps)

    assert outcome.result == "failed"
    assert site.puts() == []


def test_photos_still_missing_after_uploading_stop_after_three_posts(
        db, sleeps):
    photo = website_item(db, 1)
    stuck = reply(409, "photos_missing", missing=[photo])
    site = FakeSite(stuck, reply(201), stuck, reply(201), stuck)

    outcome = send(db, site, sleeps)

    assert len(site.posts()) == website.POSTS_PER_ATTEMPT == 3
    assert (outcome.result, outcome.wait) == ("failed", "heartbeat")


def test_an_empty_snapshot_is_sent_with_confirm_empty(db, sleeps):
    site = FakeSite()

    outcome = send(db, site, sleeps)

    (post,) = site.posts()
    assert json.loads(post[2])["confirm_empty"] is True
    assert outcome.result == "applied"


def test_items_every_one_left_out_send_nothing(db, sleeps):
    website_item(db, 1, name="x" * 121)
    site = FakeSite()

    outcome = send(db, site, sleeps)

    assert site.requests == []
    assert outcome.result == "failed"
    assert "left out #1: name over 120 characters" in outcome.message


def test_an_applied_snapshot_names_what_was_left_out(db, sleeps):
    website_item(db, 1)
    website_item(db, 2, quantity_received=100)

    outcome = send(db, FakeSite(), sleeps)

    assert outcome.result == "applied"
    assert outcome.message == "left out #2: more than 99 available"


# Errors ------------------------------------------------------------------------

def test_a_rate_limit_is_waited_out_as_the_site_asks(db, sleeps):
    website_item(db, 1)
    site = FakeSite(reply(429, "rate_limited", {"Retry-After": "7"}))

    outcome = send(db, site, sleeps)

    assert outcome.result == "applied"
    assert sleeps == [7]


def test_a_rate_limit_that_goes_on_is_left_until_the_heartbeat(db, sleeps):
    website_item(db, 1)
    limited = reply(429, "rate_limited", {"Retry-After": "99999"})
    site = FakeSite(*[limited] * 10)

    outcome = send(db, site, sleeps)

    assert len(site.requests) == website.RATE_LIMIT_TRIES + 1
    assert sleeps == [website.RETRY_AFTER_MAX] * website.RATE_LIMIT_TRIES
    assert (outcome.result, outcome.wait) == ("failed", "heartbeat")
    assert outcome.message == "429 rate_limited"


def test_a_server_error_is_tried_again_with_backoff(db, sleeps):
    website_item(db, 1)
    site = FakeSite(reply(500, "server_error"), reply(500, "server_error"))

    outcome = send(db, site, sleeps)

    assert outcome.result == "applied"
    assert sleeps == [30, 120]


def test_a_site_that_keeps_failing_is_left_until_the_heartbeat(db, sleeps):
    website_item(db, 1)
    site = FakeSite(*[reply(500, "server_error")] * 2,
                    *[website.SiteUnreachable("no answer from the site")] * 8)

    outcome = send(db, site, sleeps)

    assert sleeps == [30, 120, 600]
    assert len(site.requests) == 4
    assert (outcome.result, outcome.wait) == ("failed", "heartbeat")
    assert outcome.message == "no answer from the site"


@pytest.mark.parametrize("status, error, wait", [
    (400, "invalid_snapshot", "new snapshot"),
    (400, "empty_snapshot", "new snapshot"),
    (413, "too_large", "new snapshot"),
    (401, "unauthorized", "heartbeat"),
])
def test_a_refusal_is_never_sent_again_in_the_same_attempt(
        db, sleeps, status, error, wait):
    website_item(db, 1)
    site = FakeSite(reply(status, error), *[reply(200, status="applied")] * 3)

    outcome = send(db, site, sleeps)

    assert len(site.requests) == 1
    assert sleeps == []
    assert (outcome.result, outcome.message, outcome.wait) == (
        "failed", f"{status} {error}", wait)


def test_an_invalid_snapshot_names_its_first_problem(db, sleeps):
    website_item(db, 1)
    site = FakeSite(reply(400, "invalid_snapshot", details=[
        {"path": "items[0].name", "problem": "must be one line"}]))

    assert send(db, site, sleeps).message == (
        "400 invalid_snapshot: items[0].name must be one line")


def test_an_unauthorized_photo_upload_waits_for_the_heartbeat(db, sleeps):
    photo = website_item(db, 1)
    site = FakeSite(reply(409, "photos_missing", missing=[photo]),
                    reply(401, "unauthorized"))

    outcome = send(db, site, sleeps)

    assert len(site.requests) == 2
    assert (outcome.message, outcome.wait) == (
        "photo upload: 401 unauthorized", "heartbeat")


def test_a_strange_error_code_is_not_repeated(db, sleeps):
    website_item(db, 1)
    site = FakeSite(reply(400, "<script>" + SECRET))

    assert send(db, site, sleeps).message == "400 error"


# A retry sends what the database holds then -------------------------------------

class SellDuring(Sleeps):
    """A sleep during which the last unit of an item is sold."""

    def __init__(self, db, product_id):
        super().__init__()
        self.db, self.product_id = db, product_id

    def __call__(self, seconds):
        super().__call__(seconds)
        if len(self) == 1:
            add_sale(self.db, 99, self.product_id, 1)


def posted_ids(site):
    return [[item["id"] for item in json.loads(post[2])["items"]]
            for post in site.posts()]


@pytest.mark.parametrize("trouble", [
    reply(500, "server_error"),
    reply(429, "rate_limited", {"Retry-After": "600"}),
    website.SiteUnreachable("no answer from the site"),
])
def test_an_item_sold_during_a_backoff_is_not_in_the_retry(db, trouble):
    for product_id in (1, 2):
        website_item(db, product_id, quantity_received=1)
    sleeps = SellDuring(db, 1)
    site = FakeSite(trouble, known=website.build_snapshot(db, NOW).photo_paths)

    outcome = send(db, site, sleeps)

    assert posted_ids(site) == [["1", "2"], ["2"]]
    assert (outcome.result, outcome.item_count) == ("applied", 1)
    # The next cycle compares with what was sent last, not what was first
    # built, so the sale is not sent a second time as a change.
    assert outcome.fingerprint == website.build_snapshot(db, NOW).fingerprint


def test_after_a_retry_the_next_cycle_compares_with_what_was_sent(db, capsys):
    # The sale went out with the retry, so the next cycle has no change to
    # send; it would, if it compared with the snapshot built before the wait.
    for product_id in (1, 2):
        website_item(db, product_id, quantity_received=1)
    site = FakeSite(reply(500, "server_error"),
                    known=website.build_snapshot(db, NOW).photo_paths)
    state = website.State()
    website.run_cycle(db, site, state, NOW, SellDuring(db, 1))

    assert website.run_cycle(db, site, state, NOW + timedelta(minutes=1),
                             Sleeps()) is None
    assert len(site.posts()) == 2


def test_an_item_sold_while_a_photo_upload_waits_is_not_in_the_resend(db):
    known = website_item(db, 1, quantity_received=1)
    waiting = website_item(db, 2, quantity_received=1)
    sleeps = SellDuring(db, 2)
    site = FakeSite(reply(409, "photos_missing", missing=[waiting]),
                    reply(500, "server_error"), known={known})

    outcome = send(db, site, sleeps)

    assert sleeps == [30]
    assert posted_ids(site) == [["1", "2"], ["1"]]
    assert outcome.result == "applied"


def test_a_retry_with_nothing_left_sends_an_empty_snapshot_confirmed(db):
    website_item(db, 1, quantity_received=1)
    sleeps = SellDuring(db, 1)
    site = FakeSite(reply(500, "server_error"),
                    known=website.build_snapshot(db, NOW).photo_paths)

    send(db, site, sleeps)

    assert json.loads(site.posts()[1][2]) == {
        **json.loads(site.posts()[1][2]), "items": [], "confirm_empty": True}


# One sync at a time -------------------------------------------------------------

class TriggerDuring(Sleeps):
    """A sleep during which another cycle is started, as a change or the
    heartbeat would start one."""

    def __init__(self, start):
        super().__init__()
        self.start, self.results = start, []

    def __call__(self, seconds):
        super().__call__(seconds)
        self.results.append(self.start())


def test_a_trigger_during_a_backoff_starts_no_second_sync(db, capsys):
    website_item(db, 1)
    site = FakeSite(reply(500, "server_error"), reply(500, "server_error"),
                    known=website.build_snapshot(db, NOW).photo_paths)
    later = NOW + timedelta(hours=1)
    sleeps = TriggerDuring(lambda: website.run_cycle(
        db, site, website.State(), later, Sleeps()))

    outcome = website.run_cycle(db, site, website.State(), NOW, sleeps)

    assert sleeps.results == [None, None]
    assert len(site.posts()) == 3          # the one sync's three tries
    assert outcome.result == "applied"
    assert capsys.readouterr().out.count("applied") == 1


def test_a_sync_in_another_process_holds_this_one_off(db, capsys):
    website_item(db, 1)
    site = FakeSite()
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as other:
        other.execute("SELECT pg_advisory_lock(%s)", (website.LOCK_KEY,))

        assert website.run_cycle(db, site, website.State(), NOW, Sleeps()) is None
        assert site.requests == []

        other.execute("SELECT pg_advisory_unlock(%s)", (website.LOCK_KEY,))

    assert website.run_cycle(db, site, website.State(), NOW,
                             Sleeps()).result == "applied"


def test_a_finished_or_failed_cycle_lets_the_next_one_run(db, monkeypatch,
                                                          capsys):
    website_item(db, 1)
    state = website.State()
    website.run_cycle(db, FakeSite(), state, NOW, Sleeps())

    def broken(*args):
        raise RuntimeError("the database went away")
    with monkeypatch.context() as patch:
        patch.setattr(website, "build_snapshot", broken)
        with pytest.raises(RuntimeError):
            website.run_cycle(db, FakeSite(), website.State(), NOW, Sleeps())

    assert website.run_cycle(db, FakeSite(), website.State(), NOW,
                             Sleeps()).result == "applied"
    assert db.execute("SELECT count(*) AS n FROM pg_locks WHERE "
                      "locktype = 'advisory' AND pid = pg_backend_pid()"
                      ).fetchone()["n"] == 0


# When the next attempt is due ---------------------------------------------------

def snap(fingerprint):
    return website.Snapshot(body={"items": []}, fingerprint=fingerprint)


def test_the_first_cycle_always_sends():
    assert website.due(website.State(), snap("a"), NOW)


@pytest.mark.parametrize("wait, changed, minutes, expected", [
    ("change", False, 1, False),
    ("change", True, 1, True),        # a change goes at once
    ("change", False, 15, True),      # and the heartbeat anyway
    ("new snapshot", False, 15, False),   # a 400: never the same again
    ("new snapshot", True, 1, True),
    ("heartbeat", True, 1, False),    # a 401: never a loop
    ("heartbeat", True, 14, False),
    ("heartbeat", False, 15, True),
])
def test_an_attempt_is_due_on_a_change_or_the_heartbeat(
        wait, changed, minutes, expected):
    state = website.State(fingerprint="a", attempted_at=NOW, wait=wait)

    assert website.due(state, snap("b" if changed else "a"),
                       NOW + timedelta(minutes=minutes)) is expected


# A cycle, and what it records --------------------------------------------------

def status_row(db):
    return db.execute("SELECT * FROM website_sync_status").fetchone()


def test_a_cycle_sends_a_change_at_once_and_otherwise_waits_for_the_heartbeat(
        db, sleeps, capsys):
    website_item(db, 1)
    site, state = FakeSite(), website.State()

    assert website.run_cycle(db, site, state, NOW, sleeps).result == "applied"
    assert website.run_cycle(db, site, state, NOW + timedelta(minutes=1),
                             sleeps) is None

    db.execute("UPDATE products SET listed_price_cents = 8000 WHERE id = 1")
    assert website.run_cycle(db, site, state, NOW + timedelta(minutes=2),
                             sleeps).result == "applied"
    assert website.run_cycle(db, site, state, NOW + timedelta(minutes=17),
                             sleeps).result == "applied"
    # The first cycle posts twice (409, the photo, again), then one for the
    # change and one for the heartbeat; nothing in between.
    assert len(site.posts()) == 4


def test_a_cycle_records_what_happened_and_keeps_the_last_applied_time(
        db, sleeps, capsys):
    website_item(db, 1)
    state = website.State()
    website.run_cycle(db, FakeSite(), state, NOW, sleeps)

    row = status_row(db)
    assert (row["result"], row["item_count"], row["message"]) == (
        "applied", 1, "")
    assert row["attempted_at"] == row["applied_at"] == NOW

    later = NOW + timedelta(minutes=20)
    website.run_cycle(db, FakeSite(reply(401, "unauthorized")), state, later,
                      sleeps)

    row = status_row(db)
    assert (row["result"], row["message"], row["item_count"]) == (
        "failed", "401 unauthorized", None)
    assert (row["attempted_at"], row["applied_at"]) == (later, NOW)
    assert db.execute("SELECT count(*) AS n FROM website_sync_status"
                      ).fetchone()["n"] == 1


def test_the_secret_is_in_no_log_line_status_or_message(db, monkeypatch,
                                                        sleeps, capsys):
    website_item(db, 1)
    site = website.Site(website.load_settings(ENV))

    def refuse(req, timeout):
        raise urllib.error.HTTPError(
            req.full_url, 401, "Unauthorized",
            {"WWW-Authenticate": req.get_header("Authorization")},
            io.BytesIO(json.dumps({"error": "unauthorized",
                                   "message": req.get_header("Authorization")
                                   }).encode()))
    monkeypatch.setattr(site.opener, "open", refuse)

    outcome = website.run_cycle(db, site, website.State(), NOW, sleeps)

    assert outcome.message == "401 unauthorized"
    assert SECRET not in capsys.readouterr().out
    assert SECRET not in json.dumps(status_row(db), default=str)


def test_nothing_is_sent_for_an_item_that_is_not_on_the_website(db, sleeps,
                                                                capsys):
    add_product(db, 1, 2)
    add_photo(db, 1)
    site = FakeSite()

    website.run_cycle(db, site, website.State(), NOW, sleeps)

    assert json.loads(site.posts()[0][2])["items"] == []
