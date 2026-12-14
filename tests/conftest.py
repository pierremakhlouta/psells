"""Fixtures shared by every test file in this folder.

pytest loads this file on its own and injects what it finds here, so a test
that wants the database only has to name `db` as a parameter. There is nothing
to import and nothing to remember.
"""

import os

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row

import api
import dependencies
import photos
import psells
from helpers import TEST_DATABASE_URL, log_in


# PostgreSQL -----------------------------------------------------------------

START_TEST_DATABASE = "docker compose --profile test up -d --wait db-test"

TEST_CATEGORIES = ["Accessories", "Bags", "Glasses", "Hats", "Hoodies", "Shoes",
                   "Sneakers", "Sunglasses", "T-Shirts", "Tops", "Watches",
                   "apples"]


@pytest.fixture(autouse=True)
def offsite_leftovers(tmp_path):
    """Point offsite-backup.sh's list of copies left for a run by hand at
    this test's own folder, for every test and every script a test starts.

    Without it, a test that ran the photos' clean-up read the real
    ~/PSells-Backups/offsite-leftovers.txt, removed its names from the
    test's own folder and deleted the list, so the Mac forgot three expired
    iCloud copies (found 27 November 2026)."""
    path = tmp_path / "offsite-leftovers.txt"
    before = os.environ.get("PSELLS_OFFSITE_LEFTOVERS")
    os.environ["PSELLS_OFFSITE_LEFTOVERS"] = str(path)
    yield path
    if before is None:
        del os.environ["PSELLS_OFFSITE_LEFTOVERS"]
    else:
        os.environ["PSELLS_OFFSITE_LEFTOVERS"] = before


@pytest.fixture(autouse=True)
def no_real_config(monkeypatch, tmp_path):
    """Point the config file at one that does not exist, for every test and
    every script a test starts, so no test can read the real
    data/config.json and its business figures.

    A test that needs a figure pins it with partner_rate and the fixtures
    below it, or sets CONFIG_FILE to a file of its own; the seed's tests use
    the sample configuration. Without this, a test that forgot a pin read
    the Mac's real file and passed there, and failed only on CI, which has
    none (28 November 2026). Now it fails everywhere, at once.
    """
    missing = str(tmp_path / "no-config-in-tests.json")
    monkeypatch.setattr(psells, "CONFIG_FILE", missing)
    monkeypatch.setenv("PSELLS_CONFIG", missing)
    return missing


@pytest.fixture(scope="session", autouse=True)
def postgres_schema():
    """Build the PostgreSQL schema once, before the first test runs.

    Autouse and session scoped, so every run needs the test database, and a
    run without it stops at once with one sentence saying how to start it. A
    database test skipped for want of a server would look like a pass.

    It wipes everything in the database it is pointed at, so it refuses any
    database whose name does not end in _test. The real database is not
    reachable from outside its stack anyway; this makes pointing the suite at
    it by mistake a refusal rather than a loss.
    """
    name = conninfo_to_dict(TEST_DATABASE_URL).get("dbname", "")
    if not name.endswith("_test"):
        pytest.exit(
            f"Refusing to run the tests against the database {name!r}: they "
            "wipe it, so its name must end in _test.",
            returncode=pytest.ExitCode.USAGE_ERROR,
        )

    schema_path = os.path.join(os.path.dirname(psells.__file__), "schema.sql")

    try:
        connection = psycopg.connect(
            TEST_DATABASE_URL, autocommit=True, connect_timeout=3)
    except psycopg.OperationalError:
        pytest.exit(
            "No test database at 127.0.0.1:5433 (or PSELLS_TEST_DATABASE_URL). "
            "Start it with: " + START_TEST_DATABASE,
            returncode=pytest.ExitCode.USAGE_ERROR,
        )

    with connection:
        connection.execute("DROP SCHEMA IF EXISTS public CASCADE")
        connection.execute("CREATE SCHEMA public")
        with open(schema_path) as schema:
            connection.execute(schema.read())
        # The categories the tests file their products under. Categories are
        # a list to choose from, and a product under any other is refused, so
        # the list holds these from the start, as a real one would hold the
        # business's own.
        connection.execute(
            "INSERT INTO categories (name) SELECT unnest(%s::text[])",
            (TEST_CATEGORIES,))


@pytest.fixture
def db():
    """A database connection whose every change is undone after the test.

    The test runs inside one transaction that is rolled back at the end, so
    tests never see each other's rows and nothing has to be deleted. A
    statement the database refuses aborts the transaction it is in, so a test
    that expects a refusal wraps the statement in db.transaction(), which
    inside an open transaction is a savepoint: the refusal rolls back to it and
    the test carries on.

    The application's own writes behave the same way here. Each is wrapped in
    connection.transaction(), which on this connection is a savepoint inside
    the test's transaction, so it is undone with everything else. On a
    connection from psells.connect, which is in autocommit, the same block is
    a real transaction that commits; test_connect.py proves that separately,
    because nothing here can.

    Rows come back as dicts, so row["name"] reads a column by name, as
    psells.connect sets up for the application.

    Sequences are the one thing a rollback does not undo. Ids a test used are
    gone for good, which is exactly the behaviour that ends id reuse.
    """
    connection = psycopg.connect(TEST_DATABASE_URL, row_factory=dict_row)

    # Opens the transaction now, so that a transaction() block, the test's or
    # the application's, becomes a savepoint inside it rather than a
    # transaction of its own that would commit.
    connection.execute("SELECT 1")

    yield connection

    connection.rollback()
    connection.close()


