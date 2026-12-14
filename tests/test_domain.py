import os
from datetime import date, timedelta

import psycopg
import pytest

import psells

from helpers import add_payment, add_product, add_return, add_sale, stock


def test_view_counts_down_from_sales(db):
    add_product(db, 1, quantity_received=10)
    add_sale(db, 1, item_id=1, quantity=4)

    row = stock(db, 1)

    assert row["quantity_sold"] == 4
    assert row["quantity_available"] == 6


def test_view_with_nothing_sold(db):
    add_product(db, 1, quantity_received=5)

    row = stock(db, 1)

    assert row["quantity_sold"] == 0
    assert row["quantity_available"] == 5


def test_view_when_sold_out(db):
    add_product(db, 1, quantity_received=3)
    add_sale(db, 1, item_id=1, quantity=3)

    assert stock(db, 1)["quantity_available"] == 0


def test_view_subtracts_returns_as_well_as_sales(db):
    """The case the old Python helper could not express at all."""
    add_product(db, 1, quantity_received=10)
    add_sale(db, 1, item_id=1, quantity=3)
    add_return(db, 1, item_id=1, quantity=2)

    row = stock(db, 1)

    assert row["quantity_sold"] == 3
    assert row["quantity_returned"] == 2
    assert row["quantity_available"] == 5


def test_view_does_not_multiply_sales_by_returns(db):
    """Two sales and three returns must not become six rows.

    Joining both tables to products at once would do exactly that, and both
    sums would come out wrong. The view aggregates each table separately first.
    """
    add_product(db, 1, quantity_received=20)
    add_sale(db, 1, item_id=1, quantity=1)
    add_sale(db, 2, item_id=1, quantity=2)
    add_return(db, 1, item_id=1, quantity=1)
    add_return(db, 2, item_id=1, quantity=1)
    add_return(db, 3, item_id=1, quantity=1)

    row = stock(db, 1)

    assert row["quantity_sold"] == 3
    assert row["quantity_returned"] == 3
    assert row["quantity_available"] == 14


def test_view_keeps_products_that_have_never_sold(db):
    """Most of the real inventory has never sold.

    A plain JOIN instead of a LEFT JOIN would drop every one of them from the
    view, silently, and the inventory listing would lose most of its rows.
    """
    add_product(db, 1, quantity_received=5)
    add_product(db, 2, quantity_received=7)
    add_sale(db, 1, item_id=1, quantity=1)

    ids = [r["id"] for r in db.execute("SELECT id FROM products_view ORDER BY id")]

    assert ids == [1, 2]
    assert stock(db, 2)["quantity_available"] == 7


@pytest.fixture
def inventory():
    return [
        {"id": 1, "name": "Nike Air Max 90"},
        {"id": 2, "name": "Nike Air Force 1"},
        {"id": 3, "name": "Adidas Samba"}
    ]


def test_find_items_by_name_exact_name(inventory):
    matches = psells.find_items_by_name(inventory, "Adidas Samba")

    assert [item["id"] for item in matches] == [3]


def test_find_items_by_name_is_case_insensitive(inventory):
    lower = psells.find_items_by_name(inventory, "adidas samba")
    upper = psells.find_items_by_name(inventory, "ADIDAS SAMBA")

    assert [item["id"] for item in lower] == [3]
    assert [item["id"] for item in upper] == [3]


def test_find_items_by_name_matches_a_substring(inventory):
    matches = psells.find_items_by_name(inventory, "force")

    assert [item["id"] for item in matches] == [2]


def test_find_items_by_name_returns_every_match(inventory):
    matches = psells.find_items_by_name(inventory, "nike")

    assert [item["id"] for item in matches] == [1, 2]


def test_find_items_by_name_returns_empty_list_when_nothing_matches(inventory):
    assert psells.find_items_by_name(inventory, "Puma") == []

@pytest.fixture
def catalogue():
    return [
        {"id": 1, "name": "Nike Air Max 90", "category": "Shoes"},
        {"id": 2, "name": "Ray-Ban Aviator", "category": "Glasses"},
        {"id": 3, "name": "Reading Glasses", "category": "Accessories"},
    ]


def test_search_matches_a_category(catalogue):
    matches = psells.find_items_by_name_or_category(catalogue, "glasses")

    assert sorted(item["id"] for item in matches) == [2, 3]


def test_search_matches_a_name(catalogue):
    matches = psells.find_items_by_name_or_category(catalogue, "aviator")

    assert [item["id"] for item in matches] == [2]


def test_search_lists_a_product_once_when_both_match(catalogue):
    """Item 2 matches "glass" by category and item 3 by name.

    Neither should appear twice, and a term hitting both fields on the same
    product must not duplicate it either.
    """
    matches = psells.find_items_by_name_or_category(catalogue, "glass")
    ids = [item["id"] for item in matches]

    assert sorted(ids) == [2, 3]
    assert len(ids) == len(set(ids))


def test_search_with_no_match_returns_an_empty_list(catalogue):
    assert psells.find_items_by_name_or_category(catalogue, "kettle") == []


def test_choosing_a_product_still_matches_on_name_only(catalogue):
    """The deliberate asymmetry, locked down.

    Browsing matches category. Choosing a product to sell, edit or delete does
    not, because that would list an entire category and then act on whichever
    id was typed. Widening this later should be a decision, not an accident.
    """
    assert psells.find_items_by_name(catalogue, "glasses") == [catalogue[2]]


def test_category_counts_lists_each_category_once(db):
    add_product(db, 1, quantity_received=1, category="Watches")
    add_product(db, 2, quantity_received=1, category="Watches")
    add_product(db, 3, quantity_received=1, category="Bags")

    rows = psells.category_counts(db)

    assert [(r["category"], r["products"]) for r in rows] == [
        ("Bags", 1),
        ("Watches", 2),
    ]


def test_category_counts_is_alphabetical(db):
    for i, category in enumerate(["Watches", "Bags", "Shoes"], start=1):
        add_product(db, i, quantity_received=1, category=category)

    assert [r["category"] for r in psells.category_counts(db)] == [
        "Bags", "Shoes", "Watches"
    ]


def test_category_counts_sorts_by_character_code_as_sqlite_did(db):
    """Capitals before lowercase, and a hyphen before a letter, whatever the
    server's locale. Decided at the move to PostgreSQL: its default follows
    the server's locale, which in the postgres image is English and would put
    "apples" first and file "T-Shirts" as if the hyphen were not there."""
    for i, category in enumerate(["apples", "Tops", "T-Shirts", "Bags"],
                                 start=1):
        add_product(db, i, quantity_received=1, category=category)

    assert [r["category"] for r in psells.category_counts(db)] == [
        "Bags", "T-Shirts", "Tops", "apples"
    ]


def test_partner_share_default_mode(monkeypatch):
    monkeypatch.setattr(psells, "default_partner_share_percent", lambda: 40.0)

    item = {
        "partner_share_mode": "default",
        "retail_price_cents": 50000
    }

    assert psells.partner_share_for(item) == 20000


def test_partner_share_rounds_a_fraction_of_a_cent(monkeypatch):
    """40 percent of 19.99 is 799.6 cents, which is not a payable amount."""
    monkeypatch.setattr(psells, "default_partner_share_percent", lambda: 40.0)

    item = {
        "partner_share_mode": "default",
        "retail_price_cents": 1999
    }

    assert psells.partner_share_for(item) == 800


def test_partner_share_rounds_half_away_from_zero(monkeypatch):
    """5 percent of 10 cents is exactly half a cent.

    Python's built-in round() would give 0 here, because it rounds half to the
    nearest even number. Money is settled between two people, so it rounds up.
    """
    monkeypatch.setattr(psells, "default_partner_share_percent", lambda: 5.0)

    item = {
        "partner_share_mode": "default",
        "retail_price_cents": 10
    }

    assert psells.partner_share_for(item) == 1


def test_partner_share_custom_percent_mode():
    item = {
        "partner_share_mode": "custom_percent",
        "retail_price_cents": 70000,
        "partner_share_percent": 40.0
    }

    assert psells.partner_share_for(item) == 28000


def test_partner_share_custom_amount_mode_ignores_retail_price():
    item = {
        "partner_share_mode": "custom_amount",
        "retail_price_cents": 70000,
        "partner_share_amount_cents": 3000
    }

    assert psells.partner_share_for(item) == 3000


def test_partner_share_for_a_discontinued_item():
    item = {
        "partner_share_mode": "custom_amount",
        "retail_price_cents": 0,
        "partner_share_amount_cents": 2500
    }

    assert psells.partner_share_for(item) == 2500


def test_partner_share_unknown_mode_raises():
    item = {
        "partner_share_mode": "percentage",
        "retail_price_cents": 10000
    }

    with pytest.raises(ValueError, match="Invalid partner share mode"):
        psells.partner_share_for(item)

def test_a_product_with_sales_cannot_be_deleted(db):
    """I1, the issue this phase was meant to close.

    Deleting a product used to leave its sales pointing at nothing. The foreign
    key now refuses it outright, which is what makes the rule a guarantee rather
    than something the application has to remember.
    """
    add_product(db, 1, quantity_received=5)
    add_sale(db, 1, item_id=1, quantity=1)

    # IntegrityError, the parent: PostgreSQL 18 raises RestrictViolation here
    # and 16 raised ForeignKeyViolation. The savepoint keeps the test's own
    # transaction usable after the refusal.
    with pytest.raises(psycopg.errors.IntegrityError):
        with db.transaction():
            db.execute("DELETE FROM products WHERE id = 1")


def test_a_product_with_returns_cannot_be_deleted(db):
    add_product(db, 1, quantity_received=5)
    add_return(db, 1, item_id=1, quantity=1)

    # IntegrityError, the parent: PostgreSQL 18 raises RestrictViolation here
    # and 16 raised ForeignKeyViolation. The savepoint keeps the test's own
    # transaction usable after the refusal.
    with pytest.raises(psycopg.errors.IntegrityError):
        with db.transaction():
            db.execute("DELETE FROM products WHERE id = 1")


def test_a_product_with_no_transactions_can_be_deleted(db):
    """Blocking must not mean nothing is ever deletable.

    Most products have never sold, and correcting a mistyped one has to stay
    possible.
    """
    add_product(db, 1, quantity_received=5)

    db.execute("DELETE FROM products WHERE id = 1")

    assert db.execute("SELECT COUNT(*) AS n FROM products").fetchone()["n"] == 0


@pytest.fixture
def totals(db):
    """Two products, three sales, one return, two payments.

    Every figure below was worked out by hand so the tests check arithmetic
    rather than agree with whatever the code happens to produce.

        received   5 + 10                      = 15
        sold       2 + 3 + 1                   = 6
        returned   1                           = 1
        available  15 - 6 - 1                  = 8
        revenue    2*15000 + 3*8000 + 1*1999   = 55999
        partner    2*7000  + 3*2500 + 1*800    = 22300
        profit     55999 - 22300               = 33699
        paid       10000 + 5000                = 15000
        owing      22300 - 15000               = 7300
    """
    add_product(db, 1, quantity_received=5)
    add_product(db, 2, quantity_received=10)

    add_sale(db, 1, item_id=1, quantity=2,
             sale_price_cents=15000, partner_share_cents=7000)
    add_sale(db, 2, item_id=2, quantity=3,
             sale_price_cents=8000, partner_share_cents=2500)
    add_sale(db, 3, item_id=2, quantity=1,
             sale_price_cents=1999, partner_share_cents=800)

    add_return(db, 1, item_id=1, quantity=1)

    add_payment(db, 1, 10000)
    add_payment(db, 2, 5000)

    return psells.dashboard_totals(db)


def test_dashboard_quantities(totals):
    assert totals["total_received"] == 15
    assert totals["total_sold"] == 6
    assert totals["total_available"] == 8
    assert totals["total_returned"] == 1


def test_dashboard_revenue(totals):
    assert totals["total_revenue"] == 55999


def test_dashboard_partner_share_earned(totals):
    assert totals["total_partner_share"] == 22300


def test_dashboard_profit(totals):
    assert totals["total_profit"] == 33699


def test_dashboard_total_paid(totals):
    assert totals["total_paid"] == 15000


def test_dashboard_balance_owing(totals):
    assert totals["balance_owing"] == 7300


