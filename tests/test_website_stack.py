"""The website sync in the stack: its role, its service and how it starts.

The role's tests run website-sync/role.sql in the test database, as
create-role.sh does in the stack, give the role an invented password, then
connect as psells_website and try what it must and must not do. Nothing here
reaches Docker or a network; every value is invented.
"""

import glob
import os
import shutil
import subprocess
from datetime import datetime, timezone

import psycopg
import pytest
import yaml
from psycopg import errors, sql
from psycopg.conninfo import make_conninfo

import psells
import website
from helpers import TEST_DATABASE_URL, add_product
from test_backup import NOTIFY_SCRIPT, START_SCRIPT, stand_in, stand_in_osascript
from test_container import compose_aws
from test_website import add_photo, fresh_hashes  # noqa: F401
from test_website_sync import ENV, FakeSite, Sleeps

PROJECT = psells.PROJECT_DIR
ROLE_SQL = os.path.join(PROJECT, "website-sync", "role.sql")
ROLE_SCRIPT = os.path.join(PROJECT, "website-sync", "create-role.sh")
OVERLAY = os.path.join(PROJECT, "compose.website.yaml")
INVENTED_PASSWORD = "invented-website-password-for-the-tests"
NOW = datetime(2026, 11, 27, 18, 0, tzinfo=timezone.utc)


def read(path):
    with open(path) as file:
        return file.read()


def compose_file(path):
    with open(path) as file:
        return yaml.safe_load(file)


# The role ----------------------------------------------------------------------

@pytest.fixture
def committed():
    """Rows the role's own connection can see: committed, so removed again
    afterwards by hand. Yields an owner connection with autocommit."""
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True,
                         row_factory=psycopg.rows.dict_row) as owner:
        yield owner
        for table in ("website_sync_status", "photos", "sales", "products"):
            owner.execute(sql.SQL("DELETE FROM {}").format(sql.Identifier(table)))


@pytest.fixture
def role(committed):
    """A connection as psells_website, after role.sql has run as the owner."""
    committed.execute(read(ROLE_SQL))
    committed.execute(sql.SQL("ALTER ROLE psells_website LOGIN PASSWORD {}")
                      .format(sql.Literal(INVENTED_PASSWORD)))
    url = make_conninfo(TEST_DATABASE_URL, user="psells_website",
                        password=INVENTED_PASSWORD)
    with psycopg.connect(url, autocommit=True,
                         row_factory=psycopg.rows.dict_row) as connection:
        yield connection


def test_the_role_builds_a_snapshot_and_records_its_status(role, committed):
    add_product(committed, 1, 2, on_website=True, notes="private")
    photo = add_photo(committed, 1)

    snap = website.build_snapshot(role, NOW)
    website.record_status(role, website.Outcome("applied", "", 1), NOW)
    website.record_status(role, website.Outcome("failed", "401 unauthorized"), NOW)

    assert snap.body["items"][0]["photos"] == [photo]
    assert committed.execute("SELECT result FROM website_sync_status"
                             ).fetchone()["result"] == "failed"
    # And a whole cycle runs as it, the lock that keeps one sync at a time
    # included.
    assert website.run_cycle(role, FakeSite(known={photo}), website.State(),
                             NOW, Sleeps()).result == "applied"


@pytest.mark.parametrize("query", [
    "SELECT notes FROM products_view",
    "SELECT partner_share_percent FROM products_view",
    "SELECT partner_share_amount_cents FROM products_view",
    "SELECT marketplace_price_cents FROM products_view",
    "SELECT quantity_sold FROM products_view",
    "SELECT price_reviewed_on FROM products_view",
    "SELECT partner_cut_reviewed_on FROM products_view",
    "SELECT * FROM products_view",
    "SELECT id FROM products",
    "SELECT id FROM sales",
    "SELECT id FROM returns",
    "SELECT id FROM payments",
    "SELECT id FROM users",
    "SELECT * FROM sessions",
    "SELECT id FROM corrections",
    "SELECT body FROM listing_templates",
])
def test_the_role_reads_nothing_beyond_the_website_columns(role, query):
    with pytest.raises(errors.InsufficientPrivilege):
        role.execute(query)