@pytest.fixture
def partner_rate(monkeypatch):
    """Pin the default partner share at 40 percent for one test.

    Two reasons, and the second matters more than the first.

    A default-mode product sends partner_share_for to the config file. data/ is
    gitignored, so a checkout has no config file at all and the test dies with
    FileNotFoundError raised four frames below the line under test. It passes on
    a developer's machine and fails on CI, which is the worst shape a test
    failure can take. Resolving that path beside psells.py rather than beside
    the shell removed one cause of this and not this one: on CI the file is
    missing, not merely somewhere else.

    And the real rate is a business figure that does not belong in a public
    repository. Pinning an invented 40 percent keeps it out, and makes every
    expected partner cut in a test arithmetic a reader can check by eye.
    """
    monkeypatch.setattr(psells, "default_partner_share_percent", lambda: 40.0)

    return 40.0


@pytest.fixture
def listing_minimum(monkeypatch):
    """Pin the minimum listing profit at an invented $15.00 for one test.

    For partner_rate's reasons: the real minimum is a business figure kept in
    the ignored config file, which CI does not have.
    """
    monkeypatch.setattr(psells, "minimum_listing_profit_cents", lambda: 1500)

    return 1500


@pytest.fixture
def stale_days(monkeypatch):
    """Pin "not selling" at an invented 30 days listed, for partner_rate's
    reasons."""
    monkeypatch.setattr(psells, "stale_listing_days", lambda: 30)

    return 30


@pytest.fixture
def drop_room(monkeypatch):
    """Pin the least room shown on the price drops page at an invented
    $25.00, for partner_rate's reasons."""
    monkeypatch.setattr(psells, "price_drop_minimum_room_cents", lambda: 2500)

    return 2500


@pytest.fixture
def cut_review_cutoff(monkeypatch):
    """Set no cutoff for the Partner cut review list, as Pierre has not
    chosen one yet: every listed item shows. A test of the cutoff pins an
    invented one of its own."""
    monkeypatch.setattr(psells, "partner_cut_review_profit_cents", lambda: None)

    return None


@pytest.fixture
def photo_dir(monkeypatch, tmp_path):
    """Keep photos in a folder of this test's own, never in data/photos."""
    folder = tmp_path / "photos"
    monkeypatch.setattr(photos, "PHOTOS_DIR", str(folder))

    return folder


@pytest.fixture
def answers(monkeypatch):
    """Queue the replies a feature function will read from input().

    Call it with one string per question, in the order the function asks. Each
    call to input() takes the next one, and running out raises StopIteration,
    so a function that asks more questions than the test expected fails loudly
    instead of hanging.

    Remember that a rejected answer costs two: every ask_ helper loops until
    what it gets is valid, so feeding "abc" to ask_int consumes an answer and
    asks again.
    """
    def queue(*values):
        remaining = iter(values)
        monkeypatch.setattr("builtins.input", lambda prompt="": next(remaining))

    return queue


@pytest.fixture
def client(db, partner_rate, listing_minimum, stale_days, drop_room,
           cut_review_cutoff, photo_dir):
    """A logged-in test client whose requests run against the test database.

    It calls the application directly rather than opening a socket, and swaps
    the connection dependency for the in-memory db fixture, so no request made
    through it touches a file. Here rather than in test_api.py so that any test
    file driving the application gets the same override.

    The override is keyed on dependencies.get_connection, the function itself,
    so it replaces the connection for every route that asks for one.
    """
    api.app.dependency_overrides[dependencies.get_connection] = lambda: db

    cookie_value, form_token = log_in(db)

    # The cookie goes straight into the client's cookie jar, which sends it on
    # every request, redirects included; a Cookie header set by hand is
    # dropped when a redirect is followed. Placed there without the Secure
    # flag the login page gives it, so it reaches this client's plain-http
    # test address. tests/test_login.py uses an https client to test the real
    # cookie.
    #
    # The form token goes in the header a program would use, so a test about
    # a form's fields need not copy the hidden one. tests/test_forms.py posts
    # the hidden field itself, with no header, to prove the pages' own way
    # works.
    yield TestClient(api.app,
                     cookies={dependencies.SESSION_COOKIE: cookie_value},
                     headers={dependencies.FORM_TOKEN_HEADER: form_token})

    api.app.dependency_overrides.clear()


@pytest.fixture
def anonymous(db, partner_rate, listing_minimum, stale_days, drop_room,
              cut_review_cutoff):
    """A test client with no session, over https as the browser is.

    For the login page and for proving that everything else refuses. Every
    figure from the config file is pinned, as for client: a test here that
    logs in and opens a page reads them too, and without the pins it read
    the Mac's own data/config.json, which CI does not have (found 28
    November 2026, when /items began to ask for the price drops).
    """
    api.app.dependency_overrides[dependencies.get_connection] = lambda: db

    yield TestClient(api.app, base_url="https://testserver")

    api.app.dependency_overrides.clear()
