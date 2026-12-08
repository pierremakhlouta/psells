"""Post on website: one press, in the On Instagram, not website view, ticks
Post on website for an item whose only reason for being off the site was that it was
not ticked, and comes back to the same view saying so."""

import re

import psells
import web
from helpers import add_product, add_sale, form_data, forms, paragraphs, table_rows
from test_items import add_photo

VIEW = "/items?channel=instagram-not-website"


def a_shop(db):
    """1 only not ticked; 2 not ticked and not listed; 3 not ticked, no
    photo; 4 not ticked and sold out. All on Instagram."""
    add_product(db, 1, 1, name="Ready Boots", on_instagram=True)
    add_photo(db, 1)
    add_product(db, 2, 1, name="Unlisted Bag", on_instagram=True, listed=False)
    add_photo(db, 2)
    add_product(db, 3, 1, name="Unphotographed Hat", on_instagram=True)
    add_product(db, 4, 1, name="Sold Watch", on_instagram=True)
    add_photo(db, 4)
    add_sale(db, 1, 4, 1)


def buttons(page):
    """The Post on website forms, one per item: each is in the page twice,
    under the name for narrow screens and in the last column for wide ones."""
    found = [f for f in forms(page) if "/website" in f["action"]]
    return [f for i, f in enumerate(found)
            if f["action"] not in [g["action"] for g in found[:i]]]


def test_put_on_website_ticks_the_item_and_raises_its_version(db):
    add_product(db, 1, 1)
    before = psells.all_products(db)[0]

    assert psells.put_on_website(db, 1) is True

    after = psells.all_products(db)[0]
    assert (before["on_website"], after["on_website"]) == (False, True)
    assert after["version"] == before["version"] + 1


def test_put_on_website_says_so_for_an_id_that_does_not_exist(db):
    assert psells.put_on_website(db, 99) is False


def test_only_an_item_whose_one_reason_is_not_ticked_gets_the_button(client, db):
    a_shop(db)

    page = client.get(VIEW).text

    assert [f["action"] for f in buttons(page)] == [
        "http://testserver/products/1/website?back=channel%3Dinstagram-not-website"]
    assert all(f["method"] == "post" for f in buttons(page))


def test_the_not_on_website_view_has_the_button_and_comes_back_to_itself(
        client, db):
    add_product(db, 1, 1, name="Ready Boots")
    add_photo(db, 1)
    (form,) = buttons(client.get("/items?channel=not-website").text)

    assert form["action"] == (
        "http://testserver/products/1/website?back=channel%3Dnot-website")
    response = client.post(form["action"], data=form_data(form),
                           follow_redirects=False)
    assert response.headers["location"] == (
        "http://testserver/items?channel=not-website&website=1")


def test_the_button_is_only_in_those_views(client, db):
    a_shop(db)

    for other in ("/items", "/items?stock=all", "/items?channel=instagram"):
        assert buttons(client.get(other).text) == [], other


def test_pressing_it_ticks_the_item_and_returns_to_the_view_saying_so(client,
                                                                     db):
    a_shop(db)
    (form,) = buttons(client.get(VIEW + "&sort=price").text)

    response = client.post(form["action"], data=form_data(form),
                           follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == (
        "http://testserver/items?channel=instagram-not-website&sort=price"
        "&website=1")
    assert psells.all_products(db)[0]["on_website"] is True
    page = client.get(response.headers["location"]).text
    assert [t for t, _ in paragraphs(page, "notice")] == [
        "Ready Boots is set to post on the website. It goes live within "
        "about 30 seconds."]
    # It is on the website now, so it has left this view.
    assert "Ready Boots" not in " ".join(" ".join(r) for r in table_rows(page))


def test_the_demo_says_it_is_ticked_and_nothing_about_a_sync(client, db,
                                                            monkeypatch):
    a_shop(db)
    monkeypatch.setenv("PSELLS_DEMO", "1")

    page = client.get("/items?channel=instagram-not-website&website=1").text

    assert [t for t, _ in paragraphs(page, "notice")] == [
        "Ready Boots is set to post on the website."]


def test_a_website_word_naming_nothing_says_nothing(client, db):
    a_shop(db)

    for value in ("99", "abc", "", "<b>1</b>"):
        page = client.get(VIEW, params={"website": value}).text
        assert paragraphs(page, "notice") == [], value


def test_an_id_that_does_not_exist_is_a_404(client, db):
    response = client.post("/products/99/website", follow_redirects=False)

    assert response.status_code == 404


def test_it_needs_the_form_token_like_every_post(client, db, anonymous):
    a_shop(db)

    response = anonymous.post("/products/1/website", follow_redirects=False)

    assert response.status_code in (302, 303, 403)
    assert psells.all_products(db)[0]["on_website"] is False


def test_the_sync_sends_the_item_once_it_is_pressed(client, db):
    """Ticked, listed, in stock, photographed: the sync's own query now
    picks it, as the website filter does."""
    import website

    a_shop(db)
    (form,) = buttons(client.get(VIEW).text)
    client.post(form["action"], data=form_data(form))

    assert [row["id"] for row in db.execute(website.WEBSITE_PRODUCTS)] == [1]
