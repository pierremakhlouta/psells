"""Tests for deploy/aws/, what runs PSells on the AWS server.

deploy.sh rewrites .env, so what matters most is where it refuses to run: on
the Mac, where .env holds the real database's password, and anywhere but the
server's /opt/psells. backup-to-s3.sh must refuse on the Mac too, or the real
records could be copied to S3. Those refusals are tested by running a copy of the
script in a temporary folder, never the real one, with stand-in docker and aws
commands that record being called, so a refusal is shown to happen before
anything is touched.

The rest is read as text: that the server gets the sample configuration, and
that the renewal timer's service agrees with compose.aws.yaml about where it
runs and where the challenge files go.
"""

import configparser
import os
import re
import shutil
import subprocess

import pytest
import yaml

import auth
import psells


DEPLOY_DIR = os.path.join(psells.PROJECT_DIR, "deploy", "aws")
SCRIPT = os.path.join(DEPLOY_DIR, "deploy.sh")
BACKUP = os.path.join(DEPLOY_DIR, "backup-to-s3.sh")
SERVICE = os.path.join(DEPLOY_DIR, "psells-certbot-renew.service")
TIMER = os.path.join(DEPLOY_DIR, "psells-certbot-renew.timer")
BACKUP_SERVICE = os.path.join(DEPLOY_DIR, "psells-backup.service")
BACKUP_TIMER = os.path.join(DEPLOY_DIR, "psells-backup.timer")
RESET = os.path.join(DEPLOY_DIR, "reset-demo.sh")
RESET_SERVICE = os.path.join(DEPLOY_DIR, "psells-reset.service")
RESET_TIMER = os.path.join(DEPLOY_DIR, "psells-reset.timer")

ORIGINAL_ENV = "POSTGRES_PASSWORD=the-real-one\n"


@pytest.fixture
def project(tmp_path):
    """A stand-in project folder holding a copy of deploy.sh and a .env,
    with docker and aws on the PATH replaced by commands that only record
    that they were called."""
    folder = tmp_path / "psells"
    (folder / "deploy" / "aws").mkdir(parents=True)
    shutil.copy(SCRIPT, folder / "deploy" / "aws" / "deploy.sh")
    shutil.copy(BACKUP, folder / "deploy" / "aws" / "backup-to-s3.sh")
    shutil.copy(RESET, folder / "deploy" / "aws" / "reset-demo.sh")
    (folder / ".env").write_text(ORIGINAL_ENV)

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "calls"
    for command in ("docker", "aws", "systemctl"):
        stand_in = bin_dir / command
        stand_in.write_text(f'#!/bin/sh\necho {command} >> "{calls}"\n')
        stand_in.chmod(0o755)
    return folder, bin_dir, calls


