import os
import json
import math
import re
import sys
import urllib.parse
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


# Where the data lives.
#
# The configuration file defaults to the data folder beside this file rather
# than beside the shell that started the process. Relative paths cost this
# project three separate surprises: the CI tests failed four frames below the
# line under test because a checkout has no data folder, the API served nothing
# unless uvicorn happened to be started from the right directory, and a sandbox
# worked only as a side effect of changing directory. PSELLS_CONFIG overrides
# it, which is how the container is given its one mounted file.
#
# The database is a PostgreSQL server named by PSELLS_DATABASE_URL, and has no
# default: the only place the application runs against the real one is inside
# the Compose stack, which sets it. A default would have to name a host and a
# password, and a wrong guess connecting somewhere is worse than a sentence.
#
# Both are read once, when this module is imported, because a process does not
# change its mind about which database it is using halfway through.

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))


def path_from_environment(variable, *parts):
    """An override from the environment, or a path beside this file.

    An empty variable counts as unset. Exporting PSELLS_CONFIG= and meaning
    "use the default" is a reasonable reading, and treating it as a path to the
    file "" is not.
    """
    return os.environ.get(variable) or os.path.join(PROJECT_DIR, *parts)


CONFIG_FILE = path_from_environment("PSELLS_CONFIG", "data", "config.json")
DATABASE_URL = os.environ.get("PSELLS_DATABASE_URL", "")


class DatabaseUnavailable(RuntimeError):
    """The database cannot be reached, with a sentence saying what to do."""


def connect():
    """Open the database and hand back a connection that is ready to use.

    autocommit is on, and that is not a shortcut. With it off, psycopg opens a
    transaction at the first statement and keeps it open until something
    commits. Every write here is wrapped in connection.transaction(), and inside
    a transaction that is already open that block is only a savepoint: the
    write would look done, be visible to this connection, and vanish when the
    connection closed. With autocommit on, a read is its own statement and each
    transaction() block is a real transaction that commits when it ends.

    dict_row makes a row readable by column name, so product["name"] keeps
    working, as sqlite3.Row did. Unlike sqlite3.Row it cannot be read by
    position, so a query read by position names its column instead.

    Raises DatabaseUnavailable with a sentence when PSELLS_DATABASE_URL is not
    set or the server does not answer.
    """
    if not DATABASE_URL:
        raise DatabaseUnavailable(
            "PSELLS_DATABASE_URL is not set. PSells runs against the database "
            "in its Compose stack: docker compose exec app python psells.py"
        )

    try:
        return psycopg.connect(
            DATABASE_URL, autocommit=True, row_factory=dict_row)
    except psycopg.OperationalError as error:
        raise DatabaseUnavailable(
            f"Could not reach the database: {error}".strip()
        ) from error


def all_products(connection):
    """Every product, with its derived quantities, in id order.

    Always read through products_view rather than the products table, because
    quantity_sold, quantity_returned and quantity_available only exist there.

    ORDER BY is not decoration. Without it the database makes no promise about
    the order rows come back in. It happens to match id order today, which is
    exactly the kind of accident that changes silently later.
    """
    return connection.execute(
        "SELECT * FROM products_view ORDER BY id"
    ).fetchall()


def in_stock_products(connection):
    """Every product with at least one unit available, in id order.

    The inventory: what can still be sold or returned. Together with
    out_of_stock_products it splits every product exactly once, because the
    two conditions are each other's opposite.
    """
    return connection.execute(
        "SELECT * FROM products_view WHERE quantity_available > 0 ORDER BY id"
    ).fetchall()


def out_of_stock_products(connection):
    """Every product with no unit available, in id order.

    Written as the opposite of in_stock_products' condition rather than as
    "= 0", so a product with a negative figure, were one ever recorded, is
    still on one of the two lists. A NULL would be on neither, since
    NOT (NULL > 0) is NULL; products_view's COALESCE is what keeps
    quantity_available from ever being one.
    """
    return connection.execute(
        "SELECT * FROM products_view WHERE NOT (quantity_available > 0) "
        "ORDER BY id"
    ).fetchall()


def out_of_stock_reason(product):
    """Why a product has nothing left, from its derived quantities.

    "Sold out" when every unit received was sold, "Returned" when every unit
    went back to the partner, and otherwise how many of each, such as
    "2 sold, 1 returned of 3". Only for a product with nothing available; one
    with units left has no reason to give, and asking is a mistake.
    """
    if product["quantity_available"] > 0:
        raise ValueError(f"Product {product['id']} is not out of stock.")

    sold = product["quantity_sold"]
    returned = product["quantity_returned"]
    received = product["quantity_received"]

    if sold == received:
        return "Sold out"
    if returned == received:
        return "Returned"
    return f"{sold} sold, {returned} returned of {received}"


def sales_history(connection):
    """Every sale, newest first, with what it came to.

    Each row is the sale as recorded, with its product's name and category,
    and three figures worked out from the sale's own frozen columns only:
    sale_total_cents (quantity times the price each), partner_cut_cents
    (quantity times the per-unit cut frozen when it sold) and profit_cents
    (the first less the second). Never from the product's prices or share as
    they are now, so editing a product never changes a past sale. These are
    the same sums dashboard_totals makes over all sales, made per sale.

    Sales on the same date come newest id first.
    """
    return connection.execute(
        SALE_ROWS + "ORDER BY s.date DESC, s.id DESC"
    ).fetchall()


# The rows each history lists, written once, so that one record read on its
# own, for an edit form or a confirmation, is exactly the row the list shows.
SALE_ROWS = (
    "SELECT s.id, s.date, s.item_id, p.name, p.category, s.quantity, "
    "       s.sale_price_cents, s.partner_share_cents, "
    "       s.quantity * s.sale_price_cents AS sale_total_cents, "
    "       s.quantity * s.partner_share_cents AS partner_cut_cents, "
    "       s.quantity * s.sale_price_cents "
    "         - s.quantity * s.partner_share_cents AS profit_cents "
    "FROM sales s JOIN products p ON p.id = s.item_id "
)
RETURN_ROWS = (
    "SELECT r.id, r.date, r.item_id, p.name, p.category, r.quantity, "
    "       r.notes "
    "FROM returns r JOIN products p ON p.id = r.item_id "
)
PAYMENT_ROWS = "SELECT * FROM payments "


def returns_history(connection):
    """Every return to the partner, newest first, with its product's name and
    category. Returns on the same date come newest id first."""
    return connection.execute(
        RETURN_ROWS + "ORDER BY r.date DESC, r.id DESC"
    ).fetchall()


def payments_history(connection):
    """Every payment to the partner, newest first; on the same date, newest
    id first."""
    return connection.execute(
        PAYMENT_ROWS + "ORDER BY date DESC, id DESC"
    ).fetchall()


def find_sale(connection, sale_id):
    """One sale as sales_history lists it, or None."""
    return connection.execute(SALE_ROWS + "WHERE s.id = %s",
                              (sale_id,)).fetchone()


def find_return(connection, return_id):
    """One return as returns_history lists it, or None."""
    return connection.execute(RETURN_ROWS + "WHERE r.id = %s",
                              (return_id,)).fetchone()


def find_payment(connection, payment_id):
    """One payment as payments_history lists it, or None."""
    return connection.execute(PAYMENT_ROWS + "WHERE id = %s",
                              (payment_id,)).fetchone()


def format_cents(cents, *, symbol=True):
    """Format a whole number of cents as money, for display only.

    Thousands are grouped with commas, $12,345.67, because a figure has to be
    read at a glance and not counted.

    symbol=False leaves out the dollar sign and the commas, giving text
    parse_money reads back as the same number of cents. That is what an edit
    form puts in a box to be typed over, so the two conversions stay the only
    two.

    The dollar sign is part of what comes back, so a negative figure reads
    -$3.00 and not $-3.00. It used to be left to the caller, and every caller
    printed a "$" in front of whatever this returned, minus sign included. One
    function owning the whole rendering is what stops that coming back the next
    time somebody adds a call site.

    Deliberately integer arithmetic. Dividing by 100 would turn money back into
    a float at the last moment, which is the one thing the storage decision was
    meant to stop. Handles a negative figure, which balance owing can be.
    """
    sign = "-" if cents < 0 else ""
    cents = abs(cents)

    if symbol:
        return f"{sign}${cents // 100:,}.{cents % 100:02d}"

    return f"{sign}{cents // 100}.{cents % 100:02d}"


def format_day(day, this_year):
    """A date as a table shows it: "Nov 26", and "Nov 26, 2025" when it is
    not in this_year. For display only, as format_cents is."""
    text = f"{day:%b} {day.day}"
    return text if day.year == this_year else f"{text}, {day.year}"


def format_ratio(ratio):
    """Format a ratio as a percentage, for display only: 0.6123 is "61.2%".

    The analytics warehouse's views give margins, sell-through and shares as
    unrounded fractions, and this is the one place they become text: one
    decimal place, half away from zero, through Decimal so a value such as
    0.0005 is not lost to a float's representation. None, which a view gives
    when there is nothing to divide by, is "n/a" rather than 0%: a month
    without a sale has no margin, not a margin of nothing.
    """
    if ratio is None:
        return "n/a"
    percent = (Decimal(str(ratio)) * 100).quantize(
        Decimal("0.1"), rounding=ROUND_HALF_UP)
    return f"{percent}%"


def parse_money(text):
    """Turn a typed dollar figure into a whole number of cents.

    Raises ValueError if the text is not a number, or if it carries more than
    two decimal places. A tenth of a cent is not an amount of money, and quietly
    rounding it away would store a different figure from the one that was typed.
    """
    try:
        amount = Decimal(text.strip())
    except InvalidOperation:
        raise ValueError("not a number")

    if not amount.is_finite():
        raise ValueError("not a finite number")

    if amount != amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP):
        raise ValueError("more than two decimal places")

    return int(amount * 100)


def load_config():
    if not os.path.exists(CONFIG_FILE):
        raise FileNotFoundError(
            f"{CONFIG_FILE} not found. "
            f"Copy sample_data/config.json into data/ and set your own values."
        )

    with open(CONFIG_FILE) as f:
        return json.load(f)


def ask_text(prompt):
    while True:
        value = input(prompt).strip()

        if value:
            return value

        print("Input cannot be blank. Please try again.")


def ask_optional_text(prompt):
    return input(prompt).strip()


def ask_int(prompt, min_value=None, max_value=None):
    while True:
        try:
            value = int(input(prompt))

            if min_value is not None and value < min_value:
                print(f"Value must be at least {min_value}.")
                continue

            if max_value is not None and value > max_value:
                print(f"Value must be at most {max_value}.")
                continue

            return value

        except ValueError:
            print("Please enter a valid whole number.")


def ask_float(prompt, min_value=None, max_value=None):
    while True:
        try:
            value = float(input(prompt))

            # float() reads "nan" and "inf" as numbers, and neither is an
            # amount of anything. nan would also pass every range check below,
            # because it compares false with every number. Refused the same way
            # as text that is not a number at all.
            if not math.isfinite(value):
                raise ValueError(f"{value} is not a finite number")

            if min_value is not None and value < min_value:
                print(f"Value must be at least {min_value}.")
                continue

            if max_value is not None and value > max_value:
                print(f"Value must be at most {max_value}.")
                continue

            return value

        except ValueError:
            print("Please enter a valid number.")


def ask_money(prompt, min_cents=None, max_cents=None):
    while True:
        try:
            cents = parse_money(input(prompt))
        except ValueError:
            print("Please enter an amount in dollars, for example 12.50.")
            continue

        if min_cents is not None and cents < min_cents:
            print(f"Value must be at least {format_cents(min_cents)}.")
            continue

        if max_cents is not None and cents > max_cents:
            print(f"Value must be at most {format_cents(max_cents)}.")
            continue

        return cents


def ask_choice(prompt, options):
    while True:
        value = input(prompt).strip().lower()

        if value in options:
            return value

        print("Invalid choice. Please try again.")


def ask_date(prompt):
    while True:
        text = input(
            f"{prompt} (YYYY-MM-DD, blank for today): "
        ).strip()

        if text == "":
            return date.today().isoformat()

        try:
            parsed = datetime.strptime(text, "%Y-%m-%d")
            return parsed.strftime("%Y-%m-%d")

        except ValueError:
            print("Please enter a valid date in YYYY-MM-DD format.")


def ask_edit_text(prompt, current):
    # None is a value not entered yet, shown as nothing and kept on Enter.
    shown = "" if current is None else current
    value = input(f"{prompt} [{shown}]: ").strip()

    if value == "":
        return current

    return value


def ask_edit_number(
    prompt,
    current,
    value_type,
    min_value=None,
    max_value=None
):
    while True:
        value = input(f"{prompt} [{current}]: ").strip()

        if value == "":
            return current

        try:
            value = value_type(value)

            if min_value is not None and value < min_value:
                print(f"Value must be at least {min_value}.")
                continue

            if max_value is not None and value > max_value:
                print(f"Value must be at most {max_value}.")
                continue

            return value

        except ValueError:
            if value_type is int:
                print("Please enter a valid whole number.")
            else:
                print("Please enter a valid number.")


def ask_edit_money(prompt, current_cents, min_cents=None, max_cents=None):
    while True:
        shown = "not yet" if current_cents is None else format_cents(
            current_cents)
        text = input(f"{prompt} [{shown}]: ").strip()

        if text == "":
            return current_cents

        try:
            cents = parse_money(text)
        except ValueError:
            print("Please enter an amount in dollars, for example 12.50.")
            continue

        if min_cents is not None and cents < min_cents:
            print(f"Value must be at least {format_cents(min_cents)}.")
            continue

        if max_cents is not None and cents > max_cents:
            print(f"Value must be at most {format_cents(max_cents)}.")
            continue

        return cents


def ask_edit_choice(prompt, current, options):
    while True:
        value = input(
            f"{prompt} [{current}]: "
        ).strip().lower()

        if value == "":
            return current

        if value in options:
            return value

        print("Invalid choice. Please try again.")


def ask_edit_date(prompt, current):
    """A date, with Enter keeping the current one."""
    while True:
        text = input(f"{prompt} [{current}]: ").strip()

        if text == "":
            return current

        try:
            return datetime.strptime(text, "%Y-%m-%d").strftime("%Y-%m-%d")
        except ValueError:
            print("Please enter a valid date in YYYY-MM-DD format.")


def ask_partner_share(retail_discontinued):
    """Ask how the partner's cut is set for one product.

    Returns three values, (mode, percent, amount_cents), with exactly one of the
    last two filled in and the other None. That is the shape the products table
    requires, and the matrix constraint refuses anything else.

    A product discontinued at retail has no retail price to take a percentage
    of, so the fixed per-unit amount is the only mode offered rather than being
    offered and then rejected.

    This replaces four near-identical copies of the same block that used to sit
    inside add and edit.
    """
    if retail_discontinued:
        amount_cents = ask_money(
            "Partner share per unit ($): ",
            min_cents=0
        )

        return "custom_amount", None, amount_cents

    mode = ask_choice(
        "Partner-share mode "
        "(default/custom_percent/custom_amount): ",
        ["default", "custom_percent", "custom_amount"]
    )

    if mode == "custom_percent":
        percent = ask_float(
            "Partner share percentage (%): ",
            min_value=0,
            max_value=100
        )

        return mode, percent, None

    if mode == "custom_amount":
        amount_cents = ask_money(
            "Partner share per unit ($): ",
            min_cents=0
        )

        return mode, None, amount_cents

    return mode, None, None