def test_dashboard_on_an_empty_database(db):
    """SUM over no rows is NULL, not zero.

    Without COALESCE in every one of those queries, this raises rather than
    returning zeros, and it would do so on a fresh database with no returns
    recorded, which is the state the real one was in after the migration.
    """
    empty = psells.dashboard_totals(db)

    assert empty["total_received"] == 0
    assert empty["total_returned"] == 0
    assert empty["total_revenue"] == 0
    assert empty["total_available"] == 0
    assert empty["balance_owing"] == 0


# create_sale -----------------------------------------------------------------
#
# The whole of recording a sale with none of the asking. record_sale drives it
# from a keyboard and the API drives it from a request body, so the rules below
# are the only thing standing between a bad request and a bad row. Several of
# these cannot happen through the CLI at all, because a prompt refuses them
# first, and those are exactly the ones worth having.

def sale_count(connection):
    return connection.execute("SELECT COUNT(*) AS n FROM sales").fetchone()["n"]


def test_create_sale_stores_the_row_and_returns_the_cut(db, partner_rate):
    add_product(db, 1, quantity_received=10)

    partner_cut = psells.create_sale(db, 1, 2, 8999, "2026-09-14")

    sale = db.execute("SELECT * FROM sales").fetchone()

    assert partner_cut == 4000
    assert sale["item_id"] == 1
    assert sale["quantity"] == 2
    assert sale["sale_price_cents"] == 8999
    assert sale["partner_share_cents"] == 4000
    assert sale["date"] == date(2026, 9, 14)
    assert stock(db, 1)["quantity_available"] == 8


def test_create_sale_refuses_an_unknown_product(db, partner_rate):
    with pytest.raises(psells.SaleError, match="No product with id 99"):
        psells.create_sale(db, 99, 1, 100, "2026-09-14")

    assert sale_count(db) == 0


def test_create_sale_refuses_a_quantity_below_one(db, partner_rate):
    add_product(db, 1, quantity_received=10)

    with pytest.raises(psells.SaleError, match="at least 1"):
        psells.create_sale(db, 1, 0, 100, "2026-09-14")

    assert sale_count(db) == 0


def test_create_sale_refuses_more_than_is_available(db, partner_rate):
    add_product(db, 1, quantity_received=3)

    with pytest.raises(psells.SaleError, match="Only 3 available"):
        psells.create_sale(db, 1, 4, 100, "2026-09-14")

    assert sale_count(db) == 0


def test_create_sale_refuses_a_sold_out_product(db, partner_rate):
    add_product(db, 1, quantity_received=2)
    add_sale(db, 1, item_id=1, quantity=2)

    with pytest.raises(psells.SaleError, match="no stock available"):
        psells.create_sale(db, 1, 1, 100, "2026-09-14")

    assert sale_count(db) == 1


def test_create_sale_refuses_a_negative_price(db, partner_rate):
    add_product(db, 1, quantity_received=10)

    with pytest.raises(psells.SaleError, match="cannot be negative"):
        psells.create_sale(db, 1, 1, -100, "2026-09-14")

    assert sale_count(db) == 0


def test_create_sale_refuses_a_date_that_does_not_exist(db, partner_rate):
    """The schema refuses this too, but not with a sentence anyone can act on.

    Caught here so the caller gets a message about its input rather than a
    constraint failure, which an API would otherwise report as a server error.
    """
    add_product(db, 1, quantity_received=10)

    with pytest.raises(psells.SaleError, match="not a date"):
        psells.create_sale(db, 1, 1, 100, "2026-02-30")

    assert sale_count(db) == 0


def test_create_sale_stores_a_date_written_without_leading_zeros(
        db, partner_rate):
    """strptime reads 2026-9-3, and it is a real date, so it is stored as that
    day. Under SQLite the schema checked text and accepted only 2026-09-03,
    which is why create_sale writes the date back zero-padded; the DATE column
    stores a day rather than characters, and this holds either way."""
    add_product(db, 1, quantity_received=5)

    psells.create_sale(db, 1, 1, 9000, "2026-9-3")

    stored = db.execute("SELECT date FROM sales").fetchone()["date"]

    assert stored == date(2026, 9, 3)


def test_create_sale_freezes_the_cut_at_the_moment_of_sale(db, partner_rate,
                                                           monkeypatch):
    add_product(db, 1, quantity_received=10)

    psells.create_sale(db, 1, 1, 8999, "2026-09-14")

    monkeypatch.setattr(psells, "default_partner_share_percent", lambda: 10.0)

    assert psells.create_sale(db, 1, 1, 8999, "2026-09-15") == 1000
    # A row is a dict, not a tuple, so read the column out of each.
    stored = [
        row["partner_share_cents"]
        for row in db.execute(
            "SELECT partner_share_cents FROM sales ORDER BY id"
        )
    ]

    assert stored == [4000, 1000]


# The whole of adding a product with none of the asking. add drives it from a
# keyboard and the web form will drive it from a request, so every rule is
# tested here once, directly, rather than through either of them.

def new_product(**overrides):
    """Arguments for an acceptable product on the default share."""
    values = {
        "category": "Shoes",
        "name": "Jordan 1 Chicago",
        "quantity_received": 10,
        "retail_discontinued": False,
        "retail_price_cents": 10000,
        "listed_price_cents": 9000,
        "condition": "Brand new",
        "notes": "boxed",
        "partner_share_mode": "default",
        "partner_share_percent": None,
        "partner_share_amount_cents": None,
    }
    values.update(overrides)

    return values


def refusal(db, **overrides):
    """The problems create_product raises, having checked nothing was stored."""
    with pytest.raises(psells.ProductError) as refused:
        psells.create_product(db, **new_product(**overrides))

    assert db.execute("SELECT COUNT(*) AS n FROM products").fetchone()["n"] == 0

    return refused.value.problems


def test_create_product_stores_every_field_and_returns_the_id(db):
    product_id = psells.create_product(db, **new_product())

    stored = dict(db.execute(
        "SELECT * FROM products WHERE id = %s", (product_id,)
    ).fetchone())

    today = db.execute("SELECT CURRENT_DATE AS d").fetchone()["d"]
    assert stored == {
        "id": product_id,
        "category": "Shoes",
        "name": "Jordan 1 Chicago",
        "quantity_received": 10,
        "retail_price_cents": 10000,
        "listed_price_cents": 9000,
        "retail_discontinued": 0,
        "partner_share_mode": "default",
        "partner_share_percent": None,
        "partner_share_amount_cents": None,
        "condition": "Brand new",
        "notes": "boxed",
        # Arrived today. Not listed: a new item is listed from its page once
        # it has its photos, which it needs.
        "marketplace_price_cents": None,
        "details": "",
        "on_instagram": False,
        "on_website": False,
        "arrived_on": today,
        "listed_on": None,
        "listed": False,
        "photos_required": True,
        "price_reviewed_on": None,
        "partner_cut_reviewed_on": None,
        "version": 1,
    }


def test_create_product_lets_the_database_choose_the_id(db):
    first = psells.create_product(db, **new_product())
    second = psells.create_product(db, **new_product(name="Jordan 4 Bred"))

    assert second == first + 1


def test_create_product_strips_the_text_it_stores(db):
    product_id = psells.create_product(db, **new_product(
        category="  Shoes ", name=" Jordan 1 ", condition=" Used ",
        notes="  boxed  ",
    ))

    stored = db.execute(
        "SELECT category, name, condition, notes FROM products WHERE id = %s",
        (product_id,)
    ).fetchone()

    assert tuple(stored.values()) == ("Shoes", "Jordan 1", "Used", "boxed")


def test_create_product_stores_a_custom_percentage(db):
    product_id = psells.create_product(db, **new_product(
        partner_share_mode="custom_percent", partner_share_percent=35.5,
    ))

    stored = db.execute(
        "SELECT partner_share_percent, partner_share_amount_cents "
        "FROM products WHERE id = %s", (product_id,)
    ).fetchone()

    assert tuple(stored.values()) == (35.5, None)


def test_create_product_stores_a_discontinued_product(db):
    product_id = psells.create_product(db, **new_product(
        retail_discontinued=True, retail_price_cents=0,
        partner_share_mode="custom_amount", partner_share_amount_cents=1250,
    ))

    stored = db.execute(
        "SELECT retail_discontinued, retail_price_cents, "
        "partner_share_mode, partner_share_amount_cents "
        "FROM products WHERE id = %s", (product_id,)
    ).fetchone()

    assert tuple(stored.values()) == (1, 0, "custom_amount", 1250)


def test_create_product_reports_every_problem_at_once(db):
    """Seven things wrong, seven sentences, one refusal, nothing stored."""
    problems = refusal(
        db,
        category=" ", name="", quantity_received=0, retail_price_cents=0,
        listed_price_cents=-1, condition="", partner_share_mode="bogus",
    )

    assert set(problems) == {
        "category", "name", "quantity_received", "retail_price",
        "listed_price", "condition", "partner_share_mode",
    }
    assert problems["category"] == "Category cannot be blank."


def test_a_product_error_is_a_value_error_that_reads_as_a_sentence(db):
    with pytest.raises(ValueError) as refused:
        psells.create_product(db, **new_product(name="", condition=""))

    assert str(refused.value) == (
        "Name cannot be blank. Condition cannot be blank."
    )


def test_a_quantity_must_be_a_whole_number_of_at_least_one(db):
    assert "quantity_received" in refusal(db, quantity_received=0)
    assert "quantity_received" in refusal(db, quantity_received=2.5)
    assert "quantity_received" in refusal(db, quantity_received=True)

    assert psells.create_product(db, **new_product(quantity_received=1))


def test_a_retail_price_must_be_at_least_one_cent(db):
    """Zero is reserved for products discontinued at retail."""
    assert refusal(db, retail_price_cents=0)["retail_price"] == (
        "Retail price must be at least $0.01."
    )

    assert psells.create_product(db, **new_product(retail_price_cents=1))


def test_a_listed_price_of_zero_is_allowed(db):
    assert psells.create_product(db, **new_product(listed_price_cents=0))


def test_a_discontinued_product_cannot_have_a_retail_price(db):
    problems = refusal(
        db, retail_discontinued=True, retail_price_cents=5000,
        partner_share_mode="custom_amount", partner_share_amount_cents=100,
    )

    assert set(problems) == {"retail_price"}


def test_a_discontinued_product_must_take_a_fixed_amount(db):
    problems = refusal(db, retail_discontinued=True, retail_price_cents=0)

    assert set(problems) == {"partner_share_mode"}


@pytest.mark.parametrize("percent", [-1, 100.5, float("nan"), float("inf"),
                                     True, None, "35"])
def test_a_percentage_outside_nought_to_a_hundred_is_refused(db, percent):
    """nan and infinity included: float() accepts both from text."""
    problems = refusal(db, partner_share_mode="custom_percent",
                       partner_share_percent=percent)

    assert set(problems) == {"partner_share_percent"}


@pytest.mark.parametrize("percent", [0, 100, 12.5])
def test_a_percentage_from_nought_to_a_hundred_is_accepted(db, percent):
    assert psells.create_product(db, **new_product(
        partner_share_mode="custom_percent", partner_share_percent=percent,
    ))


def test_a_fixed_amount_cannot_be_negative_but_can_be_zero(db):
    """Zero is accepted on purpose: open issue I9, still intentional."""
    problems = refusal(db, partner_share_mode="custom_amount",
                       partner_share_amount_cents=-1)

    assert set(problems) == {"partner_share_amount"}
    assert psells.create_product(db, **new_product(
        partner_share_mode="custom_amount", partner_share_amount_cents=0,
    ))


def test_a_mode_carries_only_its_own_value(db):
    """The shape the matrix constraint requires, refused in a sentence first."""
    assert set(refusal(db, partner_share_percent=40)) == {
        "partner_share_percent"}
    assert set(refusal(db, partner_share_amount_cents=500)) == {
        "partner_share_amount"}
    assert set(refusal(db, partner_share_mode="custom_percent",
                       partner_share_percent=40,
                       partner_share_amount_cents=500)) == {
        "partner_share_amount"}


def test_a_field_that_could_not_be_read_is_required(db):
    """None is what a caller parsing text passes for a field it could not
    read. product_problems skips it, create_product refuses it."""
    problems = refusal(db, name=None, quantity_received=None)

    assert problems == {
        "name": "This field is required.",
        "quantity_received": "This field is required.",
    }
    assert psells.product_problems(**{
        k: v for k, v in new_product(name=None).items() if k != "notes"
    }) == {}