def run(folder, bin_dir, script="deploy.sh"):
    environment = dict(os.environ,
                       PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return subprocess.run(
        ["bash", str(folder / "deploy" / "aws" / script)],
        capture_output=True, text=True, env=environment)


def test_it_refuses_where_the_real_configuration_is(project):
    folder, bin_dir, calls = project
    (folder / "data").mkdir()
    (folder / "data" / "config.json").write_text("{}")

    result = run(folder, bin_dir)

    assert result.returncode == 1
    assert "data/config.json exists" in result.stderr
    assert (folder / ".env").read_text() == ORIGINAL_ENV
    assert not calls.exists()


def test_it_refuses_anywhere_but_the_servers_project_folder(project):
    folder, bin_dir, calls = project

    result = run(folder, bin_dir)

    assert result.returncode == 1
    assert "/opt/psells" in result.stderr
    assert (folder / ".env").read_text() == ORIGINAL_ENV
    assert not calls.exists()


def test_the_server_gets_the_sample_configuration_only():
    with open(SCRIPT) as script:
        text = script.read()

    # One configuration line in the .env it writes, naming the sample file.
    assert [line for line in text.splitlines()
            if line.startswith("PSELLS_CONFIG_FILE=")] == [
        "PSELLS_CONFIG_FILE=./sample_data/config.json"]
    # And the stack it starts is the server's.
    assert "docker compose -f compose.yaml -f compose.aws.yaml" in text


class ComposeLoader(yaml.SafeLoader):
    """A safe loader that also reads Compose's !override tag, as a list, and
    !reset, as None."""


ComposeLoader.add_constructor(
    "!override", lambda loader, node: loader.construct_sequence(node))
ComposeLoader.add_constructor("!reset", lambda loader, node: None)


def unit(path):
    parser = configparser.ConfigParser(strict=False, interpolation=None)
    parser.optionxform = str
    parser.read(path)
    return parser


def test_renewal_runs_where_deploy_puts_the_project_and_as_compose_says():
    service = unit(SERVICE)["Service"]
    with open(os.path.join(psells.PROJECT_DIR, "compose.aws.yaml")) as overlay:
        certbot = yaml.load(overlay, Loader=ComposeLoader)["services"]["certbot"]
    webroot = [volume.split(":")[1] for volume in certbot["volumes"]
               if volume.startswith("./data/acme:")]

    assert service["WorkingDirectory"] == "/opt/psells"
    assert service["Type"] == "oneshot"
    start = service["ExecStart"].split()
    assert start[:8] == ["/usr/bin/docker", "compose", "-f", "compose.yaml",
                         "-f", "compose.aws.yaml", "run", "--rm"]
    assert start[8:10] == ["certbot", "renew"]
    # The webroot certbot writes to is the one nginx serves the challenge from.
    assert start[start.index("--webroot-path") + 1] == webroot[0] == "/var/www/acme"
    assert service["ExecStartPost"].endswith("exec -T proxy nginx -s reload")


def test_renewal_is_tried_twice_a_day_and_survives_the_server_being_off():
    timer = unit(TIMER)

    assert timer["Timer"]["OnCalendar"] == "*-*-* 03,15:00:00"
    assert timer["Timer"]["Persistent"] == "true"
    assert timer["Install"]["WantedBy"] == "timers.target"


# The daily backup to S3 ------------------------------------------------------

def test_the_backup_refuses_where_the_real_records_are(project):
    folder, bin_dir, calls = project
    (folder / "data").mkdir()
    (folder / "data" / "config.json").write_text("{}")

    result = run(folder, bin_dir, "backup-to-s3.sh")

    assert result.returncode == 1
    assert "the real data never leaves the Mac" in result.stderr
    # Refused before docker or aws is ever called: nothing dumped, nothing sent.
    assert not calls.exists()


def test_the_backup_is_proved_before_it_is_sent_and_only_under_daily():
    with open(BACKUP) as script:
        text = script.read()

    # The one copy to S3 comes after the restore check and the counts.
    copies = [line for line in text.splitlines() if "aws s3 cp" in line]
    assert len(copies) == 1
    assert text.index("aws s3 cp") > text.index("pg_restore")
    assert text.index("aws s3 cp") > text.index('[ "$RESTORED" = "$LIVE" ]')
    assert '"s3://$bucket/daily/$NAME"' in text


def test_the_backup_runs_daily_from_where_deploy_puts_it():
    service = unit(BACKUP_SERVICE)["Service"]
    timer = unit(BACKUP_TIMER)

    assert service["Type"] == "oneshot"
    assert service["ExecStart"] == "/opt/psells/deploy/aws/backup-to-s3.sh"
    assert os.access(BACKUP, os.X_OK)
    assert timer["Timer"]["OnCalendar"] == "*-*-* 08:00:00"
    assert timer["Timer"]["Persistent"] == "true"
    assert timer["Install"]["WantedBy"] == "timers.target"


def test_deploy_installs_and_enables_every_unit_in_the_folder():
    with open(SCRIPT) as script:
        text = script.read()
    units = sorted(name for name in os.listdir(DEPLOY_DIR)
                   if name.endswith((".service", ".timer")))
    install = text[text.index("install -m 644"):text.index("/etc/systemd/system/")]
    enable = [line for line in text.splitlines()
              if line.startswith("systemctl enable --now")]

    assert units == ["psells-analytics.service", "psells-analytics.timer",
                     "psells-backup.service", "psells-backup.timer",
                     "psells-certbot-renew.service", "psells-certbot-renew.timer",
                     "psells-reset.service", "psells-reset.timer"]
    for name in units:
        assert f"deploy/aws/{name}" in install, name
    assert len(enable) == 1
    assert set(enable[0].split()[3:]) == {
        name for name in units if name.endswith(".timer")}


# A server that sets itself up ------------------------------------------------

FIRST_BOOT = os.path.join(DEPLOY_DIR, "first-boot.sh")


def test_deploy_reads_the_certificates_name_from_the_file_nginx_reads():
    with open(SCRIPT) as script:
        line = [line for line in script.read().splitlines()
                if line.startswith("NAME=$(")][0]
    with open(os.path.join(psells.PROJECT_DIR, "nginx", "sites", "aws",
                           "https.conf")) as site:
        served = re.search(r"^server_name (\S+);$", site.read(), re.M).group(1)

    # Run the script's own line against the real file.
    found = subprocess.run(["bash", "-c", f'{line}; echo "$NAME"'],
                           cwd=psells.PROJECT_DIR, capture_output=True,
                           text=True).stdout.strip()

    assert found == served == "psells.lakeshorefreight.me"


def test_a_certificate_is_fetched_only_when_missing_and_before_the_stack():
    with open(SCRIPT) as script:
        text = script.read()
    fetch = text.index("certonly --standalone")

    # Only when none exists, so a redeploy never asks Let's Encrypt again.
    assert re.search(r'if \[ -e "data/letsencrypt/live/\$NAME/fullchain.pem" \]',
                     text)
    # Before nginx holds port 80, then renewals switched to nginx's webroot.
    assert fetch < text.index("compose up -d --wait") \
        < text.index("reconfigure")
    # Through the pinned certbot service, as nginx's user, into its folders.
    assert "compose run --rm -p 80:80 certbot certonly" in text
    assert "install -d -o 101 -g 101 -m 700 data/letsencrypt" in text
    # Staging only when asked for.
    assert '[ "${PSELLS_ACME_STAGING:-0}" = 1 ] && staging=(--staging)' in text


def test_deploy_reloads_nginx_after_checking_its_configuration():
    # A changed nginx.conf is a mounted file, which compose up does not see.
    with open(SCRIPT) as script:
        text = script.read()
    up = text.index("compose up -d --wait")
    check = text.index("compose exec -T proxy nginx -t || fail")
    reload = text.index("compose exec -T proxy nginx -s reload")

    assert up < check < reload < text.index('echo "== sample data"')


def monitoring_settings(parameters):
    """Run deploy.sh's block that reads /psells/grafana, with a stand-in aws
    that answers the given name and value pairs, and return the variables it
    set, or None if it stopped the deploy."""
    with open(SCRIPT) as script:
        text = script.read()
    block = text[text.index('echo "== monitoring settings'):
                 text.index("# Readable by root only")]
    answer = "".join(f"{name}\t{value}\n" for name, value in parameters)
    program = f"""
set -euo pipefail
REGION=ca-central-1
fail() {{ echo "deploy.sh: $*" >&2; exit 1; }}
aws() {{ printf '%s' {shlex_quote(answer)}; }}
{block}
echo "$metrics_url|$metrics_user|$logs_url|$logs_user|$grafana_token"
"""
    result = subprocess.run(["bash", "-c", program], capture_output=True,
                            text=True)
    return (result.stdout.strip().splitlines()[-1] if result.returncode == 0
            else None)


def shlex_quote(text):
    return "'" + text.replace("'", "'\\''") + "'"


GOOD_MONITORING = [
    ("/psells/grafana/logs_url", "https://logs-prod-1.grafana.net/loki/api/v1/push"),
    ("/psells/grafana/logs_user", "1111111"),
    ("/psells/grafana/metrics_url", "https://prometheus-prod-1.grafana.net/api/prom/push"),
    ("/psells/grafana/metrics_user", "2222222"),
    ("/psells/grafana/token", "glc_ZXhhbXBsZQ=="),
]


def test_deploy_reads_the_monitoring_settings():
    assert monitoring_settings(GOOD_MONITORING) == (
        "https://prometheus-prod-1.grafana.net/api/prom/push|2222222|"
        "https://logs-prod-1.grafana.net/loki/api/v1/push|1111111|"
        "glc_ZXhhbXBsZQ==")


@pytest.mark.parametrize("name, value", [
    ("/psells/grafana/metrics_url", "http://prometheus-prod-1.grafana.net/api/prom/push"),
    ("/psells/grafana/metrics_url", "https://evil.example/api/prom/push"),
    ("/psells/grafana/logs_url", "https://logs.grafana.net/push'; rm -rf /"),
    ("/psells/grafana/logs_user", "12a"),
    ("/psells/grafana/token", "glc_abc def"),
    ("/psells/grafana/token", "not-a-grafana-token"),
])
def test_deploy_stops_on_a_monitoring_setting_that_looks_wrong(name, value):
    parameters = [(n, value if n == name else v) for n, v in GOOD_MONITORING]

    assert monitoring_settings(parameters) is None


def test_deploy_stops_when_a_monitoring_setting_is_missing():
    assert monitoring_settings(GOOD_MONITORING[:-1]) is None


def test_deploy_writes_the_monitoring_settings_into_env():
    with open(SCRIPT) as script:
        text = script.read()
    env = text[text.index("cat > .env.new <<EOF"):text.index("mv .env.new .env")]

    for line in ("GRAFANA_METRICS_URL=$metrics_url",
                 "GRAFANA_METRICS_USER=$metrics_user",
                 "GRAFANA_LOGS_URL=$logs_url", "GRAFANA_LOGS_USER=$logs_user",
                 "GRAFANA_TOKEN=$grafana_token"):
        assert line in env, line


def test_first_boot_prepares_the_host_then_deploys_the_public_repository():
    with open(FIRST_BOOT) as script:
        text = script.read()

    assert os.access(FIRST_BOOT, os.X_OK)
    assert text.startswith("#!/bin/bash\n")
    assert "REPOSITORY=https://github.com/pierremakhlouta/psells.git" in text
    assert "PROJECT_DIR=/opt/psells" in text
    # Every host step comes before the deploy, and the deploy is last.
    for step in ("fallocate -l 2G /swapfile", "docker-compose-plugin",
                 "snap install aws-cli", "git clone"):
        assert text.index(step) < text.index('"$PROJECT_DIR/deploy/aws/deploy.sh"'), step
    assert text.rstrip().endswith('"$PROJECT_DIR/deploy/aws/deploy.sh"')


def test_deploy_runs_the_published_image_of_the_commit_and_builds_nothing():
    with open(SCRIPT) as script:
        text = script.read()

    # The digest of the commit's own published image, resolved first.
    assert 'published=$(docker buildx imagetools inspect "$REGISTRY_IMAGE:$commit"' in text
    assert "REGISTRY_IMAGE=ghcr.io/pierremakhlouta/psells" in text
    assert text.index("== image") < text.index("cat > .env.new")
    # A digest it is sent must be that one, or nothing is deployed.
    assert '[ "$PSELLS_IMAGE_DIGEST" != "$published" ]; then' in text
    assert "PSELLS_IMAGE=$image\n" in text
    # Pulled, never built, on the server.
    assert "--build" not in text
    assert "compose up -d --wait" in text



def test_deploy_ends_by_naming_the_image_the_app_runs():
    # The Deploy workflow looks for this exact line, "running <image>@<digest>".
    with open(SCRIPT) as script:
        last = script.read().rstrip().splitlines()[-1]

    assert last == """echo "running $(docker inspect -f '{{.Config.Image}}' "$(compose ps -q app)")\""""


# The live database: the container, or RDS -----------------------------------

LIVE_DATABASE = os.path.join(DEPLOY_DIR, "live-database.sh")


def call_live(host, *arguments):
    """Runs live() from live-database.sh with stand-in compose and docker
    that print their arguments and the PGPASSWORD they were given."""
    script = f"""
        compose() {{ if [ "$1 $2" = "config --images" ]; then echo postgres:18.6@sha256:abc; else echo "compose $*"; fi; }}
        docker() {{ echo "docker $*"; echo "PGPASSWORD=${{PGPASSWORD:-unset}}"; }}
        POSTGRES_USER=psells POSTGRES_PASSWORD=not-a-real-password POSTGRES_DB=psells POSTGRES_HOST={host}
        . "{LIVE_DATABASE}"
        live {" ".join(arguments)}
    """
    return subprocess.run(["bash", "-c", script], capture_output=True,
                          text=True, check=True).stdout


def test_live_uses_the_database_container_when_there_is_no_host():
    out = call_live("", "psql", "-tA")

    assert out.strip() == "compose exec -T db psql -U psells -d psells -tA"


def test_live_reaches_rds_over_verified_tls_and_keeps_the_password_off_the_command():
    out = call_live("psells.abc.ca-central-1.rds.amazonaws.com", "pg_dump",
                    "--format=custom")
    command, password = out.strip().splitlines()

    # The pinned PostgreSQL image, since the server has no client of its own.
    assert command.startswith("docker run --rm -i -e PGPASSWORD ")
    assert " postgres:18.6@sha256:abc pg_dump " in command
    # RDS's certificate checked against AWS's authorities, by name.
    assert "sslmode=verify-full sslrootcert=/rds-ca.pem" in command
    assert "host=psells.abc.ca-central-1.rds.amazonaws.com" in command
    assert command.endswith("--format=custom")
    # The password reaches the container through the environment only.
    assert "not-a-real-password" not in command
    assert password == "PGPASSWORD=not-a-real-password"


def test_deploy_points_the_app_at_rds_only_when_the_switch_made_a_host():
    with open(SCRIPT) as script:
        text = script.read()

    # A host may hold dots; nothing else may.
    assert '"$PARAMETERS/host") [[ "$value" =~ ^[A-Za-z0-9.-]+$ ]] ;;' in text
    # AWS's authorities for RDS, over HTTPS, refused unless a certificate.
    assert "https://truststore.pki.rds.amazonaws.com/ca-central-1/ca-central-1-bundle.pem" in text
    assert 'openssl x509 -noout -in data/rds-ca.pem.new || fail' in text
    # Verified TLS settings only when there is a host.
    settings = text[text.index('rds_settings=""'):text.index("umask 077")]
    assert 'if [ -n "$host" ]; then' in settings
    assert "sslmode=verify-full&sslrootcert=/config/rds-ca.pem" in settings


def test_an_empty_database_gets_the_schema_then_the_sample_data():
    with open(SCRIPT) as script:
        text = script.read()
    data = text[text.index('echo "== sample data"'):text.index('echo "== analytics')]

    assert "live psql -q -v ON_ERROR_STOP=1 --single-transaction < schema.sql" in data
    assert data.index("schema.sql") < data.index("sample_data/seed.sql")
    # The database through live, which may be RDS, never the db container.
    assert "compose exec -T db" not in data
    # And the photos the seed's rows name, into the app's photos volume.
    assert ("tar -cf - -C sample_data/photos . | compose exec -T app tar -xf - "
            "-C /photos") in data
    assert data.index("sample_data/seed.sql") < data.index("sample_data/photos")


def test_the_backup_dumps_the_live_database_and_proves_it_in_the_container():
    with open(BACKUP) as script:
        text = script.read()

    assert "live pg_dump --format=custom > \"$DUMP\"" in text
    assert 'LIVE="$(live psql -tAc "SELECT count(*) FROM products")"' in text
    # The restore check stays in the local container's throwaway database.
    assert 'in_db "pg_restore -U' in text
    # And the Mac guard still comes before .env is read.
    assert text.index("[ ! -e data/config.json ]") < text.index(". ./.env")


# The analytics on the server ---------------------------------------------------

ANALYTICS_SERVICE = os.path.join(DEPLOY_DIR, "psells-analytics.service")
ANALYTICS_TIMER = os.path.join(DEPLOY_DIR, "psells-analytics.timer")
AWS_ANALYTICS = os.path.join(psells.PROJECT_DIR, "compose.aws-analytics.yaml")
SERVER_FILES = ("-f compose.yaml -f compose.aws.yaml "
                "-f compose.analytics.yaml -f compose.aws-analytics.yaml")


def read(path):
    with open(path) as file:
        return file.read()


def test_the_servers_analytics_pull_their_image_under_a_memory_ceiling():
    services = yaml.load(read(AWS_ANALYTICS), Loader=ComposeLoader)["services"]

    assert services["warehouse"] == {"mem_limit": "128m"}
    etl = services["etl"]
    assert etl["image"].startswith("${PSELLS_ANALYTICS_IMAGE:?")
    assert etl["mem_limit"] == "192m"
    # Whichever database the app uses, RDS included, as the app's address does.
    assert etl["environment"]["PSELLS_DATABASE_URL"] == (
        "postgresql://psells_etl:${PSELLS_ETL_PASSWORD:?set PSELLS_ETL_PASSWORD in .env}"
        "@${POSTGRES_HOST:-db}:5432/${POSTGRES_DB:?set POSTGRES_DB in .env}"
        "${POSTGRES_URL_OPTIONS:-}")
    assert etl["volumes"] == ["./data/rds-ca.pem:/config/rds-ca.pem:ro"]
    # Built nowhere on the server: !reset clears the analytics file's build.
    assert "build" in etl and etl["build"] is None
    assert "build: !reset null" in read(AWS_ANALYTICS)


def test_the_backup_and_renewal_files_name_no_analytics_service():
    # They lay compose.aws.yaml over compose.yaml alone, where a warehouse or
    # etl setting would name a service that does not exist.
    services = set(yaml.load(read(os.path.join(psells.PROJECT_DIR, "compose.aws.yaml")),
                             Loader=ComposeLoader)["services"])
    assert not services & {"warehouse", "etl"}
    assert "-f compose.yaml -f compose.aws.yaml run --rm certbot" in read(SERVICE)
    assert 'docker compose -f compose.yaml -f compose.aws.yaml "$@"' in read(BACKUP)


def test_deploy_runs_the_stack_with_its_analytics_and_the_published_etl():
    text = read(SCRIPT)

    assert ("docker compose -f compose.yaml -f compose.aws.yaml \\\n"
            "        -f compose.analytics.yaml -f compose.aws-analytics.yaml") in text
    assert 'docker buildx imagetools inspect "$REGISTRY_IMAGE:analytics-$commit"' in text
    assert "PSELLS_ANALYTICS_IMAGE=$analytics_image\n" in text
    assert text.index("analytics_published=") < text.index("cat > .env.new")


def test_deploy_takes_the_three_analytics_passwords_from_parameter_store():
    text = read(SCRIPT)

    for name in ("warehouse_password", "etl_password", "reader_password"):
        assert f'"$PARAMETERS/{name}") {name}="$value" ;;' in text
    # Refused unless all three are there, before .env is written.
    assert ('if [ -z "$warehouse_password" ] || [ -z "$etl_password" ] || '
            '[ -z "$reader_password" ]; then\n'
            '    fail "expected warehouse_password, etl_password and reader_password '
            'under $PARAMETERS"') in text
    assert text.index('[ -z "$reader_password" ]') < text.index("cat > .env.new")
    for line in ("PSELLS_WAREHOUSE_PASSWORD=$warehouse_password",
                 "PSELLS_ETL_PASSWORD=$etl_password",
                 "PSELLS_READER_PASSWORD=$reader_password",
                 "PSELLS_WAREHOUSE_URL=postgresql://psells_reader:$reader_password"
                 "@warehouse:5432/psells_warehouse"):
        assert line + "\n" in text, line


def test_deploy_makes_both_roles_with_passwords_on_stdin_then_builds_the_warehouse():
    text = read(SCRIPT)
    analytics = text[text.index("== analytics"):text.index("== timers")]

    # The ETL's role where the app's database is, through live(), RDS included.
    assert "cat analytics/etl_role.sql" in analytics
    assert ("printf \"ALTER ROLE psells_etl LOGIN PASSWORD '%s';\\n\" \"$etl_password\"\n"
            "} | live psql -q -v ON_ERROR_STOP=1") in analytics
    assert "cat analytics/reader_role.sql" in analytics
    assert ("} | compose exec -T warehouse psql -q -v ON_ERROR_STOP=1 "
            "-U psells_warehouse -d psells_warehouse") in analytics
    # printf is a shell builtin: the password is in no process's arguments.
    assert "-v etl_password" not in analytics and "PASSWORD=$" not in analytics
    assert 'compose run --rm --no-deps etl || fail "the analytics ETL did not complete"' in analytics
    # After the tables and sample records exist.
    assert text.index("== sample data") < text.index("== analytics")


def test_the_hourly_service_runs_the_etl_alone_where_deploy_puts_it():
    service = configparser.ConfigParser()
    service.read(ANALYTICS_SERVICE)
    timer = configparser.ConfigParser()
    timer.read(ANALYTICS_TIMER)

    assert service["Service"]["WorkingDirectory"] == "/opt/psells"
    assert service["Service"]["Type"] == "oneshot"
    assert service["Service"]["ExecStart"] == (
        f"/usr/bin/docker compose {SERVER_FILES} run --rm --no-deps etl")
    assert timer["Timer"]["OnCalendar"] == "hourly"
    assert timer["Timer"]["Persistent"] == "true"


def test_live_picks_one_postgres_image_though_the_warehouse_runs_it_too():
    assert ("image=$(compose config --images | grep '^postgres:' | sort -u)"
            in read(os.path.join(DEPLOY_DIR, "live-database.sh")))


# The nightly reset of the demo's records ----------------------------------------

def test_the_reset_refuses_where_the_real_records_are(project):
    folder, bin_dir, calls = project
    (folder / "data").mkdir()
    (folder / "data" / "config.json").write_text("{}")

    result = run(folder, bin_dir, "reset-demo.sh")

    assert result.returncode == 1
    assert "data/config.json exists" in result.stderr
    assert not calls.exists()


def reset_statements():
    """What reset-demo.sh sends to psql, split into statements."""
    text = subprocess.run(["bash", "-c", f'. "{RESET}" && reset_sql'],
                          capture_output=True, text=True, check=True).stdout
    statements = [re.sub(r"^--.*$", "", s, flags=re.M).strip()
                  for s in text.split(";\n")]
    return [s.rstrip(";") for s in statements if s]


def test_the_reset_is_one_transaction_that_empties_then_loads():
    statements = reset_statements()

    assert statements[0] == "BEGIN"
    assert statements[1] == ("TRUNCATE corrections, photos, sales, returns, "
                             "payments, products, categories, conditions "
                             "RESTART IDENTITY")
    assert statements[-1] == "COMMIT"
    assert statements.count("BEGIN") == 1 and statements.count("COMMIT") == 1


def copy_a_product(db, category, name):
    """A new product like the first one, under another category and name,
    whatever columns the schema gives products; returns its id."""
    columns = [row["column_name"] for row in db.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name = 'products' AND column_name NOT IN ('id', 'category', 'name') "
        "ORDER BY ordinal_position")]
    listed = ", ".join(columns)
    return db.execute(
        f"INSERT INTO products (category, name, {listed}) "
        f"SELECT %s, %s, {listed} FROM products ORDER BY id LIMIT 1 RETURNING id",
        (category, name)).fetchone()["id"]


