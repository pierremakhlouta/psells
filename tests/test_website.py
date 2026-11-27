"""The website snapshot: which items go, and exactly what each carries.

Every figure and name here is invented.
"""

import hashlib
import json
import os
import uuid
from datetime import datetime, timezone

import pytest

import photos
import website
from helpers import add_payment, add_product, add_return, add_sale

NOW = datetime(2026, 11, 27, 18, 4, 11, tzinfo=timezone.utc)
PRIVATE = "PRIVATE-MARKER"


@pytest.fixture(autouse=True)
def fresh_hashes(monkeypatch, photo_dir):
    """Every test starts with no photo hash remembered, and its own folder."""
    monkeypatch.setattr(website, "_hashes", {})


def add_photo(db, product_id, data=None):
    """One photo file and its row; returns the file's SHA-256."""
    data = data if data is not None else uuid.uuid4().bytes * 8
    name = f"{uuid.uuid4().hex}.jpg"
    os.makedirs(photos.PHOTOS_DIR, exist_ok=True)
    with open(photos.path_of({"file_name": name}), "wb") as f:
        f.write(data)
    db.execute("INSERT INTO photos (product_id, file_name) VALUES (%s, %s)",
               (product_id, name))
    return hashlib.sha256(data).hexdigest()


def website_item(db, product_id, quantity_received=2, **overrides):
    """A product that belongs on the website, with one photo."""
    add_product(db, product_id, quantity_received, on_website=True,
                **overrides)
    return add_photo(db, product_id)


def snapshot(db):
    return website.build_snapshot(db, now=NOW)


def ids(snap):
    return [item["id"] for item in snap.body["items"]]


# The allowlist -------------------------------------------------------------------

def test_an_item_carries_the_ten_fields_and_nothing_else(db):
    cover = website_item(db, 7, quantity_received=3, name="Example Watch",
                         category="Shoes", condition="Like new",
                         listed_price_cents=145000, retail_price_cents=289500,
                         details="Box and papers.\nWorn twice.")
    second = add_photo(db, 7)
    add_sale(db, 1, 7, 1, sale_price_cents=140000)

    (item,) = snapshot(db).body["items"]

    assert tuple(item) == website.ITEM_FIELDS
    assert item == {
        "id": "7", "name": "Example Watch", "category": "Shoes",
        "condition": "Like new", "listed_price": 145000,
        "retail_price": 289500, "discontinued": False,
        "details": "Box and papers.\nWorn twice.", "quantity": 2,
        "photos": [cover, second]}


def test_nothing_private_reaches_the_snapshot(db):
    # Every column that is not one of the ten holds a marker or a figure
    # found nowhere else, and so do the records about the item.
    website_item(db, 1, quantity_received=5, notes=PRIVATE,
                 partner_share_mode="custom_amount",
                 partner_share_amount_cents=777771,
                 marketplace_price_cents=777772,
                 price_reviewed_on="2026-11-02", arrived_on="2026-10-03",
                 on_instagram=True)
    add_sale(db, 1, 1, 1, sale_price_cents=777773, partner_share_cents=777774)
    add_return(db, 1, 1, 1, notes=PRIVATE)
    add_payment(db, 1, amount_cents=777775, note=PRIVATE)

    text = json.dumps(snapshot(db).body)

    assert PRIVATE not in text
    for figure in ("77777", "2026-11-02", "2026-10-03", "10-03"):
        assert figure not in text
    assert set(snapshot(db).body) == {"snapshot_id", "generated_at", "items"}


def test_the_query_reads_only_the_columns_the_ten_fields_need():
    selected = website.WEBSITE_PRODUCTS.split("FROM")[0]
    assert "*" not in selected
    for private in ("notes", "partner", "marketplace", "sold", "returned",
                    "reviewed", "arrived", "instagram"):
        assert private not in selected


# Which items go ------------------------------------------------------------------