# The whole of editing a product with none of the asking. Every field is
# given; the rules are create_product's plus the intake floor.

def stored_product(db, product_id=1):
    return dict(db.execute(
        "SELECT * FROM products WHERE id = %s", (product_id,)
    ).fetchone())


def edit_refusal(db, product_id=1, **overrides):
    """The problems update_product raises, having checked nothing changed."""
    before = stored_product(db, product_id)

    with pytest.raises(psells.ProductError) as refused:
        psells.update_product(db, product_id, **new_product(**overrides))

    assert stored_product(db, product_id) == before

    return refused.value.problems


def test_update_product_replaces_every_field(db):
    add_product(db, 1, quantity_received=5, name="Old name", notes="old")

    today = db.execute("SELECT CURRENT_DATE AS d").fetchone()["d"]
    psells.update_product(db, 1, **new_product(
        category="Hats", name="New name", quantity_received=8,
        retail_price_cents=5000, listed_price_cents=4500, condition="Used",
        notes="new", partner_share_mode="custom_percent",
        partner_share_percent=30.0,
    ))

    assert stored_product(db) == {
        "id": 1, "category": "Hats", "name": "New name",
        "quantity_received": 8, "retail_price_cents": 5000,
        "listed_price_cents": 4500, "retail_discontinued": 0,
        "partner_share_mode": "custom_percent", "partner_share_percent": 30.0,
        "partner_share_amount_cents": None, "condition": "Used",
        "notes": "new",
        # Listed from before the workflow, undated; an edit keeps both, and
        # the save counts.
        "marketplace_price_cents": None, "details": "", "on_instagram": False,
        "on_website": False,
        "arrived_on": today, "listed_on": None, "listed": True,
        "photos_required": False,
        # A listed item whose price changed: reviewed today.
        # A listed item whose price and partner cut changed: both reviewed.
        "price_reviewed_on": today, "partner_cut_reviewed_on": today,
        "version": 2,
    }


def test_update_product_leaves_other_products_alone(db):
    add_product(db, 1, quantity_received=5)
    add_product(db, 2, quantity_received=5, name="Untouched")
    before = stored_product(db, 2)

    psells.update_product(db, 1, **new_product(name="Changed"))

    assert stored_product(db, 2) == before


def test_notes_can_be_cleared(db):
    """Blank means cleared, which is what a form showing the notes means.
    The command line's edit still cannot do this: open issue I8."""
    add_product(db, 1, quantity_received=5, notes="boxed")

    psells.update_product(db, 1, **new_product(notes=""))

    assert stored_product(db)["notes"] == ""


def test_update_product_is_held_to_the_same_rules_as_create(db):
    add_product(db, 1, quantity_received=5)

    problems = edit_refusal(db, name="", listed_price_cents=-1,
                            partner_share_mode="bogus")

    assert set(problems) == {"name", "listed_price", "partner_share_mode"}


def test_the_intake_cannot_fall_below_what_has_already_gone(db):
    """Four sold and one returned: five units have left the intake."""
    add_product(db, 1, quantity_received=10)
    add_sale(db, 1, item_id=1, quantity=4)
    add_return(db, 1, item_id=1, quantity=1)

    assert edit_refusal(db, quantity_received=4) == {
        "quantity_received": "Quantity received cannot be less than 5, the "
                             "units already sold or returned.",
    }

    psells.update_product(db, 1, **new_product(quantity_received=5))

    assert stored_product(db)["quantity_received"] == 5


def test_the_intake_floor_is_still_one_when_nothing_has_gone(db):
    add_product(db, 1, quantity_received=10)

    assert set(edit_refusal(db, quantity_received=0)) == {"quantity_received"}


def test_going_discontinued_needs_a_fixed_amount(db):
    add_product(db, 1, quantity_received=5)

    assert set(edit_refusal(db, retail_discontinued=True,
                            retail_price_cents=0)) == {"partner_share_mode"}

    psells.update_product(db, 1, **new_product(
        retail_discontinued=True, retail_price_cents=0,
        partner_share_mode="custom_amount", partner_share_amount_cents=700,
    ))

    assert stored_product(db)["retail_discontinued"] == 1


def test_coming_back_to_retail_needs_a_retail_price(db):
    add_product(db, 1, quantity_received=5, retail_price_cents=0,
                retail_discontinued=1, partner_share_mode="custom_amount",
                partner_share_amount_cents=700)

    assert set(edit_refusal(db, retail_price_cents=0)) == {"retail_price"}


def test_an_edit_never_rewrites_a_sale(db):
    """The cut frozen onto a sale stays, and so does every dashboard figure
    built from sales, whatever the product's partner share becomes."""
    add_product(db, 1, quantity_received=5)
    add_sale(db, 1, item_id=1, quantity=2, sale_price_cents=9000,
             partner_share_cents=3500)
    sale_before = dict(db.execute("SELECT * FROM sales").fetchone())
    totals_before = psells.dashboard_totals(db)

    psells.update_product(db, 1, **new_product(
        quantity_received=5, partner_share_mode="custom_amount",
        partner_share_amount_cents=100, listed_price_cents=1,
    ))

    assert dict(db.execute("SELECT * FROM sales").fetchone()) == sale_before
    assert psells.dashboard_totals(db) == totals_before


def test_editing_a_product_that_does_not_exist(db):
    with pytest.raises(psells.ProductNotFound):
        psells.update_product(db, 99, **new_product())


def test_update_product_strips_the_text_it_stores(db):
    add_product(db, 1, quantity_received=5)

    psells.update_product(db, 1, **new_product(name="  Spaced  ",
                                                notes=" n "))

    assert stored_product(db)["name"] == "Spaced"
    assert stored_product(db)["notes"] == "n"


# A product from a form's text. Everything arrives as a string, and a field
# left empty arrives as "". These test the reading; the rules themselves are
# create_product's, tested above.

def form_text(**overrides):
    """A form as a browser sends it, for an acceptable default-share product."""
    fields = {
        "category": "Shoes",
        "name": "Jordan 1 Chicago",
        "quantity_received": "10",
        "retail_discontinued": "",
        "retail_price": "100.00",
        "listed_price": "90.00",
        "condition": "Brand new",
        "notes": "",
        "partner_share_mode": "default",
        "partner_share_percent": "",
        "partner_share_amount": "",
    }
    fields.update(overrides)

    return fields


def text_refusal(db, **overrides):
    with pytest.raises(psells.ProductError) as refused:
        psells.create_product_from_text(db, form_text(**overrides))

    assert db.execute("SELECT COUNT(*) AS n FROM products").fetchone()["n"] == 0

    return refused.value.problems


def test_a_product_is_read_from_text_and_stored_in_cents(db):
    product_id = psells.create_product_from_text(db, form_text())

    stored = db.execute(
        "SELECT quantity_received, retail_price_cents, listed_price_cents "
        "FROM products WHERE id = %s", (product_id,)
    ).fetchone()

    assert tuple(stored.values()) == (10, 10000, 9000)


def test_every_field_left_empty_is_reported_at_once(db):
    problems = text_refusal(db, **{key: "" for key in form_text()})

    # The condition, the retail price, the listed price and the Marketplace
    # price may wait: an item arrives before it is researched.
    assert problems == {
        "category": "Category cannot be blank.",
        "name": "Name cannot be blank.",
        "quantity_received": "This field is required.",
        "partner_share_mode": "This field is required.",
    }


def test_spaces_alone_count_as_empty(db):
    problems = text_refusal(db, name="   ", quantity_received="  ")

    assert problems["name"] == "Name cannot be blank."
    assert problems["quantity_received"] == "This field is required."


def test_money_that_is_not_an_amount_gets_the_command_lines_sentence(db):
    problems = text_refusal(db, listed_price="9O.00", retail_price="12.345")

    assert problems == {
        "listed_price": psells.MONEY_TEXT_PROBLEM,
        "retail_price": psells.MONEY_TEXT_PROBLEM,
    }


def test_a_quantity_must_be_written_as_a_whole_number(db):
    assert text_refusal(db, quantity_received="2.5") == {
        "quantity_received":
            "Quantity received must be a whole number, at least 1.",
    }


def test_what_cannot_be_read_and_what_breaks_a_rule_come_together(db):
    """A blank name is a rule; a price of abc cannot be read. One refusal."""
    problems = text_refusal(db, name="", listed_price="abc",
                            quantity_received="0")

    assert set(problems) == {"name", "listed_price", "quantity_received"}


def test_the_discontinued_box_is_ticked_or_not_and_nothing_else(db):
    assert set(text_refusal(db, retail_discontinued="maybe")) == {
        "retail_discontinued"}


def test_a_discontinued_product_ignores_the_retail_price_typed(db):
    """Zero by definition, and the command line never asks for it."""
    product_id = psells.create_product_from_text(db, form_text(
        retail_discontinued="yes", retail_price="100.00",
        partner_share_mode="custom_amount", partner_share_amount="12.50",
    ))

    stored = db.execute(
        "SELECT retail_discontinued, retail_price_cents, "
        "partner_share_amount_cents FROM products WHERE id = %s", (product_id,)
    ).fetchone()

    assert tuple(stored.values()) == (1, 0, 1250)


def test_a_value_for_a_mode_not_chosen_is_ignored(db):
    product_id = psells.create_product_from_text(db, form_text(
        partner_share_percent="35", partner_share_amount="5.00",
    ))

    stored = db.execute(
        "SELECT partner_share_percent, partner_share_amount_cents "
        "FROM products WHERE id = %s", (product_id,)
    ).fetchone()

    assert tuple(stored.values()) == (None, None)


def test_the_chosen_modes_value_is_required(db):
    assert text_refusal(db, partner_share_mode="custom_percent") == {
        "partner_share_percent": "This field is required."}
    assert text_refusal(db, partner_share_mode="custom_amount") == {
        "partner_share_amount": "This field is required."}


@pytest.mark.parametrize("text", ["abc", "nan", "inf", "150", "-1"])
def test_a_percentage_typed_badly_is_refused(db, text):
    problems = text_refusal(db, partner_share_mode="custom_percent",
                            partner_share_percent=text)

    assert problems == {"partner_share_percent":
                        "Partner share percentage must be a number from 0 to 100."}


def test_a_fixed_amount_is_read_as_money(db):
    assert text_refusal(db, partner_share_mode="custom_amount",
                        partner_share_amount="12.5.0") == {
        "partner_share_amount": psells.MONEY_TEXT_PROBLEM}


# An edit form's text, both ways.

@pytest.mark.parametrize("overrides", [
    {},
    {"partner_share_mode": "custom_percent", "partner_share_percent": 33.333333},
    {"partner_share_mode": "custom_percent", "partner_share_percent": 0.1},
    {"partner_share_mode": "custom_amount", "partner_share_amount_cents": 1},
    {"retail_discontinued": 1, "retail_price_cents": 0,
     "partner_share_mode": "custom_amount", "partner_share_amount_cents": 0},
    {"listed_price_cents": 0, "notes": ""},
])
def test_a_products_form_text_reads_back_as_the_product(db, overrides):
    """Opening the edit form and saving it unchanged must change nothing."""
    add_product(db, 1, quantity_received=10, **overrides)
    product = psells.all_products(db)[0]

    values, problems = psells.read_product_text(
        psells.product_form_text(product))

    assert problems == {}
    assert values == {
        key: bool(product[key]) if key == "retail_discontinued" else product[key]
        for key in values
    }


def test_update_product_from_text_reports_the_floor_with_the_rest(db):
    """A price that cannot be read, a blank name and a quantity below what
    has gone: all three in one refusal."""
    add_product(db, 1, quantity_received=10)
    add_sale(db, 1, item_id=1, quantity=6)

    with pytest.raises(psells.ProductError) as refused:
        psells.update_product_from_text(db, 1, form_text(
            name="", listed_price="abc", quantity_received="3"))

    assert set(refused.value.problems) == {"name", "listed_price",
                                           "quantity_received"}


def test_update_product_from_text_for_a_missing_product(db):
    with pytest.raises(psells.ProductNotFound):
        psells.update_product_from_text(db, 99, form_text(listed_price="x"))


# A sale from a form's text.

def test_a_sale_is_read_from_text(db, partner_rate):
    add_product(db, 1, quantity_received=5)

    cut = psells.create_sale_from_text(
        db, 1, {"quantity": " 2 ", "sale_price": "85.50", "date": "2026-9-3"})

    stored = db.execute("SELECT quantity, sale_price_cents, date, "
                        "partner_share_cents FROM sales").fetchone()

    assert tuple(stored.values()) == (2, 8550, date(2026, 9, 3), 4000)
    assert cut == 4000