def test_the_reset_puts_the_seed_back_and_keeps_the_login(db):
    # A visitor's day: a product added, a sale deleted and logged, and the
    # demo's one login.
    auth.set_password(db, "demo", "an-invented-demo-password")
    for statement in reset_statements()[1:-1]:
        db.execute(statement)
    # The visitor adds a category of their own first, as the settings page
    # lets anyone with the login do.
    db.execute("INSERT INTO categories (name) VALUES ('Visitors')")
    copy_a_product(db, "Visitors", "Something odd")
    sale = db.execute("SELECT * FROM sales ORDER BY id LIMIT 1").fetchone()
    db.execute("INSERT INTO corrections (record_type, record_id, action, before) "
               "VALUES ('sale', %s, 'delete', '{}')", (sale["id"],))
    db.execute("DELETE FROM sales WHERE id = %s", (sale["id"],))

    # Inside the test's transaction, without its BEGIN and COMMIT.
    for statement in reset_statements()[1:-1]:
        db.execute(statement)

    counts = {table: db.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]
              for table in ("products", "sales", "returns", "payments",
                            "corrections", "users", "photos")}
    assert counts == {"products": 87, "sales": 240, "returns": 12,
                      "payments": 11, "corrections": 0, "users": 1,
                      "photos": 5}
    assert db.execute("SELECT count(*) AS n FROM products WHERE category = 'Visitors'"
                      ).fetchone()["n"] == 0
    # And their category is gone with it.
    assert db.execute("SELECT count(*) AS n FROM categories WHERE name = 'Visitors'"
                      ).fetchone()["n"] == 0
    # The ids start again where the seed leaves them.
    assert copy_a_product(db, "Hats", "Next") == 88


