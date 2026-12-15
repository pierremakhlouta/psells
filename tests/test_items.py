"""The Items page's list: psells.items, website_reasons and still_needs.

Every filter is a question an existing function already answers, so most of
these hold the list equal to that function's answer rather than to a list
written out here.
"""

import itertools
from datetime import date

import pytest

import psells
import website
from helpers import add_product, add_return, add_sale


NEW_ITEM = {"photos_required": True, "listed": False}
UNRESEARCHED = {"listed_price_cents": None, "retail_price_cents": None,
                "condition": None, **NEW_ITEM}


@pytest.fixture
def config(partner_rate, listing_minimum, stale_days, drop_room,
           cut_review_cutoff):
    """Every figure from the config file pinned at an invented value."""


def add_photo(db, product_id, name=None):
    db.execute("INSERT INTO photos (product_id, file_name) VALUES (%s, %s)",
               (product_id, name or f"{product_id}.jpg"))


def a_shop(db):
    """One item at every stage, and a second In progress one.

    1 In progress, 2 Needs photos, 3 Ready to list, 4 Listed (on Instagram
    and the website), 5 Sold, 6 Returned, 7 In progress (on Instagram)."""
    add_product(db, 1, 1, **UNRESEARCHED, name="Wool Scarf",
                arrived_on=date(2026, 9, 1))
    add_product(db, 2, 1, **NEW_ITEM, category="Bags", name="Canvas Tote")
    add_product(db, 3, 1, **NEW_ITEM, condition="Open box")
    add_photo(db, 3)
    add_product(db, 4, 2, on_instagram=True, on_website=True,
                listed_price_cents=12000, listed_on=date(2026, 8, 1))
    add_photo(db, 4)
    add_product(db, 5, 1, name="Leather Belt", listed_price_cents=3000)
    add_sale(db, 1, 5, 1)
    add_product(db, 6, 1)
    add_return(db, 1, 6, 1)
    add_product(db, 7, 1, **UNRESEARCHED, on_instagram=True,
                arrived_on=date(2026, 7, 1))


def ids(result):
    return [row["product"]["id"] for row in result["rows"]]


def not_returned(products):
    """The products a view shows: every one but those whose every unit went
    back to the partner (stage Returned), which only stage=returned shows."""
    return [p for p in products
            if psells.product_stage(p, True) != "Returned"]


# website_reasons -------------------------------------------------------------

def a_row(**overrides):
    row = {"on_website": True, "listed": True, "quantity_available": 1}
    row.update(overrides)
    return row


def test_an_item_meeting_all_four_conditions_has_no_reason():
    assert psells.website_reasons(a_row(), has_photo=True) == []


@pytest.mark.parametrize("overrides, has_photo, reason", [
    ({"on_website": False}, True, "not selected"),
    ({"listed": False}, True, "not listed"),
    ({"quantity_available": 0}, True, "no stock"),
    ({}, False, "no photo"),
])
def test_each_condition_alone_gives_its_own_reason(overrides, has_photo,
                                                   reason):
    assert psells.website_reasons(a_row(**overrides), has_photo) == [reason]


def test_every_reason_that_applies_is_given_in_a_fixed_order():
    assert psells.website_reasons(
        a_row(on_website=False, listed=False, quantity_available=0),
        has_photo=False) == ["not selected", "not listed", "no stock", "no photo"]


def test_on_the_website_means_what_the_sync_sends_for_every_combination(
        db, config):
    """The sync's own query and website_reasons agree on all sixteen
    combinations of the four conditions."""
    for number, (ticked, listed, stocked, photo) in enumerate(
            itertools.product([True, False], repeat=4), start=1):
        add_product(db, number, 1, on_website=ticked, listed=listed)
        if not stocked:
            add_sale(db, number, number, 1)
        if photo:
            add_photo(db, number)

    sent = {row["id"] for row in db.execute(website.WEBSITE_PRODUCTS)}
    shown = set(ids(psells.items(db, channel="website")))

    assert sent == shown == {1}


# still_needs ------------------------------------------------------------------

def test_still_needs_is_the_missing_information_then_the_photos(partner_rate):
    product = {"condition": None, "retail_price_cents": None,
               "retail_discontinued": False, "listed_price_cents": None}

    assert psells.still_needs("In progress", product) == [
        "condition", "retail", "price"]
    assert psells.still_needs("Needs photos", product) == ["photos"]
    for stage in ("Ready to list", "Listed", "Sold", "Returned"):
        assert psells.still_needs(stage, product) == []


# The default and stock --------------------------------------------------------