def test_every_sale_field_left_empty_is_reported_at_once(db):
    """A blank date is not a problem: it means today."""
    with pytest.raises(psells.SaleInputError) as refused:
        psells.create_sale_from_text(db, 1, {})

    assert refused.value.problems == {
        "quantity": "This field is required.",
        "sale_price": "This field is required.",
    }


def test_a_sale_input_error_is_a_sale_error(db):
    """So a caller catching SaleError, as the API does, still catches it."""
    with pytest.raises(psells.SaleError):
        psells.create_sale_from_text(db, 1, {"quantity": "x"})


def test_input_problems_are_found_before_the_product_is_looked_up(db):
    """No product 99, but the text is wrong: the text is reported."""
    with pytest.raises(psells.SaleInputError):
        psells.create_sale_from_text(db, 99, {"quantity": "0",
                                              "sale_price": "1"})


# Formatting money -------------------------------------------------------------
#
# format_cents had no test of its own until Phase 03b. It was covered only
# through the strings the menu functions print, which meant the one thing it
# got wrong, sign placement, was pinned in a dashboard test rather than named
# here. A page renders far more money than the CLI ever printed.

def test_format_cents_renders_dollars_and_cents():
    assert psells.format_cents(1234) == "$12.34"


def test_format_cents_pads_the_cents():
    """9 cents is $0.09, not $0.9."""
    assert psells.format_cents(9) == "$0.09"


def test_format_cents_renders_zero():
    assert psells.format_cents(0) == "$0.00"


def test_format_cents_puts_the_minus_outside_the_dollar_sign():
    """-$3.00, not $-3.00. Balance owing goes negative on an overpayment."""
    assert psells.format_cents(-300) == "-$3.00"


def test_format_cents_handles_a_negative_part_of_a_dollar():
    assert psells.format_cents(-9) == "-$0.09"


def test_format_cents_can_leave_out_the_dollar_sign():
    """For an edit form: text parse_money reads back as the same cents."""
    assert psells.format_cents(1234, symbol=False) == "12.34"
    assert psells.format_cents(-9, symbol=False) == "-0.09"
    assert psells.parse_money(psells.format_cents(1234, symbol=False)) == 1234


def test_format_cents_groups_thousands_for_display():
    """$12,345.67 reads at a glance; $12345.67 has to be counted."""
    assert psells.format_cents(1234567) == "$12,345.67"
    assert psells.format_cents(99999) == "$999.99"
    assert psells.format_cents(100000) == "$1,000.00"
    assert psells.format_cents(-123456) == "-$1,234.56"


def test_format_cents_without_the_symbol_has_no_commas_either():
    """That text goes into an edit form's box, and parse_money reads neither
    a dollar sign nor a comma. Grouping it would break the round trip."""
    assert psells.format_cents(1234567, symbol=False) == "12345.67"
    assert psells.parse_money(psells.format_cents(1234567, symbol=False)) == 1234567


def test_format_cents_does_not_go_through_a_float():
    """A figure a float cannot hold exactly still renders exactly."""
    assert psells.format_cents(102030405060708090) == "$1,020,304,050,607,080.90"


# The whole of recording a return with none of the asking.

def returns_stored(db):
    return [dict(row) for row in db.execute("SELECT * FROM returns ORDER BY id")]


def test_create_return_stores_the_row_and_returns_its_id(db):
    add_product(db, 1, quantity_received=10)

    return_id = psells.create_return(db, 1, 2, "2026-09-14", " damaged box ")

    assert returns_stored(db) == [{"id": return_id, "date": date(2026, 9, 14),
                                   "item_id": 1, "quantity": 2,
                                   "notes": "damaged box"}]


def test_create_return_reduces_stock_and_leaves_the_intake(db):
    """Received 10, sold 3, returned 2: 5 remain, and 10 is still 10."""
    add_product(db, 1, quantity_received=10)
    add_sale(db, 1, item_id=1, quantity=3)

    psells.create_return(db, 1, 2, "2026-09-14", "")

    assert tuple(stock(db, 1).values()) == (3, 2, 5)
    assert db.execute("SELECT quantity_received FROM products").fetchone()["quantity_received"] == 10


def test_create_return_moves_only_the_stock_figures(db):
    """Money is from sales and payments; a return changes neither."""
    add_product(db, 1, quantity_received=10)
    add_sale(db, 1, item_id=1, quantity=3)
    before = psells.dashboard_totals(db)

    psells.create_return(db, 1, 2, "2026-09-14", "")
    after = psells.dashboard_totals(db)

    assert after["total_returned"] == before["total_returned"] + 2
    assert after["total_available"] == before["total_available"] - 2
    for key in ("total_received", "total_sold", "total_revenue", "total_profit",
                "total_partner_share", "total_paid", "balance_owing"):
        assert after[key] == before[key], key


def test_create_return_stores_the_date_zero_padded(db):
    add_product(db, 1, quantity_received=10)

    psells.create_return(db, 1, 1, "2026-9-3", "")

    assert returns_stored(db)[0]["date"] == date(2026, 9, 3)


@pytest.mark.parametrize("quantity, date_text, message", [
    (0, "2026-09-14", "Quantity must be at least 1."),
    (True, "2026-09-14", "Quantity must be at least 1."),
    (4, "2026-09-14", "Only 3 available, so 4 cannot be returned."),
    (1, "2026-02-30", "'2026-02-30' is not a date in YYYY-MM-DD form."),
])
def test_create_return_refuses_with_a_sentence(db, quantity, date_text,
                                               message):
    add_product(db, 1, quantity_received=3)

    with pytest.raises(psells.ReturnError) as refused:
        psells.create_return(db, 1, quantity, date_text, "")

    assert str(refused.value) == message
    assert returns_stored(db) == []


def test_create_return_refuses_a_product_with_no_stock(db):
    add_product(db, 1, quantity_received=2, name="Retired Diver")
    add_sale(db, 1, item_id=1, quantity=2)

    with pytest.raises(psells.ReturnError) as refused:
        psells.create_return(db, 1, 1, "2026-09-14", "")

    assert str(refused.value) == "Retired Diver has no stock available to return."


def test_create_return_for_a_product_that_does_not_exist(db):
    with pytest.raises(psells.ProductNotFound):
        psells.create_return(db, 99, 1, "2026-09-14", "")


# The whole of recording a payment with none of the asking.

def payments_stored(db):
    return [dict(row) for row in db.execute("SELECT * FROM payments ORDER BY id")]


def test_create_payment_stores_the_row_and_returns_its_id(db):
    payment_id = psells.create_payment(db, 15000, "2026-9-14", " e-transfer ")

    assert payments_stored(db) == [{"id": payment_id, "date": date(2026, 9, 14),
                                    "amount_cents": 15000,
                                    "notes": "e-transfer"}]


def test_a_payment_moves_only_paid_and_the_balance(db):
    """Balance owing is partner share earned minus paid, and nothing else."""
    add_product(db, 1, quantity_received=10)
    add_sale(db, 1, item_id=1, quantity=2, sale_price_cents=9000,
             partner_share_cents=3500)
    before = psells.dashboard_totals(db)

    psells.create_payment(db, 5000, "2026-09-14", "")
    after = psells.dashboard_totals(db)

    assert after["total_paid"] == before["total_paid"] + 5000
    assert after["balance_owing"] == before["balance_owing"] - 5000
    for key in before:
        if key not in ("total_paid", "balance_owing"):
            assert after[key] == before[key], key


def test_a_payment_of_zero_is_accepted(db):
    """Deliberate, as on the command line."""
    psells.create_payment(db, 0, "2026-09-14", "")

    assert payments_stored(db)[0]["amount_cents"] == 0


@pytest.mark.parametrize("amount, date_text, message", [
    (-1, "2026-09-14", "Amount cannot be negative."),
    (12.5, "2026-09-14", "Amount cannot be negative."),
    (True, "2026-09-14", "Amount cannot be negative."),
    (100, "2026-13-01", "'2026-13-01' is not a date in YYYY-MM-DD form."),
])
def test_create_payment_refuses_with_a_sentence(db, amount, date_text,
                                                message):
    with pytest.raises(psells.PaymentError) as refused:
        psells.create_payment(db, amount, date_text, "")

    assert str(refused.value) == message
    assert payments_stored(db) == []


def test_create_payment_from_text_reports_every_problem_at_once(db):
    with pytest.raises(psells.PaymentInputError) as refused:
        psells.create_payment_from_text(db, {"amount": "abc",
                                             "date": "2026-02-30"})

    assert refused.value.problems == {
        "amount": psells.MONEY_TEXT_PROBLEM,
        "date": "Please enter a valid date in YYYY-MM-DD format.",
    }
    assert isinstance(refused.value, psells.PaymentError)


def test_all_payments_are_listed_oldest_first(db):
    psells.create_payment(db, 100, "2026-09-14", "b")
    psells.create_payment(db, 200, "2026-09-01", "a")

    assert [p["amount_cents"] for p in psells.all_payments(db)] == [100, 200]


# Deleting a product with none of the asking.

def products_left(db):
    return [row["id"] for row in db.execute("SELECT id FROM products ORDER BY id")]


def test_a_product_with_no_history_has_no_blocker_and_is_deleted(db):
    add_product(db, 1, quantity_received=5)
    add_product(db, 2, quantity_received=5)

    assert psells.deletion_blocker(db, 1) is None

    psells.delete_product(db, 1)

    assert products_left(db) == [2]


def test_a_deleted_products_id_is_never_given_to_the_next_one(db):
    """The id-reuse limitation recorded in Phase 03b, closed by the move to
    PostgreSQL. Under SQLite, deleting the newest product freed its id, and a
    browser tab left open on its edit form would post to whichever product was
    added next. A sequence never hands out the same id twice."""
    deleted = psells.create_product(db, **new_product(name="Added by mistake"))
    psells.delete_product(db, deleted)

    added_next = psells.create_product(db, **new_product(name="Added next"))

    assert added_next != deleted
    assert added_next > deleted


@pytest.mark.parametrize("sales, returns, sentence", [
    (1, 0, "This item has 1 sale recorded against it."),
    (2, 0, "This item has 2 sales recorded against it."),
    (0, 1, "This item has 1 return recorded against it."),
    (2, 3, "This item has 2 sales and 3 returns recorded against it."),
])
def test_history_blocks_the_delete_with_a_sentence(db, sales, returns,
                                                   sentence):
    add_product(db, 1, quantity_received=10)
    for n in range(sales):
        add_sale(db, n + 1, item_id=1, quantity=1)
    for n in range(returns):
        add_return(db, n + 1, item_id=1, quantity=1)

    assert psells.deletion_blocker(db, 1) == sentence

    with pytest.raises(psells.DeleteRefused) as refused:
        psells.delete_product(db, 1)

    assert str(refused.value) == sentence
    assert products_left(db) == [1]


def test_deleting_a_product_that_does_not_exist(db):
    with pytest.raises(psells.ProductNotFound):
        psells.delete_product(db, 99)


def test_when_the_database_still_refuses_it_is_a_sentence(db):
    """Something points at the product that deletion_blocker does not know
    about: here, a table added for the test. The database refuses, and that
    arrives as DeleteRefused, not as an IntegrityError.

    Nothing is committed. Under SQLite it had to be: a refused write inside
    `with connection:` rolled back everything uncommitted, the product this
    test had just inserted included. The application's write is now a
    connection.transaction() block, which on the test's connection is a
    savepoint, so the refusal undoes only the delete it refused. A commit here
    would leave the product and the table behind for every test after it.
    """
    add_product(db, 1, quantity_received=5)
    db.execute("CREATE TABLE notes_elsewhere (item_id INTEGER NOT NULL "
               "REFERENCES products(id) ON DELETE RESTRICT)")
    db.execute("INSERT INTO notes_elsewhere VALUES (1)")

    assert psells.deletion_blocker(db, 1) is None

    with pytest.raises(psells.DeleteRefused) as refused:
        psells.delete_product(db, 1)

    assert "The database refused the deletion." in str(refused.value)
    assert products_left(db) == [1]


# Where the data lives --------------------------------------------------------