def test_only_a_ticked_listed_item_with_stock_and_a_photo_goes(db):
    website_item(db, 1)
    add_product(db, 2, 2)                                  # not ticked
    add_photo(db, 2)
    website_item(db, 3, listed=False, listed_price_cents=9000)  # not listed
    website_item(db, 4, quantity_received=1)               # sold out
    add_sale(db, 1, 4, 1)
    website_item(db, 5, quantity_received=1)               # returned
    add_return(db, 1, 5, 1)
    add_product(db, 6, 2, on_website=True)                 # no photo

    assert ids(snapshot(db)) == ["1"]


def test_quantity_is_what_is_left_after_sales_and_returns(db):
    website_item(db, 1, quantity_received=6)
    add_sale(db, 1, 1, 2)
    add_return(db, 1, 1, 1)

    assert snapshot(db).body["items"][0]["quantity"] == 3


def test_items_come_in_id_order(db):
    for product_id in (30, 4, 12):
        website_item(db, product_id)

    assert ids(snapshot(db)) == ["4", "12", "30"]


# Money ------------------------------------------------------------------------

def test_money_goes_as_cents_and_a_missing_retail_price_as_null(db):
    website_item(db, 1, listed_price_cents=1, retail_price_cents=None)
    website_item(db, 2, listed_price_cents=4550, retail_price_cents=12999)

    first, second = snapshot(db).body["items"]

    assert (first["listed_price"], first["retail_price"]) == (1, None)
    assert (second["listed_price"], second["retail_price"]) == (4550, 12999)
    assert all(type(item["listed_price"]) is int for item in (first, second))


def test_a_product_discontinued_at_retail_has_a_null_retail_price(db):
    website_item(db, 1, retail_discontinued=1, retail_price_cents=0,
                 partner_share_mode="custom_amount",
                 partner_share_amount_cents=1500)

    (item,) = snapshot(db).body["items"]

    assert (item["retail_price"], item["discontinued"]) == (None, True)


# Photos -----------------------------------------------------------------------

def test_photos_follow_psells_order_and_are_the_hash_of_each_file(db):
    hashes = [website_item(db, 1)] + [add_photo(db, 1) for _ in range(3)]

    snap = snapshot(db)

    assert snap.body["items"][0]["photos"] == hashes
    in_psells_order = [photos.path_of(p) for p in photos.product_photos(db, 1)]
    assert [snap.photo_paths[h] for h in hashes] == in_psells_order
    for digest, path in snap.photo_paths.items():
        with open(path, "rb") as f:
            assert hashlib.sha256(f.read()).hexdigest() == digest


def test_the_same_picture_twice_is_sent_once_where_it_first_is(db):
    cover = website_item(db, 1)
    other = add_photo(db, 1)
    with open(photos.path_of(photos.product_photos(db, 1)[0]), "rb") as f:
        add_photo(db, 1, data=f.read())

    assert snapshot(db).body["items"][0]["photos"] == [cover, other]


def test_a_file_replaced_under_the_same_name_is_hashed_again(db):
    # As loading the sample photos again does: the same name, new bytes, and
    # the new file's own modified time.
    first = website_item(db, 1)
    assert snapshot(db).body["items"][0]["photos"] == [first]

    path = photos.path_of(photos.product_photos(db, 1)[0])
    # The same size as the first (128 bytes), so only the time tells them apart.
    replacement = b"y" * 128
    with open(path, "wb") as f:
        f.write(replacement)
    status = os.stat(path)
    os.utime(path, ns=(status.st_atime_ns, status.st_mtime_ns + 1_000_000_000))

    assert snapshot(db).body["items"][0]["photos"] == [
        hashlib.sha256(replacement).hexdigest()]


def test_a_file_left_alone_is_read_once(db, monkeypatch):
    website_item(db, 1)
    snapshot(db)
    opened = []
    real_open = open
    monkeypatch.setattr("builtins.open",
                        lambda *a, **k: opened.append(a[0]) or real_open(*a, **k))

    snapshot(db)

    assert opened == []


# Left out, with the reason -----------------------------------------------------