def test_with_nothing_asked_it_lists_the_items_in_stock(db, config):
    a_shop(db)

    result = psells.items(db)

    assert result["defaulted"] is True
    assert result["stock"] == "in"
    assert set(ids(result)) == {
        p["id"] for p in psells.in_stock_products(db)}


@pytest.mark.parametrize("asked", [
    {"q": "belt"}, {"stage": "sold"}, {"stock": "all"},
    {"channel": "instagram"}, {"category": "Shoes"},
    {"condition": "Brand new"}, {"view": "price-drops"},
])
def test_any_search_or_filter_drops_the_in_stock_default(db, config, asked):
    a_shop(db)

    assert psells.items(db, **asked)["defaulted"] is False


def test_a_search_finds_a_sold_item(db, config):
    a_shop(db)

    assert ids(psells.items(db, q="belt")) == [5]


def test_a_sort_alone_keeps_the_default(db, config):
    a_shop(db)

    result = psells.items(db, sort="price")

    assert result["defaulted"] is True
    assert 5 not in ids(result)


@pytest.mark.parametrize("stock, listing", [
    ("in", psells.in_stock_products), ("out", psells.out_of_stock_products),
    ("all", psells.all_products),
])
def test_each_stock_choice_is_the_list_that_function_gives(db, config, stock,
                                                           listing):
    a_shop(db)

    assert sorted(ids(psells.items(db, stock=stock))) == [
        p["id"] for p in not_returned(listing(db))]


def test_an_item_out_of_stock_says_why(db, config):
    a_shop(db)

    reasons = {row["product"]["id"]: row["out_of_stock"]
               for row in psells.items(db, stock="all")["rows"]}
    [returned] = psells.items(db, stage="returned")["rows"]

    assert reasons[5] == "Sold out"
    assert returned["out_of_stock"] == "Returned"
    assert reasons[4] is None


# Search and the ID jump -------------------------------------------------------

@pytest.mark.parametrize("typed", ["4", "#4", "  4 "])
def test_a_bare_id_jumps_to_the_item(db, config, typed):
    a_shop(db)

    assert psells.items(db, q=typed) == {"jump": 4}


def test_a_bare_id_jumps_to_a_sold_item_too(db, config):
    a_shop(db)

    assert psells.items(db, q="5") == {"jump": 5}


def test_a_number_that_is_no_items_id_says_so_and_searches_names(db, config):
    a_shop(db)
    add_product(db, 8, 1, name="iPhone 99 case")

    result = psells.items(db, q="99")

    assert result["no_such_id"] is True
    assert ids(result) == [8]


def test_a_search_matches_names_and_categories_as_the_cli_does(db, config):
    a_shop(db)
    everything = psells.all_products(db)

    for term in ("bags", "SCARF", "o"):
        assert sorted(ids(psells.items(db, q=term))) == [
            p["id"] for p in not_returned(
                psells.find_items_by_name_or_category(everything, term))]
        assert psells.items(db, q=term)["no_such_id"] is False


# Stages, channels, category and condition --------------------------------------

def test_each_stage_is_that_stages_group_in_the_pipeline(db, config):
    a_shop(db)
    groups = psells.pipeline(db)

    for value, stage in psells.ITEM_STAGES.items():
        assert sorted(ids(psells.items(db, stage=value))) == sorted(
            p["id"] for p in groups[stage])


def test_each_row_carries_its_stage_and_what_it_still_needs(db, config):
    a_shop(db)

    rows = {row["product"]["id"]: row
            for row in psells.items(db, stock="all")["rows"]}

    assert rows[2]["stage"] == "Needs photos"
    assert rows[2]["still_needs"] == ["photos"]
    assert rows[1]["still_needs"] == psells.missing_information(
        rows[1]["product"])
    assert rows[4]["still_needs"] == []


def off_the_website(db):
    """a_shop and two listed items off the website: 8 on Instagram, not
    ticked and with no photo; 9 not on Instagram, ticked, with no photo. And
    10, on Instagram, sold out, off the website."""
    a_shop(db)
    add_product(db, 8, 1, on_instagram=True)
    add_product(db, 9, 1, on_website=True)
    add_product(db, 10, 1, on_instagram=True)
    add_sale(db, 2, 10, 1)


def test_the_channels(db, config):
    off_the_website(db)

    assert sorted(ids(psells.items(db, channel="instagram"))) == [4, 7, 8, 10]
    assert ids(psells.items(db, channel="website")) == [4]
    assert ids(psells.items(db, channel="instagram-not-website")) == [8]
    assert sorted(ids(psells.items(db, channel="not-website"))) == [8, 9]