def test_the_default_paths_sit_beside_psells_not_beside_the_shell(monkeypatch):
    """An absolute path under the project, whatever directory anybody is in."""
    monkeypatch.delenv("PSELLS_CONFIG", raising=False)

    path = psells.path_from_environment("PSELLS_CONFIG", "data", "config.json")

    assert os.path.isabs(path)
    assert path == os.path.join(psells.PROJECT_DIR, "data", "config.json")


def test_the_environment_overrides_the_default(monkeypatch):
    monkeypatch.setenv("PSELLS_CONFIG", "/config/config.json")

    assert psells.path_from_environment(
        "PSELLS_CONFIG", "data", "config.json"
    ) == "/config/config.json"


def test_an_empty_variable_counts_as_unset(monkeypatch):
    """PSELLS_CONFIG= means use the default, not open the file named "".

    Exporting a variable as empty is a normal way to say "never mind", and
    os.environ.get would otherwise hand back the empty string as a real answer.
    """
    monkeypatch.setenv("PSELLS_CONFIG", "")

    assert psells.path_from_environment(
        "PSELLS_CONFIG", "data", "config.json"
    ) == os.path.join(psells.PROJECT_DIR, "data", "config.json")


# The workflow: lists, stages, an unknown payout -------------------------------------

def view_row(db, product_id=1):
    return db.execute("SELECT * FROM products_view WHERE id = %s",
                      (product_id,)).fetchone()


def test_a_new_product_must_choose_its_category_and_condition_from_the_lists(db):
    with pytest.raises(psells.ProductError) as error:
        psells.create_product(db, **new_product(category="Shose", condition="Mint"))

    assert error.value.problems == {
        "category": "Choose a category from the list.",
        "condition": "Choose a condition from the list.",
    }


def test_a_hidden_category_is_not_offered_but_a_product_keeps_it(db):
    add_product(db, 1, quantity_received=2, category="Hats")
    db.execute("UPDATE categories SET hidden = true WHERE name = 'Hats'")

    with pytest.raises(psells.ProductError) as error:
        psells.create_product(db, **new_product(category="Hats"))
    assert error.value.problems == {"category": "Choose a category from the list."}

    # The product already under it may be saved with it unchanged.
    psells.update_product(db, 1, **new_product(category="Hats", name="Kept"))
    assert view_row(db)["category"] == "Hats"
    assert "Hats" not in psells.categories(db)
    assert "Hats" in psells.categories(db, include_hidden=True)


def test_the_conditions_are_read_best_first(db):
    assert psells.conditions(db) == ["Brand new", "Open box", "Like new", "Used",
                                     "Damaged"]


def test_a_percentage_payout_is_unknown_until_there_is_a_retail_price(monkeypatch):
    monkeypatch.setattr(psells, "default_partner_share_percent", lambda: 40.0)

    for mode, percent in (("default", None), ("custom_percent", 30.0)):
        item = {"partner_share_mode": mode, "partner_share_percent": percent,
                "retail_price_cents": None}
        assert psells.partner_share_for(item) is None, mode
    # A fixed amount needs no retail price.
    assert psells.partner_share_for({
        "partner_share_mode": "custom_amount", "partner_share_amount_cents": 700,
        "retail_price_cents": None}) == 700


def test_an_item_without_a_payout_cannot_be_sold(db, partner_rate):
    add_product(db, 1, quantity_received=2, retail_price_cents=None,
                listed_price_cents=None, condition=None)

    with pytest.raises(psells.SaleError, match="partner share is unknown"):
        psells.create_sale(db, 1, 1, 5000, "2026-10-18")
    assert db.execute("SELECT count(*) AS n FROM sales").fetchone()["n"] == 0


NEW_ITEM = {"photos_required": True, "listed": False}


def test_ticking_listed_dates_the_listing_and_unticking_clears_it(db,
                                                                  partner_rate):
    add_product(db, 1, quantity_received=2, marketplace_price_cents=8000,
                **NEW_ITEM)
    db.execute("INSERT INTO photos (product_id, file_name) VALUES (1, 'a.jpg')")
    today = psells.today(db)
    assert view_row(db)["listed_on"] is None

    psells.update_product(db, 1, **new_product(listed=True))
    assert (view_row(db)["listed"], view_row(db)["listed_on"]) == (True, today)

    # Saved again while listed: the date stays.
    db.execute("UPDATE products SET listed_on = '2026-01-01'")
    psells.update_product(db, 1, **new_product(listed_price_cents=8000))
    assert view_row(db)["listed_on"] == date(2026, 1, 1)

    # Taken down: back to Ready to list, the date gone; posted again, today.
    psells.update_product(db, 1, **new_product(listed=False))
    assert (view_row(db)["listed"], view_row(db)["listed_on"]) == (False, None)
    psells.update_product(db, 1, **new_product(listed=True))
    assert view_row(db)["listed_on"] == today


def test_listed_is_ticked_only_once_nothing_is_missing(db, partner_rate):
    add_product(db, 1, quantity_received=2, listed_price_cents=None,
                marketplace_price_cents=None, **NEW_ITEM)

    with pytest.raises(psells.ProductError) as refused:
        psells.update_product(db, 1, **new_product(listed_price_cents=None,
                                                   listed=True))

    assert refused.value.problems["listed"] == (
        "Tick Listed once the item has everything: it still needs "
        "price and photos.")
    assert view_row(db)["listed"] is False


def test_listed_waits_for_the_photos_of_an_item_that_needs_them(db, partner_rate):
    add_product(db, 1, quantity_received=2, marketplace_price_cents=8000,
                **NEW_ITEM)

    with pytest.raises(psells.ProductError, match="it still needs photos"):
        psells.update_product(db, 1, **new_product(listed=True))

    db.execute("INSERT INTO photos (product_id, file_name) VALUES (1, 'a.jpg')")
    psells.update_product(db, 1, **new_product(listed=True))
    assert view_row(db)["listed"] is True


def test_a_listed_item_keeps_its_listed_price(db, partner_rate):
    add_product(db, 1, quantity_received=2)  # listed, from before

    with pytest.raises(psells.ProductError) as refused:
        psells.update_product(db, 1, **new_product(listed_price_cents=None))

    assert refused.value.problems["listed"].startswith(
        "A listed item needs its price.")


def test_an_item_listed_before_is_never_refused_for_what_it_lacks(db,
                                                                  partner_rate):
    # The products from before have no Marketplace price, and are listed.
    add_product(db, 1, quantity_received=2)

    psells.update_product(db, 1, **new_product(name="Renamed"))

    assert (view_row(db)["name"], view_row(db)["listed"]) == ("Renamed", True)


def test_the_database_refuses_a_listing_without_a_price_or_a_stray_date(db):
    add_product(db, 1, quantity_received=2, listed_price_cents=None, **NEW_ITEM)

    for change in ("listed = true", "listed_on = CURRENT_DATE"):
        with pytest.raises(psycopg.errors.CheckViolation):
            with db.transaction():
                db.execute(f"UPDATE products SET {change}")


def test_every_save_raises_the_version(db):
    add_product(db, 1, quantity_received=2)

    psells.update_product(db, 1, **new_product())
    psells.update_product(db, 1, **new_product())

    assert view_row(db)["version"] == 3


@pytest.mark.parametrize("fields, has_photo, stage", [
    # Anything missing: In progress, photos or not.
    ({"condition": None, "retail_price_cents": None, "listed_price_cents": None},
     False, "In progress"),
    ({"listed_price_cents": None, "marketplace_price_cents": 8000}, True,
     "In progress"),
    # Everything but its photos; the Marketplace price is optional (27
    # November 2026).
    ({}, False, "Needs photos"),
    # Everything.
    ({}, True, "Ready to list"),
    ({"marketplace_price_cents": 8000}, True, "Ready to list"),
    # Listed is the tick, whatever else.
    ({"listed": True}, False, "Listed"),
])
def test_the_stage_follows_the_information_the_photos_and_the_tick(
        db, partner_rate, fields, has_photo, stage):
    add_product(db, 1, quantity_received=2, **{**NEW_ITEM, **fields})

    assert psells.product_stage(view_row(db), has_photo) == stage


def test_an_item_from_before_needs_no_photos(db, partner_rate):
    add_product(db, 1, quantity_received=2, marketplace_price_cents=8000,
                listed=False, photos_required=False)

    assert psells.product_stage(view_row(db), False) == "Ready to list"


def test_an_item_with_nothing_left_is_sold_or_returned(db, partner_rate):
    add_product(db, 1, quantity_received=1)
    add_sale(db, 1, 1, 1)
    add_product(db, 2, quantity_received=1)
    add_return(db, 1, 2, 1)

    assert psells.product_stage(view_row(db, 1), False) == "Sold"
    assert psells.product_stage(view_row(db, 2), False) == "Returned"


@pytest.mark.parametrize("fields, missing", [
    ({}, []),
    ({"condition": None}, ["condition"]),
    # A missing retail price is said once, not again as the unknown cut.
    ({"retail_price_cents": None}, ["retail"]),
    ({"partner_share_mode": "custom_amount",
      "partner_share_amount_cents": None}, ["partner share"]),
    ({"listed_price_cents": None}, ["price"]),
    # Optional since 27 November 2026.
    ({"marketplace_price_cents": None}, []),
    # Discontinued at retail, with its fixed payout, lacks nothing.
    ({"retail_price_cents": 0, "retail_discontinued": 1,
      "partner_share_mode": "custom_amount", "partner_share_amount_cents": 900},
     []),
])
def test_missing_information_names_what_an_item_still_needs(partner_rate,
                                                            fields, missing):
    product = {"condition": "Brand new", "retail_price_cents": 10000,
               "retail_discontinued": 0, "partner_share_mode": "default",
               "partner_share_percent": None, "partner_share_amount_cents": None,
               "marketplace_price_cents": 8000, "listed_price_cents": 9000}
    product.update(fields)

    assert psells.missing_information(product) == missing


# Settings: the lists and the templates ----------------------------------------------

def entries(db, kind):
    return [(row["name"], row["hidden"], row["products"])
            for row in psells.list_entries(db, kind)]


def test_a_list_shows_every_value_with_how_many_products_have_it(db):
    add_product(db, 1, quantity_received=2, category="Hats")
    add_product(db, 2, quantity_received=2, category="Hats", condition="Used")
    db.execute("UPDATE categories SET hidden = true WHERE name = 'Bags'")

    categories = entries(db, "category")
    assert ("Hats", False, 2) in categories
    assert ("Bags", True, 0) in categories
    assert [name for name, _, _ in categories] == psells.categories(
        db, include_hidden=True)
    assert entries(db, "condition") == [
        ("Brand new", False, 1), ("Open box", False, 0), ("Like new", False, 0),
        ("Used", False, 1), ("Damaged", False, 0)]


def test_an_added_value_is_offered_and_a_new_condition_goes_last(db):
    assert psells.add_list_entry(db, "category", "  Scarves ") == "Scarves"
    assert psells.add_list_entry(db, "condition", "For parts") == "For parts"

    assert "Scarves" in psells.categories(db)
    assert psells.conditions(db)[-1] == "For parts"


@pytest.mark.parametrize("text, sentence", [
    ("", "Category cannot be blank."),
    ("   ", "Category cannot be blank."),
    ("Hats", "There is already a category named Hats."),
    ("hats", "There is already a category named Hats."),
    (" HATS ", "There is already a category named Hats."),
])
def test_a_blank_or_existing_value_is_refused(db, text, sentence):
    with pytest.raises(psells.ListError) as error:
        psells.add_list_entry(db, "category", text)

    assert str(error.value) == sentence


def test_a_rename_reaches_every_product_and_its_sales_stay(db):
    add_product(db, 1, quantity_received=3, category="Hats")
    add_sale(db, 1, item_id=1, quantity=1)
    sale_before = db.execute("SELECT * FROM sales WHERE id = 1").fetchone()

    assert psells.rename_list_entry(db, "category", "Hats", " Caps ") == "Caps"

    assert view_row(db)["category"] == "Caps"
    assert "Hats" not in psells.categories(db, include_hidden=True)
    assert db.execute("SELECT * FROM sales WHERE id = 1").fetchone() == sale_before


def test_a_rename_may_change_its_own_capitals_but_not_take_another_name(db):
    assert psells.rename_list_entry(db, "category", "apples", "Apples") == "Apples"

    with pytest.raises(psells.ListError) as error:
        psells.rename_list_entry(db, "category", "Apples", "hats")
    assert str(error.value) == "There is already a category named Hats."

    with pytest.raises(psells.ListError) as error:
        psells.rename_list_entry(db, "category", "Mittens", "Gloves")
    assert str(error.value) == "There is no category named Mittens."