def test_the_reset_runs_nightly_before_the_backup_and_then_rebuilds_analytics():
    service = unit(RESET_SERVICE)["Service"]
    timer = unit(RESET_TIMER)
    text = read(RESET)

    assert service["Type"] == "oneshot"
    assert service["ExecStart"] == "/opt/psells/deploy/aws/reset-demo.sh"
    assert os.access(RESET, os.X_OK)
    assert timer["Timer"]["OnCalendar"] == "*-*-* 07:00:00"
    assert unit(BACKUP_TIMER)["Timer"]["OnCalendar"] == "*-*-* 08:00:00"
    assert timer["Timer"]["Persistent"] == "true"
    assert timer["Install"]["WantedBy"] == "timers.target"
    # The warehouse after the records, through the server's files.
    assert text.index("live psql -q -v ON_ERROR_STOP=1") < text.index("run --rm --no-deps etl")
    assert SERVER_FILES.replace(" -f compose.analytics.yaml", " \\\n        -f compose.analytics.yaml") in text


def test_the_reset_deletes_the_uploaded_photos_after_the_records(project):
    folder, bin_dir, calls = project
    shutil.copy(os.path.join(DEPLOY_DIR, "live-database.sh"),
                folder / "deploy" / "aws" / "live-database.sh")
    (folder / ".env").write_text("POSTGRES_USER=psells\nPOSTGRES_DB=psells\n")
    (folder / "sample_data").mkdir()
    (folder / "sample_data" / "seed.sql").write_text("BEGIN;\nSELECT 1;\nCOMMIT;\n")
    (folder / "sample_data" / "photos").mkdir()
    (folder / "sample_data" / "photos" / "sample-1.jpg").write_bytes(b"jpeg")
    (bin_dir / "docker").write_text(
        f'#!/bin/sh\necho "$*" >> "{calls}"\ncat > /dev/null\necho 3\n')

    result = run(folder, bin_dir, "reset-demo.sh")

    assert result.returncode == 0, result.stderr
    made = calls.read_text().splitlines()
    (records,) = [i for i, call in enumerate(made)
                  if call.endswith("exec -T db psql -U psells -d psells -q -v ON_ERROR_STOP=1")]
    (photos,) = [i for i, call in enumerate(made)
                 if call.endswith(" exec -T app find /photos -mindepth 1 -delete")]
    (sample,) = [i for i, call in enumerate(made)
                 if call.endswith(" exec -T app tar -xf - -C /photos")]
    (etl,) = [i for i, call in enumerate(made) if call.endswith(" run --rm --no-deps etl")]
    assert records < photos < sample < etl
    assert "-f compose.aws.yaml" in made[photos]


