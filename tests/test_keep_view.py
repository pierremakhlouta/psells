"""Keeping the Items view: an item opened from Items returns to the exact view
it was opened from (search, filters, sort, view), at its own row, whatever
is done with it there. Only known filters with valid values travel."""

import re
from datetime import date

import pytest

import web
from helpers import add_product, add_sale, form_data, forms, paragraphs
from test_items import a_shop_with_drops

VIEW = "q=boots&stage=listed&stock=in&category=Shoes&sort=price"


def edit_link(page, product_id):
    found = re.search(
        rf'<a class="row-link" href="([^"]*/products/{product_id}/edit[^"]*)"',
        page)
    return found.group(1).replace("&amp;", "&")


def posting_form(page, action_part):
    (form,) = [f for f in forms(page) if f["method"] == "post"
               and action_part in f["action"]]
    return form


# The back an address carries -------------------------------------------------------

@pytest.mark.parametrize("raw, view", [
    (None, None),
    ("", ""),
    (VIEW, "q=boots&stage=listed&stock=in&category=Shoes&sort=price"),
    # Order and unknown or invalid values do not survive.
    ("sort=price&evil=1&stage=bogus&stock=in", "stock=in&sort=price"),
    ("price-drops", "view=price-drops"),
    ("//evil.example/x", ""),
    ("https://evil.example/?q=1", ""),
])
def test_only_known_filters_with_valid_values_travel(raw, view):
    assert web.item_view(raw) == view


def test_the_way_back_is_always_the_items_page(client, db):
    add_product(db, 1, 1)

    page = client.get("/products/1/edit",
                      params={"back": "//evil.example/x"}).text

    assert '<a href="http://testserver/items#item-1">Cancel</a>' in page


# From the list to the item and back ------------------------------------------------

def test_each_row_carries_the_view_it_is_in(client, db):
    add_product(db, 1, 1, name="Boots")

    page = client.get("/items?" + VIEW + "&junk=1").text

    assert edit_link(page, 1) == (
        "http://testserver/products/1/edit?back=q%3Dboots%26stage%3Dlisted"
        "%26stock%3Din%26category%3DShoes%26sort%3Dprice")


def test_each_row_is_the_anchor_it_comes_back_to(client, db):
    add_product(db, 1, 1)

    assert '<tr id="item-1">' in client.get("/items").text


def test_cancel_goes_back_to_the_view_at_the_items_row(client, db):
    add_product(db, 1, 1, name="Boots")
    link = edit_link(client.get("/items?" + VIEW).text, 1)

    page = client.get(link).text

    assert (f'<a href="http://testserver/items?{VIEW.replace("&", "&amp;")}'
            '#item-1">Cancel</a>') in page


def test_cancel_from_the_default_view_goes_back_to_it(client, db):
    add_product(db, 1, 1)
    link = edit_link(client.get("/items").text, 1)

    assert '<a href="http://testserver/items#item-1">Cancel</a>' in client.get(
        link).text