def test_hiding_and_showing_a_value(db):
    psells.set_list_entry_hidden(db, "condition", "Damaged", True)
    assert "Damaged" not in psells.conditions(db)

    psells.set_list_entry_hidden(db, "condition", "Damaged", False)
    assert psells.conditions(db)[-1] == "Damaged"


def test_only_a_value_no_product_has_can_be_deleted(db):
    add_product(db, 1, quantity_received=1, category="Hats")
    add_product(db, 2, quantity_received=1, category="Hats")

    with pytest.raises(psells.ListError) as error:
        psells.delete_list_entry(db, "category", "Hats")
    assert str(error.value) == (
        "2 products have Hats, so it cannot be deleted. Hide it instead.")

    psells.delete_list_entry(db, "category", "Bags")
    assert "Bags" not in psells.categories(db, include_hidden=True)


def test_a_template_is_saved_with_plain_line_breaks(db):
    psells.save_listing_template(db, "facebook",
                                 "{name}\r\nPrice: {price}\r\n{details}")

    assert psells.listing_templates(db) == {
        "facebook": "{name}\nPrice: {price}\n{details}", "instagram": ""}


@pytest.mark.parametrize("body, unknown", [
    ("{name} for {cost}", "{cost}"),
    ("{Name}", "{Name}"),
    ("{ name }", "{ name }"),
])
def test_a_template_with_a_placeholder_psells_cannot_fill_is_refused(
        db, body, unknown):
    with pytest.raises(psells.ListError) as error:
        psells.save_listing_template(db, "instagram", body)

    assert str(error.value) == (
        f"PSells cannot fill {unknown}. The placeholders are {{name}}, "
        "{price}, {retail}, {condition}, {details}.")
    assert psells.listing_templates(db)["instagram"] == ""


# An item that arrives before it is researched -------------------------------------

LIGHT = {"retail_price_cents": None, "listed_price_cents": None,
         "condition": None}


def test_an_item_arrives_with_only_its_category_name_and_quantity(db):
    product_id = psells.create_product_from_text(db, form_text(
        retail_price="", listed_price="", condition=""))

    row = view_row(db, product_id)
    assert (row["condition"], row["retail_price_cents"],
            row["listed_price_cents"], row["marketplace_price_cents"],
            row["details"]) == (None, None, None, None, "")
    assert psells.product_stage(row, False) == "In progress"


def test_research_typed_into_the_form_is_stored(db, partner_rate):
    product_id = psells.create_product_from_text(db, form_text(
        listed_price="", marketplace_price="85.50", details=" With box "))

    row = view_row(db, product_id)
    assert (row["marketplace_price_cents"], row["details"]) == (8550, "With box")
    # No listed price yet: still in progress.
    assert psells.product_stage(row, False) == "In progress"


def test_a_negative_marketplace_price_is_refused(db):
    assert text_refusal(db, marketplace_price="-5") == {
        "marketplace_price": "Marketplace price cannot be negative."}
    assert refusal(db, marketplace_price_cents=-1) == {
        "marketplace_price": "Marketplace price cannot be negative."}


def test_an_edit_that_does_not_name_the_research_keeps_it(db):
    # The terminal's edit does not ask for the Marketplace price or details
    # yet, so leaving them out must keep them, not empty them.
    add_product(db, 1, quantity_received=2, marketplace_price_cents=7000,
                details="With box")

    psells.update_product(db, 1, **new_product(name="Renamed"))

    row = view_row(db)
    assert (row["name"], row["marketplace_price_cents"], row["details"]) == (
        "Renamed", 7000, "With box")


def test_an_edit_can_empty_the_research_it_names(db):
    add_product(db, 1, quantity_received=2, marketplace_price_cents=7000,
                details="With box", listed=False)

    psells.update_product(db, 1, **new_product(**LIGHT),
                          marketplace_price_cents=None, details="")

    row = view_row(db)
    assert (row["condition"], row["retail_price_cents"],
            row["listed_price_cents"], row["marketplace_price_cents"],
            row["details"]) == (None, None, None, None, "")


def test_a_form_offers_a_products_own_hidden_value_and_no_other(db):
    add_product(db, 1, quantity_received=1, category="Hats", condition="Used")
    db.execute("UPDATE categories SET hidden = true WHERE name IN ('Hats', 'Bags')")
    db.execute("UPDATE conditions SET hidden = true WHERE name = 'Used'")

    new = psells.form_choices(db)
    edit = psells.form_choices(db, view_row(db))

    assert "Hats" not in new["category"] and "Used" not in new["condition"]
    assert "Hats" in edit["category"] and "Used" in edit["condition"]
    assert "Bags" not in edit["category"]


def test_the_terminal_prints_an_unresearched_item_without_failing(db, capsys,
                                                                 partner_rate):
    add_product(db, 1, quantity_received=1, **LIGHT)

    psells.print_product(view_row(db))

    printed = capsys.readouterr().out
    assert "Listed Price: Not yet" in printed
    assert "Partner Cut: Unknown" in printed
    assert "Condition: Not yet" in printed


def test_the_terminal_refuses_to_sell_before_asking_anything(db, capsys,
                                                            answers,
                                                            partner_rate):
    add_product(db, 1, quantity_received=1, **LIGHT)
    answers("Product 1")  # the product to sell, and nothing more

    psells.record_sale(db)

    assert "has no retail price yet" in capsys.readouterr().out
    assert db.execute("SELECT COUNT(*) AS n FROM sales").fetchone()["n"] == 0


def test_the_terminal_says_why_a_product_was_not_added(db, capsys, answers,
                                                       partner_rate):
    answers("Shose", "Boots", "1", "no", "100", "90", "Brand new", "",
            "default")

    psells.add(db)

    assert "Not added. Choose a category from the list." in capsys.readouterr().out
    assert db.execute("SELECT COUNT(*) AS n FROM products").fetchone()["n"] == 0


def test_the_terminal_edits_an_unresearched_item_keeping_its_blanks(db, capsys,
                                                                   answers,
                                                                   partner_rate):
    add_product(db, 1, quantity_received=2, marketplace_price_cents=5000, **LIGHT)
    before = view_row(db)
    # The product, then Enter at every question, then no change of share.
    answers("Product 1", "", "", "", "", "", "", "", "", "no")

    psells.edit(db)

    assert "Product updated successfully." in capsys.readouterr().out
    after = view_row(db)
    assert after.pop("version") == before.pop("version") + 1
    assert after == before


# Whether an item is worth listing ---------------------------------------------------

@pytest.mark.parametrize("content, expected", [
    ("{}", None),
    ('{"minimum_listing_profit_cents": 0}', 0),
    ('{"minimum_listing_profit_cents": 2500}', 2500),
])
def test_the_minimum_listing_profit_is_read_from_the_config_file(
        monkeypatch, tmp_path, content, expected):
    config = tmp_path / "config.json"
    config.write_text(content)
    monkeypatch.setattr(psells, "CONFIG_FILE", str(config))

    assert psells.minimum_listing_profit_cents() == expected


@pytest.mark.parametrize("value", ['"1500"', "15.5", "-1", "true"])
def test_a_minimum_that_is_not_whole_cents_is_refused(monkeypatch, tmp_path,
                                                      value):
    config = tmp_path / "config.json"
    config.write_text(f'{{"minimum_listing_profit_cents": {value}}}')
    monkeypatch.setattr(psells, "CONFIG_FILE", str(config))

    with pytest.raises(ValueError, match="minimum_listing_profit_cents"):
        psells.minimum_listing_profit_cents()


def worth(listed_price_cents, **overrides):
    """A default-mode item with a $100.00 retail price, so a 40 percent
    payout of $40.00, and a Marketplace price that no figure uses."""
    item = {"partner_share_mode": "default", "partner_share_percent": None,
            "partner_share_amount_cents": None, "retail_price_cents": 10000,
            "marketplace_price_cents": 99900,
            "listed_price_cents": listed_price_cents}
    item.update(overrides)
    return psells.listing_figures(item)


@pytest.mark.parametrize("listed, profit, flagged", [
    (6000, 2000, False),
    (5500, 1500, False),   # exactly the minimum is worth listing
    (5499, 1499, True),
    (3000, -1000, True),
])
def test_an_item_under_the_minimum_profit_is_not_worth_listing(
        partner_rate, listing_minimum, listed, profit, flagged):
    # The profit is at the listed price, not the Marketplace price.
    assert worth(listed) == {"payout": 4000, "profit": profit,
                                  "not_worth_listing": flagged}


def test_no_minimum_flags_nothing(monkeypatch, partner_rate):
    monkeypatch.setattr(psells, "minimum_listing_profit_cents", lambda: None)

    assert worth(100)["not_worth_listing"] is False


@pytest.mark.parametrize("listed, overrides", [
    (None, {}),                             # no listed price yet
    (5000, {"retail_price_cents": None}),   # no payout yet
])
def test_an_unknown_profit_is_never_flagged_and_reads_no_minimum(
        monkeypatch, partner_rate, listed, overrides):
    def unread():
        raise AssertionError("the minimum was read without a profit")
    monkeypatch.setattr(psells, "minimum_listing_profit_cents", unread)

    figures = worth(listed, **overrides)

    assert figures["profit"] is None
    assert figures["not_worth_listing"] is False


def test_a_fixed_payout_counts_without_a_retail_price(partner_rate,
                                                      listing_minimum):
    assert worth(2000, partner_share_mode="custom_amount",
                 partner_share_amount_cents=700, retail_price_cents=None) == {
        "payout": 700, "profit": 1300, "not_worth_listing": True}


# The pipeline: every item under its stage ------------------------------------------

def a_shop_at_every_stage(db):
    """One product per stage, plus a second In progress one, added newest
    first so id order is not insertion order. Product 3 has the photos."""
    unresearched = {"listed_price_cents": None, "retail_price_cents": None,
                    "condition": None, **NEW_ITEM}
    ready = {"marketplace_price_cents": 6000, **NEW_ITEM}
    add_product(db, 7, quantity_received=1, **unresearched)
    add_product(db, 6, quantity_received=1)
    add_return(db, 1, 6, 1)
    add_product(db, 5, quantity_received=1)
    add_sale(db, 1, 5, 1)
    add_product(db, 4, quantity_received=2)
    add_product(db, 3, quantity_received=1, **ready)
    db.execute("INSERT INTO photos (product_id, file_name) VALUES "
               "(3, 'a.jpg'), (3, 'b.jpg')")
    add_product(db, 2, quantity_received=1, **ready)
    add_product(db, 1, quantity_received=1, **unresearched)


def test_the_pipeline_puts_every_item_under_its_stage(db, partner_rate):
    a_shop_at_every_stage(db)

    groups = psells.pipeline(db)

    assert {stage: [product["id"] for product in products]
            for stage, products in groups.items()} == {
        "In progress": [1, 7], "Needs photos": [2], "Ready to list": [3],
        "Listed": [4], "Sold": [5], "Returned": [6]}
    assert list(groups) == list(psells.STAGES)
    assert psells.stage_counts(groups) == {
        "In progress": 2, "Needs photos": 1, "Ready to list": 1, "Listed": 1,
        "Sold": 1, "Returned": 1}


def test_each_item_is_at_the_stage_product_stage_gives(db, partner_rate):
    a_shop_at_every_stage(db)

    for stage, products in psells.pipeline(db).items():
        for product in products:
            assert psells.product_stage(product, product["id"] == 3) == stage


def test_an_empty_shop_has_every_stage_at_zero(db):
    assert psells.stage_counts(psells.pipeline(db)) == dict.fromkeys(
        psells.STAGES, 0)


# Two people editing one item -------------------------------------------------------

def test_a_save_from_an_older_version_is_refused_and_writes_nothing(db,
                                                                    partner_rate):
    add_product(db, 1, quantity_received=2, name="Boots")
    psells.update_product(db, 1, **new_product(name="Boots, size 9"),
                          expected_version=1)
    assert view_row(db)["version"] == 2

    with pytest.raises(psells.ChangedMeanwhile,
                       match="Someone changed this item since you opened it"):
        psells.update_product(db, 1, **new_product(name="Boots, black"),
                              expected_version=1)

    assert view_row(db)["name"] == "Boots, size 9"
    assert view_row(db)["version"] == 2