def test_a_deploy_removes_the_images_no_container_uses_once_it_has_succeeded():
    # 144 old images filled the server's disk by 22 October 2026, and every
    # deploy after failed while pulling.
    with open(SCRIPT) as script:
        text = script.read()

    prune = text.index("docker image prune -a -f")
    # After the new containers are up and checked, never before.
    assert text.index("compose up -d --wait") < prune
    assert text.index("compose run --rm --no-deps etl") < prune
    assert prune < text.index('echo "== deployed')
    # Images only: never a volume, where the records are.
    assert "volume prune" not in text and "system prune" not in text
    assert "--volumes" not in text


# Migrations ------------------------------------------------------------------
#
# The demo deploys on every push. A database made before a migration has to
# get it before the new app starts, or the app would run ahead of its tables.

def deploy_text():
    with open(SCRIPT) as script:
        return script.read()


def migrations_block():
    text = deploy_text()
    return text[text.index('echo "== migrations"'):text.index('echo "== stack"')]


def test_migrations_are_applied_before_the_new_app_starts():
    text = deploy_text()

    assert (text.index('echo "== migrations"') < text.index('echo "== stack"')
            < text.index("compose up -d --wait\n"))
    block = migrations_block()
    # Only the database container, started alone; RDS needs no starting.
    assert 'if [ -z "${POSTGRES_HOST:-}" ]; then\n    # The database container' in block
    assert "compose up -d --wait db\n" in block
    assert ('live psql -q -v ON_ERROR_STOP=1 --single-transaction < '
            '"migrations/$file"') in block