@pytest.mark.parametrize("channel", ["instagram-not-website", "not-website"])
def test_the_off_the_website_views_show_only_listed_items(db, config, channel):
    """Pierre, 8 December 2026: an item not yet listed, sold or returned is
    not one that should be on the website, so neither view shows it."""
    off_the_website(db)

    rows = psells.items(db, channel=channel)["rows"]

    assert rows and {row["stage"] for row in rows} == {"Listed"}
    assert all(row["website_reasons"] for row in rows)


def test_off_the_website_carries_the_reasons(db, config):
    off_the_website(db)

    rows = {row["product"]["id"]: row["website_reasons"]
            for row in psells.items(db, channel="not-website")["rows"]}

    assert rows == {8: ["not selected", "no photo"], 9: ["no photo"]}


def test_category_and_condition_match_exactly(db, config):
    a_shop(db)

    assert ids(psells.items(db, category="Bags")) == [2]
    assert ids(psells.items(db, category="bag")) == []
    assert ids(psells.items(db, condition="Open box")) == [3]


def test_the_choices_offered_are_the_values_items_have(db, config):
    a_shop(db)

    result = psells.items(db)

    assert result["categories"] == ["Bags", "Shoes"]
    assert result["conditions"] == ["Brand new", "Open box"]


def test_filters_combine(db, config):
    a_shop(db)

    assert ids(psells.items(db, category="Shoes", stock="out")) == [5]
    assert ids(psells.items(db, category="Shoes", stage="returned")) == [6]


@pytest.mark.parametrize("asked", [
    {"stage": "bogus"}, {"stock": "some"}, {"channel": "tiktok"},
    {"view": "x"}, {"sort": "random"},
])
def test_an_unknown_value_is_ignored(db, config, asked):
    a_shop(db)

    result = psells.items(db, **asked)

    assert result["defaulted"] is True
    assert ids(result) == ids(psells.items(db))


# Price drops and the chips ------------------------------------------------------

def a_shop_with_drops(db):
    add_product(db, 1, 1, listed_price_cents=9000, listed_on=date(2026, 1, 1))
    add_product(db, 2, 1, listed_price_cents=19000, listed_on=date(2026, 1, 1))
    # Listed today: not waiting long enough to be a price drop.
    add_product(db, 3, 1, listed_price_cents=9000, listed_on=psells.today(db))


def test_the_price_drops_view_is_price_drops_in_its_order(db, config):
    a_shop_with_drops(db)

    result = psells.items(db, view="price-drops")

    assert ids(result) == [d["product"]["id"] for d in psells.price_drops(db)]
    assert ids(result) == [2, 1]
    assert result["rows"][0]["drop"] == psells.price_drops(db)[0]


def test_a_row_off_the_price_drops_list_has_no_drop(db, config):
    a_shop_with_drops(db)

    rows = {row["product"]["id"]: row for row in psells.items(db)["rows"]}

    assert rows[3]["drop"] is None


def test_the_chips_count_what_each_quick_view_shows(db, config):
    a_shop(db)
    add_product(db, 8, 1, listed_price_cents=19000, listed_on=date(2026, 1, 1))

    chips = psells.items(db)["chips"]

    assert chips == {
        "needs-photos": len(ids(psells.items(db, stage="needs-photos"))),
        "ready": len(ids(psells.items(db, stage="ready"))),
        "listed": len(ids(psells.items(db, stage="listed"))),
        "price-drops": len(ids(psells.items(db, view="price-drops"))),
        "partner-cut": len(ids(psells.items(db, view="partner-cut"))),
        "instagram-not-website": len(ids(
            psells.items(db, channel="instagram-not-website"))),
        "not-website": len(ids(psells.items(db, channel="not-website"))),
    }
    assert chips["price-drops"] == len(psells.price_drops(db)) > 0
    assert chips["partner-cut"] == len(psells.partner_cut_review(db)) > 0


def test_the_chips_do_not_change_with_the_filters(db, config):
    a_shop(db)

    assert psells.items(db, q="belt")["chips"] == psells.items(db)["chips"]


# Sorting ------------------------------------------------------------------------

def test_newest_first_by_default(db, config):
    a_shop(db)

    # 6 is Returned, so in no list but its own.
    assert ids(psells.items(db, stock="all")) == [7, 5, 4, 3, 2, 1]


def test_waiting_longest_puts_listed_items_first(db, config):
    """Listed items by the day they were listed, one with no date first as
    the oldest; then the items not listed, which have no wait, newest
    first."""
    a_shop(db)
    add_product(db, 8, 1, listed_on=date(2026, 9, 1))

    result = psells.items(db, stock="all", sort="waiting")

    # 5 (sold) was listed before PSells recorded the date, 4 on 1 August,
    # 8 on 1 September; 7, 3, 2 and 1 are not listed.
    assert ids(result) == [5, 4, 8, 7, 3, 2, 1]