@pytest.mark.parametrize("statement", [
    "UPDATE products SET name = 'x'",
    "DELETE FROM photos",
    "INSERT INTO payments (date, amount_cents) VALUES ('2026-01-01', 100)",
    "DELETE FROM website_sync_status",
    "TRUNCATE website_sync_status",
    "CREATE TABLE stolen (x int)",
])
def test_the_role_changes_no_record(role, statement):
    with pytest.raises(errors.InsufficientPrivilege):
        role.execute(statement)


def test_the_role_has_exactly_its_grants_however_often_it_is_run(role, committed):
    committed.execute("GRANT SELECT ON users TO psells_website")
    committed.execute("GRANT SELECT (notes) ON products_view TO psells_website")
    committed.execute(read(ROLE_SQL))

    tables = committed.execute(
        "SELECT table_name, privilege_type FROM "
        "information_schema.role_table_grants WHERE grantee = 'psells_website'"
    ).fetchall()
    columns = committed.execute(
        "SELECT table_name, column_name FROM information_schema.column_privileges "
        "WHERE grantee = 'psells_website' AND table_name <> 'website_sync_status'"
    ).fetchall()

    assert {(r["table_name"], r["privilege_type"]) for r in tables} == {
        ("website_sync_status", "SELECT"), ("website_sync_status", "INSERT"),
        ("website_sync_status", "UPDATE")}
    assert {(r["table_name"], r["column_name"]) for r in columns} == {
        *(("products_view", c) for c in (
            "id", "name", "category", "condition", "listed_price_cents",
            "retail_price_cents", "retail_discontinued", "details",
            "quantity_available", "on_website", "listed")),
        *(("photos", c) for c in ("id", "product_id", "file_name", "added_at"))}


def test_the_role_file_holds_no_password_and_the_script_keeps_it_off_the_command_line():
    script = read(ROLE_SCRIPT)

    assert "PASSWORD" not in read(ROLE_SQL).upper().replace("NO PASSWORD", "")
    assert "\\getenv website_password PSELLS_WEBSITE_PASSWORD" in script
    assert ("ALTER ROLE psells_website LOGIN PASSWORD :'website_password';"
            in script)
    assert "exec -T -e PSELLS_WEBSITE_PASSWORD db" in script
    assert "ON_ERROR_STOP=1" in script
    assert os.access(ROLE_SCRIPT, os.X_OK)


def copy_role_files(tmp_path):
    project = tmp_path / "psells"
    (project / "website-sync").mkdir(parents=True)
    for path in (ROLE_SQL, ROLE_SCRIPT):
        shutil.copy(path, project / "website-sync" / os.path.basename(path))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    return project, bin_dir


def test_the_script_refuses_without_a_password_and_reaches_no_docker(tmp_path):
    project, bin_dir = copy_role_files(tmp_path)
    (project / ".env").write_text("POSTGRES_USER=psells\n")
    calls = tmp_path / "calls"
    stand_in(bin_dir / "docker", f'echo "$*" >> "{calls}"\n')

    result = subprocess.run(
        ["bash", str(project / "website-sync" / "create-role.sh")],
        capture_output=True, text=True,
        env=dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}"))

    assert result.returncode == 1
    assert "No PSELLS_WEBSITE_PASSWORD in .env" in result.stderr
    assert not calls.exists()


def test_the_script_passes_the_password_by_environment_never_on_a_command_line(
        tmp_path):
    project, bin_dir = copy_role_files(tmp_path)
    calls, seen = tmp_path / "calls", tmp_path / "seen"
    stand_in(bin_dir / "docker",
             f'echo "$*" >> "{calls}"\n'
             f'echo "$PSELLS_WEBSITE_PASSWORD" > "{seen}"\ncat >> "{calls}"\n')

    result = subprocess.run(
        ["bash", str(project / "website-sync" / "create-role.sh")],
        capture_output=True, text=True,
        env=dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}",
                 PSELLS_WEBSITE_PASSWORD=INVENTED_PASSWORD))

    assert result.returncode == 0, result.stderr
    recorded = calls.read_text()
    assert seen.read_text().strip() == INVENTED_PASSWORD
    assert INVENTED_PASSWORD not in recorded + result.stdout + result.stderr
    assert recorded.startswith(f"compose --project-directory {project} "
                               "exec -T -e PSELLS_WEBSITE_PASSWORD db ")
    assert read(ROLE_SQL) in recorded