def test_every_migration_from_0006_on_is_applied_by_deploy():
    listed = re.findall(r"^migrate (\S+) ", migrations_block(), re.M)
    later = sorted(name for name in os.listdir(os.path.join(psells.PROJECT_DIR,
                                                            "migrations"))
                   if name >= "0006")

    assert listed == later


def run_migrate(tmp_path, tables, applied, psql_fails=False):
    """deploy.sh's migrate function alone, in bash, against a stand-in live
    that answers the two questions as told and records what it is given."""
    text = deploy_text()
    function = text[text.index("migrate() {"):text.index("\n}\n", text.index("migrate() {")) + 3]
    calls = tmp_path / "calls"
    (tmp_path / "migrations").mkdir()
    (tmp_path / "migrations" / "0006_website.sql").write_text("-- the migration\n")
    script = f"""
set -euo pipefail
fail() {{ echo "FAILED: $1"; exit 1; }}
live() {{
    echo "live $*" >> "{calls}"
    case "$*" in
        *"public.products"*) echo {'t' if tables else 'f'} ;;
        *-tA*) echo {'t' if applied else 'f'} ;;
        *) cat >> "{calls}"; return {1 if psql_fails else 0} ;;
    esac
}}
{function}
migrate 0006_website.sql "SELECT to_regclass('public.website_sync_status') IS NOT NULL"
"""
    result = subprocess.run(["bash", "-c", script], cwd=tmp_path,
                            capture_output=True, text=True)
    return result, calls.read_text() if calls.exists() else ""