def test_price_highest_first_and_none_last(db, config):
    a_shop(db)
    # A free item is still a price, so it comes before the unpriced ones.
    add_product(db, 8, 1, listed_price_cents=0)

    prices = [row["product"]["listed_price_cents"]
              for row in psells.items(db, stock="all", sort="price")["rows"]]

    assert prices[0] == 12000
    assert prices[-3:] == [0, None, None]
    known = [price for price in prices if price is not None]
    assert known == sorted(known, reverse=True)


@pytest.mark.parametrize("sort, highest_first", [
    ("share-high", True), ("share-low", False)])
def test_partner_share_sorts_with_unknown_last(db, config, sort,
                                               highest_first):
    add_product(db, 1, 1, retail_price_cents=10000)
    add_product(db, 2, 1, retail_price_cents=30000)
    add_product(db, 3, 1, partner_share_mode="custom_amount",
                partner_share_amount_cents=0)
    # A percentage with no retail price: its share is unknown.
    add_product(db, 4, 1, retail_price_cents=None)
    add_product(db, 5, 1, retail_price_cents=20000)

    rows = psells.items(db, sort=sort)["rows"]
    shares = [row["figures"]["payout"] for row in rows]

    assert shares[-1] is None and ids({"rows": rows})[-1] == 4
    known = shares[:-1]
    assert known == sorted(known, reverse=highest_first)
    assert 0 in known


def test_a_partner_share_sort_overrides_the_partner_cut_order(db, config):
    # Shares $40, $60 and $20; profits $50, $30 and $70.
    add_product(db, 1, 1, retail_price_cents=10000)
    add_product(db, 2, 1, retail_price_cents=15000)
    add_product(db, 3, 1, retail_price_cents=5000)

    assert ids(psells.items(db, view="partner-cut")) == [2, 1, 3]
    assert ids(psells.items(db, view="partner-cut", sort="share-high")) == [
        2, 1, 3]
    assert ids(psells.items(db, view="partner-cut", sort="share-low")) == [
        3, 1, 2]


def test_a_sort_asked_for_overrides_the_price_drops_order(db, config):
    a_shop_with_drops(db)

    assert ids(psells.items(db, view="price-drops", sort="newest")) == [2, 1]
    assert ids(psells.items(db, view="price-drops", sort="waiting")) == [1, 2]



# Returned items stay out of sight ---------------------------------------------
#
# An item whose every unit went back to the partner is done with. It is left
# out of every view, search and count unless Returned is the stage asked for;
# its records stay as they are, and its ID still opens it.

def test_a_returned_item_is_in_no_view_unless_returned_is_asked_for(db, config):
    a_shop(db)  # item 6 is Returned

    for asked in [{}, {"stock": "all"}, {"stock": "out"}, {"q": "product"},
                  {"category": "Shoes"}, {"condition": "Brand new"},
                  {"channel": "instagram"}, {"sort": "waiting"},
                  {"view": "price-drops"}]:
        assert 6 not in ids(psells.items(db, **asked)), asked

    assert ids(psells.items(db, stage="returned")) == [6]


def test_a_returned_item_still_opens_by_its_id(db, config):
    a_shop(db)

    assert psells.items(db, q="6") == {"jump": 6}
    assert psells.items(db, q="#6") == {"jump": 6}


def test_no_count_includes_a_returned_item(db, config):
    a_shop(db)
    add_product(db, 9, 1, on_instagram=True)
    add_return(db, 2, 9, 1)  # Returned, on Instagram, not on the website

    chips = psells.items(db)["chips"]

    assert chips["instagram-not-website"] == len(
        ids(psells.items(db, channel="instagram-not-website")))
    assert 9 not in ids(psells.items(db, channel="instagram-not-website"))


def test_an_item_partly_returned_and_partly_sold_still_shows(db, config):
    """Sold, not Returned: it sold something, so it is history worth seeing."""
    add_product(db, 1, 3)
    add_sale(db, 1, 1, 2)
    add_return(db, 1, 1, 1)

    assert ids(psells.items(db, stock="out")) == [1]


def test_the_records_of_a_returned_item_are_left_as_they_are(db, config):
    a_shop(db)
    before = db.execute("SELECT * FROM products_view WHERE id = 6").fetchone()

    psells.items(db)

    assert db.execute("SELECT * FROM products_view WHERE id = 6").fetchone() == before
