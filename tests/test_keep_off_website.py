"""Keep off website: one press, in the On Instagram, not website or the Not
on website view, marks an item Pierre keeps off the website on purpose
(sold on Facebook only, say). It leaves both views and their counts, and
the tick on the item's page shows it and undoes it (Pierre, 17 December
2026). An item is never both kept off and set to post on the website."""

import psycopg
import pytest

import psells
from helpers import (add_product, form_data, forms, paragraphs, table_rows)
from test_items import add_photo
from test_domain import new_product
from test_web import stored, submit_edit_form

VIEWS = ("/items?channel=not-website", "/items?channel=instagram-not-website")


def a_shop(db):
    """1 off the site only for want of its tick; 2 ticked, no photo; 3 not
    listed. All on Instagram."""
    add_product(db, 1, 1, name="Ready Boots", on_instagram=True)
    add_photo(db, 1)
    add_product(db, 2, 1, name="Unphotographed Hat", on_instagram=True,
                on_website=True)
    add_product(db, 3, 1, name="Unlisted Bag", on_instagram=True,
                listed=False)


def keep_off_buttons(page):
    """The Keep off website forms, one per item: each is in the page twice,
    under the name for narrow screens and in the last column for wide ones."""
    found = [f for f in forms(page) if "/keep-off-website" in f["action"]]
    return [f for i, f in enumerate(found)
            if f["action"] not in [g["action"] for g in found[:i]]]


def row(db, product_id=1):
    return {p["id"]: p for p in psells.all_products(db)}[product_id]


# The rule ---------------------------------------------------------------------------

def test_keeping_off_sets_it_unticks_post_on_website_and_raises_the_version(db):
    add_product(db, 1, 1, on_website=True)
    before = row(db)

    assert psells.keep_off_website(db, 1) is True

    after = row(db)
    assert (after["keep_off_website"], after["on_website"]) == (True, False)
    assert after["version"] == before["version"] + 1


def test_keeping_off_says_so_for_an_id_that_does_not_exist(db):
    assert psells.keep_off_website(db, 99) is False


def test_put_on_website_clears_it(db):
    add_product(db, 1, 1)
    psells.keep_off_website(db, 1)

    psells.put_on_website(db, 1)

    assert (row(db)["on_website"], row(db)["keep_off_website"]) == (True, False)


def test_a_save_ticking_post_on_website_clears_it(db, partner_rate):
    add_product(db, 1, 1)
    psells.keep_off_website(db, 1)

    psells.update_product(db, 1, **new_product(), on_website=True,
                          keep_off_website=True)

    assert (row(db)["on_website"], row(db)["keep_off_website"]) == (True, False)


def test_a_save_can_set_it_and_clear_it(db, partner_rate):
    add_product(db, 1, 1)

    psells.update_product(db, 1, **new_product(), keep_off_website=True)
    assert row(db)["keep_off_website"] is True

    # Left out, it keeps what it was, as the command line's edit does.
    psells.update_product(db, 1, **new_product(name="Renamed"))
    assert row(db)["keep_off_website"] is True

    psells.update_product(db, 1, **new_product(), keep_off_website=False)
    assert row(db)["keep_off_website"] is False


def test_the_database_refuses_an_item_both_ticked_and_kept_off(db):
    add_product(db, 1, 1, on_website=True)

    with pytest.raises(psycopg.errors.CheckViolation):
        db.execute("UPDATE products SET keep_off_website = true WHERE id = 1")


# The views ----------------------------------------------------------------------

@pytest.mark.parametrize("channel", ["not-website", "instagram-not-website"])
def test_an_item_kept_off_leaves_both_views_and_their_counts(db, channel,
                                                             partner_rate,
                                                             listing_minimum,
                                                             stale_days):
    a_shop(db)
    before = psells.items(db, channel=channel)

    psells.keep_off_website(db, 1)
    after = psells.items(db, channel=channel)

    ids = [r["product"]["id"] for r in after["rows"]]
    assert 1 in [r["product"]["id"] for r in before["rows"]] and 1 not in ids
    assert after["chips"][channel] == before["chips"][channel] - 1 == len(ids)
    # Still an item like any other everywhere else.
    assert 1 in [r["product"]["id"] for r in psells.items(db)["rows"]]