def test_a_database_without_tables_is_left_for_schema_sql(tmp_path):
    result, calls = run_migrate(tmp_path, tables=False, applied=False)

    assert result.returncode == 0
    assert "--single-transaction" not in calls


def test_a_migration_already_applied_is_not_applied_again(tmp_path):
    result, calls = run_migrate(tmp_path, tables=True, applied=True)

    assert result.returncode == 0
    assert "already applied: migrations/0006_website.sql" in result.stdout
    assert "--single-transaction" not in calls


def test_a_missing_migration_is_applied_in_one_transaction(tmp_path):
    result, calls = run_migrate(tmp_path, tables=True, applied=False)

    assert result.returncode == 0
    assert "live psql -q -v ON_ERROR_STOP=1 --single-transaction" in calls
    assert "-- the migration" in calls
    assert "applied migrations/0006_website.sql" in result.stdout


def test_a_migration_that_fails_stops_the_deploy(tmp_path):
    result, _ = run_migrate(tmp_path, tables=True, applied=False,
                            psql_fails=True)

    assert result.returncode == 1
    assert "FAILED: migrations/0006_website.sql did not apply" in result.stdout


def test_the_website_probe_tells_a_database_before_0006_from_one_after(db):
    probe = re.search(r'^migrate 0006_website\.sql "(.+)"$', migrations_block(),
                      re.M).group(1)
    with open(os.path.join(psells.PROJECT_DIR, "schema.sql")) as source:
        schema = source.read()

    db.execute("CREATE SCHEMA before_0006")
    db.execute("SET LOCAL search_path TO before_0006")
    db.execute(schema.split("-- Website ---")[0])
    db.execute("SET LOCAL search_path TO public")

    assert db.execute(probe.replace("public.", "before_0006.")).fetchone()[
        "?column?"] is False
    # The test database is schema.sql whole, so it has it.
    assert db.execute(probe).fetchone()["?column?"] is True