def default_partner_share_percent():
    config = load_config()

    percent = config.get("default_partner_share_percent")

    if not isinstance(percent, (int, float)) or isinstance(percent, bool):
        raise ValueError(
            f"default_partner_share_percent in {CONFIG_FILE} "
            f"must be a number, found {percent!r}"
        )

    if not 0 <= percent <= 100:
        raise ValueError(
            f"default_partner_share_percent in {CONFIG_FILE} "
            f"must be between 0 and 100, found {percent}"
        )

    return percent


def partner_share_for(item):
    """The partner's cut for one unit of this item, in cents, or None while a
    percentage has no retail price to apply to.

    This is the only place in PSells where a fraction of a cent can appear, so
    it is the only place that rounds. A percentage of a price does not have to
    land on a whole cent, and the result has to, because it is about to be
    frozen onto a sale and settled with a real person.

    The arithmetic goes through Decimal rather than float so that the rounding
    decision is made on an exact number. Rounding half away from zero rather
    than Python's half-to-even, because that is the convention people expect
    when money is being split.
    """
    mode = item["partner_share_mode"]

    # A percentage of a retail price nobody has entered yet is not a number:
    # the item has not been researched. None, so it is never mistaken for 0,
    # and create_sale refuses to freeze it onto a sale.
    if mode != "custom_amount" and item["retail_price_cents"] is None:
        return None

    if mode == "default":
        percent = default_partner_share_percent()

    elif mode == "custom_percent":
        percent = item["partner_share_percent"]

    elif mode == "custom_amount":
        return item["partner_share_amount_cents"]

    else:
        raise ValueError(f"Invalid partner share mode: {mode}")

    exact = Decimal(item["retail_price_cents"]) * Decimal(str(percent)) / 100

    return int(exact.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def minimum_listing_profit_cents():
    """The least profit per unit, in cents, that makes an item worth listing,
    or None when the config file sets none, so nothing is flagged.

    A business figure, so it lives in data/config.json beside the partner
    rate, never in source.
    """
    minimum = load_config().get("minimum_listing_profit_cents")

    if minimum is None:
        return None

    if not isinstance(minimum, int) or isinstance(minimum, bool) or minimum < 0:
        raise ValueError(
            f"minimum_listing_profit_cents in {CONFIG_FILE} "
            f"must be a whole number of cents, 0 or more, found {minimum!r}"
        )

    return minimum


def stale_listing_days():
    """How many days listed makes an item "not selling", or None when the
    config file sets none, so nothing is flagged. Pierre's figure, kept
    beside the partner rate rather than in source."""
    days = load_config().get("stale_listing_days")

    if days is None:
        return None

    if not isinstance(days, int) or isinstance(days, bool) or days < 1:
        raise ValueError(
            f"stale_listing_days in {CONFIG_FILE} "
            f"must be a whole number of days, 1 or more, found {days!r}"
        )

    return days


def today(connection):
    """The database's date, the one arrived_on and listed_on are stamped
    with, so a count of days never mixes two clocks."""
    return connection.execute("SELECT CURRENT_DATE AS d").fetchone()["d"]


def waiting_since(product):
    """The date pipeline orders an item by within its stage: the day Listed
    was ticked, for a listed item, and the day it arrived otherwise. None
    when not recorded. Only a listed item's is a wait (waiting)."""
    if product["listed"]:
        return product["listed_on"]
    return product["arrived_on"]


def waiting(product, on):
    """How long a listed item has waited to sell, as of the date on.

    An item waits from the day it was listed; one not listed yet has not
    started waiting (Pierre, 8 December 2026: until then it counted from the
    day it arrived). listed says which. days is None for an item not listed,
    and for a listed one whose listing date was never recorded, as for the
    products from before the workflow. not_selling is true for a listed
    item waiting at least stale_listing_days, never for one whose days are
    unknown or when no limit is set; the config file is read only once
    there are days to compare.
    """
    listed = bool(product["listed"])
    since = product["listed_on"] if listed else None
    days = None if since is None else (on - since).days

    limit = stale_listing_days() if days is not None else None

    return {"days": days, "listed": listed,
            "not_selling": limit is not None and days >= limit}


def home_summary(connection):
    """What the Home page shows, every figure worked out here.

    to_do: how many items are In progress, Need photos and are Ready to list,
    from pipeline. not_selling: listed items in stock flagged by waiting.
    price_drops: how many items price_drops finds. month: this calendar
    month's sales so far (by the database's date), their count, units,
    revenue and profit, each sale counted at the figures it froze.
    balance_owing_cents: dashboard_totals' balance owed to the partner.
    """
    groups = pipeline(connection)
    counts = stage_counts(groups)
    on = today(connection)
    month = connection.execute(
        "SELECT count(*) AS sales, "
        "COALESCE(sum(quantity), 0) AS units, "
        "COALESCE(sum(quantity * sale_price_cents), 0) AS revenue_cents, "
        "COALESCE(sum(quantity * (sale_price_cents - partner_share_cents)), 0) "
        "AS profit_cents "
        "FROM sales WHERE date_trunc('month', date) = date_trunc('month', %s::date)",
        (on,)).fetchone()

    return {
        "to_do": {stage: counts[stage]
                  for stage in ("In progress", "Needs photos", "Ready to list")},
        "not_selling": sum(1 for product in groups["Listed"]
                           if waiting(product, on)["not_selling"]),
        "price_drops": len(price_drops(connection)),
        "month": dict(month),
        "month_name": on.strftime("%B %Y"),
        "balance_owing_cents": dashboard_totals(connection)["balance_owing"],
    }


# The website sync tries at least every 15 minutes, its heartbeat; a last
# try older than this means it has stopped: the Mac asleep, Docker down, or
# the service not running.
WEBSITE_SYNC_STALE_SECONDS = 20 * 60


def _ago(seconds):
    if seconds < 60:
        return "just now"
    if seconds < 60 * 60:
        return f"{seconds // 60} min ago"
    if seconds < 48 * 60 * 60:
        return f"{seconds // 3600} h ago"
    return f"{seconds // 86400} days ago"


def website_sync_status(connection):
    """The Home page's line about the website sync, as {"text", "problem"}.

    From website_sync_status, the row website.py writes after every try:
    when it last tried and how that went, the site's error if it failed,
    and the items it left out if any. Times are how long ago, by the
    database's clock, so no time zone is involved. problem is true for a
    failure, and for a sync that has not tried for longer than its
    heartbeat allows, which is how a stopped sync shows.
    """
    row = connection.execute(
        "SELECT result, message, item_count, "
        "floor(extract(epoch FROM now() - attempted_at))::integer AS tried, "
        "floor(extract(epoch FROM now() - applied_at))::integer AS applied "
        "FROM website_sync_status").fetchone()
    if row is None:
        return {"text": "Website: the sync has not run yet.", "problem": False}

    message = row["message"].strip()
    detail = f" {message[:1].upper()}{message[1:]}." if message else ""
    if row["result"] == "applied":
        count = row["item_count"] or 0
        text = (f"Website: synced {_ago(row['tried'])}, "
                f"{count} item{'' if count == 1 else 's'}.{detail}")
    else:
        text = f"Website: failed {_ago(row['tried'])}: {message or 'no reason given'}."
        if row["applied"] is not None:
            text += f" Last synced {_ago(row['applied'])}."

    stale = row["tried"] > WEBSITE_SYNC_STALE_SECONDS
    if stale:
        text += " The sync seems to have stopped: it tries every 15 minutes."
    return {"text": text, "problem": row["result"] != "applied" or stale}


def price_drop_minimum_room_cents():
    """The least room, in cents, worth showing on the price drops page, or
    None when the config file sets none, so every item with any room shows.
    Pierre's figure, kept beside the partner rate rather than in source."""
    room = load_config().get("price_drop_minimum_room_cents")

    if room is None:
        return None

    if not isinstance(room, int) or isinstance(room, bool) or room < 0:
        raise ValueError(
            f"price_drop_minimum_room_cents in {CONFIG_FILE} "
            f"must be a whole number of cents, 0 or more, found {room!r}"
        )

    return room


def mark_price_reviewed(connection, product_id):
    """Record that a listed item's price was looked at today, which takes it
    off the Price drops list until it has gone another stale_listing_days
    without selling. A save like any other: it raises the version. Returns
    False for an id that does not exist."""
    with connection.transaction():
        return connection.execute(
            "UPDATE products SET price_reviewed_on = CURRENT_DATE, "
            "version = version + 1 WHERE id = %s",
            (product_id,)).rowcount == 1


def put_on_website(connection, product_id):
    """Tick Post on website for one item, as its form's tick does, from the
    Items page's On Instagram, not website view. A save like any other: it raises
    the version, so a form open elsewhere is told the item changed. The sync
    sends it on its next look, if the item is listed, in stock and
    photographed. Returns False for an id that does not exist."""
    with connection.transaction():
        return connection.execute(
            "UPDATE products SET on_website = true, version = version + 1 "
            "WHERE id = %s", (product_id,)).rowcount == 1


def price_drops(connection):
    """The listed items a price could come down on, most room first.

    An item counts once it is listed, in stock, and has waited at least
    stale_listing_days since it was listed, or has no listing date at all
    (the products from before the workflow, which are the oldest); and, once
    its price has been reviewed (mark_price_reviewed, or a change of its
    listed price), only after another stale_listing_days without selling. Its
    break-even price is the partner's payout: sold at it, the item makes
    nothing and loses nothing. Its room is the listed price less that, and
    only an item with more room than price_drop_minimum_room_cents (any room
    at all when none is set) is shown. An item whose payout is unknown is
    left out.

    Each entry is {"product", "days", "break_even_cents", "room_cents"}.
    """
    on = today(connection)
    limit = stale_listing_days()
    least_room = price_drop_minimum_room_cents() or 0
    drops = []

    for product in in_stock_products(connection):
        if not product["listed"]:
            continue
        days = waiting(product, on)["days"]
        if days is not None and (limit is None or days < limit):
            continue
        reviewed = product["price_reviewed_on"]
        if reviewed is not None and (limit is None
                                     or (on - reviewed).days < limit):
            continue
        payout = partner_share_for(product)
        if payout is None:
            continue
        room = product["listed_price_cents"] - payout
        if room > least_room:
            drops.append({"product": product, "days": days,
                          "break_even_cents": payout, "room_cents": room})

    drops.sort(key=lambda drop: (-drop["room_cents"], drop["product"]["id"]))
    return drops


def partner_cut_review_profit_cents():
    """The profit per unit, in cents, under which a listed item goes on the
    Partner cut review list, or None when the config file sets none, so
    every listed item goes on it. Pierre's figure, not chosen yet (14
    December 2026), kept beside the partner rate rather than in source."""
    cutoff = load_config().get("partner_cut_review_profit_cents")

    if cutoff is None:
        return None

    if not isinstance(cutoff, int) or isinstance(cutoff, bool) or cutoff < 0:
        raise ValueError(
            f"partner_cut_review_profit_cents in {CONFIG_FILE} "
            f"must be a whole number of cents, 0 or more, found {cutoff!r}"
        )

    return cutoff


def mark_partner_cut_reviewed(connection, product_id):
    """Record that a listed item's partner cut was looked at today, which
    takes it off the Partner cut review list for good: for now it is a
    one-time list. A save like any other: it raises the version. Returns
    False for an id that does not exist."""
    with connection.transaction():
        return connection.execute(
            "UPDATE products SET partner_cut_reviewed_on = CURRENT_DATE, "
            "version = version + 1 WHERE id = %s",
            (product_id,)).rowcount == 1


def partner_cut_review(connection):
    """The listed items to ask the partner about a lower cut, lowest profit
    first (Pierre, 14 December 2026).

    An item counts once it is listed and in stock, its partner cut is known,
    and it has not been reviewed (mark_partner_cut_reviewed, or a change of
    its cut while listed). With partner_cut_review_profit_cents set, only an
    item whose profit is under it counts; with none set, every such item
    does. The cut and the profit are listing_figures'; a price below the cut
    is a negative profit and comes first.

    Each entry is {"product", "payout_cents", "profit_cents"}.
    """
    entries = []
    cutoff = None
    cutoff_read = False

    for product in in_stock_products(connection):
        if not product["listed"] or product["partner_cut_reviewed_on"]:
            continue
        figures = listing_figures(product)
        if figures["profit"] is None:
            continue
        # Read once, and only once there is a profit to compare.
        if not cutoff_read:
            cutoff = partner_cut_review_profit_cents()
            cutoff_read = True
        if cutoff is not None and figures["profit"] >= cutoff:
            continue
        entries.append({"product": product, "payout_cents": figures["payout"],
                        "profit_cents": figures["profit"]})

    entries.sort(key=lambda entry: (entry["profit_cents"],
                                    entry["product"]["id"]))
    return entries


def listing_figures(product):
    """What listing one unit of this item would leave, in cents.

    payout is partner_share_for's cut. profit is the listed price less that
    payout, None until both are known. Until 27 November 2026 it was the
    average Marketplace price less the payout; Pierre found that figure no
    use once the price is set, and the Marketplace price is optional now.
    not_worth_listing is true when the profit is under
    minimum_listing_profit_cents, and never while the profit is unknown or
    no minimum is set. The config file is read for the minimum only once
    there is a profit to compare.
    """
    payout = partner_share_for(product)
    listed = product["listed_price_cents"]

    profit = (None if payout is None or listed is None
              else listed - payout)

    minimum = None if profit is None else minimum_listing_profit_cents()

    return {
        "payout": payout,
        "profit": profit,
        "not_worth_listing": minimum is not None and profit < minimum,
    }


def dashboard_totals(connection):
    """The nine dashboard figures, computed by the database.

    Quantities are counts. Every money figure is in cents.

    COALESCE is not decoration. SUM over zero rows returns NULL rather than 0,
    so with an empty returns table the subtraction below would be done against
    None and raise.
    """
    def total(sql):
        return connection.execute(sql).fetchone()["total"]

    total_received = total(
        "SELECT COALESCE(SUM(quantity_received), 0) AS total FROM products"
    )
    total_sold = total(
        "SELECT COALESCE(SUM(quantity), 0) AS total FROM sales"
    )
    total_returned = total(
        "SELECT COALESCE(SUM(quantity), 0) AS total FROM returns"
    )
    total_revenue = total(
        "SELECT COALESCE(SUM(quantity * sale_price_cents), 0) AS total "
        "FROM sales"
    )
    total_partner_share = total(
        "SELECT COALESCE(SUM(quantity * partner_share_cents), 0) AS total "
        "FROM sales"
    )
    total_paid = total(
        "SELECT COALESCE(SUM(amount_cents), 0) AS total FROM payments"
    )

    return {
        "total_received": total_received,
        "total_sold": total_sold,
        "total_available": total_received - total_sold - total_returned,
        "total_returned": total_returned,
        "total_revenue": total_revenue,
        "total_partner_share": total_partner_share,
        "total_profit": total_revenue - total_partner_share,
        "total_paid": total_paid,
        "balance_owing": total_partner_share - total_paid
    }


class SaleError(ValueError):
    """A sale that cannot be recorded, with a message safe to show a caller.

    Raised by create_sale rather than returned, so no caller can record a sale
    by ignoring a return value it forgot to check.
    """


class ProductNotFound(SaleError):
    """The product itself does not exist, rather than the sale being wrong.

    A separate type because the two are different problems with different
    answers: one means correct the id, the other means correct the sale. Callers
    that do not care can still catch SaleError and get both.
    """


# The stages an item passes through, in order. Worked out from what the item
# has and the Listed tick, never stored; see product_stage.
STAGES = ("In progress", "Needs photos", "Ready to list", "Listed", "Sold",
          "Returned")


def missing_information(product):
    """What an item still needs before it can be listed, as short words in
    the form's order; [] when nothing is missing.

    The category, name and quantity are always there. The rest: a condition,
    a retail price (or discontinued at retail), a partner share that can be
    worked out, and the listed price, said "condition", "retail", "partner
    share" and "price" (28 November 2026: "retail, price" reads as the
    website's "Retail $X" does). Notes, details, Instagram and the
    Marketplace price never count; the Marketplace price did until 27
    November 2026, when Pierre made it optional. A missing retail price is
    said once, not again as the share it leaves unknown.
    """
    missing = []
    if product["condition"] is None:
        missing.append("condition")
    if product["retail_price_cents"] is None and not product["retail_discontinued"]:
        missing.append("retail")
    elif partner_share_for(product) is None:
        missing.append("partner share")
    if product["listed_price_cents"] is None:
        missing.append("price")
    return missing


def needs_photos(product, has_photo):
    """Whether an item still has to be photographed: it was added after
    photos became part of listing (photos_required) and has none yet. The
    products from before count as photographed."""
    return bool(product["photos_required"]) and not has_photo


def product_stage(product, has_photo):
    """The stage an item is at.

    product is a products_view row. With nothing left in stock it is Sold if
    any unit sold, else Returned to the partner. With stock: Listed once
    Listed is ticked; otherwise In progress while any information is missing,
    Needs photos once only its photos are, and Ready to list with everything.
    """
    if product["quantity_available"] <= 0:
        return "Sold" if product["quantity_sold"] > 0 else "Returned"
    if product["listed"]:
        return "Listed"
    if missing_information(product):
        return "In progress"
    if needs_photos(product, has_photo):
        return "Needs photos"
    return "Ready to list"


def oldest_first(product):
    """The sort key that puts the item waiting longest first: by the date its
    wait counts from, an unknown date (from before the workflow) older than
    any known one, then by id."""
    since = waiting_since(product)
    return (since is not None, since or date.min, product["id"])


def longest_waiting_first(product):
    """The Items page's Waiting longest order: the listed items first, by
    oldest_first (one with no listing date first, as the oldest); then the
    items not listed, which are not waiting (waiting), newest first."""
    if product["listed"]:
        return (0, *oldest_first(product))
    return (1, False, date.min, -product["id"])


def pipeline(connection):
    """Every product under the stage product_stage gives it, as
    {stage: [product, ...]} with every stage in STAGES order, empty or not.

    Within a stage the item waiting longest comes first: by the day it was
    listed for a listed item, by the day it arrived otherwise, and an item
    with no such date, from before the workflow, before any. Which products
    have a photo is asked once, not once per product.
    """
    photographed = {row["product_id"] for row in connection.execute(
        "SELECT DISTINCT product_id FROM photos").fetchall()}

    groups = {stage: [] for stage in STAGES}

    for product in all_products(connection):
        groups[product_stage(product, product["id"] in photographed)].append(
            product)

    for products in groups.values():
        products.sort(key=oldest_first)

    return groups


def stage_counts(groups):
    """How many products are at each stage, from pipeline's groups."""
    return {stage: len(products) for stage, products in groups.items()}


# The Items page ----------------------------------------------------------------
#
# One list of every item, narrowed by a search and filters that arrive as the
# page's query. Every filter is a question an existing function already
# answers: the stage is product_stage's, the price drops are price_drops',
# the wait is waiting's. Nothing here is a new rule.

def website_reasons(product, has_photo):
    """Why an item is not on the public website, as short tags in a fixed
    order; [] when it is.

    The same four conditions as website.WEBSITE_PRODUCTS, the query the sync
    sends from, which is left as it is; a test holds the two equal on every
    combination. An item the sync leaves out for breaking one of the site's
    limits (website.item_problem) still counts as on the website here: those
    need its photos' hashes and sizes, and the Home status line names them.
    """
    reasons = []
    if not product["on_website"]:
        reasons.append("not selected")
    if not product["listed"]:
        reasons.append("not listed")
    if not product["quantity_available"] > 0:
        reasons.append("no stock")
    if not has_photo:
        reasons.append("no photo")
    return reasons


def still_needs(stage, product):
    """What an item still needs before it can be listed, as tags: the
    information missing while it is In progress, its photos while it Needs
    photos, and nothing at any other stage."""
    if stage == "In progress":
        return missing_information(product)
    if stage == "Needs photos":
        return ["photos"]
    return []


# The values each filter takes in the page's address, and what each means.
ITEM_STAGES = {"in-progress": "In progress", "needs-photos": "Needs photos",
               "ready": "Ready to list", "listed": "Listed", "sold": "Sold",
               "returned": "Returned"}
ITEM_STOCK = ("in", "out", "all")
ITEM_CHANNELS = ("instagram", "website", "instagram-not-website",
                 "not-website")
ITEM_VIEWS = ("price-drops", "partner-cut")
ITEM_SORTS = ("newest", "waiting", "price", "share-high", "share-low")

# A bare item ID, with or without the # the pages print before one.
ITEM_ID = re.compile(r"#?(\d{1,9})")


def item_filters(q="", stage="", stock="", channel="", category="",
                 condition="", view="", sort=""):
    """The filters the Items page was asked for, each stripped, and each of
    the fixed-choice ones dropped when it is not one of its values, so a
    mistyped address shows the default list rather than an error. Category
    and condition are matched exactly as typed: a value no item has finds
    nothing, which is what was asked."""
    def choice(value, values):
        value = value.strip()
        return value if value in values else ""

    return {
        "q": q.strip(),
        "stage": choice(stage, ITEM_STAGES),
        "stock": choice(stock, ITEM_STOCK),
        "channel": choice(channel, ITEM_CHANNELS),
        "category": category.strip(),
        "condition": condition.strip(),
        "view": choice(view, ITEM_VIEWS),
        "sort": choice(sort, ITEM_SORTS),
    }


def items(connection, **asked):
    """The Items page: every item, narrowed by item_filters(**asked).

    With no search or filter at all it shows the items in stock, the list
    the page replaced; any search or filter, a Sold or Returned stage among
    them, drops that default, so a search finds a sold item too. stock=all
    asks for every item outright. A Returned item, every unit back with the
    partner, is left out of everything unless stage=returned is asked for.

    A search that is a bare ID (42 or #42) of an existing item returns only
    {"jump": id}: the page goes straight to it. Any other search matches
    names and categories, as find_items_by_name_or_category does; a bare
    number that is no item's ID is searched for that way and no_such_id says
    so.

    The two off-the-website channels show Listed items only (Pierre, 8
    December 2026): an item not yet listed, sold or returned is not one that
    should be on the website. not-website is every such item off the
    website, instagram-not-website those of them on Instagram.

    Sorted newest first (highest ID), or by waiting (longest_waiting_first)
    or price (highest listed price first, none
    last), or partner share (listing_figures' payout, share-high or
    share-low, unknown last either way). The Price drops view keeps price_drops' order, most room first,
    and the Partner cut review view partner_cut_review's, lowest profit
    first, unless a sort was asked for.

    Each row: product, stage, figures (listing_figures), waiting, still_needs,
    website_reasons, can_put_on_website (its only reason is "not selected"),
    out_of_stock (out_of_stock_reason, or None in stock), drop (its
    price_drops entry, or None) and cut_review (its partner_cut_review
    entry, or None). chips counts what each quick
    view would show, over every item.
    """
    filters = item_filters(**asked)

    found = ITEM_ID.fullmatch(filters["q"])
    if found and connection.execute(
            "SELECT 1 FROM products WHERE id = %s",
            (int(found.group(1)),)).fetchone():
        return {"jump": int(found.group(1))}

    everything = all_products(connection)
    photographed = {row["product_id"] for row in connection.execute(
        "SELECT DISTINCT product_id FROM photos").fetchall()}
    drops = {drop["product"]["id"]: drop for drop in price_drops(connection)}
    cut_reviews = {entry["product"]["id"]: entry
                   for entry in partner_cut_review(connection)}
    on = today(connection)

    rows = []
    for product in everything:
        has_photo = product["id"] in photographed
        stage = product_stage(product, has_photo)
        rows.append({
            "product": product,
            "stage": stage,
            "figures": listing_figures(product),
            "waiting": waiting(product, on),
            "still_needs": still_needs(stage, product),
            "website_reasons": website_reasons(product, has_photo),
            # Off the website only for want of the tick: one press puts it on.
            "can_put_on_website": website_reasons(product, has_photo)
            == ["not selected"],
            "out_of_stock": (None if product["quantity_available"] > 0
                             else out_of_stock_reason(product)),
            "drop": drops.get(product["id"]),
            "cut_review": cut_reviews.get(product["id"]),
        })

    # An item whose every unit went back to the partner is done with: it is
    # in no view, search or count unless Returned is the stage asked for
    # (Pierre, 28 November 2026). Its records stay as they are, and its ID
    # still opens it, above.
    if filters["stage"] != "returned":
        rows = [row for row in rows if row["stage"] != "Returned"]

    stages = {stage: sum(1 for row in rows if row["stage"] == stage)
              for stage in STAGES}
    def off_the_website(row):
        return row["stage"] == "Listed" and bool(row["website_reasons"])

    chips = {
        "needs-photos": stages["Needs photos"],
        "ready": stages["Ready to list"],
        "listed": stages["Listed"],
        "price-drops": len(drops),
        "partner-cut": len(cut_reviews),
        "instagram-not-website": sum(
            1 for row in rows
            if off_the_website(row) and row["product"]["on_instagram"]),
        "not-website": sum(1 for row in rows if off_the_website(row)),
    }

    defaulted = not any(filters[key] for key in (
        "q", "stage", "stock", "channel", "category", "condition", "view"))
    stock = "in" if defaulted else filters["stock"]

    if filters["q"]:
        matching = {product["id"] for product in
                    find_items_by_name_or_category(everything, filters["q"])}
        rows = [row for row in rows if row["product"]["id"] in matching]
    if filters["stage"]:
        rows = [row for row in rows
                if row["stage"] == ITEM_STAGES[filters["stage"]]]
    if stock == "in":
        rows = [row for row in rows if row["product"]["quantity_available"] > 0]
    elif stock == "out":
        rows = [row for row in rows
                if not row["product"]["quantity_available"] > 0]
    if filters["channel"] == "instagram":
        rows = [row for row in rows if row["product"]["on_instagram"]]
    elif filters["channel"] == "website":
        rows = [row for row in rows if not row["website_reasons"]]
    elif filters["channel"] == "instagram-not-website":
        rows = [row for row in rows
                if off_the_website(row) and row["product"]["on_instagram"]]
    elif filters["channel"] == "not-website":
        rows = [row for row in rows if off_the_website(row)]
    if filters["category"]:
        rows = [row for row in rows
                if row["product"]["category"] == filters["category"]]
    if filters["condition"]:
        rows = [row for row in rows
                if row["product"]["condition"] == filters["condition"]]
    if filters["view"] == "price-drops":
        rows = [row for row in rows if row["drop"] is not None]
    elif filters["view"] == "partner-cut":
        rows = [row for row in rows if row["cut_review"] is not None]

    sort = filters["sort"]
    if sort == "waiting":
        rows.sort(key=lambda row: longest_waiting_first(row["product"]))
    elif sort == "price":
        rows.sort(key=lambda row: (
            row["product"]["listed_price_cents"] is None,
            -(row["product"]["listed_price_cents"] or 0),
            row["product"]["id"]))
    elif sort in ("share-high", "share-low"):
        # listing_figures' partner share; unknown last either way.
        direction = -1 if sort == "share-high" else 1
        rows.sort(key=lambda row: (
            row["figures"]["payout"] is None,
            direction * (row["figures"]["payout"] or 0),
            row["product"]["id"]))
    elif filters["view"] == "price-drops":
        order = list(drops)
        rows.sort(key=lambda row: order.index(row["product"]["id"]))
    elif filters["view"] == "partner-cut":
        order = list(cut_reviews)
        rows.sort(key=lambda row: order.index(row["product"]["id"]))
    else:
        rows.sort(key=lambda row: -row["product"]["id"])

    return {
        "jump": None,
        "no_such_id": found is not None,
        "filters": filters,
        "stock": stock,
        "defaulted": defaulted,
        "rows": rows,
        "chips": chips,
        "categories": sorted({product["category"] for product in everything}),
        "conditions": sorted({product["condition"] for product in everything
                              if product["condition"] is not None}),
    }


def unknown_payout_problem(product):
    """Why a product whose partner payout is unknown cannot be sold."""
    return (f"{product['name']} has no retail price yet, so its partner "
            "share is unknown. Enter the retail price or a fixed partner "
            "share before selling it.")


def create_sale(connection, product_id, quantity, sale_price_cents, sale_date):
    """Record one sale and return the partner cut that was frozen onto it.

    This is the whole of recording a sale with none of the asking. record_sale
    is the same operation driven by a keyboard, and the API drives it from a
    request body; both end up here, so the rules below are enforced once and
    the partner cut is computed in one place.

    The checks repeat what the prompts already guarantee, which is deliberate.
    A caller that is not a prompt has guaranteed nothing.
    """
    product = connection.execute(
        "SELECT * FROM products_view WHERE id = %s",
        (product_id,)
    ).fetchone()

    if product is None:
        raise ProductNotFound(f"No product with id {product_id}.")

    available = product["quantity_available"]

    if available <= 0:
        raise SaleError(f"{product['name']} has no stock available to sell.")

    if quantity < 1:
        raise SaleError("Quantity must be at least 1.")

    if quantity > available:
        raise SaleError(
            f"Only {available} available, so {quantity} cannot be sold."
        )

    if sale_price_cents < 0:
        raise SaleError("Sale price cannot be negative.")

    # The schema refuses an impossible date too, but a constraint failure is
    # not a sentence anybody can act on, and the API would surface it as a
    # server error rather than as bad input.
    #
    # strptime reads 2026-9-3 as well as 2026-09-03. The date is written back
    # zero-padded, as ask_date does, so every caller hands the database the one
    # form, whatever the column would have accepted.
    try:
        sale_date = datetime.strptime(sale_date, "%Y-%m-%d").strftime(
            "%Y-%m-%d")
    except (ValueError, TypeError):
        raise SaleError(f"{sale_date!r} is not a date in YYYY-MM-DD form.")

    partner_cut = partner_share_for(product)

    # A payout is never guessed: the partner is owed what the rule gives, and
    # a cut frozen as 0 would short them for good.
    if partner_cut is None:
        raise SaleError(unknown_payout_problem(product))

    # One insert. The product is not touched at all: units sold is derived from
    # this table, so there is no second value that could fall out of step.
    # The id is left out so the database's sequence assigns it.
    with connection.transaction():
        connection.execute(
            "INSERT INTO sales "
            "(date, item_id, quantity, sale_price_cents, partner_share_cents) "
            "VALUES (%s, %s, %s, %s, %s)",
            (sale_date, product_id, quantity, sale_price_cents, partner_cut)
        )

    return partner_cut



class ReturnError(ValueError):
    """A return that cannot be recorded, with a message safe to show a caller.

    Raised by create_return when the stock disagrees with a return that was
    otherwise well formed, as SaleError is by create_sale.
    """


def create_return(connection, product_id, quantity, return_date, notes):
    """Record units going back out of stock, and return the new return's id.

    The whole of recording a return with none of the asking. record_return is
    the same operation driven by a keyboard; the web form drives it from a
    request. The checks repeat what the prompts guarantee, for the reason
    create_sale gives: a caller that is not a prompt has guaranteed nothing.

    A return is its own row. The product is not touched: quantity_received
    means the units originally taken in, and units available is derived from
    received minus sold minus returned, so there is no second figure that could
    fall out of step. The date is written back zero-padded, as create_sale's is.

    Raises ProductNotFound for an id that does not exist, the same exception
    create_sale and update_product raise, and ReturnError for the rest.
    """
    product = connection.execute(
        "SELECT * FROM products_view WHERE id = %s",
        (product_id,)
    ).fetchone()

    if product is None:
        raise ProductNotFound(f"No product with id {product_id}.")

    available = product["quantity_available"]

    if available <= 0:
        raise ReturnError(
            f"{product['name']} has no stock available to return."
        )

    if not _is_whole_number(quantity) or quantity < 1:
        raise ReturnError("Quantity must be at least 1.")

    if quantity > available:
        raise ReturnError(
            f"Only {available} available, so {quantity} cannot be returned."
        )

    try:
        return_date = datetime.strptime(return_date, "%Y-%m-%d").strftime(
            "%Y-%m-%d")
    except (ValueError, TypeError):
        raise ReturnError(f"{return_date!r} is not a date in YYYY-MM-DD form.")

    with connection.transaction():
        return connection.execute(
            "INSERT INTO returns (date, item_id, quantity, notes) "
            "VALUES (%s, %s, %s, %s) RETURNING id",
            (return_date, product_id, quantity, (notes or "").strip())
        ).fetchone()["id"]

class PaymentError(ValueError):
    """A payment that cannot be recorded, with a message safe to show."""


def create_payment(connection, amount_cents, payment_date, notes):
    """Record one payment to the partner and return the new payment's id.

    The whole of recording a payment with none of the asking. record_payment is
    the same operation driven by a keyboard; the web form drives it from a
    request. A payment belongs to no product: it is money paid to the partner,
    and the balance owing is the partner share earned on sales minus every
    payment.

    A payment of zero is accepted. That is deliberate and was confirmed as
    wanted rather than tolerated; a test on the command line says so. A negative
    amount is refused. The date is written back zero-padded, as for a sale.
    """
    if not _is_whole_number(amount_cents) or amount_cents < 0:
        raise PaymentError("Amount cannot be negative.")

    try:
        payment_date = datetime.strptime(payment_date, "%Y-%m-%d").strftime(
            "%Y-%m-%d")
    except (ValueError, TypeError):
        raise PaymentError(
            f"{payment_date!r} is not a date in YYYY-MM-DD form."
        )

    with connection.transaction():
        return connection.execute(
            "INSERT INTO payments (date, amount_cents, notes) "
            "VALUES (%s, %s, %s) RETURNING id",
            (payment_date, amount_cents, (notes or "").strip())
        ).fetchone()["id"]

class DeleteRefused(ValueError):
    """A product that cannot be deleted, with the sentence saying why."""


def deletion_blocker(connection, product_id):
    """Why this product cannot be deleted, as a sentence, or None if it can.

    A product with sales or returns recorded against it keeps them: the foreign
    keys would refuse the delete anyway, but "FOREIGN KEY constraint failed" is
    not an answer to a person. Asked before offering to delete, so nobody is
    asked to confirm something that is then refused.
    """
    sale_count = connection.execute(
        "SELECT COUNT(*) AS n FROM sales WHERE item_id = %s",
        (product_id,)
    ).fetchone()["n"]

    return_count = connection.execute(
        "SELECT COUNT(*) AS n FROM returns WHERE item_id = %s",
        (product_id,)
    ).fetchone()["n"]

    blocking = []

    if sale_count:
        blocking.append(f"{sale_count} sale" + ("" if sale_count == 1 else "s"))

    if return_count:
        blocking.append(
            f"{return_count} return" + ("" if return_count == 1 else "s")
        )

    if not blocking:
        return None

    return f"This item has {' and '.join(blocking)} recorded against it."


def photo_blocker(connection, product_id):
    """Why this product cannot be deleted yet because of its photos, or None.

    Separate from deletion_blocker because it is not history: the photos can
    be deleted, one by one from the Edit page, and then the product can.
    Deleting a product does not quietly delete files with it.
    """
    count = connection.execute(
        "SELECT COUNT(*) AS n FROM photos WHERE product_id = %s",
        (product_id,)
    ).fetchone()["n"]

    if not count:
        return None

    return (f"This item has {count} photo" + ("" if count == 1 else "s")
            + ". Delete " + ("it" if count == 1 else "them")
            + " from its page first, then delete the item.")


def delete_product(connection, product_id):
    """Delete a product with no history, or raise saying why not.

    The whole of deleting with none of the asking. delete asks for a yes first;
    the web page's confirmation is its own page. The check is repeated here
    rather than trusted, and the database is the last word: if it still
    refuses, something points at the product that deletion_blocker does not
    know about, and the refusal is a sentence rather than a stack trace.

    Raises ProductNotFound for an id that does not exist, and DeleteRefused
    otherwise.
    """
    if connection.execute("SELECT 1 FROM products WHERE id = %s",
                          (product_id,)).fetchone() is None:
        raise ProductNotFound(f"No product with id {product_id}.")

    blocker = deletion_blocker(connection, product_id)

    if blocker is not None:
        raise DeleteRefused(blocker)

    photos = photo_blocker(connection, product_id)

    if photos is not None:
        raise DeleteRefused(photos)

    # IntegrityError, the parent, not the particular refusal: PostgreSQL 18
    # reports ON DELETE RESTRICT as RestrictViolation where 16 reported
    # ForeignKeyViolation, and the sentence is the same whichever it was.
    try:
        with connection.transaction():
            connection.execute("DELETE FROM products WHERE id = %s",
                               (product_id,))
    except psycopg.errors.IntegrityError:
        raise DeleteRefused(
            "The database refused the deletion. Something still refers to "
            "this item, so nothing was removed."
        )

PARTNER_SHARE_MODES = ("default", "custom_percent", "custom_amount")


class ProductError(ValueError):
    """A product that cannot be stored, with every reason at once.

    problems maps a field name to a sentence safe to show a person. It holds
    every problem found, not just the first: the command line asks one question
    at a time and can stop at the first bad answer, but a form arrives whole,
    and making someone fix one field, resubmit and meet the next is a bad way to
    be told there were three.
    """

    def __init__(self, problems):
        self.problems = dict(problems)
        super().__init__(" ".join(self.problems.values()))


def _is_whole_number(value):
    # bool is a subclass of int, so True would otherwise pass as 1.
    return isinstance(value, int) and not isinstance(value, bool)


def product_problems(category, name, quantity_received, retail_discontinued,
                     retail_price_cents, listed_price_cents, condition,
                     partner_share_mode, partner_share_percent,
                     partner_share_amount_cents):
    """Every rule a new product must satisfy, as {field: sentence}.

    Empty when the product is acceptable. These are the rules add has always
    enforced through its prompts, and the ones the schema enforces again at the
    bottom, stated once here so that a caller with no prompts, a web form, is
    held to the same rules and told about them in sentences rather than by a
    constraint failure.

    A value of None means the caller could not read that field at all, and has
    already said so; it is skipped here rather than reported twice.
    """
    problems = {}

    for field, label, text in (("category", "Category", category),
                               ("name", "Name", name),
                               ("condition", "Condition", condition)):
        if text is not None and not str(text).strip():
            problems[field] = f"{label} cannot be blank."

    if quantity_received is not None and not (
            _is_whole_number(quantity_received) and quantity_received >= 1):
        problems["quantity_received"] = (
            "Quantity received must be a whole number, at least 1."
        )

    if retail_discontinued:
        # Zero is what discontinued means in the schema, not a price someone
        # typed, and the only mode that makes sense is a fixed amount: there is
        # no retail price left to take a percentage of.
        if retail_price_cents not in (None, 0):
            problems["retail_price"] = (
                "An item discontinued at retail has no retail price."
            )

        if partner_share_mode not in (None, "custom_amount"):
            problems["partner_share_mode"] = (
                "An item discontinued at retail takes a fixed partner "
                "share per unit."
            )

    elif retail_price_cents is not None and not (
            _is_whole_number(retail_price_cents) and retail_price_cents >= 1):
        problems["retail_price"] = "Retail price must be at least $0.01."

    if listed_price_cents is not None and not (
            _is_whole_number(listed_price_cents) and listed_price_cents >= 0):
        problems["listed_price"] = "Price cannot be negative."

    if (partner_share_mode is not None
            and partner_share_mode not in PARTNER_SHARE_MODES):
        problems["partner_share_mode"] = (
            "Partner share mode must be default, custom_percent or "
            "custom_amount."
        )

    if partner_share_mode == "custom_percent":
        # A missing percentage is reported as required by create_product. The
        # range check also refuses nan and infinity, which float() accepts
        # from text: nan compares false with every number, so it is never
        # between 0 and 100, and infinity is never at most 100. Stored, nan
        # would become NULL and fail the schema's matrix constraint.
        if partner_share_percent is not None and not (
                isinstance(partner_share_percent, (int, float))
                and not isinstance(partner_share_percent, bool)
                and 0 <= partner_share_percent <= 100):
            problems["partner_share_percent"] = (
                "Partner share percentage must be a number from 0 to 100."
            )
    elif partner_share_percent is not None:
        problems["partner_share_percent"] = (
            "A partner share percentage belongs only to custom_percent."
        )

    if partner_share_mode == "custom_amount":
        # A missing amount is reported as required by create_product.
        if partner_share_amount_cents is not None and not (
                _is_whole_number(partner_share_amount_cents)
                and partner_share_amount_cents >= 0):
            problems["partner_share_amount"] = (
                "Partner share amount cannot be negative."
            )
    elif partner_share_amount_cents is not None:
        problems["partner_share_amount"] = (
            "A fixed partner amount belongs only to custom_amount."
        )

    return problems


def categories(connection, include_hidden=False):
    """The category list, by name: the ones offered for a new item, or every
    one, hidden ones included."""
    return [row["name"] for row in connection.execute(
        "SELECT name FROM categories "
        + ("" if include_hidden else "WHERE NOT hidden ")
        + 'ORDER BY name COLLATE "C"'
    ).fetchall()]


def conditions(connection, include_hidden=False):
    """The condition list, best first: the ones offered, or every one."""
    return [row["name"] for row in connection.execute(
        "SELECT name FROM conditions "
        + ("" if include_hidden else "WHERE NOT hidden ")
        + "ORDER BY position, name"
    ).fetchall()]


def form_choices(connection, current=None):
    """What a product form's two lists offer: the values shown, and the
    product's own when it has a hidden one, so an edit keeps it. current is
    the product as stored, for an edit."""
    offered = {"category": categories(connection),
               "condition": conditions(connection)}
    for field, values in offered.items():
        if current is not None and current[field] and current[field] not in values:
            values.append(current[field])
    return offered


def _listed_problems(connection, category, condition, current=None):
    """A category or condition not on its list, as {field: sentence}.

    The database refuses one anyway, through its foreign keys; this says so
    in a sentence. A hidden one is not offered for a new item, but a product
    that already has it keeps it: current is the product as stored, for an
    edit.
    """
    problems = {}
    for field, label, value, table in (
            ("category", "category", category, "categories"),
            ("condition", "condition", condition, "conditions")):
        if value is None or not str(value).strip():
            continue
        row = connection.execute(
            f"SELECT hidden FROM {table} WHERE name = %s", (str(value).strip(),)
        ).fetchone()
        unchanged = current is not None and current[field] == str(value).strip()
        if row is None or (row["hidden"] and not unchanged):
            problems[field] = f"Choose a {label} from the list."
    return problems


# The settings page: the two lists and the two templates -----------------------

# Each list's table, the products column that names a value on it, and the
# order it is offered in. Fixed text, chosen by kind, never built from input.
LISTS = {
    "category": ("categories", "category", 'l.name COLLATE "C"'),
    "condition": ("conditions", "condition", "l.position, l.name"),
}


class ListError(ValueError):
    """A change to the category or condition list that cannot be made, with
    the sentence saying why."""


def list_entries(connection, kind):
    """Every value on one list, hidden ones included, in the order it is
    offered, each with how many products have it."""
    table, column, order = LISTS[kind]
    return connection.execute(
        f"SELECT l.name, l.hidden, COUNT(p.id) AS products FROM {table} l "
        f"LEFT JOIN products p ON p.{column} = l.name "
        f"GROUP BY l.name ORDER BY {order}"
    ).fetchall()


def _list_name(connection, kind, text, keep=None):
    """text as a name for the list, trimmed, or ListError.

    A name differing from one already there only in capitals is refused, as
    the misspelling the lists exist to stop; keep is the value being renamed,
    which may change its own capitals.
    """
    table, _, _ = LISTS[kind]
    label = kind.capitalize()
    name = (text or "").strip()
    if not name:
        raise ListError(f"{label} cannot be blank.")
    clash = connection.execute(
        f"SELECT name FROM {table} WHERE lower(name) = lower(%s) "
        "AND name IS DISTINCT FROM %s",
        (name, keep),
    ).fetchone()
    if clash is not None:
        raise ListError(f"There is already a {kind} named {clash['name']}.")
    return name


def _require_entry(connection, kind, name):
    table, _, _ = LISTS[kind]
    if connection.execute(f"SELECT 1 FROM {table} WHERE name = %s",
                          (name,)).fetchone() is None:
        raise ListError(f"There is no {kind} named {name}.")


def add_list_entry(connection, kind, text):
    """Add a value to the list, offered from now on; a new condition goes
    last. Returns the name as stored."""
    table, _, _ = LISTS[kind]
    name = _list_name(connection, kind, text)
    with connection.transaction():
        if kind == "condition":
            connection.execute(
                "INSERT INTO conditions (name, position) "
                "SELECT %s, COALESCE(MAX(position), 0) + 1 FROM conditions",
                (name,))
        else:
            connection.execute(f"INSERT INTO {table} (name) VALUES (%s)",
                               (name,))
    return name


def rename_list_entry(connection, kind, name, text):
    """Rename a value; the database carries the new name to every product
    that has it. Returns the new name."""
    table, _, _ = LISTS[kind]
    _require_entry(connection, kind, name)
    new_name = _list_name(connection, kind, text, keep=name)
    if new_name != name:
        with connection.transaction():
            connection.execute(f"UPDATE {table} SET name = %s WHERE name = %s",
                               (new_name, name))
    return new_name


def set_list_entry_hidden(connection, kind, name, hidden):
    """Hide a value, so it is not offered for a new item, or show it again.
    Products that have it keep it."""
    table, _, _ = LISTS[kind]
    _require_entry(connection, kind, name)
    with connection.transaction():
        connection.execute(f"UPDATE {table} SET hidden = %s WHERE name = %s",
                           (bool(hidden), name))


def delete_list_entry(connection, kind, name):
    """Remove a value no product has; one in use is hidden instead."""
    table, column, _ = LISTS[kind]
    _require_entry(connection, kind, name)
    used = connection.execute(
        f"SELECT COUNT(*) AS n FROM products WHERE {column} = %s", (name,)
    ).fetchone()["n"]
    if used:
        raise ListError(
            f"{used} product{'' if used == 1 else 's'} "
            f"{'has' if used == 1 else 'have'} {name}, so it cannot be "
            "deleted. Hide it instead.")
    with connection.transaction():
        connection.execute(f"DELETE FROM {table} WHERE name = %s", (name,))


TEMPLATE_PLATFORMS = ("facebook", "instagram")
TEMPLATE_PLACEHOLDERS = ("name", "price", "retail", "condition", "details")


def listing_templates(connection):
    """The listing templates, {platform: body}, Facebook first."""
    bodies = {row["platform"]: row["body"] for row in connection.execute(
        "SELECT platform, body FROM listing_templates").fetchall()}
    return {platform: bodies.get(platform, "")
            for platform in TEMPLATE_PLATFORMS}


def save_listing_template(connection, platform, body):
    """Store one platform's template, or ListError naming a placeholder
    PSells cannot fill.

    A browser sends a text box's line breaks as CRLF; they are kept as plain
    line breaks, the way a listing is pasted.
    """
    if platform not in TEMPLATE_PLATFORMS:
        raise ListError(f"There is no {platform} template.")
    body = (body or "").replace("\r\n", "\n")
    unknown = [found for found in re.findall(r"\{([^{}]*)\}", body)
               if found not in TEMPLATE_PLACEHOLDERS]
    if unknown:
        known = ", ".join("{" + name + "}" for name in TEMPLATE_PLACEHOLDERS)
        raise ListError(f"PSells cannot fill {{{unknown[0]}}}. "
                        f"The placeholders are {known}.")
    with connection.transaction():
        connection.execute(
            "UPDATE listing_templates SET body = %s WHERE platform = %s",
            (body, platform))


# Where an item is researched: each site's search, with the item's name as
# the search. The Canadian sites, where the business sells.
RESEARCH_SEARCHES = (
    ("Amazon", "https://www.amazon.ca/s?k="),
    ("Best Buy", "https://www.bestbuy.ca/en-ca/search?search="),
    ("Walmart", "https://www.walmart.ca/en/search?q="),
    ("Facebook Marketplace", "https://www.facebook.com/marketplace/search/?query="),
)


def research_links(product):
    """A search for the item's name on each site research uses, as
    (site, address). The name is quoted, so nothing in it can add to the
    address or leave the search."""
    query = urllib.parse.quote_plus(product["name"])
    return [(site, start + query) for site, start in RESEARCH_SEARCHES]


MULTIPLE_QUANTITIES = "Multiple quantities available"


def listing_text(product, body):
    """The listing for one product from one platform's template, ready to
    paste, or "" when the template is empty.

    Each placeholder is filled from the product: {name}, {price} the listed
    price, {retail}, {condition} and {details}. A line whose placeholder has
    nothing to say is left out rather than posted half empty: {retail} when
    the retail price is unknown or the item is discontinued at retail, and
    {condition}, {details} or {price} when there is none. Blank lines left
    behind close up to one. With more than one unit in stock, a line saying
    so follows the price's line, or ends the listing if no line has the
    price.
    """
    if not body.strip():
        return ""

    retail = product["retail_price_cents"]
    listed = product["listed_price_cents"]
    values = {
        "name": product["name"],
        "price": None if listed is None else format_cents(listed),
        "retail": (None if retail is None or product["retail_discontinued"]
                   else format_cents(retail)),
        "condition": product["condition"],
        "details": (product["details"] or "").strip() or None,
    }
    several = product["quantity_available"] > 1

    lines = []
    said_several = False
    for line in body.split("\n"):
        names = re.findall(r"\{(\w+)\}", line)
        if any(values.get(name) is None for name in names):
            continue
        lines.append(re.sub(r"\{(\w+)\}",
                            lambda found: values[found.group(1)], line))
        if several and "price" in names and not said_several:
            lines.append(MULTIPLE_QUANTITIES)
            said_several = True
    if several and not said_several:
        lines += ["", MULTIPLE_QUANTITIES]

    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def listings(connection, product):
    """The listings a listed product shows, {platform: text}: Facebook for
    every listed item, Instagram too once it is ticked as also there. An
    item not listed yet has none."""
    if product["listed_price_cents"] is None:
        return {}
    bodies = listing_templates(connection)
    shown = [platform for platform in TEMPLATE_PLATFORMS
             if platform != "instagram" or product["on_instagram"]]
    return {platform: listing_text(product, bodies[platform])
            for platform in shown}


def _every_product_problem(category, name, quantity_received,
                           retail_discontinued, retail_price_cents,
                           listed_price_cents, condition, partner_share_mode,
                           partner_share_percent, partner_share_amount_cents):
    """product_problems, plus a field that is None where one is needed.

    None means "could not be read", which only a caller parsing text can
    produce, and a product cannot be stored with a field missing.
    """
    problems = product_problems(
        category, name, quantity_received, retail_discontinued,
        retail_price_cents, listed_price_cents, condition,
        partner_share_mode, partner_share_percent, partner_share_amount_cents,
    )

    # The condition, the retail price and the listed price are not here: an
    # item arrives before it is researched, and is listed later still.
    needed = [("category", category), ("name", name),
              ("quantity_received", quantity_received),
              ("partner_share_mode", partner_share_mode)]

    if partner_share_mode == "custom_percent":
        needed.append(("partner_share_percent", partner_share_percent))

    if partner_share_mode == "custom_amount":
        needed.append(("partner_share_amount", partner_share_amount_cents))

    for field, value in needed:
        if value is None:
            problems.setdefault(field, "This field is required.")

    return problems

# What update_product's research arguments default to: keep the stored value.
# The terminal application does not ask for them yet, and an edit made there
# must not empty what was researched on the pages.
_KEEP = object()


def _optional_text(text):
    """Text stripped, or None when there is none: an empty condition is one
    not chosen yet, which the list's foreign key would refuse as ""."""
    text = (text or "").strip()
    return text or None


def _marketplace_problem(marketplace_price_cents):
    if marketplace_price_cents is not None and not (
            _is_whole_number(marketplace_price_cents)
            and marketplace_price_cents >= 0):
        return {"marketplace_price": "Marketplace price cannot be negative."}
    return {}


def create_product(connection, category, name, quantity_received,
                   retail_discontinued, retail_price_cents, listed_price_cents,
                   condition, notes, partner_share_mode, partner_share_percent,
                   partner_share_amount_cents, marketplace_price_cents=None,
                   details="", on_instagram=False, on_website=False):
    """Store one new product and return the id the database gave it.

    The whole of adding a product with none of the asking. add is the same
    operation driven by a keyboard; the web form drives it from a request. Both
    end here, so the rules are checked once, by product_problems, and every
    problem is raised together in one ProductError.

    The checks repeat what add's prompts already guarantee, which is
    deliberate, as in create_sale: a caller that is not a prompt has guaranteed
    nothing. Text is stripped here too, so a caller that forgets cannot store
    leading or trailing spaces.
    """
    problems = {
        **_listed_problems(connection, category, condition),
        **_marketplace_problem(marketplace_price_cents),
        **_every_product_problem(
            category, name, quantity_received, retail_discontinued,
            retail_price_cents, listed_price_cents, condition,
            partner_share_mode, partner_share_percent,
            partner_share_amount_cents,
        ),
    }

    if problems:
        raise ProductError(problems)

    # The id is left out: the database's sequence assigns it, and refuses one
    # supplied here. A sequence never hands out the same id twice, so a deleted
    # product's id is never given to the next one.
    with connection.transaction():
        return connection.execute(
            "INSERT INTO products "
            "(category, name, quantity_received, retail_price_cents, "
            "listed_price_cents, retail_discontinued, partner_share_mode, "
            "partner_share_percent, partner_share_amount_cents, "
            "condition, notes, marketplace_price_cents, details, "
            "on_instagram, on_website) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, "
            "%s) "
            "RETURNING id",
            (category.strip(), name.strip(), quantity_received,
             retail_price_cents, listed_price_cents,
             1 if retail_discontinued else 0,
             partner_share_mode, partner_share_percent,
             partner_share_amount_cents, _optional_text(condition),
             (notes or "").strip(), marketplace_price_cents,
             (details or "").strip(), bool(on_instagram), bool(on_website))
        ).fetchone()["id"]


def _intake_floor_problem(connection, product_id, quantity_received):
    """The one rule an edit adds: received cannot fall below what has gone.

    Units sold and units returned have both left the original intake. Returns
    {} or {"quantity_received": sentence}. Raises ProductNotFound for an id that
    does not exist, which is checked first because nothing else about an edit
    means anything without the product.
    """
    product = connection.execute(
        "SELECT * FROM products_view WHERE id = %s",
        (product_id,)
    ).fetchone()

    if product is None:
        raise ProductNotFound(f"No product with id {product_id}.")

    gone = product["quantity_sold"] + product["quantity_returned"]

    if (_is_whole_number(quantity_received)
            and 1 <= quantity_received < gone):
        return {"quantity_received": (
            f"Quantity received cannot be less than {gone}, the units already "
            f"sold or returned."
        )}

    return {}

class ChangedMeanwhile(ValueError):
    """A save made from a copy of a product that someone else has saved since.

    Raised rather than saving, so the second of two people editing one item
    does not silently undo the first's changes. Nothing is written.
    """

    def __init__(self):
        super().__init__(CHANGED_MEANWHILE)


CHANGED_MEANWHILE = ("Someone changed this item since you opened it, so "
                     "nothing was saved.")


def _listed_tick_problem(connection, product_id, current, listed, proposed):
    """Why Listed cannot be as asked, as {"listed": sentence}, or {}.

    A listed item needs its listed price, always. Ticking Listed on an item
    not listed yet needs everything else too: no information missing, and
    its photos in when it needs them. An item already listed, as every
    product from before this was, is never refused for what it lacks.
    """
    if current is None or not listed:
        return {}
    if current["listed"]:
        if proposed["listed_price_cents"] is None:
            return {"listed": "A listed item needs its price. Untick "
                              "Listed to take it down first."}
        return {}
    has_photo = connection.execute(
        "SELECT 1 FROM photos WHERE product_id = %s LIMIT 1",
        (product_id,)).fetchone() is not None
    lacking = missing_information(proposed)
    if needs_photos(current, has_photo):
        lacking.append("photos")
    if lacking:
        return {"listed": "Tick Listed once the item has everything: it still "
                          "needs " + _and_list(lacking) + "."}
    return {}


def _and_list(words):
    return words[0] if len(words) == 1 else (
        ", ".join(words[:-1]) + " and " + words[-1])


def update_product(connection, product_id, category, name, quantity_received,
                   retail_discontinued, retail_price_cents, listed_price_cents,
                   condition, notes, partner_share_mode, partner_share_percent,
                   partner_share_amount_cents, marketplace_price_cents=_KEEP,
                   details=_KEEP, on_instagram=_KEEP, on_website=_KEEP,
                   listed=_KEEP, expected_version=None):
    """Replace every field of one product with the values given.

    The whole of editing a product with none of the asking. edit is the same
    operation driven by a keyboard; the web edit form drives it from a request.
    Every value is given, not only the ones that changed: the command line's
    keep-current convention is how edit fills in the ones left alone, and a form
    arrives with every field anyway.

    The rules are create_product's, through the same _every_product_problem,
    plus one that only exists once a product has history: the units received
    cannot fall below the units already sold plus returned, which have both left
    the original intake. Every problem is raised at once in one ProductError.

    Sales are never touched. Each one froze its own partner cut when it
    happened, so changing a product's partner share here changes what later
    sales will take and nothing that has already been sold.

    Raises ProductNotFound for an id that does not exist, the same exception
    create_sale raises for one, because it is the same fact about the world.

    expected_version is the version of the product the caller started from,
    when it has one: the edit page's hidden field, or the product the
    terminal printed. A product saved by someone else since has a higher
    version, and the save raises ChangedMeanwhile instead. The version is
    compared in the UPDATE itself, so no save can slip in between a check
    and the write.
    """
    current = connection.execute(
        "SELECT category, condition, marketplace_price_cents, details, "
        "on_instagram, on_website, listed, photos_required "
        "FROM products WHERE id = %s",
        (product_id,)
    ).fetchone()
    if current is not None:
        if marketplace_price_cents is _KEEP:
            marketplace_price_cents = current["marketplace_price_cents"]
        if details is _KEEP:
            details = current["details"]
        if on_instagram is _KEEP:
            on_instagram = current["on_instagram"]
        if on_website is _KEEP:
            on_website = current["on_website"]
        if listed is _KEEP:
            listed = current["listed"]
    problems = {
        **_intake_floor_problem(connection, product_id, quantity_received),
        **_listed_tick_problem(connection, product_id, current, listed, {
            "condition": _optional_text(condition),
            "retail_price_cents": retail_price_cents,
            "retail_discontinued": retail_discontinued,
            "marketplace_price_cents": marketplace_price_cents,
            "listed_price_cents": listed_price_cents,
            "partner_share_mode": partner_share_mode,
            "partner_share_percent": partner_share_percent,
            "partner_share_amount_cents": partner_share_amount_cents,
        }),
        **_listed_problems(connection, category, condition, current),
        **_marketplace_problem(marketplace_price_cents),
        **_every_product_problem(
            category, name, quantity_received, retail_discontinued,
            retail_price_cents, listed_price_cents, condition,
            partner_share_mode, partner_share_percent,
            partner_share_amount_cents,
        ),
    }

    if problems:
        raise ProductError(problems)

    with connection.transaction():
        updated = connection.execute(
            "UPDATE products SET "
            "category = %s, name = %s, quantity_received = %s, "
            "retail_price_cents = %s, listed_price_cents = %s, "
            "retail_discontinued = %s, partner_share_mode = %s, "
            "partner_share_percent = %s, partner_share_amount_cents = %s, "
            "condition = %s, notes = %s, "
            "marketplace_price_cents = %s, details = %s, on_instagram = %s, "
            "on_website = %s, "
            # Dated the day Listed is ticked and emptied when it is unticked,
            # so a listing taken down and posted again counts afresh; a
            # product listed before the workflow keeps its unknown date. The
            # right side of SET reads the row as it was.
            "listed_on = CASE WHEN %s AND NOT listed THEN CURRENT_DATE "
            "WHEN NOT %s THEN NULL ELSE listed_on END, "
            "listed = %s, "
            # A listed item's new price counts as reviewing it, so a drop
            # just made takes it off the Price drops list.
            "price_reviewed_on = CASE WHEN listed AND "
            "listed_price_cents IS DISTINCT FROM %s::integer "
            "THEN CURRENT_DATE ELSE price_reviewed_on END, "
            # Likewise a listed item's new partner cut, which takes it off
            # the Partner cut review list. A change of the default
            # percentage in the config file is no change here.
            "partner_cut_reviewed_on = CASE WHEN listed AND "
            "(partner_share_mode, partner_share_percent, "
            "partner_share_amount_cents) IS DISTINCT FROM "
            "(%s::text, %s::double precision, %s::integer) "
            "THEN CURRENT_DATE ELSE partner_cut_reviewed_on END, "
            "version = version + 1 "
            "WHERE id = %s AND (%s::integer IS NULL OR version = %s)",
            (category.strip(), name.strip(), quantity_received,
             retail_price_cents, listed_price_cents,
             1 if retail_discontinued else 0,
             partner_share_mode, partner_share_percent,
             partner_share_amount_cents, _optional_text(condition),
             (notes or "").strip(), marketplace_price_cents,
             (details or "").strip(), bool(on_instagram), bool(on_website),
             bool(listed),
             bool(listed), bool(listed), listed_price_cents,
             partner_share_mode, partner_share_percent,
             partner_share_amount_cents,
             product_id, expected_version, expected_version)
        )

        if updated.rowcount == 0 and current is not None:
            raise ChangedMeanwhile()

# The fields a product form sends, by the names it sends them under. Every value
# arrives as text, and a field the person left empty arrives as "".
PRODUCT_FORM_FIELDS = (
    "category", "name", "quantity_received", "retail_discontinued",
    "retail_price", "listed_price", "condition", "notes",
    "partner_share_mode", "partner_share_percent", "partner_share_amount",
    "marketplace_price", "details", "on_instagram", "on_website", "listed",
)

MONEY_TEXT_PROBLEM = "Please enter an amount in dollars, for example 12.50."


def read_product_text(fields):
    """Turn a product form's text into create_product's values.

    Returns (values, problems). A field that cannot be read becomes None in
    values, with a sentence in problems saying why; create_product then treats
    the None as required rather than reporting it twice.

    Money goes through parse_money, the only place text becomes cents. A field
    that does not apply to the choices made is ignored, as the command line
    never asks it: the retail price of a product discontinued at retail, which
    is zero by definition, and the percentage or amount of a mode that was not
    chosen.
    """
    text = {key: (fields.get(key) or "").strip() for key in PRODUCT_FORM_FIELDS}
    problems = {}

    def money(key, required=True):
        if not text[key]:
            if required:
                problems[key] = "This field is required."
            return None

        try:
            return parse_money(text[key])
        except ValueError:
            problems[key] = MONEY_TEXT_PROBLEM
            return None

    quantity_received = None

    if not text["quantity_received"]:
        problems["quantity_received"] = "This field is required."
    else:
        try:
            quantity_received = int(text["quantity_received"])
        except ValueError:
            problems["quantity_received"] = (
                "Quantity received must be a whole number, at least 1."
            )

    # A ticked checkbox sends its value, "yes"; an unticked one sends nothing.
    if text["retail_discontinued"] not in ("", "yes"):
        problems["retail_discontinued"] = "Discontinued is either ticked or not."

    retail_discontinued = text["retail_discontinued"] == "yes"

    if text["on_instagram"] not in ("", "yes"):
        problems["on_instagram"] = "Posted on Instagram is either ticked or not."

    if text["on_website"] not in ("", "yes"):
        problems["on_website"] = "Post on website is either ticked or not."

    if text["listed"] not in ("", "yes"):
        problems["listed"] = "Listed is either ticked or not."
    # Blank until researched, as are the condition and the Marketplace price;
    # blank until listed, the listed price.
    retail_price_cents = (0 if retail_discontinued
                          else money("retail_price", required=False))

    mode = text["partner_share_mode"] or None
    percent = None
    amount_cents = None

    if mode == "custom_percent" and text["partner_share_percent"]:
        try:
            # nan and inf read as floats here and are refused by the range
            # check in product_problems.
            percent = float(text["partner_share_percent"])
        except ValueError:
            problems["partner_share_percent"] = (
                "Partner share percentage must be a number from 0 to 100."
            )

    if mode == "custom_amount" and text["partner_share_amount"]:
        amount_cents = money("partner_share_amount")

    values = {
        "category": text["category"],
        "name": text["name"],
        "quantity_received": quantity_received,
        "retail_discontinued": retail_discontinued,
        "retail_price_cents": retail_price_cents,
        "listed_price_cents": money("listed_price", required=False),
        "condition": text["condition"] or None,
        "notes": text["notes"],
        "marketplace_price_cents": money("marketplace_price", required=False),
        "details": text["details"],
        "on_instagram": text["on_instagram"] == "yes",
        "on_website": text["on_website"] == "yes",
        "listed": text["listed"] == "yes",
        "partner_share_mode": mode,
        "partner_share_percent": percent,
        "partner_share_amount_cents": amount_cents,
    }

    return values, problems


def listing_preview(connection, fields, gone=0):
    """The listings a product form's text would make, without saving it.

    For the form's Generate listing button. Returns {"problems", "missing",
    "listings"}: the fields that could not be read, as read_product_text
    words them; else the information still missing, as missing_information
    names it; else each platform's listing, as listings makes it for a saved
    item, Instagram only if ticked. gone is the units already sold or
    returned, for an item being edited, so "Multiple quantities available"
    counts what is left.
    """
    values, problems = read_product_text(fields)
    if problems:
        return {"problems": problems, "missing": [], "listings": {}}

    product = {**values,
               "quantity_available": values["quantity_received"] - gone}
    missing = missing_information(product)
    if missing:
        return {"problems": {}, "missing": missing, "listings": {}}
    return {"problems": {}, "missing": [],
            "listings": listings(connection, product)}


def create_product_from_text(connection, fields):
    """Add a product from a form's text and return its new id.

    Every problem is reported at once: what could not be read, and every rule
    the readable fields break, in one ProductError. Nothing is stored unless
    there are none.

    A new item is never listed: it has no photos yet, and Listed is ticked
    on its page once they are in. The add form does not offer the tick, and
    a post that sends it anyway is refused.
    """
    values, problems = read_product_text(fields)
    if values.pop("listed"):
        problems["listed"] = ("A new item is not listed yet. Tick Listed on "
                              "its page once it has everything and its photos.")

    if problems:
        rule_values = {key: value for key, value in values.items()
                       if key not in ("notes", "details",
                                      "marketplace_price_cents",
                                      "on_instagram", "on_website")}
        raise ProductError({
            **_every_product_problem(**rule_values),
            **_marketplace_problem(values["marketplace_price_cents"]),
            **problems})

    return create_product(connection, **values)


def product_form_text(product):
    """One stored product as the text an edit form starts from.

    The inverse of read_product_text: reading this text back gives the product's
    own values, so opening the edit form and saving it unchanged changes
    nothing. Money is written without the dollar sign, because that is what
    parse_money reads. A percentage is written with str(), which Python
    guarantees reads back as the identical float; a shortened form such as
    "33.3" for 33.333333 would quietly change it on the first save.
    """
    percent = product["partner_share_percent"]
    amount = product["partner_share_amount_cents"]
    discontinued = bool(product["retail_discontinued"])

    def money(cents):
        return "" if cents is None else format_cents(cents, symbol=False)

    return {
        "category": product["category"],
        "name": product["name"],
        "quantity_received": str(product["quantity_received"]),
        "retail_discontinued": "yes" if discontinued else "",
        "retail_price": "" if discontinued else money(
            product["retail_price_cents"]),
        "listed_price": money(product["listed_price_cents"]),
        "condition": product["condition"] or "",
        "notes": product["notes"],
        "marketplace_price": money(product["marketplace_price_cents"]),
        "details": product["details"],
        "on_instagram": "yes" if product["on_instagram"] else "",
        "on_website": "yes" if product["on_website"] else "",
        "listed": "yes" if product["listed"] else "",
        "partner_share_mode": product["partner_share_mode"],
        "partner_share_percent": "" if percent is None else str(percent),
        "partner_share_amount": "" if amount is None else format_cents(
            amount, symbol=False),
        # Not a field anyone types: the version the form was opened at, sent
        # back with the save so update_product can tell whether someone
        # saved the product in between.
        "version": str(product["version"]),
    }


def update_product_from_text(connection, product_id, fields):
    """Change a product from an edit form's text.

    As create_product_from_text, every problem at once: what could not be read,
    every rule the readable fields break, and the intake floor. Raises
    ProductNotFound for an id that does not exist, and ChangedMeanwhile when
    the form's version is no longer the product's. A form without a version
    is not checked; one whose version is not a whole number is treated as
    out of date, since it did not come from the form PSells served.
    """
    values, problems = read_product_text(fields)

    version_text = (fields.get("version") or "").strip()
    expected_version = (None if version_text == "" else
                        int(version_text) if version_text.isdigit() else -1)

    if problems:
        rule_values = {key: value for key, value in values.items()
                       if key not in ("notes", "details",
                                      "marketplace_price_cents",
                                      "on_instagram", "on_website",
                                      "listed")}
        raise ProductError({
            **_intake_floor_problem(connection, product_id,
                                    values["quantity_received"]),
            **_every_product_problem(**rule_values),
            **_marketplace_problem(values["marketplace_price_cents"]),
            **problems,
        })

    update_product(connection, product_id, **values,
                   expected_version=expected_version)


# The fields a sale form sends. As with a product form, every value is text.
SALE_FORM_FIELDS = ("quantity", "sale_price", "date")


class SaleInputError(SaleError):
    """A sale form whose text is wrong in itself, with a sentence per field.

    A SaleError, so a caller catching SaleError still catches it. Separate from
    the stock refusals create_sale raises, because the two have different
    answers: this one means correct what was typed, and a stock refusal means
    what was typed was fine and the stock disagrees with it.
    """

    def __init__(self, problems):
        self.problems = dict(problems)
        super().__init__(" ".join(self.problems.values()))


def _read_quantity_text(text, problems):
    """A quantity of whole units from a form, or None with a sentence added."""
    if not text:
        problems["quantity"] = "This field is required."
        return None

    try:
        quantity = int(text)
    except ValueError:
        quantity = None

    if quantity is None or quantity < 1:
        problems["quantity"] = "Quantity must be a whole number, at least 1."
        return None

    return quantity


def _read_date_text(text, problems):
    """A date from a form, read the way the command line's ask_date reads it.

    Blank means today. A date that parses is written back zero-padded, the only
    form the schema accepts. Otherwise None, with a sentence added.
    """
    if not text:
        return date.today().isoformat()

    try:
        return datetime.strptime(text, "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        problems["date"] = "Please enter a valid date in YYYY-MM-DD format."
        return None

def read_sale_text(fields):
    """Turn a sale form's text into create_sale's values.

    Returns (values, problems), as read_product_text does. The date is read the
    way the command line's ask_date reads it: blank means today, and a date
    that parses is written back in the zero-padded form the schema requires, so
    2026-9-3 is stored as 2026-09-03 rather than refused by a constraint.
    """
    text = {key: (fields.get(key) or "").strip() for key in SALE_FORM_FIELDS}
    problems = {}

    quantity = _read_quantity_text(text["quantity"], problems)

    sale_price_cents = None

    if not text["sale_price"]:
        problems["sale_price"] = "This field is required."
    else:
        try:
            sale_price_cents = parse_money(text["sale_price"])
        except ValueError:
            problems["sale_price"] = MONEY_TEXT_PROBLEM
        else:
            if sale_price_cents < 0:
                problems["sale_price"] = "Sale price cannot be negative."
                sale_price_cents = None

    sale_date = _read_date_text(text["date"], problems)

    values = {"quantity": quantity, "sale_price_cents": sale_price_cents,
              "sale_date": sale_date}

    return values, problems


def create_sale_from_text(connection, product_id, fields):
    """Record a sale from a form's text and return the partner cut frozen.

    Raises SaleInputError when the text is wrong in itself, and otherwise
    whatever create_sale raises: ProductNotFound, or SaleError when the stock
    disagrees with a sale that was well formed.
    """
    values, problems = read_sale_text(fields)

    if problems:
        raise SaleInputError(problems)

    return create_sale(connection, product_id, values["quantity"],
                       values["sale_price_cents"], values["sale_date"])


# The fields a return form sends.
RETURN_FORM_FIELDS = ("quantity", "date", "notes")


class ReturnInputError(ReturnError):
    """A return form whose text is wrong in itself, with a sentence per field.

    A ReturnError, as SaleInputError is a SaleError, and separate from the
    stock refusals for the same reason: correct what was typed, rather than the
    stock disagreeing with what was typed.
    """

    def __init__(self, problems):
        self.problems = dict(problems)
        super().__init__(" ".join(self.problems.values()))


def read_return_text(fields):
    """Turn a return form's text into create_return's values, as
    (values, problems). Quantity and date are read exactly as a sale form's
    are. Notes are free text and may be empty."""
    text = {key: (fields.get(key) or "").strip() for key in RETURN_FORM_FIELDS}
    problems = {}

    values = {"quantity": _read_quantity_text(text["quantity"], problems),
              "return_date": _read_date_text(text["date"], problems),
              "notes": text["notes"]}

    return values, problems


def create_return_from_text(connection, product_id, fields):
    """Record a return from a form's text and return the new return's id.

    Raises ReturnInputError when the text is wrong in itself, and otherwise
    whatever create_return raises.
    """
    values, problems = read_return_text(fields)

    if problems:
        raise ReturnInputError(problems)

    return create_return(connection, product_id, values["quantity"],
                         values["return_date"], values["notes"])


def all_payments(connection):
    """Every payment to the partner, oldest first."""
    return connection.execute(
        "SELECT * FROM payments ORDER BY id"
    ).fetchall()


# The fields a payment form sends.
PAYMENT_FORM_FIELDS = ("amount", "date", "notes")


class PaymentInputError(PaymentError):
    """A payment form whose text is wrong in itself, a sentence per field."""

    def __init__(self, problems):
        self.problems = dict(problems)
        super().__init__(" ".join(self.problems.values()))


def read_payment_text(fields):
    """Turn a payment form's text into create_payment's values, as
    (values, problems).

    The amount is read by parse_money and may be zero, as on the command line.
    The date is read as every form's date is.
    """
    text = {key: (fields.get(key) or "").strip() for key in PAYMENT_FORM_FIELDS}
    problems = {}

    amount_cents = None

    if not text["amount"]:
        problems["amount"] = "This field is required."
    else:
        try:
            amount_cents = parse_money(text["amount"])
        except ValueError:
            problems["amount"] = MONEY_TEXT_PROBLEM
        else:
            if amount_cents < 0:
                problems["amount"] = "Amount cannot be negative."

    payment_date = _read_date_text(text["date"], problems)

    values = {"amount_cents": amount_cents, "payment_date": payment_date,
              "notes": text["notes"]}

    return values, problems


def create_payment_from_text(connection, fields):
    """Record a payment from a form's text and return the new payment's id.

    Raises PaymentInputError with a sentence per field when anything is wrong;
    a payment has no stock to disagree with, so there is no second kind of
    refusal.
    """
    values, problems = read_payment_text(fields)

    if problems:
        raise PaymentInputError(problems)

    return create_payment(connection, values["amount_cents"],
                          values["payment_date"], values["notes"])


# Correcting a sale, return or payment ----------------------------------------
#
# A record entered wrongly can be edited, to fix a typo, or deleted, when it
# should never have existed. Either way the change and a row in corrections,
# holding the whole record before and, for an edit, after, are written in one
# transaction, so the figures can be corrected and what was corrected is still
# known. The rules are the ones that held when the record was entered:
#
#   A sale keeps its product and the per-unit partner cut frozen when it sold.
#   Only its date, quantity and price each can change, so its partner cut is
#   still quantity times the cut agreed at the time.
#
#   A return keeps its product; its date, quantity and notes can change. A
#   payment's date, amount and notes can change.
#
#   A sale's or return's new quantity may be anything from 1 up to what is
#   available plus the record's own units, so no product is ever left with
#   less than none available. Zero is refused: that is a delete.
#
#   A delete gives a sale's or return's units back to stock, which can never
#   break the stock rule, and lowers what a deleted payment paid.
#
# Saving an edit that changes nothing writes nothing, not even a correction:
# nothing was corrected.

class SaleNotFound(SaleError):
    """No sale with that id: correct the id, not the sale."""


class ReturnNotFound(ReturnError):
    """No return with that id."""


class PaymentNotFound(PaymentError):
    """No payment with that id."""


# The table behind each kind of record, under the name corrections uses.
CORRECTED_TABLES = {"sale": "sales", "return": "returns",
                    "payment": "payments"}


def _stored_record(connection, record_type, record_id):
    """The record as stored, as JSON, locked until the transaction ends, or
    None. to_jsonb writes every column, dates as YYYY-MM-DD."""
    row = connection.execute(
        f"SELECT to_jsonb(t) AS record FROM {CORRECTED_TABLES[record_type]} t "
        "WHERE id = %s FOR UPDATE",
        (record_id,)
    ).fetchone()

    return None if row is None else row["record"]


def _log_correction(connection, record_type, record_id, action, before,
                    after=None):
    connection.execute(
        "INSERT INTO corrections (record_type, record_id, action, before, "
        "after) VALUES (%s, %s, %s, %s, %s)",
        (record_type, record_id, action, Jsonb(before),
         None if after is None else Jsonb(after))
    )


def _checked_date(text, error):
    """A YYYY-MM-DD date written back zero-padded, or error raised."""
    try:
        return datetime.strptime(text, "%Y-%m-%d").strftime("%Y-%m-%d")
    except (ValueError, TypeError):
        raise error(f"{text!r} is not a date in YYYY-MM-DD form.")


def _check_new_quantity(connection, product_id, old_quantity, new_quantity,
                        error, kind):
    """Refuse a quantity that would leave the product with less than none.

    What is available now plus this record's own units is the most the record
    can hold: the stock create_sale or create_return would have seen had the
    record never been entered.
    """
    if not _is_whole_number(new_quantity) or new_quantity < 1:
        raise error("Quantity must be at least 1.")

    product = connection.execute(
        "SELECT name, quantity_available FROM products_view WHERE id = %s",
        (product_id,)
    ).fetchone()
    most = product["quantity_available"] + old_quantity

    if new_quantity > most:
        raise error(
            f"{product['name']} has {product['quantity_available']} more "
            f"available, so this {kind} can be at most {most}, "
            f"not {new_quantity}."
        )


def _edit(connection, record_type, record_id, update, values, before):
    """Apply one UPDATE and log it, unless it changed nothing. Returns whether
    it changed anything."""
    connection.execute(update, (*values, record_id))
    after = _stored_record(connection, record_type, record_id)

    if after == before:
        return False

    _log_correction(connection, record_type, record_id, "edit", before, after)
    return True


def update_sale(connection, sale_id, quantity, sale_price_cents, sale_date):
    """Correct a sale's quantity, price each and date, and return whether
    anything changed.

    The product and the frozen per-unit partner cut are not touched. Raises
    SaleNotFound for an id that does not exist and SaleError for the rest.
    """
    if not _is_whole_number(sale_price_cents) or sale_price_cents < 0:
        raise SaleError("Sale price cannot be negative.")

    sale_date = _checked_date(sale_date, SaleError)

    with connection.transaction():
        before = _stored_record(connection, "sale", sale_id)

        if before is None:
            raise SaleNotFound(f"No sale with id {sale_id}.")

        _check_new_quantity(connection, before["item_id"], before["quantity"],
                            quantity, SaleError, "sale")
        return _edit(connection, "sale", sale_id,
              "UPDATE sales SET date = %s, quantity = %s, "
              "sale_price_cents = %s WHERE id = %s",
              (sale_date, quantity, sale_price_cents), before)


def update_return(connection, return_id, quantity, return_date, notes):
    """Correct a return's quantity, date and notes. The product is not
    touched. Raises ReturnNotFound or ReturnError."""
    return_date = _checked_date(return_date, ReturnError)

    with connection.transaction():
        before = _stored_record(connection, "return", return_id)

        if before is None:
            raise ReturnNotFound(f"No return with id {return_id}.")

        _check_new_quantity(connection, before["item_id"], before["quantity"],
                            quantity, ReturnError, "return")
        return _edit(connection, "return", return_id,
              "UPDATE returns SET date = %s, quantity = %s, notes = %s "
              "WHERE id = %s",
              (return_date, quantity, (notes or "").strip()), before)


def update_payment(connection, payment_id, amount_cents, payment_date, notes):
    """Correct a payment's amount, date and notes. Raises PaymentNotFound or
    PaymentError. Zero is accepted, as when a payment is recorded."""
    if not _is_whole_number(amount_cents) or amount_cents < 0:
        raise PaymentError("Amount cannot be negative.")

    payment_date = _checked_date(payment_date, PaymentError)

    with connection.transaction():
        before = _stored_record(connection, "payment", payment_id)

        if before is None:
            raise PaymentNotFound(f"No payment with id {payment_id}.")

        return _edit(connection, "payment", payment_id,
              "UPDATE payments SET date = %s, amount_cents = %s, notes = %s "
              "WHERE id = %s",
              (payment_date, amount_cents, (notes or "").strip()), before)


def _delete(connection, record_type, record_id, not_found):
    with connection.transaction():
        before = _stored_record(connection, record_type, record_id)

        if before is None:
            raise not_found(f"No {record_type} with id {record_id}.")

        connection.execute(
            f"DELETE FROM {CORRECTED_TABLES[record_type]} WHERE id = %s",
            (record_id,)
        )
        _log_correction(connection, record_type, record_id, "delete", before)


def deleted_record(connection, record_type, record_id):
    """The record as it was before it was deleted, from corrections, or None
    if no record of that kind and id was ever deleted. Lets a page confirm a
    delete with what was deleted, from the log rather than from the address."""
    row = connection.execute(
        "SELECT before FROM corrections WHERE record_type = %s "
        "AND record_id = %s AND action = 'delete'",
        (record_type, record_id)
    ).fetchone()

    return None if row is None else row["before"]


def delete_sale(connection, sale_id):
    """Remove a sale, giving its units back to stock. Raises SaleNotFound."""
    _delete(connection, "sale", sale_id, SaleNotFound)


def delete_return(connection, return_id):
    """Remove a return, giving its units back to stock. Raises
    ReturnNotFound."""
    _delete(connection, "return", return_id, ReturnNotFound)


def delete_payment(connection, payment_id):
    """Remove a payment. Raises PaymentNotFound."""
    _delete(connection, "payment", payment_id, PaymentNotFound)


# The same corrections from a form's text, and the text an edit form starts
# from. Reading that text back gives the record's own values, so saving an
# edit form unchanged changes nothing.

def sale_form_text(sale):
    return {"quantity": str(sale["quantity"]),
            "sale_price": format_cents(sale["sale_price_cents"], symbol=False),
            "date": str(sale["date"])}


def return_form_text(item_return):
    return {"quantity": str(item_return["quantity"]),
            "date": str(item_return["date"]), "notes": item_return["notes"]}


def payment_form_text(payment):
    return {"amount": format_cents(payment["amount_cents"], symbol=False),
            "date": str(payment["date"]), "notes": payment["notes"]}


def update_sale_from_text(connection, sale_id, fields):
    """Raises SaleInputError for text wrong in itself, and otherwise what
    update_sale raises."""
    values, problems = read_sale_text(fields)

    if problems:
        raise SaleInputError(problems)

    update_sale(connection, sale_id, values["quantity"],
                values["sale_price_cents"], values["sale_date"])


def update_return_from_text(connection, return_id, fields):
    values, problems = read_return_text(fields)

    if problems:
        raise ReturnInputError(problems)

    update_return(connection, return_id, values["quantity"],
                  values["return_date"], values["notes"])


def update_payment_from_text(connection, payment_id, fields):
    values, problems = read_payment_text(fields)

    if problems:
        raise PaymentInputError(problems)

    update_payment(connection, payment_id, values["amount_cents"],
                   values["payment_date"], values["notes"])

def view_dashboard(connection):
    totals = dashboard_totals(connection)

    print("Dashboard")
    print()
    print(f"Total received: {totals['total_received']}")
    print(f"Total sold: {totals['total_sold']}")
    print(f"Total available: {totals['total_available']}")
    print(f"Total returned: {totals['total_returned']}")
    print()
    print(f"Total revenue: {format_cents(totals['total_revenue'])}")
    print(f"Total profit: {format_cents(totals['total_profit'])}")
    print(
        f"Total partner share earned: "
        f"{format_cents(totals['total_partner_share'])}"
    )
    print(f"Total paid: {format_cents(totals['total_paid'])}")
    print(f"Balance owing: {format_cents(totals['balance_owing'])}")


def maybe_cents(cents, blank="Not yet"):
    """format_cents for an amount that may not be entered yet."""
    return blank if cents is None else format_cents(cents)


def print_product(product, reason=None):
    """One product's block. reason is out_of_stock_reason's, for the
    out-of-stock list only."""
    partner_cut = partner_share_for(product)

    print(f"ID: {product['id']}")
    print(f"Name: {product['name']}")
    print(f"Category: {product['category']}")
    print(f"Available: {product['quantity_available']}")
    if reason is not None:
        print(f"Reason: {reason}")
    print(f"Listed Price: {maybe_cents(product['listed_price_cents'])}")
    print(f"Marketplace Price: "
          f"{maybe_cents(product['marketplace_price_cents'])}")
    print(f"Partner Cut: {maybe_cents(partner_cut, 'Unknown')}")
    print(f"Discontinued: {'Yes' if product['retail_discontinued'] else 'No'}")
    print(f"Condition: {product['condition'] or 'Not yet'}")
    if product["details"]:
        print(f"Details: {product['details']}")
    print(f"On Instagram: {'Yes' if product['on_instagram'] else 'No'}")
    print(f"On Website: {'Yes' if product['on_website'] else 'No'}")
    print()
def view_inventory(connection):
    """The products in stock, as the inventory page lists them. Those with
    none available are under option 11."""
    products = in_stock_products(connection)

    if not products:
        print("No products in stock.")
        return

    for product in products:
        print_product(product)


def find_items_by_name(inventory, name):
    matches = []

    for item in inventory:
        if name.lower() in item["name"].lower():
            matches.append(item)

    return matches


def find_items_by_name_or_category(inventory, term):
    """Products whose name or category contains the term, case-insensitively.

    Deliberately separate from find_items_by_name rather than replacing it.
    This one is for browsing, where a wide match is the point. Choosing a
    product to sell, edit or delete still matches on name only, because a wide
    match there would list an entire category before asking which one you meant,
    and then act on the answer.
    """
    matches = []

    for item in inventory:
        if (term.lower() in item["name"].lower()
                or term.lower() in item["category"].lower()):
            matches.append(item)

    return matches


def category_counts(connection):
    """Every category once, with how many products are in it, A to Z.

    Alphabetical rather than largest first, because this list exists to be
    scanned for a name you half remember.

    COLLATE "C" sorts by character code, as SQLite did: capitals before
    lowercase, the same on every server. PostgreSQL's default follows the
    server's locale, which can ignore case and punctuation and can differ
    between a laptop and CI. Decided at the move to PostgreSQL.
    """
    return connection.execute(
        "SELECT category, COUNT(*) AS products "
        "FROM products "
        "GROUP BY category "
        'ORDER BY category COLLATE "C"'
    ).fetchall()


def select_product(inventory, action_word):
    name = ask_text(
        f"Search for a product to {action_word}: "
    )

    matches = find_items_by_name(inventory, name)

    if not matches:
        print("No products found.")
        return None

    if len(matches) == 1:
        product = matches[0]

    else:
        print("Multiple products found:")

        for item in matches:
            print(
                f"ID: {item['id']} | "
                f"Name: {item['name']}"
            )

        valid_ids = [
            item["id"]
            for item in matches
        ]

        while True:
            product_id = ask_int(
                f"Enter the ID of the product to {action_word}: "
            )

            if product_id in valid_ids:
                break

            print(
                "Invalid ID. Please choose one of "
                "the IDs shown above."
            )

        product = next(
            item for item in inventory
            if item["id"] == product_id
        )

    return product
def list_categories(connection):
    rows = category_counts(connection)

    if not rows:
        print("Inventory is empty.")
        return

    width = max(len(row["category"]) for row in rows)

    print("Categories")
    print()

    for row in rows:
        print(f"{row['category']:<{width}}  {row['products']}")

    print()
    print(f"{len(rows)} categories, {sum(r['products'] for r in rows)} products")


def search(connection):
    """Search the products in stock, as the inventory page's search does."""
    products = in_stock_products(connection)

    term = ask_text("Search by product name or category: ")
    matches = find_items_by_name_or_category(products, term)

    if not matches:
        print("No products in stock found.")
        return

    for product in matches:
        print_product(product)


def view_out_of_stock(connection):
    """The products with none available, each with out_of_stock_reason's
    reason, as the out-of-stock page lists them."""
    products = out_of_stock_products(connection)

    if not products:
        print("No products are out of stock.")
        return

    for product in products:
        print_product(product, out_of_stock_reason(product))


def view_sales_history(connection):
    """Every sale, newest first, with the figures sales_history worked out
    from the sale's own frozen columns."""
    sales = sales_history(connection)

    if not sales:
        print("No sales recorded yet.")
        return

    for sale in sales:
        print(f"ID: {sale['id']}")
        print(f"Date: {sale['date']}")
        print(f"Product: {sale['name']}")
        print(f"Category: {sale['category']}")
        print(f"Quantity: {sale['quantity']}")
        print(f"Price Each: {format_cents(sale['sale_price_cents'])}")
        print(f"Sale Total: {format_cents(sale['sale_total_cents'])}")
        print(f"Partner Cut: {format_cents(sale['partner_cut_cents'])}")
        print(f"Profit: {format_cents(sale['profit_cents'])}")
        print()


def view_returns_history(connection):
    """Every return to the partner, newest first."""
    returns = returns_history(connection)

    if not returns:
        print("No returns recorded yet.")
        return

    for item_return in returns:
        print(f"ID: {item_return['id']}")
        print(f"Date: {item_return['date']}")
        print(f"Product: {item_return['name']}")
        print(f"Category: {item_return['category']}")
        print(f"Quantity: {item_return['quantity']}")
        print(f"Notes: {item_return['notes']}")
        print()


def view_payments_history(connection):
    """Every payment to the partner, newest first."""
    payments = payments_history(connection)

    if not payments:
        print("No payments recorded yet.")
        return

    for payment in payments:
        print(f"ID: {payment['id']}")
        print(f"Date: {payment['date']}")
        print(f"Amount: {format_cents(payment['amount_cents'])}")
        print(f"Notes: {payment['notes']}")
        print()


def add(connection):
    category = ask_text("Category: ")
    name = ask_text("Name: ")

    quantity_received = ask_int(
        "Quantity received: ",
        min_value=1
    )

    retail_discontinued = ask_choice(
        "Discontinued? (yes/no): ",
        ["yes", "no"]
    ) == "yes"

    if retail_discontinued:
        retail_price_cents = 0
    else:
        # At least one cent. Zero is reserved for products discontinued at
        # retail, and the database enforces that, so a zero entered here would
        # be refused on insert rather than stored.
        retail_price_cents = ask_money(
            "Retail price: ",
            min_cents=1
        )

    listed_price_cents = ask_money(
        "Listed price: ",
        min_cents=0
    )

    condition = ask_text("Condition: ")
    notes = ask_optional_text("Notes: ")

    mode, percent, amount_cents = ask_partner_share(retail_discontinued)

    try:
        create_product(
            connection, category, name, quantity_received, retail_discontinued,
            retail_price_cents, listed_price_cents, condition, notes,
            mode, percent, amount_cents,
        )
    except ProductError as refused:
        print(f"Not added. {refused}")
        return

    print("Product added successfully.")


def edit(connection):
    products = all_products(connection)

    if not products:
        print("Inventory is empty.")
        return

    product = select_product(products, "edit")

    if product is None:
        return

    print("Product selected:")
    print_product(product)

    category = ask_edit_text("Category", product["category"])
    name = ask_edit_text("Name", product["name"])

    # Units already sold plus units already returned have both left the original
    # intake, so the intake cannot be corrected to less than their sum.
    gone = product["quantity_sold"] + product["quantity_returned"]

    quantity_received = ask_edit_number(
        "Quantity received",
        product["quantity_received"],
        int,
        min_value=max(1, gone)
    )

    was_discontinued = bool(product["retail_discontinued"])

    retail_discontinued = ask_edit_choice(
        "Discontinued? (yes/no)",
        "yes" if was_discontinued else "no",
        ["yes", "no"]
    ) == "yes"

    if retail_discontinued:
        retail_price_cents = 0

    elif was_discontinued:
        # Coming back to retail, so there is no previous price to offer as a
        # default. Zero is not allowed, since zero means discontinued.
        retail_price_cents = ask_money(
            "Retail price: ",
            min_cents=1
        )

    else:
        retail_price_cents = ask_edit_money(
            "Retail price",
            product["retail_price_cents"],
            min_cents=1
        )

    listed_price_cents = ask_edit_money(
        "Listed price",
        product["listed_price_cents"],
        min_cents=0
    )

    condition = ask_edit_text("Condition", product["condition"])
    notes = ask_edit_text("Notes", product["notes"])

    # Partner share. Keep whatever the product already has unless something
    # forces a change or the user asks for one.
    mode = product["partner_share_mode"]
    percent = product["partner_share_percent"]
    amount_cents = product["partner_share_amount_cents"]

    if retail_discontinued and not was_discontinued:
        # Newly discontinued at retail. A percentage of a price that no longer
        # exists is meaningless, so the fixed amount is forced rather than
        # offered. A product already on a fixed amount keeps it.
        if mode != "custom_amount":
            mode, percent, amount_cents = ask_partner_share(True)

    else:
        if not retail_discontinued and not was_discontinued:
            print(f"Current partner-share mode: {mode}")

            if mode == "custom_percent":
                print(f"Current partner-share percentage: {percent}")
            elif mode == "custom_amount":
                print(
                    f"Current partner-share amount: "
                    f"{format_cents(amount_cents)}"
                )

        change = ask_choice(
            "Change partner share? (yes/no): ",
            ["yes", "no"]
        )

        if change == "yes":
            mode, percent, amount_cents = ask_partner_share(retail_discontinued)

    # The version the product had when it was chosen: a save from a page in
    # the meantime makes this one refused, not silently undone.
    try:
        update_product(
            connection, product["id"], category, name, quantity_received,
            retail_discontinued, retail_price_cents, listed_price_cents,
            condition, notes, mode, percent, amount_cents,
            expected_version=product["version"],
        )
    except ProductError as refused:
        print(f"Not saved. {refused}")
        return
    except ChangedMeanwhile as refused:
        print(f"{refused} Choose it again to see it as it is now.")
        return

    print("Product updated successfully.")


def delete(connection):
    products = all_products(connection)

    if not products:
        print("Inventory is empty.")
        return

    product = select_product(products, "delete")

    if product is None:
        return

    print("Product selected:")
    print_product(product)

    # Ask what is pointing at this product before offering to delete it, so
    # nobody is asked to confirm something that is then refused.
    blocker = deletion_blocker(connection, product["id"])

    if blocker is not None:
        print(blocker)
        print("Deleting it would lose that history, so it is refused.")
        print("If you no longer stock it, leaving it in place costs nothing.")
        return

    photos = photo_blocker(connection, product["id"])

    if photos is not None:
        print(photos)
        return

    confirmation = ask_choice(
        "Delete this product? (yes/no): ",
        ["yes", "no"]
    )

    if confirmation == "no":
        print("Cancelled.")
        return

    try:
        delete_product(connection, product["id"])
    except DeleteRefused:
        # The check above should have caught this. If it did not, something
        # points at this product that the check does not know about, and a
        # sentence beats a stack trace.
        print("The database refused the deletion. Something still refers to")
        print("this product, so nothing was removed.")
        return

    print("Product deleted.")


def record_sale(connection):
    products = all_products(connection)

    if not products:
        print("Inventory is empty.")
        return

    product = select_product(products, "sell")

    if product is None:
        return

    available = product["quantity_available"]

    if available <= 0:
        print("No stock available to sell.")
        return

    # Said before the questions, not after them; create_sale refuses it too.
    if partner_share_for(product) is None:
        print(unknown_payout_problem(product))
        return

    quantity = ask_int(
        "Quantity sold: ",
        min_value=1,
        max_value=available
    )

    sale_price_cents = ask_money(
        "Sale price per unit ($): ",
        min_cents=0
    )

    sale_date = ask_date("Date")

    partner_cut = partner_share_for(product)

    print()
    print("Sale information:")
    print(f"Product: {product['name']}")
    print(f"Quantity sold: {quantity}")
    print(f"Sale price per unit: {format_cents(sale_price_cents)}")
    print(f"Date: {sale_date}")
    print(f"Partner cut per unit: {format_cents(partner_cut)}")

    # The prompts above collected the answers. Recording the sale is create_sale,
    # which the API calls with the same arguments from a request body. The
    # partner cut is computed there as well as above, deliberately: the figure
    # printed in the summary is worked out from the same product row by the same
    # function, and leaving that line where it is keeps this output in the order
    # it has always been in.
    create_sale(
        connection,
        product["id"],
        quantity,
        sale_price_cents,
        sale_date
    )

    print("Sale recorded.")


def record_return(connection):
    products = all_products(connection)

    if not products:
        print("Inventory is empty.")
        return

    product = select_product(products, "return")

    if product is None:
        return

    available = product["quantity_available"]

    if available <= 0:
        print("No stock available to return.")
        return

    quantity = ask_int(
        "Quantity returned: ",
        min_value=1,
        max_value=available
    )

    return_date = ask_date("Date")
    notes = ask_optional_text("Notes: ")

    # The intake quantity is no longer reduced. It means units originally
    # received, and this return is recorded as its own fact, by create_return.
    create_return(connection, product["id"], quantity, return_date, notes)

    print("Return recorded.")


def record_payment(connection):
    payment_date = ask_date("Date")

    amount_cents = ask_money(
        "Amount ($): ",
        min_cents=0
    )

    notes = ask_optional_text("Notes: ")

    create_payment(connection, amount_cents, payment_date, notes)

    print("Payment recorded.")


# Fixing a sale, return or payment --------------------------------------------
#
# Options 15 to 17. Each lists its history with ids, asks which record, then
# edit or delete. An edit asks every field that can change, Enter keeping the
# current value, as product Edit does; a delete says what it changes and asks
# yes or no. The rules, and the corrections log, are the functions' above.

def choose_record(connection, history, view, find, kind, empty):
    """List the records, ask for an id, and return that record, or None."""
    if not history(connection):
        print(empty)
        return None

    view(connection)
    record_id = ask_int(f"{kind.capitalize()} ID: ", min_value=1)
    record = find(connection, record_id)

    if record is None:
        print(f"No {kind} with id {record_id}.")

    return record


def confirm_delete(kind, consequence):
    print(consequence)
    print(f"The {kind} as it was is kept in the corrections log.")

    return ask_choice(f"Delete this {kind}? (yes/no): ", ["yes", "no"]) == "yes"


def report_edit(kind, changed):
    if changed:
        print(f"{kind.capitalize()} updated. The {kind} as it was is kept in "
              "the corrections log.")
    else:
        print("Nothing changed.")


def fix_sale(connection):
    sale = choose_record(connection, sales_history, view_sales_history,
                         find_sale, "sale", "No sales recorded yet.")

    if sale is None:
        return

    if ask_choice("Edit or delete? (edit/delete): ",
                  ["edit", "delete"]) == "edit":
        print("The product and the partner cut per unit frozen when it sold "
              "stay as they are.")
        quantity = ask_edit_number("Quantity", sale["quantity"], int,
                                   min_value=1)
        price = ask_edit_money("Sale price per unit ($)",
                               sale["sale_price_cents"], min_cents=0)
        sale_date = ask_edit_date("Date", str(sale["date"]))

        try:
            changed = update_sale(connection, sale["id"], quantity, price,
                                  sale_date)
        except SaleError as refused:
            print(refused)
            return

        report_edit("sale", changed)
        return

    if not confirm_delete("sale", (
            f"Deleting it gives its {sale['quantity']} sold back to "
            f"{sale['name']}'s stock, and lowers revenue by "
            f"{format_cents(sale['sale_total_cents'])}, the partner share "
            f"earned by {format_cents(sale['partner_cut_cents'])} and profit "
            f"by {format_cents(sale['profit_cents'])}.")):
        print("Cancelled.")
        return

    delete_sale(connection, sale["id"])
    print("Sale deleted.")


def fix_return(connection):
    item_return = choose_record(connection, returns_history,
                                view_returns_history, find_return, "return",
                                "No returns recorded yet.")

    if item_return is None:
        return

    if ask_choice("Edit or delete? (edit/delete): ",
                  ["edit", "delete"]) == "edit":
        quantity = ask_edit_number("Quantity", item_return["quantity"], int,
                                   min_value=1)
        return_date = ask_edit_date("Date", str(item_return["date"]))
        notes = ask_edit_text("Notes", item_return["notes"])

        try:
            changed = update_return(connection, item_return["id"], quantity,
                                    return_date, notes)
        except ReturnError as refused:
            print(refused)
            return

        report_edit("return", changed)
        return

    if not confirm_delete("return", (
            f"Deleting it gives its {item_return['quantity']} returned back "
            f"to {item_return['name']}'s stock. No money figure changes.")):
        print("Cancelled.")
        return

    delete_return(connection, item_return["id"])
    print("Return deleted.")


def fix_payment(connection):
    payment = choose_record(connection, payments_history,
                            view_payments_history, find_payment, "payment",
                            "No payments recorded yet.")

    if payment is None:
        return

    if ask_choice("Edit or delete? (edit/delete): ",
                  ["edit", "delete"]) == "edit":
        amount = ask_edit_money("Amount ($)", payment["amount_cents"],
                                min_cents=0)
        payment_date = ask_edit_date("Date", str(payment["date"]))
        notes = ask_edit_text("Notes", payment["notes"])

        try:
            changed = update_payment(connection, payment["id"], amount,
                                     payment_date, notes)
        except PaymentError as refused:
            print(refused)
            return

        report_edit("payment", changed)
        return

    if not confirm_delete("payment", (
            f"Deleting it lowers total paid by "
            f"{format_cents(payment['amount_cents'])}, so the balance owing "
            "rises by the same.")):
        print("Cancelled.")
        return

    delete_payment(connection, payment["id"])
    print("Payment deleted.")


def main():
    try:
        default_partner_share_percent()
    except (FileNotFoundError, ValueError) as error:
        print(f"Configuration error: {error}")
        sys.exit(1)

    try:
        connection = connect()
    except DatabaseUnavailable as error:
        print(f"Database error: {error}")
        sys.exit(1)

    while True:
        choice = input(
            "Choose an option!\n"
            "0: Quit\n"
            "1: View Dashboard\n"
            "2: View Inventory (in stock)\n"
            "3: List Categories\n"
            "4: Search (in stock)\n"
            "5: Add\n"
            "6: Edit\n"
            "7: Delete\n"
            "8: Record Sale\n"
            "9: Record Return\n"
            "10: Record Payment\n"
            "11: View Out of Stock\n"
            "12: Sales History\n"
            "13: Returns History\n"
            "14: Payments History\n"
            "15: Fix Sale\n"
            "16: Fix Return\n"
            "17: Fix Payment\n"
        )

        if choice == "0":
            break

        elif choice == "1":
            view_dashboard(connection)

        elif choice == "2":
            view_inventory(connection)

        elif choice == "3":
            list_categories(connection)

        elif choice == "4":
            search(connection)

        elif choice == "5":
            add(connection)

        elif choice == "6":
            edit(connection)

        elif choice == "7":
            delete(connection)

        elif choice == "8":
            record_sale(connection)

        elif choice == "9":
            record_return(connection)

        elif choice == "10":
            record_payment(connection)

        elif choice == "11":
            view_out_of_stock(connection)

        elif choice == "12":
            view_sales_history(connection)

        elif choice == "13":
            view_returns_history(connection)

        elif choice == "14":
            view_payments_history(connection)

        elif choice == "15":
            fix_sale(connection)

        elif choice == "16":
            fix_return(connection)

        elif choice == "17":
            fix_payment(connection)

        else:
            print("Invalid input try again!\n")

    connection.close()


if __name__ == "__main__":
    main()