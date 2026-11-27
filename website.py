"""The public website, psells.ca: what PSells sends it.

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
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone

import photos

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