def test_the_partner_cut_probe_tells_a_database_before_0007_from_one_after(db):
    probe = re.search(r'^migrate 0007_partner_cut_review\.sql "(.+)"$',
                      migrations_block(), re.M).group(1)
    with open(os.path.join(psells.PROJECT_DIR, "schema.sql")) as source:
        schema = source.read()

    db.execute("CREATE SCHEMA before_0007")
    db.execute("SET LOCAL search_path TO before_0007")
    db.execute(schema.split("-- Partner cut review ---")[0])
    db.execute("SET LOCAL search_path TO public")

    assert db.execute(probe.replace("'public'", "'before_0007'")).fetchone()[
        "exists"] is False
    # The test database is schema.sql whole, so it has it.
    assert db.execute(probe).fetchone()["exists"] is True


def test_the_keep_off_probe_tells_a_database_before_0008_from_one_after(db):
    probe = re.search(r'^migrate 0008_keep_off_website\.sql "(.+)"$',
                      migrations_block(), re.M).group(1)
    with open(os.path.join(psells.PROJECT_DIR, "schema.sql")) as source:
        schema = source.read()

    db.execute("CREATE SCHEMA before_0008")
    db.execute("SET LOCAL search_path TO before_0008")
    db.execute(schema.split("-- Keep off website ---")[0])
    db.execute("SET LOCAL search_path TO public")

    assert db.execute(probe.replace("'public'", "'before_0008'")).fetchone()[
        "exists"] is False
    # The test database is schema.sql whole, so it has it.
    assert db.execute(probe).fetchone()["exists"] is True