def test_a_save_without_a_version_is_not_checked(db, partner_rate):
    add_product(db, 1, quantity_received=2)
    psells.update_product(db, 1, **new_product(name="First"))

    psells.update_product(db, 1, **new_product(name="Second"))

    assert view_row(db)["name"] == "Second"


def test_a_missing_product_is_not_found_whatever_its_version(db):
    with pytest.raises(psells.ProductNotFound):
        psells.update_product(db, 9, **new_product(), expected_version=1)


def test_the_terminal_refuses_an_edit_someone_saved_over_meanwhile(
        db, capsys, monkeypatch, partner_rate):
    add_product(db, 1, quantity_received=2, name="Boots")
    replies = iter(["Boots", "", "", "", "", "", "", "", "", "no"])

    def reply(prompt=""):
        answer = next(replies)
        # While the terminal is asking, a page saves the same item.
        if prompt.startswith("Name"):
            psells.update_product(db, 1, **new_product(name="From the page"))
        return answer

    monkeypatch.setattr("builtins.input", reply)

    psells.edit(db)

    out = capsys.readouterr().out
    assert ("Someone changed this item since you opened it, so nothing was "
            "saved. Choose it again to see it as it is now.") in out
    assert "Product updated successfully." not in out
    assert view_row(db)["name"] == "From the page"


# The listing text ----------------------------------------------------------------

SEED_LIKE = ("{name}.\n\nRetail price: {retail}\nMy price: {price}\n\n"
             "Condition: {condition}.\n\n{details}\n\nPickup at the station.")


def listed(**overrides):
    product = {"name": "Kettle", "listed_price_cents": 4500,
               "retail_price_cents": 8999, "retail_discontinued": 0,
               "condition": "Open box", "details": "With its box",
               "quantity_available": 1, "on_instagram": False}
    product.update(overrides)
    return product


def test_every_placeholder_is_filled_and_the_lines_kept():
    assert psells.listing_text(listed(), SEED_LIKE) == (
        "Kettle.\n\nRetail price: $89.99\nMy price: $45.00\n\n"
        "Condition: Open box.\n\nWith its box\n\nPickup at the station.")


@pytest.mark.parametrize("overrides, gone", [
    ({"retail_price_cents": None}, "Retail price"),
    ({"retail_price_cents": 0, "retail_discontinued": 1}, "Retail price"),
    ({"condition": None}, "Condition"),
    ({"details": ""}, "With its box"),
    ({"details": "   "}, "With its box"),
])
def test_a_line_with_nothing_to_say_is_left_out(overrides, gone):
    text = psells.listing_text(listed(**overrides), SEED_LIKE)

    assert gone not in text
    assert "\n\n\n" not in text
    # No line of spaces left where the details were.
    assert [line for line in text.split("\n") if line and not line.strip()] == []
    assert text.startswith("Kettle.") and text.endswith("Pickup at the station.")


def test_details_over_several_lines_keep_them():
    text = psells.listing_text(listed(details="Box\nManual"), "{details}")

    assert text == "Box\nManual"


def test_more_than_one_in_stock_says_so_after_the_price():
    text = psells.listing_text(listed(quantity_available=3), SEED_LIKE)

    assert "My price: $45.00\nMultiple quantities available\n" in text
    assert text.count("Multiple quantities available") == 1


def test_more_than_one_in_stock_ends_a_listing_without_a_price_line():
    assert psells.listing_text(listed(quantity_available=2), "{name}") == (
        "Kettle\n\nMultiple quantities available")


def test_an_empty_template_makes_no_listing():
    assert psells.listing_text(listed(), "  \n ") == ""


def test_every_listed_item_is_on_facebook_and_instagram_once_ticked(db):
    psells.save_listing_template(db, "facebook", "FB {name}")
    psells.save_listing_template(db, "instagram", "IG {name}")

    assert psells.listings(db, listed(listed_price_cents=None)) == {}
    assert psells.listings(db, listed()) == {"facebook": "FB Kettle"}
    assert psells.listings(db, listed(on_instagram=True)) == {
        "facebook": "FB Kettle", "instagram": "IG Kettle"}


def test_the_instagram_tick_is_kept_by_an_edit_that_does_not_mention_it(
        db, partner_rate):
    add_product(db, 1, quantity_received=1, on_instagram=True)

    psells.update_product(db, 1, **new_product(name="Renamed"))

    assert view_row(db)["on_instagram"] is True


def test_a_new_product_is_off_the_website_until_ticked(db, partner_rate):
    plain = psells.create_product(db, **new_product())
    chosen = psells.create_product(db, **new_product(), on_website=True)

    found = {row["id"]: row["on_website"] for row in psells.all_products(db)}
    assert found == {plain: False, chosen: True}


def test_the_website_tick_is_kept_by_an_edit_that_does_not_mention_it(
        db, partner_rate):
    add_product(db, 1, quantity_received=1, on_website=True)

    psells.update_product(db, 1, **new_product(name="Renamed"))
    assert view_row(db)["on_website"] is True

    psells.update_product(db, 1, **new_product(), on_website=False)
    assert view_row(db)["on_website"] is False


def test_the_terminal_prints_the_research_and_listing_fields(capsys):
    psells.print_product({
        "id": 1, "name": "Kettle", "category": "Kitchen",
        "quantity_available": 1, "listed_price_cents": 4500,
        "marketplace_price_cents": 5000, "retail_discontinued": 0,
        "retail_price_cents": None, "partner_share_mode": "custom_amount",
        "partner_share_amount_cents": 700, "partner_share_percent": None,
        "condition": "Open box", "details": "With its box",
        "on_instagram": True, "on_website": True})

    printed = capsys.readouterr().out
    assert "Marketplace Price: $50.00" in printed
    assert "Details: With its box" in printed
    assert "On Instagram: Yes" in printed
    assert "On Website: Yes" in printed


def test_the_terminal_says_nothing_of_details_an_item_does_not_have(capsys):
    psells.print_product({
        "id": 1, "name": "Kettle", "category": "Kitchen",
        "quantity_available": 1, "listed_price_cents": None,
        "marketplace_price_cents": None, "retail_discontinued": 0,
        "retail_price_cents": None, "partner_share_mode": "custom_amount",
        "partner_share_amount_cents": 700, "partner_share_percent": None,
        "condition": None, "details": "", "on_instagram": False,
        "on_website": False})

    printed = capsys.readouterr().out
    assert "Marketplace Price: Not yet" in printed
    assert "Details" not in printed
    assert "On Instagram: No" in printed
    assert "On Website: No" in printed


# Stage dates: how long an item has waited ----------------------------------------

@pytest.mark.parametrize("content, expected", [
    ("{}", None),
    ('{"stale_listing_days": 1}', 1),
    ('{"stale_listing_days": 30}', 30),
])
def test_the_not_selling_limit_is_read_from_the_config_file(
        monkeypatch, tmp_path, content, expected):
    config = tmp_path / "config.json"
    config.write_text(content)
    monkeypatch.setattr(psells, "CONFIG_FILE", str(config))

    assert psells.stale_listing_days() == expected


@pytest.mark.parametrize("value", ['"30"', "0", "-1", "1.5", "true"])
def test_a_not_selling_limit_that_is_not_whole_days_is_refused(
        monkeypatch, tmp_path, value):
    config = tmp_path / "config.json"
    config.write_text(f'{{"stale_listing_days": {value}}}')
    monkeypatch.setattr(psells, "CONFIG_FILE", str(config))

    with pytest.raises(ValueError, match="stale_listing_days"):
        psells.stale_listing_days()


ON = date(2026, 10, 19)


def item(listed=True, arrived_on=date(2026, 9, 1), listed_on=date(2026, 9, 19)):
    return {"listed_price_cents": 9000, "listed": listed,
            "arrived_on": arrived_on, "listed_on": listed_on if listed else None}


@pytest.mark.parametrize("product, days", [
    (item(), 30),                                  # since it was listed
    (item(listed_on=None), None),                  # listed before PSells recorded it
    (item(listed_on=ON), 0),
])
def test_a_listed_item_waits_from_its_listing(stale_days, product, days):
    waited = psells.waiting(product, ON)

    assert waited["days"] == days
    assert waited["listed"] is True


@pytest.mark.parametrize("arrived_on", [date(2026, 9, 1), None])
def test_an_item_not_listed_has_not_started_waiting(stale_days, arrived_on):
    """Pierre, 8 December 2026: the wait starts when the item is listed, not
    when it arrives; an item still In progress, Needing photos or Ready to
    list has no days at all."""
    waited = psells.waiting(item(listed=False, arrived_on=arrived_on), ON)

    assert waited == {"days": None, "listed": False, "not_selling": False}


@pytest.mark.parametrize("listed_on, flagged", [
    (date(2026, 9, 19), True),    # 30 days: the limit itself
    (date(2026, 9, 20), False),   # 29 days
    (date(2026, 1, 1), True),
])
def test_a_listing_at_the_limit_or_past_it_is_not_selling(stale_days,
                                                          listed_on, flagged):
    assert psells.waiting(item(listed_on=listed_on), ON)["not_selling"] is flagged


def test_an_item_not_listed_is_never_not_selling_and_reads_no_limit(monkeypatch):
    def unread():
        raise AssertionError("the limit was read for an item it cannot apply to")
    monkeypatch.setattr(psells, "stale_listing_days", unread)

    assert psells.waiting(item(listed=False, arrived_on=date(2025, 1, 1)),
                          ON)["not_selling"] is False
    assert psells.waiting(item(listed_on=None), ON)["not_selling"] is False


def test_no_limit_flags_nothing(monkeypatch):
    monkeypatch.setattr(psells, "stale_listing_days", lambda: None)

    assert psells.waiting(item(listed_on=date(2020, 1, 1)), ON)["not_selling"] is False


def test_each_stage_puts_the_longest_waiting_first(db, partner_rate):
    unresearched = {"listed_price_cents": None, "retail_price_cents": None,
                    "condition": None}
    add_product(db, 1, quantity_received=1, arrived_on=date(2026, 10, 1),
                **unresearched)
    add_product(db, 2, quantity_received=1, arrived_on=date(2026, 9, 1),
                **unresearched)
    add_product(db, 3, quantity_received=1, arrived_on=None, **unresearched)
    add_product(db, 4, quantity_received=1, arrived_on=date(2026, 9, 1),
                **unresearched)
    add_product(db, 5, quantity_received=1, listed_on=date(2026, 10, 10))
    add_product(db, 6, quantity_received=1, listed_on=None)
    add_product(db, 7, quantity_received=1, arrived_on=date(2026, 10, 18),
                listed_on=date(2026, 9, 5))

    groups = psells.pipeline(db)

    assert [p["id"] for p in groups["In progress"]] == [3, 2, 4, 1]
    # A listed item waits from its listing, not its arrival.
    assert [p["id"] for p in groups["Listed"]] == [6, 7, 5]


def test_today_is_the_databases_date(db):
    assert psells.today(db) == db.execute(
        "SELECT CURRENT_DATE AS d").fetchone()["d"]


# Research links -----------------------------------------------------------------

def test_each_research_link_searches_the_items_name():
    links = psells.research_links({"name": "Boots & Laces 9/10 #1"})

    assert [site for site, _ in links] == [
        "Amazon", "Best Buy", "Walmart", "Facebook Marketplace"]
    assert links[0][1] == "https://www.amazon.ca/s?k=Boots+%26+Laces+9%2F10+%231"
    # Quoted whole: nothing in the name adds a parameter or leaves the search.
    for _, address in links:
        assert address.endswith("Boots+%26+Laces+9%2F10+%231")
        assert address.count("&") == 0 and address.count("#") == 0


# Price drops ---------------------------------------------------------------------

def drops(db):
    return [(d["product"]["id"], d["days"], d["break_even_cents"], d["room_cents"])
            for d in psells.price_drops(db)]


@pytest.mark.parametrize("content, expected", [
    ("{}", None),
    ('{"price_drop_minimum_room_cents": 0}', 0),
    ('{"price_drop_minimum_room_cents": 2000}', 2000),
])
def test_the_least_room_is_read_from_the_config_file(monkeypatch, tmp_path,
                                                     content, expected):
    config = tmp_path / "config.json"
    config.write_text(content)
    monkeypatch.setattr(psells, "CONFIG_FILE", str(config))

    assert psells.price_drop_minimum_room_cents() == expected