# The service -------------------------------------------------------------------

def service():
    return compose_file(OVERLAY)["services"]["website-sync"]


def test_the_service_runs_the_apps_image_as_the_website_role_and_writes_nothing():
    sync = service()
    environment = sync["environment"]

    assert list(compose_file(OVERLAY)["services"]) == ["website-sync"]
    assert sync["build"] == "."
    assert sync["command"] == ["python", "website.py"]
    assert sync["restart"] == "unless-stopped"
    assert sync["init"] is True
    assert environment["PSELLS_DATABASE_URL"] == (
        "postgresql://psells_website:${PSELLS_WEBSITE_PASSWORD:?set "
        "PSELLS_WEBSITE_PASSWORD in .env}@db:5432/${POSTGRES_DB:?set "
        "POSTGRES_DB in .env}")
    assert sync["volumes"] == ["photos:/photos:ro"]
    assert sync["read_only"] is True
    assert sync["cap_drop"] == ["ALL"]
    assert sync["security_opt"] == ["no-new-privileges:true"]
    assert "ports" not in sync


def test_the_site_and_secret_are_optional_and_come_from_env_only():
    environment = service()["environment"]

    assert environment["SITE_URL"] == "${SITE_URL:-}"
    assert environment["SYNC_SECRET"] == "${SYNC_SECRET:-}"
    assert set(environment) == {"PSELLS_DATABASE_URL", "SITE_URL", "SYNC_SECRET"}


def test_the_image_carries_the_sync_and_what_it_imports():
    dockerfile = read(os.path.join(PROJECT, "Dockerfile"))
    copied = next(line for line in dockerfile.splitlines()
                  if line.startswith("COPY psells.py"))

    for module in ("website.py", "photos.py", "psells.py"):
        assert f" {module} " in copied, module


def test_the_real_stack_and_the_server_know_nothing_of_the_sync():
    # compose.yaml must not need the role's password, and the AWS demo must
    # have no way to start the sync: no file of its names the overlay, the
    # service or the secret.
    assert "website-sync" not in compose_file(os.path.join(PROJECT, "compose.yaml"))["services"]
    server_files = [os.path.join(PROJECT, name) for name in (
        "compose.yaml", "compose.aws.yaml", "compose.aws-analytics.yaml",
        "compose.analytics.yaml")]
    server_files += glob.glob(os.path.join(PROJECT, "deploy", "aws", "*"))
    server_files += glob.glob(os.path.join(PROJECT, "infra", "aws", "*.tf"))
    server_files += glob.glob(os.path.join(PROJECT, "k8s", "*"))
    for path in server_files:
        text = read(path)
        for name in ("compose.website", "website-sync", "SYNC_SECRET",
                     "SITE_URL", "PSELLS_WEBSITE"):
            assert name not in text, (path, name)


def test_the_demo_is_marked_as_the_demo_so_the_sync_would_refuse_there():
    environment = compose_aws()["services"]["app"]["environment"]
    assert str(environment.get("PSELLS_DEMO")) == "1"


def test_the_env_example_holds_placeholders_and_leaves_the_sync_off():
    example = read(os.path.join(PROJECT, ".env.example"))
    settings = dict(line.split("=", 1) for line in example.splitlines()
                    if line and not line.startswith("#"))

    assert settings["PSELLS_WEBSITE_PASSWORD"] == "change-me"
    assert "SITE_URL" not in settings and "SYNC_SECRET" not in settings
    assert "# SYNC_SECRET=\n" in example
    assert website.load_settings(settings) is None


# Starting it at login -----------------------------------------------------------