@pytest.mark.parametrize("overrides, reason", [
    ({"name": "x" * 121}, "name over 120 characters"),
    ({"details": "x" * 2001}, "details over 2000 characters"),
    # An emoji is two characters to the site.
    ({"details": "\U0001F600" * 1001}, "details over 2000 characters"),
    ({"name": "Two\nlines"}, "name is more than one line"),
    ({"quantity_received": 100}, "more than 99 available"),
])
def test_an_item_the_site_would_refuse_is_left_out_with_the_reason(
        db, overrides, reason):
    website_item(db, 1)
    website_item(db, 2, **overrides)

    snap = snapshot(db)

    assert ids(snap) == ["1"]
    assert snap.left_out == [("2", reason)]


def test_at_the_limits_an_item_still_goes(db):
    website_item(db, 1, name="x" * 120, details="x" * 2000,
                 quantity_received=99)
    for _ in range(11):
        add_photo(db, 1)

    snap = snapshot(db)

    assert (ids(snap), snap.left_out) == (["1"], [])


def test_more_than_twelve_photos_leaves_the_item_out(db):
    website_item(db, 1)
    for _ in range(12):
        add_photo(db, 1)

    assert snapshot(db).left_out == [("1", "more than 12 photos")]


def test_a_photo_over_three_megabytes_leaves_the_item_out(db, monkeypatch):
    website_item(db, 1)
    # The test's photos are 128 bytes, so the limit is brought down to them.
    monkeypatch.setattr(website, "MAX_PHOTO_BYTES", 128)
    assert snapshot(db).left_out == []

    add_photo(db, 1, data=b"x" * 129)
    assert snapshot(db).left_out == [("1", "a photo over 3 MB")]


def test_two_categories_with_one_web_address_keep_the_first(db):
    db.execute("INSERT INTO categories (name) VALUES ('shoes')")
    website_item(db, 1, category="Shoes")
    website_item(db, 2, category="shoes")

    snap = snapshot(db)

    assert ids(snap) == ["1"]
    assert snap.left_out == [
        ("2", 'category "shoes" makes the same web address as "Shoes"')]


@pytest.mark.parametrize("name, expected", [
    ("Watches", "watches"),
    ("Bracelets/Accessories", "bracelets-accessories"),
    ("Lunettes & Glasses", "lunettes-glasses"),
    ("Café  Crème", "cafe-creme"),
    ("--!!--", ""),
])
def test_a_category_slug_is_made_as_the_site_makes_it(name, expected):
    assert website.slug(name) == expected


# The snapshot itself -----------------------------------------------------------

def test_the_snapshot_says_when_it_was_made_and_names_itself(db):
    website_item(db, 1)

    snap = snapshot(db)

    assert snap.body["generated_at"] == "2026-11-27T18:04:11Z"
    assert snap.body["snapshot_id"] == (
        f"2026-11-27T18:04:11Z-{snap.fingerprint[:8]}")
    assert 1 <= len(snap.body["snapshot_id"]) <= 64


def test_the_same_items_make_the_same_fingerprint_and_a_change_another(db):
    website_item(db, 1)
    first = snapshot(db).fingerprint
    later = website.build_snapshot(db, now=datetime(2027, 1, 1,
                                                    tzinfo=timezone.utc))
    assert later.fingerprint == first

    db.execute("UPDATE products SET listed_price_cents = 8000 WHERE id = 1")
    assert snapshot(db).fingerprint != first


def test_no_website_item_at_all_is_an_empty_snapshot_confirmed(db):
    add_product(db, 1, 2)                    # not ticked
    add_photo(db, 1)

    snap = snapshot(db)

    assert snap.body["items"] == []
    assert snap.body["confirm_empty"] is True
    assert snap.sendable


def test_items_every_one_left_out_are_not_confirmed_as_empty(db):
    website_item(db, 1, name="x" * 121)

    snap = snapshot(db)

    assert snap.body["items"] == []
    assert "confirm_empty" not in snap.body
    assert not snap.sendable


def test_a_snapshot_with_items_is_sendable_without_confirm_empty(db):
    website_item(db, 1)

    snap = snapshot(db)

    assert "confirm_empty" not in snap.body
    assert snap.sendable
