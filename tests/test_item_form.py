"""The item form in sections: Edit and Add, More details, and the website line."""

import re

import psells
import web
from helpers import add_product, add_sale, field_names, forms
from test_web import submit_add_form


def legends(page):
    return re.findall(r"<legend>([^<]*)</legend>", page)


def more_details(page):
    """The Add form's More details: None when absent, else whether open."""
    found = re.search(r'<details class="more"( open)?>', page)
    return None if found is None else bool(found.group(1))


def section_of(page, name):
    """The names of the fields inside one section."""
    body = re.search(rf"<legend>{re.escape(name)}</legend>(.*?)</fieldset>",
                     page, re.S).group(1)
    return re.findall(r'name="([a-z_]+)"', body)


def test_the_edit_form_is_in_its_six_sections_in_order(client, db):
    add_product(db, 1, 1)

    page = client.get("/products/1/edit").text

    assert legends(page) == ["Basics", "Pricing", "Where it's listed",
                             "Listing text", "Private notes", "Photos"]
    assert more_details(page) is None


def test_each_field_is_in_its_section(client, db):
    add_product(db, 1, 1)

    page = client.get("/products/1/edit").text

    assert section_of(page, "Basics") == [
        "category", "name", "quantity_received", "condition"]
    assert section_of(page, "Pricing") == [
        "retail_discontinued", "retail_price", "marketplace_price",
        "partner_share_mode", "partner_share_percent", "partner_share_amount",
        "listed_price"]
    assert section_of(page, "Where it's listed") == [
        "listed", "on_instagram", "on_website"]
    assert section_of(page, "Listing text") == ["details"]
    assert section_of(page, "Private notes") == ["notes"]
    assert section_of(page, "Photos") == ["photos"]


def test_the_sections_still_send_every_field_in_one_form(client, db):
    """Splitting the form must not lose a field or split the save."""
    add_product(db, 1, 1)

    (form,) = [f for f in forms(client.get("/products/1/edit").text)
               if f["method"] == "post"]

    assert set(field_names(form)) == set(web.ProductForm.model_fields) | {"photos"}


def test_add_shows_the_basics_and_folds_the_rest_under_more_details(client):
    page = client.get("/products/new").text

    assert more_details(page) is False
    before = page.split('<details class="more"')[0]
    assert legends(before) == ["Basics"]
    assert section_of(page, "Basics") == ["category", "name",
                                          "quantity_received", "condition",
                                          "listed_price"]
    assert "listed_price" not in section_of(page, "Pricing")
    assert legends(page) == ["Basics", "Pricing", "Where it's listed",
                             "Listing text", "Private notes", "Photos"]


def test_a_refusal_inside_more_details_opens_it(client, db):
    response = submit_add_form(client, category="Shoes", name="Boots",
                               quantity_received="1", retail_price="abc")

    assert response.status_code == 422
    assert more_details(response.text) is True


def test_a_refusal_in_the_basics_alone_leaves_it_closed(client, db):
    response = submit_add_form(client, category="Shoes", name="",
                               quantity_received="1", condition="Brand new",
                               listed_price="abc")

    assert response.status_code == 422
    assert more_details(response.text) is False


def test_more_details_opens_when_something_in_it_was_filled_in(client, db):
    response = submit_add_form(client, category="Shoes", name="",
                               quantity_received="1", notes="From the market")

    assert more_details(response.text) is True


def test_more_details_opens_for_a_photo_problem():
    assert web.more_details_open(web.BLANK_PRODUCT, {}, "Too big") is True
    assert web.more_details_open(web.BLANK_PRODUCT, {}, None) is False


# The website line --------------------------------------------------------------

def website_line(page):
    return re.search(r'<p class="website-status wide"[^>]*>([^<]*)</p>',
                     page).group(1).strip()


def add_photo(db, product_id):
    db.execute("INSERT INTO photos (product_id, file_name) VALUES (%s, %s)",
               (product_id, f"{product_id}.jpg"))


def test_the_item_page_says_why_it_is_not_on_the_website(client, db):
    add_product(db, 1, 1, on_website=True)
    add_product(db, 2, 1, on_website=False, listed=False)
    add_product(db, 3, 1, on_website=True)
    add_photo(db, 3)
    add_product(db, 4, 1, on_website=True)
    add_photo(db, 4)
    add_sale(db, 1, 4, 1)

    assert website_line(client.get("/products/1/edit").text) == (
        "As saved, not on the website: no photo.")
    assert website_line(client.get("/products/2/edit").text) == (
        "As saved, not on the website: not ticked, not listed, no photo.")
    assert website_line(client.get("/products/3/edit").text) == (
        "As saved, on the website.")
    assert website_line(client.get("/products/4/edit").text) == (
        "As saved, not on the website: no stock.")


def test_the_line_is_website_reasons_for_the_item_as_saved(client, db):
    add_product(db, 1, 1, on_website=False)
    add_photo(db, 1)
    product = psells.all_products(db)[0]

    assert psells.website_reasons(product, True) == ["not ticked"]
    assert website_line(client.get("/products/1/edit").text).endswith(
        "not ticked.")


def test_add_says_what_a_new_item_needs_for_the_website(client):
    assert website_line(client.get("/products/new").text) == (
        "A new item shows on the website once it is listed, has a photo "
        "and is ticked.")


def test_a_problem_alone_opens_more_details_even_with_nothing_typed():
    """A refusal normally comes with something typed, which opens it too;
    this holds even for one that does not."""
    assert web.more_details_open(web.BLANK_PRODUCT,
                                 {"retail_price": "Refused."}, None) is True
    assert web.more_details_open(web.BLANK_PRODUCT,
                                 {"listed_price": "Refused."}, None) is False
    assert web.more_details_open(web.BLANK_PRODUCT,
                                 {"name": "Refused."}, None) is False