def run_start(tmp_path, env_text=None):
    """start-stack.sh in a copy of the project with stand-ins for docker and
    sleep; returns (exit code, the docker calls it made)."""
    project = tmp_path / "psells"
    (project / "data").mkdir(parents=True)
    (project / "data" / "config.json").write_text("{}")
    shutil.copy(START_SCRIPT, project / "start-stack.sh")
    shutil.copy(NOTIFY_SCRIPT, project / "notify.sh")
    if env_text is not None:
        (project / ".env").write_text(env_text)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "calls"
    stand_in(bin_dir / "docker", f'echo "$*" >> "{calls}"\nexit 0\n')
    stand_in(bin_dir / "sleep", "exit 0\n")
    stand_in_osascript(bin_dir, tmp_path)

    result = subprocess.run(
        ["bash", str(project / "start-stack.sh")], capture_output=True,
        text=True, env=dict(os.environ, HOME=str(tmp_path / "home"),
                            PATH=f"{bin_dir}:{os.environ['PATH']}"))
    return result.returncode, calls.read_text().splitlines(), project


def ups(calls):
    return [call for call in calls if " up " in f" {call} "]


@pytest.mark.parametrize("env_text", [
    None, "POSTGRES_USER=psells\n", "PSELLS_WEBSITE_PASSWORD=\n",
    "# PSELLS_WEBSITE_PASSWORD=x\n"])
def test_login_starts_no_sync_until_its_role_password_is_in_env(tmp_path,
                                                                env_text):
    code, calls, _ = run_start(tmp_path, env_text)

    assert code == 0
    assert len(ups(calls)) == 1
    assert "compose.website.yaml" not in " ".join(calls)


def test_login_starts_the_sync_after_the_stack_and_builds_nothing(tmp_path):
    code, calls, project = run_start(
        tmp_path, f"PSELLS_WEBSITE_PASSWORD={INVENTED_PASSWORD}\n")

    stack, sync = ups(calls)
    assert code == 0
    assert stack.endswith(" up -d --wait --no-recreate")
    assert sync == (f"compose --project-directory {project} "
                    f"-f {project}/compose.yaml -f {project}/compose.website.yaml "
                    "up -d --no-recreate --no-build --no-deps website-sync")
    # Its value is never read, let alone passed.
    assert INVENTED_PASSWORD not in " ".join(calls)


# The job -----------------------------------------------------------------------

class Connections:
    """Hands out the test's connection, failing as told first."""

    def __init__(self, db, failures=0):
        self.db, self.failures, self.made = db, failures, 0

    def __call__(self):
        self.made += 1
        if self.failures:
            self.failures -= 1
            raise psells.DatabaseUnavailable("Could not reach the database")
        return self.db


@pytest.mark.parametrize("environ", [
    {}, {"SITE_URL": "https://psells.example"},
    {**ENV, "PSELLS_DEMO": "1"},
    {**ENV, "SITE_URL": "http://psells.example"},
])
def test_off_the_job_sends_nothing_and_never_connects(db, monkeypatch, capsys,
                                                      environ):
    monkeypatch.setattr(website.Site, "request", lambda *a: pytest.fail("sent"))
    connections = Connections(db)

    website.main(environ, connections, Sleeps(), cycles=3)

    assert connections.made == 0
    assert "website sync is off" in capsys.readouterr().out


def test_on_the_job_polls_and_connects_again_after_losing_the_database(
        db, monkeypatch, capsys):
    site = FakeSite()
    monkeypatch.setattr(website.Site, "request",
                        lambda self, *a: site.request(*a))
    connections = Connections(db, failures=1)
    sleeps = Sleeps()

    website.main(ENV, connections, sleeps, cycles=3)

    out = capsys.readouterr().out
    assert sleeps == [website.POLL_SECONDS] * 3
    assert connections.made == 2
    assert "cycle failed: DatabaseUnavailable" in out
    # The second cycle sent; the third found nothing changed.
    assert len(site.posts()) == 1
    assert ENV["SYNC_SECRET"] not in out


class FakeConnection:
    closed = False

    def close(self):
        self.closed = True


def test_a_cycle_that_fails_part_way_closes_its_connection_and_opens_another(
        monkeypatch, capsys):
    made = []
    monkeypatch.setattr(website, "run_cycle", lambda connection, *a: (
        None if len(made) > 1 else (_ for _ in ()).throw(
            psycopg.OperationalError("server closed the connection"))))

    def connect():
        made.append(FakeConnection())
        return made[-1]

    website.main(ENV, connect, Sleeps(), cycles=3)

    assert len(made) == 2
    assert made[0].closed and not made[1].closed
    assert "cycle failed: OperationalError" in capsys.readouterr().out