def test_saving_goes_back_to_the_view_at_the_items_row_and_says_so(client, db):
    add_product(db, 1, 1, name="Boots")
    link = edit_link(client.get("/items?" + VIEW).text, 1)
    form = posting_form(client.get(link).text, "/edit")
    data = form_data(form)
    data["notes"] = "Kept the box"

    response = client.post(form["action"], data=data, follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == (
        f"http://testserver/items?{VIEW}&saved=1#item-1")
    after = client.get(response.headers["location"]).text
    assert [t for t, _ in paragraphs(after, "notice")] == ["Saved Boots."]


def test_an_item_opened_directly_still_stays_on_its_page_when_saved(client, db):
    add_product(db, 1, 1)
    form = posting_form(client.get("/products/1/edit").text, "/edit")

    response = client.post(form["action"], data=form_data(form),
                           follow_redirects=False)

    assert response.headers["location"] == (
        "http://testserver/products/1/edit?saved=yes")


def test_a_refused_save_keeps_the_view_for_the_next_try(client, db):
    add_product(db, 1, 1, name="Boots")
    link = edit_link(client.get("/items?" + VIEW).text, 1)
    form = posting_form(client.get(link).text, "/edit")
    data = form_data(form)
    data["listed_price"] = "abc"

    page = client.post(form["action"], data=data).text
    again = posting_form(page, "/edit")

    assert again["action"] == link


# Selling, returning, deleting and photos keep it too ------------------------------

def test_selling_from_an_item_opened_in_a_view_goes_back_to_it(client, db):
    add_product(db, 1, 2, name="Boots")
    link = edit_link(client.get("/items?" + VIEW).text, 1)
    sell = re.search(r'href="([^"]*/products/1/sell[^"]*)"',
                     client.get(link).text).group(1).replace("&amp;", "&")
    page = client.get(sell).text
    assert (f'<a href="http://testserver/items?{VIEW.replace("&", "&amp;")}'
            '#item-1">Cancel</a>') in page
    form = posting_form(page, "/sell")
    data = form_data(form)
    data.update(quantity="1", sale_price="90.00", date=str(date.today()))

    response = client.post(form["action"], data=data, follow_redirects=False)

    assert response.headers["location"] == (
        f"http://testserver/items?{VIEW}&sold=1#item-1")


def test_returning_from_an_item_opened_in_a_view_goes_back_to_it(client, db):
    add_product(db, 1, 2, name="Boots")
    link = edit_link(client.get("/items?" + VIEW).text, 1)
    ret = re.search(r'href="([^"]*/products/1/return[^"]*)"',
                    client.get(link).text).group(1).replace("&amp;", "&")
    form = posting_form(client.get(ret).text, "/return")
    data = form_data(form)
    data.update(quantity="1", date=str(date.today()))

    response = client.post(form["action"], data=data, follow_redirects=False)

    assert response.headers["location"] == (
        f"http://testserver/items?{VIEW}&returned=1#item-1")


def test_deleting_an_item_opened_in_a_view_goes_back_to_it(client, db):
    add_product(db, 1, 1, name="Boots")
    link = edit_link(client.get("/items?" + VIEW).text, 1)
    delete = re.search(r'href="([^"]*/products/1/delete[^"]*)"',
                       client.get(link).text).group(1).replace("&amp;", "&")
    form = posting_form(client.get(delete).text, "/delete")

    response = client.post(form["action"], data=form_data(form),
                           follow_redirects=False)

    assert response.headers["location"] == f"http://testserver/items?{VIEW}"


def test_a_photo_deleted_keeps_the_view_on_the_items_page(client, db, photo_dir):
    add_product(db, 1, 1, name="Boots")
    db.execute("INSERT INTO photos (id, product_id, file_name) OVERRIDING "
               "SYSTEM VALUE VALUES (7, 1, 'missing.jpg')")
    link = edit_link(client.get("/items?" + VIEW).text, 1)
    delete = re.search(r'href="([^"]*/photos/7/delete[^"]*)"',
                       client.get(link).text).group(1).replace("&amp;", "&")
    page = client.get(delete).text
    cancel = re.search(r'<a href="([^"]*)">Cancel</a>', page).group(1)

    assert cancel.replace("&amp;", "&") == link + "#photos"


# Reviewed ---------------------------------------------------------------------------

def test_reviewed_goes_back_to_the_same_price_drops_view(client, db):
    a_shop_with_drops(db)
    view = "view=price-drops&category=Shoes&sort=price"
    form = [f for f in forms(client.get("/items?" + view).text)
            if "/products/2/price-reviewed" in f["action"]][0]

    response = client.post(form["action"], data=form_data(form),
                           follow_redirects=False)

    assert response.headers["location"] == (
        "http://testserver/items?category=Shoes&view=price-drops&sort=price"
        "&done=reviewed")


def test_the_row_come_back_to_clears_the_headings_and_is_marked(client, db):
    page = client.get("/items").text

    assert "tbody tr[id] { scroll-margin-top: calc(var(--header-height) + 3.5rem); }" in page
    assert "tbody tr:target {" in page