@pytest.mark.parametrize("value", ['"2000"', "20.5", "-1", "true"])
def test_a_least_room_that_is_not_whole_cents_is_refused(monkeypatch, tmp_path,
                                                         value):
    config = tmp_path / "config.json"
    config.write_text(f'{{"price_drop_minimum_room_cents": {value}}}')
    monkeypatch.setattr(psells, "CONFIG_FILE", str(config))

    with pytest.raises(ValueError, match="price_drop_minimum_room_cents"):
        psells.price_drop_minimum_room_cents()


def test_a_listed_item_sitting_long_shows_its_room_above_break_even(
        db, partner_rate, drop_room, stale_days):
    on = psells.today(db)
    # $100.00 retail: the partner's $40.00 is break-even; $90.00 listed
    # leaves $50.00 of room.
    add_product(db, 1, quantity_received=1)                     # from before
    add_product(db, 2, quantity_received=1, listed_on=on - timedelta(days=30))
    add_product(db, 3, quantity_received=1, listed_on=on - timedelta(days=29))

    assert drops(db) == [(1, None, 4000, 5000), (2, 30, 4000, 5000)]


@pytest.mark.parametrize("listed_price, shown", [
    (6500, False),   # $25.00 of room: not more than the least, so left out
    (6501, True),    # a cent more
])
def test_only_more_room_than_the_least_is_shown(db, partner_rate, drop_room,
                                                stale_days, listed_price, shown):
    add_product(db, 1, quantity_received=1, listed_price_cents=listed_price)

    assert bool(drops(db)) is shown


@pytest.mark.parametrize("overrides", [
    # Not listed, and undated, so only the tick keeps it out.
    {"listed": False, "listed_price_cents": 9000, "arrived_on": None},
    {"retail_price_cents": None, "listed": True},        # payout unknown
])
def test_an_item_not_listed_or_without_a_payout_is_left_out(
        db, partner_rate, drop_room, stale_days, overrides):
    add_product(db, 1, quantity_received=1, **overrides)

    assert drops(db) == []


def test_an_item_out_of_stock_is_left_out(db, partner_rate, drop_room,
                                          stale_days):
    add_product(db, 1, quantity_received=1)
    add_sale(db, 1, 1, 1)

    assert drops(db) == []


def test_the_most_room_comes_first(db, partner_rate, drop_room, stale_days):
    add_product(db, 1, quantity_received=1, listed_price_cents=6600)
    add_product(db, 2, quantity_received=1, listed_price_cents=9000)
    add_product(db, 3, quantity_received=1, listed_price_cents=7000)

    assert [(i, room) for i, _, _, room in drops(db)] == [
        (2, 5000), (3, 3000), (1, 2600)]


def test_without_a_least_room_any_room_shows(db, partner_rate, monkeypatch,
                                             stale_days):
    monkeypatch.setattr(psells, "price_drop_minimum_room_cents", lambda: None)
    add_product(db, 1, quantity_received=1, listed_price_cents=4001)
    add_product(db, 2, quantity_received=1, listed_price_cents=4000)

    assert drops(db) == [(1, None, 4000, 1)]


def test_the_minimum_profit_plays_no_part(db, partner_rate, drop_room,
                                          stale_days, monkeypatch):
    def unread():
        raise AssertionError("the minimum profit was read")
    monkeypatch.setattr(psells, "minimum_listing_profit_cents", unread)
    add_product(db, 1, quantity_received=1)

    assert drops(db) == [(1, None, 4000, 5000)]


def test_without_a_not_selling_limit_only_the_undated_count(
        db, partner_rate, drop_room, monkeypatch):
    monkeypatch.setattr(psells, "stale_listing_days", lambda: None)
    add_product(db, 1, quantity_received=1)
    add_product(db, 2, quantity_received=1,
                listed_on=psells.today(db) - timedelta(days=400))

    assert [i for i, *_ in drops(db)] == [1]


def test_reviewed_takes_an_item_off_until_it_waits_as_long_again(
        db, partner_rate, drop_room, stale_days):
    on = psells.today(db)
    add_product(db, 1, quantity_received=1)
    assert [i for i, *_ in drops(db)] == [1]

    assert psells.mark_price_reviewed(db, 1) is True
    assert view_row(db)["price_reviewed_on"] == on
    assert drops(db) == []

    # 29 days on, still off; 30, back.
    db.execute("UPDATE products SET price_reviewed_on = %s",
               (on - timedelta(days=29),))
    assert drops(db) == []
    db.execute("UPDATE products SET price_reviewed_on = %s",
               (on - timedelta(days=30),))
    assert [i for i, *_ in drops(db)] == [1]


def test_reviewing_is_a_save_and_needs_a_real_item(db):
    add_product(db, 1, quantity_received=1)

    psells.mark_price_reviewed(db, 1)

    assert view_row(db)["version"] == 2
    assert psells.mark_price_reviewed(db, 9) is False


def test_a_new_listed_price_counts_as_a_review(db, partner_rate, drop_room,
                                              stale_days):
    add_product(db, 1, quantity_received=1)

    psells.update_product(db, 1, **new_product(listed_price_cents=8000))

    assert view_row(db)["price_reviewed_on"] == psells.today(db)
    assert drops(db) == []


def test_saving_without_changing_the_price_is_no_review(db, partner_rate):
    add_product(db, 1, quantity_received=1)

    psells.update_product(db, 1, **new_product(name="Renamed"))

    assert view_row(db)["price_reviewed_on"] is None


def test_pricing_an_item_not_yet_listed_is_no_review(db, partner_rate):
    add_product(db, 1, quantity_received=1, listed_price_cents=None,
                listed=False, photos_required=True)

    psells.update_product(db, 1, **new_product(listed_price_cents=9000))

    assert view_row(db)["price_reviewed_on"] is None


# Partner cut review ----------------------------------------------------------

def cut_review(db):
    return [(r["product"]["id"], r["payout_cents"], r["profit_cents"])
            for r in psells.partner_cut_review(db)]


@pytest.mark.parametrize("content, expected", [
    ("{}", None),
    ('{"partner_cut_review_profit_cents": 0}', 0),
    ('{"partner_cut_review_profit_cents": 1500}', 1500),
])
def test_the_cut_review_cutoff_is_read_from_the_config_file(
        monkeypatch, tmp_path, content, expected):
    config = tmp_path / "config.json"
    config.write_text(content)
    monkeypatch.setattr(psells, "CONFIG_FILE", str(config))

    assert psells.partner_cut_review_profit_cents() == expected


@pytest.mark.parametrize("value", ['"1500"', "15.5", "-1", "true"])
def test_a_cut_review_cutoff_that_is_not_whole_cents_is_refused(
        monkeypatch, tmp_path, value):
    config = tmp_path / "config.json"
    config.write_text(f'{{"partner_cut_review_profit_cents": {value}}}')
    monkeypatch.setattr(psells, "CONFIG_FILE", str(config))

    with pytest.raises(ValueError, match="partner_cut_review_profit_cents"):
        psells.partner_cut_review_profit_cents()


def test_with_no_cutoff_every_listed_item_shows_lowest_profit_first(
        db, partner_rate, listing_minimum, cut_review_cutoff):
    add_product(db, 1, quantity_received=1)
    add_product(db, 2, quantity_received=1, listed_price_cents=5000)

    assert cut_review(db) == [(2, 4000, 1000), (1, 4000, 5000)]


def test_the_cutoff_keeps_only_profit_under_it(db, partner_rate,
                                               listing_minimum, monkeypatch):
    monkeypatch.setattr(psells, "partner_cut_review_profit_cents",
                        lambda: 1500)
    add_product(db, 1, quantity_received=1)
    add_product(db, 2, quantity_received=1, listed_price_cents=5000)
    # Exactly the cutoff: not under it.
    add_product(db, 3, quantity_received=1, listed_price_cents=5500)

    assert cut_review(db) == [(2, 4000, 1000)]


def test_a_price_below_the_cut_comes_first(db, partner_rate, listing_minimum,
                                           cut_review_cutoff):
    add_product(db, 1, quantity_received=1)
    add_product(db, 2, quantity_received=1, listed_price_cents=3000)

    assert cut_review(db) == [(2, 4000, -1000), (1, 4000, 5000)]


def test_unlisted_sold_out_and_unknown_cut_are_left_out(
        db, partner_rate, listing_minimum, cut_review_cutoff):
    add_product(db, 1, quantity_received=1, listed=False)
    add_product(db, 2, quantity_received=1)
    add_sale(db, 1, 2, 1)
    add_product(db, 3, quantity_received=1, retail_price_cents=None,
                partner_share_mode="custom_percent", partner_share_percent=30)
    add_product(db, 4, quantity_received=1)

    assert [i for i, *_ in cut_review(db)] == [4]


def test_reviewed_takes_an_item_off_for_good(db, partner_rate,
                                             listing_minimum,
                                             cut_review_cutoff):
    on = psells.today(db)
    add_product(db, 1, quantity_received=1)

    assert psells.mark_partner_cut_reviewed(db, 1) is True
    assert view_row(db)["partner_cut_reviewed_on"] == on
    assert cut_review(db) == []

    db.execute("UPDATE products SET partner_cut_reviewed_on = %s",
               (on - timedelta(days=400),))
    assert cut_review(db) == []


def test_reviewing_the_cut_is_a_save_and_needs_a_real_item(db):
    add_product(db, 1, quantity_received=1)

    psells.mark_partner_cut_reviewed(db, 1)

    assert view_row(db)["version"] == 2
    assert psells.mark_partner_cut_reviewed(db, 9) is False


def test_a_new_cut_counts_as_a_review(db, partner_rate, listing_minimum,
                                      cut_review_cutoff):
    add_product(db, 1, quantity_received=1)

    psells.update_product(db, 1, **new_product(
        partner_share_mode="custom_amount", partner_share_percent=None,
        partner_share_amount_cents=3000))

    assert view_row(db)["partner_cut_reviewed_on"] == psells.today(db)
    assert cut_review(db) == []


def test_a_new_percent_alone_counts_as_a_review(db, partner_rate):
    add_product(db, 1, quantity_received=1,
                partner_share_mode="custom_percent", partner_share_percent=30)

    psells.update_product(db, 1, **new_product(
        partner_share_mode="custom_percent", partner_share_percent=25.0))

    assert view_row(db)["partner_cut_reviewed_on"] == psells.today(db)


def test_saving_without_changing_the_cut_is_no_review(db, partner_rate):
    add_product(db, 1, quantity_received=1,
                partner_share_mode="custom_percent", partner_share_percent=30)

    psells.update_product(db, 1, **new_product(
        name="Renamed", listed_price_cents=8000,
        partner_share_mode="custom_percent", partner_share_percent=30.0))

    assert view_row(db)["partner_cut_reviewed_on"] is None


def test_a_new_cut_on_an_unlisted_item_is_no_review(db, partner_rate):
    add_product(db, 1, quantity_received=1, listed_price_cents=None,
                listed=False, photos_required=True)

    psells.update_product(db, 1, **new_product(
        listed_price_cents=None, partner_share_mode="custom_amount",
        partner_share_percent=None, partner_share_amount_cents=3000))

    assert view_row(db)["partner_cut_reviewed_on"] is None


def test_the_items_partner_cut_view_is_partner_cut_review(
        db, partner_rate, listing_minimum, stale_days, drop_room,
        cut_review_cutoff):
    add_product(db, 1, quantity_received=1)
    add_product(db, 2, quantity_received=1, listed_price_cents=5000)
    add_product(db, 3, quantity_received=1, listed=False)

    found = psells.items(db, view="partner-cut")

    assert [r["product"]["id"] for r in found["rows"]] == [
        i for i, *_ in cut_review(db)] == [2, 1]
    assert [r["cut_review"]["profit_cents"] for r in found["rows"]] == [
        1000, 5000]
    assert found["chips"]["partner-cut"] == 2
    assert psells.items(db)["chips"]["partner-cut"] == 2


def test_no_test_can_read_the_real_config():
    """conftest's no_real_config points every test, and every script a test
    starts, at a config file that does not exist."""
    real = os.path.join(psells.PROJECT_DIR, "data", "config.json")

    assert psells.CONFIG_FILE != real
    assert os.environ["PSELLS_CONFIG"] == psells.CONFIG_FILE
    with pytest.raises(FileNotFoundError):
        psells.load_config()