def test_every_row_in_both_views_has_the_button(client, db):
    a_shop(db)

    for view in VIEWS:
        page = client.get(view).text
        assert [f["action"].split("?")[0] for f in keep_off_buttons(page)] == [
            "http://testserver/products/2/keep-off-website",
            "http://testserver/products/1/keep-off-website"], view
        assert all(f["method"] == "post" for f in keep_off_buttons(page))


def test_the_button_is_only_in_those_views(client, db):
    a_shop(db)

    for other in ("/items", "/items?stock=all", "/items?channel=instagram"):
        assert keep_off_buttons(client.get(other).text) == [], other


def test_pressing_it_keeps_the_item_off_and_comes_back_saying_so(client, db):
    a_shop(db)
    page = client.get("/items?channel=not-website&sort=price").text
    form = [f for f in keep_off_buttons(page) if "/products/2/" in f["action"]][0]

    response = client.post(form["action"], data=form_data(form),
                           follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == (
        "http://testserver/items?channel=not-website&sort=price&keptoff=2")
    assert (row(db, 2)["keep_off_website"], row(db, 2)["on_website"]) == (
        True, False)
    after = client.get(response.headers["location"]).text
    assert [t for t, _ in paragraphs(after, "notice")] == [
        "Unphotographed Hat is kept off the website. Untick Keep off website "
        "on its page to undo."]
    assert "Unphotographed Hat" not in " ".join(
        " ".join(r) for r in table_rows(after))


def test_a_keptoff_word_naming_nothing_says_nothing(client, db):
    a_shop(db)

    for value in ("99", "abc", "", "<b>1</b>"):
        page = client.get(VIEWS[0], params={"keptoff": value}).text
        assert paragraphs(page, "notice") == [], value


def test_an_id_that_does_not_exist_is_a_404(client, db):
    response = client.post("/products/99/keep-off-website",
                           follow_redirects=False)

    assert response.status_code == 404


def test_it_needs_the_form_token_like_every_post(client, db, anonymous):
    a_shop(db)

    response = anonymous.post("/products/1/keep-off-website",
                              follow_redirects=False)

    assert response.status_code in (302, 303, 403)
    assert row(db)["keep_off_website"] is False


# The tick on the item's page ----------------------------------------------------

def test_the_item_page_shows_the_tick_and_saving_it_sets_and_clears_it(client,
                                                                       db):
    add_product(db, 1, quantity_received=1)
    assert 'id="keep_off_website"' in client.get("/products/1/edit").text

    submit_edit_form(client, keep_off_website="yes")
    assert stored(db)["keep_off_website"] is True

    page = client.get("/products/1/edit").text
    (form,) = [f for f in forms(page)
               if f["method"] == "post" and "/edit" in f["action"]]
    data = form_data(form)
    assert data["keep_off_website"] == "yes"
    data.pop("keep_off_website")
    client.post(form["action"], data=data)
    assert stored(db)["keep_off_website"] is False


def test_ticking_both_on_the_page_posts_it_on_the_website(client, db):
    add_product(db, 1, quantity_received=1)

    submit_edit_form(client, keep_off_website="yes", on_website="yes")

    assert (stored(db)["on_website"], stored(db)["keep_off_website"]) == (
        True, False)


def test_the_tick_is_ticked_or_not(client, db):
    add_product(db, 1, quantity_received=1)

    page = submit_edit_form(client, keep_off_website="maybe").text

    assert "Keep off website is either ticked or not." in page
    assert stored(db)["keep_off_website"] is False
