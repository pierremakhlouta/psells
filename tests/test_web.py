"""Tests for the web pages.

The pages are served by the same application as the API, so these use the same
client fixture from conftest.py, against the same in-memory database. A page is
read with table_rows, which parses the HTML and returns what each cell says,
rather than by searching the page for a string.

Three kinds of test live here. What a page shows. That it shows the same figures
the API serves, for the products and for the dashboard, which is the second of
the three rules in web.py and the only one a test can enforce directly. And that text from the database cannot become
markup in the browser.
"""

import os
import re
from datetime import date, timedelta

import pytest
from jinja2 import nodes

import photos
import psells
import web

from helpers import (add_payment, add_product, add_return, add_sale,
                     field_names, figures, form_data, forms, paragraphs,
                     table_rows)


# Column positions in the inventory table, so a test says which figure it
# means rather than which number it is.
ID, NAME, CATEGORY, CONDITION, AVAILABLE, LISTED, PARTNER_CUT, RETAIL, ACTIONS = (
    range(9))


# The inventory page ----------------------------------------------------------

def test_the_inventory_page_is_html(client):
    response = client.get("/")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")


def test_an_empty_inventory_says_so(client):
    """The {% else %} branch of the loop, which runs only when nothing did."""
    assert table_rows(client.get("/").text) == [["No products in stock."]]


def test_a_product_is_one_row_with_every_column(client, db):
    """40 percent of a 100.00 retail price, from the partner_rate fixture."""
    add_product(db, 1, quantity_received=10, name="Jordan 1 Chicago")

    rows = table_rows(client.get("/").text)

    assert rows == [[
        "1", "Jordan 1 Chicago", "Shoes", "Brand new",
        "10", "$90.00", "$40.00", "$100.00", "Sell Return Edit",
    ]]


def test_available_counts_down_from_sales_and_returns(client, db):
    add_product(db, 1, quantity_received=10)
    add_sale(db, 1, item_id=1, quantity=3)
    add_return(db, 1, item_id=1, quantity=1)

    row = table_rows(client.get("/").text)[0]

    assert row[AVAILABLE] == "6"


def test_a_sold_out_product_leaves_the_inventory_for_the_out_of_stock_page(
        client, db):
    add_product(db, 1, quantity_received=2)
    add_sale(db, 1, item_id=1, quantity=2)

    assert table_rows(client.get("/").text) == [["No products in stock."]]
    assert [row[ID] for row in table_rows(client.get("/out-of-stock").text)] == [
        "1"]


def test_a_discontinued_product_says_so_and_shows_its_fixed_cut(client, db):
    add_product(db, 1, quantity_received=1,
                retail_price_cents=0, retail_discontinued=1,
                partner_share_mode="custom_amount",
                partner_share_amount_cents=2500)

    row = table_rows(client.get("/").text)[0]

    assert row[RETAIL] == "Discontinued"
    assert row[PARTNER_CUT] == "$25.00"


def test_a_product_still_sold_at_retail_shows_its_retail_price(client, db):
    add_product(db, 1, quantity_received=1, retail_price_cents=12345)

    row = table_rows(client.get("/").text)[0]

    assert row[RETAIL] == "$123.45"


def test_products_are_listed_in_id_order(client, db):
    add_product(db, 3, quantity_received=1)
    add_product(db, 1, quantity_received=1)
    add_product(db, 2, quantity_received=1)

    ids = [row[ID] for row in table_rows(client.get("/").text)]

    assert ids == ["1", "2", "3"]


# Search ----------------------------------------------------------------------

def add_catalogue(db):
    """Five products across three categories, chosen so that a name search and
    a category search give different answers."""
    add_product(db, 1, quantity_received=1, name="Jordan 1 Chicago")
    add_product(db, 2, quantity_received=1, name="Jordan 4 Bred")
    add_product(db, 3, quantity_received=1, name="Box Logo Hoodie",
                category="Hoodies")
    add_product(db, 4, quantity_received=1, name="Air Max 90")
    add_product(db, 5, quantity_received=1, name="Chicago Bulls Cap",
                category="Hats")


def ids_shown(client, **params):
    """The ids of the product rows on the page, in the order shown.

    A product row has a cell for every column. The one-cell row that says
    nothing matched is not a product, so a search with no match gives [].
    """
    rows = table_rows(client.get("/", params=params).text)

    return [row[ID] for row in rows if len(row) == ACTIONS + 1]


def search_box(page):
    """The one input of the page's GET form."""
    # The name search, not the Go to ID box beside it.
    (form,) = [form for form in forms(page) if form["method"] == "get"
               and not form["action"].endswith("/products/go")]
    (box,) = form["inputs"]

    return form, box


def test_a_search_narrows_the_table_by_name(client, db):
    add_catalogue(db)

    assert ids_shown(client, q="chicago") == ["1", "5"]


def test_a_search_matches_a_category(client, db):
    add_catalogue(db)

    assert ids_shown(client, q="hoodies") == ["3"]


def test_a_search_ignores_case(client, db):
    add_catalogue(db)

    assert ids_shown(client, q="SHOES") == ["1", "2", "4"]


def test_the_page_searches_with_the_command_lines_search(client, db):
    """Same function, so the same answer, for every term tried."""
    add_catalogue(db)
    everything = psells.all_products(db)

    for term in ["jordan", "o", "CHICAGO", "hats", "zzz"]:
        expected = [
            str(product["id"])
            for product in psells.find_items_by_name_or_category(everything,
                                                                 term)
        ]

        assert ids_shown(client, q=term) == expected, term


def test_no_search_term_shows_everything(client, db):
    add_catalogue(db)

    assert ids_shown(client) == ["1", "2", "3", "4", "5"]
    assert ids_shown(client, q="") == ["1", "2", "3", "4", "5"]
    assert ids_shown(client, q="   ") == ["1", "2", "3", "4", "5"]


def test_spaces_around_a_term_are_ignored(client, db):
    """The command line strips what it reads, and so does the page."""
    add_catalogue(db)

    assert ids_shown(client, q="  bred ") == ["2"]


def test_a_search_with_no_match_says_so(client, db):
    add_catalogue(db)

    rows = table_rows(client.get("/", params={"q": "zzz"}).text)

    assert rows == [['No products in stock match "zzz".']]


def test_the_search_goes_through_the_form_the_page_serves(client, db):
    """Read the form's own action and field name, then submit through them.

    A test that built ?q= by hand would pass with the input misnamed, and the
    real search box would do nothing.
    """
    add_catalogue(db)

    form, box = search_box(client.get("/").text)
    response = client.get(form["action"], params={box["name"]: "chicago"})

    assert box["type"] == "search"
    assert [row[ID] for row in table_rows(response.text)] == ["1", "5"]


def test_the_term_is_put_back_in_the_box(client, db):
    add_catalogue(db)

    _, box = search_box(client.get("/", params={"q": " bred "}).text)

    assert box["value"] == "bred"


def test_a_quote_in_the_search_stays_inside_the_value(client, db):
    """Unescaped, the quote would close value early and add an attribute."""
    term = '" autofocus onfocus="alert(1)'

    page = client.get("/", params={"q": term}).text
    _, box = search_box(page)

    assert box["value"] == term
    assert "onfocus" not in box
    assert 'onfocus="alert(1)"' not in page


def test_a_search_does_not_change_the_dashboard(client, db):
    """The panel describes the business, not the rows that happen to show."""
    add_catalogue(db)
    add_sale(db, 1, item_id=3, quantity=1)

    everything = figures(client.get("/").text)
    searched = figures(client.get("/", params={"q": "chicago"}).text)

    assert searched == everything


# The out-of-stock page -------------------------------------------------------

# Column positions in the out-of-stock table: the inventory's, with the reason
# after Available.
(OUT_ID, OUT_NAME, OUT_CATEGORY, OUT_CONDITION, OUT_AVAILABLE, OUT_REASON,
 OUT_LISTED, OUT_PARTNER_CUT, OUT_RETAIL, OUT_ACTIONS) = range(10)


def out_of_stock_rows(client, **params):
    return table_rows(client.get("/out-of-stock", params=params).text)


def add_both_kinds(db):
    """Two products in stock and three out, one for each reason, with
    "Chicago" in the name of one of each kind."""
    add_product(db, 1, quantity_received=3, name="Jordan 1 Chicago")
    add_product(db, 2, quantity_received=2, name="Air Max 90")
    add_product(db, 3, quantity_received=2, name="Chicago Bulls Cap",
                category="Hats")
    add_product(db, 4, quantity_received=1, name="Box Logo Hoodie",
                category="Hoodies")
    add_product(db, 5, quantity_received=3, name="Jordan 4 Bred")
    add_sale(db, 1, item_id=1, quantity=1)
    add_sale(db, 2, item_id=3, quantity=2)
    add_return(db, 1, item_id=4, quantity=1)
    add_sale(db, 3, item_id=5, quantity=2)
    add_return(db, 2, item_id=5, quantity=1)


def test_the_out_of_stock_page_is_html(client):
    response = client.get("/out-of-stock")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")


def test_with_nothing_out_of_stock_the_page_says_so_and_has_no_table(client,
                                                                     db):
    add_product(db, 1, quantity_received=1)
    page = client.get("/out-of-stock").text

    assert "<table" not in page
    assert paragraphs(page, "empty") == [("No products are out of stock.", [])]


def test_every_product_is_on_exactly_one_of_the_two_pages(client, db):
    add_both_kinds(db)

    inventory = [row[ID] for row in table_rows(client.get("/").text)]
    out = [row[OUT_ID] for row in out_of_stock_rows(client)]

    assert inventory == ["1", "2"]
    assert out == ["3", "4", "5"]
    assert sorted(inventory + out) == sorted(
        str(p["id"]) for p in client.get("/products").json())


def test_each_out_of_stock_row_gives_the_reason_psells_gives(client, db):
    add_both_kinds(db)

    reasons = {row[OUT_ID]: row[OUT_REASON] for row in out_of_stock_rows(client)}

    assert reasons == {"3": "Sold out", "4": "Returned",
                       "5": "2 sold, 1 returned of 3"}
    for product in psells.out_of_stock_products(db):
        assert reasons[str(product["id"])] == psells.out_of_stock_reason(
            product)


def test_the_out_of_stock_page_shows_what_the_api_serves(client, db):
    add_both_kinds(db)
    add_product(db, 6, quantity_received=1, name="Odd cut",
                retail_price_cents=10003, partner_share_mode="custom_percent",
                partner_share_percent=12.5)
    add_sale(db, 4, item_id=6, quantity=1)

    rows = out_of_stock_rows(client)

    assert rows == [
        [str(p["id"]), p["name"], p["category"], p["condition"],
         str(p["quantity_available"]), p["reason"],
         psells.format_cents(p["listed_price_cents"]),
         psells.format_cents(p["partner_share_cents"]),
         "Discontinued" if p["retail_discontinued"]
         else psells.format_cents(p["retail_price_cents"]), "Edit"]
        for p in client.get("/products/out-of-stock").json()
    ]


def test_each_page_searches_only_its_own_products(client, db):
    add_both_kinds(db)

    assert ids_shown(client, q="chicago") == ["1"]
    assert [row[OUT_ID] for row in out_of_stock_rows(client, q="chicago")] == [
        "3"]
    assert [row[OUT_ID] for row in out_of_stock_rows(client, q=" HOODIES ")] == [
        "4"]


def test_the_out_of_stock_page_searches_with_the_command_lines_search(client,
                                                                      db):
    add_both_kinds(db)
    out = psells.out_of_stock_products(db)

    for term in ["jordan", "o", "CHICAGO", "hats", "zzz"]:
        expected = [str(product["id"]) for product in
                    psells.find_items_by_name_or_category(out, term)]
        shown = [row[OUT_ID] for row in out_of_stock_rows(client, q=term)]

        assert shown == expected, term


def test_an_out_of_stock_search_with_no_match_says_so(client, db):
    add_both_kinds(db)
    page = client.get("/out-of-stock", params={"q": "air max"}).text

    assert "<table" not in page
    assert paragraphs(page, "empty") == [
        ('No out-of-stock products match "air max".', [])]


def test_the_out_of_stock_search_goes_through_its_own_form(client, db):
    add_both_kinds(db)

    form, box = search_box(client.get("/out-of-stock").text)
    response = client.get(form["action"], params={box["name"]: "bred"})

    assert form["action"].endswith("/out-of-stock")
    assert [row[OUT_ID] for row in table_rows(response.text)] == ["5"]


def test_out_of_stock_rows_offer_edit_and_the_edit_page_offers_delete(client,
                                                                      db):
    add_both_kinds(db)
    page = client.get("/out-of-stock").text

    assert {row[OUT_ACTIONS] for row in table_rows(page)} == {"Edit"}
    assert "/delete" not in page
    assert "/products/4/delete" in client.get("/products/4/edit").text


def test_markup_in_a_name_is_escaped_on_the_out_of_stock_page(client, db):
    name = '<script>alert("x")</script>'
    add_product(db, 1, quantity_received=1, name=name)
    add_sale(db, 1, item_id=1, quantity=1)

    page = client.get("/out-of-stock").text

    assert "<script>" not in page
    assert out_of_stock_rows(client)[0][OUT_NAME] == name


def test_every_page_links_to_the_out_of_stock_page_from_the_nav(client, db):
    add_product(db, 1, quantity_received=1)

    for path in ["/", "/out-of-stock", "/products/new", "/products/1/edit",
                 "/payments/new"]:
        page = client.get(path).text
        current = ' aria-current="page"' if path == "/out-of-stock" else ""
        assert f'href="http://testserver/out-of-stock"{current}>Out of stock</a>' in page


def test_selling_the_last_unit_is_confirmed_with_a_link_to_out_of_stock(
        client, db):
    add_product(db, 1, quantity_received=2, name="Jordan 1 Chicago")

    response = submit_sale_form(client, quantity="2", sale_price="90.00",
                                follow_redirects=True)
    notices = paragraphs(response.text, "notice")

    assert notices == [
        ("Recorded a sale of Jordan 1 Chicago, id 1.", []),
        ("Jordan 1 Chicago has no units available, so it is listed under "
         "Out of stock.", ["http://testserver/out-of-stock"]),
    ]
    assert table_rows(response.text) == [["No products in stock."]]


def test_a_sale_that_leaves_stock_has_no_out_of_stock_notice(client, db):
    add_product(db, 1, quantity_received=2, name="Jordan 1 Chicago")

    response = submit_sale_form(client, quantity="1", sale_price="90.00",
                                follow_redirects=True)

    assert paragraphs(response.text, "notice") == [
        ("Recorded a sale of Jordan 1 Chicago, id 1.", [])]


def test_returning_the_last_unit_is_confirmed_with_the_same_link(client, db):
    add_product(db, 1, quantity_received=1, name="Box Logo Hoodie")

    response = submit_return_form(client, quantity="1", follow_redirects=True)
    (_, (_, links)) = paragraphs(response.text, "notice")

    assert links == ["http://testserver/out-of-stock"]


def test_an_edit_of_a_sold_out_item_stays_on_its_page(client, db):
    add_product(db, 1, quantity_received=1, name="Sold Hoodie")
    add_sale(db, 1, item_id=1, quantity=1)

    response = submit_edit_form(client, notes="Kept the box",
                                follow_redirects=True)
    texts = [text for text, _ in paragraphs(response.text, "notice")]

    assert str(response.url) == "http://testserver/products/1/edit?saved=yes"
    assert texts == ["Saved."]


# The history pages -----------------------------------------------------------

HISTORY_PAGES = {
    "/sales-history": "No sales recorded yet.",
    "/returns-history": "No returns recorded yet.",
    "/payments-history": "No payments recorded yet.",
}


def add_history(db):
    """Sales, returns and payments entered out of date order, with two of
    each on one date, so the order shown is the page's own."""
    add_product(db, 1, quantity_received=10, name="Jordan 1 Chicago")
    add_product(db, 2, quantity_received=5, name="Box Logo Hoodie",
                category="Hoodies")
    add_sale(db, 1, item_id=1, quantity=1, sale_price_cents=9000,
             partner_share_cents=3500, date="2026-09-03")
    add_sale(db, 2, item_id=2, quantity=3, sale_price_cents=12550,
             partner_share_cents=4020, date="2026-09-10")
    add_sale(db, 3, item_id=1, quantity=2, sale_price_cents=8800,
             partner_share_cents=3333, date="2026-09-03")
    add_return(db, 1, item_id=2, quantity=1, date="2026-09-12",
               notes="Torn seam")
    add_return(db, 2, item_id=1, quantity=1, date="2026-09-05",
               notes="Wrong size")
    add_return(db, 3, item_id=1, quantity=2, date="2026-09-12")
    add_payment(db, 1, 5000, "First transfer", date="2026-09-15")
    add_payment(db, 2, 12345, "", date="2026-09-20")
    add_payment(db, 3, 0, "Nothing owed", date="2026-09-15")


@pytest.mark.parametrize("path", HISTORY_PAGES)
def test_an_empty_history_page_says_so_and_has_no_table(client, path):
    response = client.get(path)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "<table" not in response.text
    assert paragraphs(response.text, "empty") == [(HISTORY_PAGES[path], [])]


@pytest.mark.parametrize("path", HISTORY_PAGES)
def test_every_page_links_to_the_history_pages_from_the_nav(client, db, path):
    add_product(db, 1, quantity_received=1)
    label = {"/sales-history": "Sales history",
             "/returns-history": "Returns history",
             "/payments-history": "Payment history"}[path]

    for page in ["/", "/out-of-stock", *HISTORY_PAGES, "/products/new",
                 "/products/1/edit", "/payments/new"]:
        # Marked as the current page on its own page, and only there.
        current = ' aria-current="page"' if page == path else ""
        assert f'href="http://testserver{path}"{current}>{label}</a>' in client.get(
            page).text, page


def current_links(html):
    return re.findall(r'<a href="[^"]*" aria-current="page"[^>]*>([^<]*)</a>', html)


@pytest.mark.parametrize("path, label", [
    ("/", "In stock"), ("/pipeline", "Pipeline"),
    ("/price-drops", "Price drops"),
    ("/out-of-stock", "Out of stock"),
    ("/sales-history", "Sales history"), ("/returns-history", "Returns history"),
    ("/payments-history", "Payment history"), ("/analytics", "Analytics"),
    ("/products/new", "Add product"), ("/payments/new", "Record payment"),
    ("/settings", "\u2699"),
])
def test_the_menu_marks_the_page_being_shown(client, db, path, label):
    assert current_links(client.get(path).text) == [label]


def test_a_page_not_in_the_menu_marks_none(client, db):
    add_product(db, 1, quantity_received=1)

    for page in ["/products/1/edit", "/products/1/sell", "/products/1/return"]:
        assert current_links(client.get(page).text) == [], page


def test_the_sales_page_shows_sales_history_newest_first(client, db):
    add_history(db)

    rows = table_rows(client.get("/sales-history").text)

    assert rows == [
        # Date, product, category, quantity and the partner's cut first, so
        # a picture of those shows the partner nothing of the prices.
        ["2026-09-10", "Box Logo Hoodie", "Hoodies", "3",
         "$120.60", "$125.50", "$376.50", "$255.90", "Edit Delete"],
        ["2026-09-03", "Jordan 1 Chicago", "Shoes", "2",
         "$66.66", "$88.00", "$176.00", "$109.34", "Edit Delete"],
        ["2026-09-03", "Jordan 1 Chicago", "Shoes", "1",
         "$35.00", "$90.00", "$90.00", "$55.00", "Edit Delete"],
    ]


def test_the_sales_page_shows_what_sales_history_returns(client, db):
    add_history(db)

    rows = table_rows(client.get("/sales-history").text)

    assert rows == [
        [str(sale["date"]), sale["name"], sale["category"],
         str(sale["quantity"]), psells.format_cents(sale["partner_cut_cents"]),
         psells.format_cents(sale["sale_price_cents"]),
         psells.format_cents(sale["sale_total_cents"]),
         psells.format_cents(sale["profit_cents"]), "Edit Delete"]
        for sale in psells.sales_history(db)
    ]


def test_editing_a_product_never_changes_its_row_in_the_sales_page(client,
                                                                   db):
    add_history(db)
    before = table_rows(client.get("/sales-history").text)

    submit_edit_form(client, listed_price="10.00", retail_price="20.00",
                     partner_share_mode="custom_percent",
                     partner_share_percent="90")
    after = table_rows(client.get("/sales-history").text)

    assert stored(db)["listed_price_cents"] == 1000
    assert after == before


def test_the_returns_page_shows_returns_newest_first_with_notes(client, db):
    add_history(db)

    rows = table_rows(client.get("/returns-history").text)

    assert rows == [
        ["2026-09-12", "Jordan 1 Chicago", "Shoes", "2", "", "Edit Delete"],
        ["2026-09-12", "Box Logo Hoodie", "Hoodies", "1", "Torn seam", "Edit Delete"],
        ["2026-09-05", "Jordan 1 Chicago", "Shoes", "1", "Wrong size", "Edit Delete"],
    ]


def test_the_payments_page_shows_payments_newest_first(client, db):
    add_history(db)

    rows = table_rows(client.get("/payments-history").text)

    assert rows == [
        ["2026-09-20", "$123.45", "", "Edit Delete"],
        ["2026-09-15", "$0.00", "Nothing owed", "Edit Delete"],
        ["2026-09-15", "$50.00", "First transfer", "Edit Delete"],
    ]


def test_the_history_pages_show_what_the_api_serves(client, db):
    add_history(db)
    money = psells.format_cents

    assert table_rows(client.get("/sales-history").text) == [
        [s["date"], s["name"], s["category"], str(s["quantity"]),
         money(s["partner_cut_cents"]), money(s["sale_price_cents"]),
         money(s["sale_total_cents"]), money(s["profit_cents"]),
         "Edit Delete"]
        for s in client.get("/sales").json()
    ]
    assert table_rows(client.get("/returns-history").text) == [
        [r["date"], r["name"], r["category"], str(r["quantity"]), r["notes"],
         "Edit Delete"]
        for r in client.get("/returns").json()
    ]
    assert table_rows(client.get("/payments-history").text) == [
        [p["date"], money(p["amount_cents"]), p["notes"], "Edit Delete"]
        for p in client.get("/payments").json()
    ]


def test_a_payment_recorded_on_the_page_appears_in_the_history(client, db):
    form = payment_form_of(client)
    data = form_data(form)
    data.update(amount="75.25", date="2026-09-30", notes="Cash")
    client.post(form["action"], data=data)

    rows = table_rows(client.get("/payments-history").text)

    assert rows == [["2026-09-30", "$75.25", "Cash", "Edit Delete"]]


def test_markup_in_history_text_is_escaped(client, db):
    name = '<script>alert("x")</script>'
    add_product(db, 1, quantity_received=5, name=name)
    add_sale(db, 1, item_id=1, quantity=1)
    add_return(db, 1, item_id=1, quantity=1, notes=name)
    add_payment(db, 1, 100, name)

    for path, column in [("/sales-history", 1), ("/returns-history", 1),
                         ("/returns-history", 4), ("/payments-history", 2)]:
        page = client.get(path).text

        assert "<script>" not in page, path
        assert table_rows(page)[0][column] == name, path


# Correcting a sale, return or payment ---------------------------------------------

def posting_form(page):
    (form,) = [form for form in forms(page) if form["method"] == "post"]
    return form


def submit_served_form(client, path, **typed):
    """Open a page, fill in its one posting form as served, and submit it."""
    form = posting_form(client.get(path).text)
    data = form_data(form)
    data.update(typed)
    return client.post(form["action"], data=data, follow_redirects=False)


def corrections(db):
    return db.execute("SELECT record_type, record_id, action FROM corrections "
                      "ORDER BY id").fetchall()


def test_every_history_row_links_to_its_edit_and_delete_pages(client, db):
    add_history(db)

    for path, kind in [("/sales-history", "sales"),
                       ("/returns-history", "returns"),
                       ("/payments-history", "payments")]:
        page = client.get(path).text
        for record_id in (1, 2, 3):
            assert f'href="http://testserver/{kind}-history/{record_id}/edit"' in page
            assert f'href="http://testserver/{kind}-history/{record_id}/delete"' in page


def test_a_sale_edit_form_starts_from_the_sale_and_shows_what_stays(client,
                                                                    db):
    add_history(db)

    page = client.get("/sales-history/3/edit").text
    form = posting_form(page)

    assert form["action"].endswith("/sales-history/3/edit")
    assert form_data(form) == {"quantity": "2", "sale_price": "88.00",
                               "date": "2026-09-03"}
    assert figures(page)["Product"] == "Jordan 1 Chicago, id 1"
    assert figures(page)["Partner cut per unit, frozen"] == "$33.33"
    assert figures(page)["Available now"] == str(
        web.find_product(db, 1)["quantity_available"])


def test_editing_a_sale_from_its_form_saves_logs_and_says_so(client, db):
    add_history(db)

    response = submit_served_form(client, "/sales-history/3/edit",
                                  quantity="1", sale_price="80.00")

    assert response.status_code == 303
    assert response.headers["location"].endswith("/sales-history?edited=3")
    page = client.get(response.headers["location"]).text
    assert paragraphs(page, "notice") == [
        ("Saved changes to the sale of Jordan 1 Chicago dated 2026-09-03.", [])]
    edited = psells.find_sale(db, 3)
    assert (edited["quantity"], edited["sale_price_cents"],
            edited["partner_share_cents"]) == (1, 8000, 3333)
    assert corrections(db) == [{"record_type": "sale", "record_id": 3,
                                "action": "edit"}]


def test_a_sale_edit_with_wrong_text_is_shown_again_and_changes_nothing(
        client, db):
    add_history(db)

    response = submit_served_form(client, "/sales-history/3/edit",
                                  quantity="two", sale_price="-1")

    assert response.status_code == 422
    assert "Nothing was changed." in response.text
    assert posting_form(response.text)["inputs"][1]["value"] == "two"
    assert psells.find_sale(db, 3)["quantity"] == 2
    assert corrections(db) == []


def test_a_sale_edit_past_the_stock_is_a_409_with_the_reason(client, db):
    add_history(db)
    most = web.find_product(db, 1)["quantity_available"] + 2

    response = submit_served_form(client, "/sales-history/3/edit",
                                  quantity=str(most + 1))

    assert response.status_code == 409
    assert f"can be at most {most}, not {most + 1}." in response.text
    assert corrections(db) == []


def test_the_delete_page_says_what_deleting_a_sale_changes(client, db):
    add_history(db)

    page = client.get("/sales-history/2/delete").text

    assert paragraphs(page, "lead") == [(
        "Deleting it gives its 3 sold back to Box Logo Hoodie's stock, and "
        "lowers revenue by $376.50, the partner share earned by $120.60 and "
        "profit by $255.90. The sale as it was is kept in the corrections "
        "log.", [])]
    assert psells.find_sale(db, 2) is not None


def test_deleting_a_sale_from_its_confirmation(client, db):
    add_history(db)
    before = psells.dashboard_totals(db)

    response = submit_served_form(client, "/sales-history/2/delete")

    assert response.status_code == 303
    assert response.headers["location"].endswith("/sales-history?deleted=2")
    page = client.get(response.headers["location"]).text
    assert paragraphs(page, "notice") == [
        ("Deleted the sale dated 2026-09-10. It is kept in the corrections "
         "log.", [])]
    assert psells.find_sale(db, 2) is None
    after = psells.dashboard_totals(db)
    assert before["total_revenue"] - after["total_revenue"] == 37650
    assert corrections(db) == [{"record_type": "sale", "record_id": 2,
                                "action": "delete"}]


def test_a_notice_names_only_a_record_the_log_or_the_list_has(client, db):
    """deleted=3 names a sale that was edited, not deleted: the log has a row
    for it, but not a delete."""
    add_history(db)
    psells.update_sale(db, 3, 1, 8800, "2026-09-03")

    for query in ["?deleted=2", "?deleted=3", "?deleted=99", "?deleted=abc",
                  "?edited=99", "?edited=abc"]:
        page = client.get("/sales-history" + query).text
        assert paragraphs(page, "notice") == [], query


def test_editing_and_deleting_a_return_from_its_pages(client, db):
    add_history(db)

    edited = submit_served_form(client, "/returns-history/1/edit",
                                quantity="2", notes="Both torn")
    deleted = submit_served_form(client, "/returns-history/2/delete")

    assert edited.headers["location"].endswith("/returns-history?edited=1")
    assert deleted.headers["location"].endswith("/returns-history?deleted=2")
    assert (psells.find_return(db, 1)["quantity"],
            psells.find_return(db, 1)["notes"]) == (2, "Both torn")
    assert psells.find_return(db, 2) is None
    assert [c["action"] for c in corrections(db)] == ["edit", "delete"]


def test_editing_and_deleting_a_payment_from_its_pages(client, db):
    add_history(db)

    edit_page = client.get("/payments-history/1/edit").text
    edited = submit_served_form(client, "/payments-history/1/edit",
                                amount="45.00")
    deleted = submit_served_form(client, "/payments-history/2/delete")

    assert form_data(posting_form(edit_page)) == {
        "amount": "50.00", "date": "2026-09-15", "notes": "First transfer"}
    assert edited.headers["location"].endswith("/payments-history?edited=1")
    assert deleted.headers["location"].endswith("/payments-history?deleted=2")
    assert psells.dashboard_totals(db)["total_paid"] == 4500
    assert paragraphs(client.get(deleted.headers["location"]).text,
                      "notice") == [
        ("Deleted the payment dated 2026-09-20. It is kept in the corrections "
         "log.", [])]


@pytest.mark.parametrize("kind", ["sales", "returns", "payments"])
@pytest.mark.parametrize("action", ["edit", "delete"])
def test_a_record_that_does_not_exist_is_a_404_page(client, db, kind, action):
    path = f"/{kind}-history/99/{action}"

    for response in (client.get(path), client.post(path)):
        assert response.status_code == 404
        assert "There is no" in response.text


def test_opening_a_delete_page_deletes_nothing(client, db):
    add_history(db)

    for kind in ("sales", "returns", "payments"):
        assert client.get(f"/{kind}-history/1/delete").status_code == 200

    assert corrections(db) == []
    assert psells.find_sale(db, 1) is not None


def test_markup_in_notes_is_escaped_on_the_correction_pages(client, db):
    name = '<script>alert("x")</script>'
    add_product(db, 1, quantity_received=5)
    add_return(db, 1, item_id=1, quantity=1, notes=name)

    for path in ["/returns-history/1/edit", "/returns-history/1/delete"]:
        assert "<script>" not in client.get(path).text, path


# Adding a product ------------------------------------------------------------

def add_form(client):
    """The form the add page serves, read the way a browser reads it."""
    (form,) = [form for form in forms(client.get("/products/new").text)
               if form["method"] == "post"]

    return form


def submit_add_form(client, follow_redirects=False, headers=None, **typed):
    """Fill in the served form and submit it through its own action.

    Starts from what the blank form would send, so a field the page forgot to
    offer is missing here too, then applies what the test types.
    """
    form = add_form(client)
    data = form_data(form)
    data.update(typed)

    return client.post(form["action"], data=data, headers=headers or {},
                       follow_redirects=follow_redirects)


GOOD = {
    "category": "Shoes",
    "name": "Jordan 1 Chicago",
    "quantity_received": "10",
    "retail_price": "100.00",
    "listed_price": "90.00",
    "condition": "Brand new",
}


def field(form, name):
    (found,) = [f for f in form["inputs"] if f.get("name") == name]

    return found


def products_stored(db):
    return db.execute("SELECT COUNT(*) AS n FROM products").fetchone()["n"]


def test_the_add_form_offers_every_field_the_reader_reads(client, db):
    """Three lists of the same names: the form, the model that receives it,
    and psells. A field missing from any one would be silently dropped."""
    form = add_form(client)
    offered = field_names(form)

    assert form["method"] == "post"
    assert form["action"].endswith("/products/new")
    # Every field but Listed (a new item is listed from its page, once it
    # has its photos), and the photos to add with it.
    assert offered == set(psells.PRODUCT_FORM_FIELDS) - {"listed"} | {"photos"}
    assert form["enctype"] == "multipart/form-data"
    # And the version, which only the edit form carries, hidden.
    assert set(web.ProductForm.model_fields) == (
        set(psells.PRODUCT_FORM_FIELDS) | {"version"})
    add_product(db, 1, quantity_received=1)
    # The photos travel with the edit form's fields too (27 November 2026).
    assert field_names(edit_form(client)) == (
        set(psells.PRODUCT_FORM_FIELDS) | {"version", "photos"})
    assert edit_form(client)["enctype"] == "multipart/form-data"


def test_a_blank_form_starts_empty_on_the_default_share(client):
    data = form_data(add_form(client))

    assert data.pop("partner_share_mode") == "default"
    assert set(data.values()) == {""}


def test_adding_a_product_answers_303_to_its_own_page(client, db):
    """303, not 307: a 307 would make the browser post the form again."""
    response = submit_add_form(client, **GOOD)
    # The database's sequence chose the id, so read it rather than assume it.
    new_id = db.execute("SELECT id FROM products").fetchone()["id"]

    assert response.status_code == 303
    assert response.headers["location"].endswith(
        f"/products/{new_id}/edit?added=yes")
    assert products_stored(db) == 1


def test_the_product_is_stored_as_typed_and_in_cents(client, db):
    submit_add_form(client, **GOOD, notes="boxed")

    stored = dict(db.execute("SELECT * FROM products").fetchone())

    assert stored["name"] == "Jordan 1 Chicago"
    assert stored["quantity_received"] == 10
    assert stored["retail_price_cents"] == 10000
    assert stored["listed_price_cents"] == 9000
    assert stored["notes"] == "boxed"
    assert stored["partner_share_mode"] == "default"


def test_after_adding_the_items_page_shows_it_and_says_so(client, db):
    page = submit_add_form(client, follow_redirects=True, **GOOD).text
    new_id = db.execute("SELECT id FROM products").fetchone()["id"]

    assert f"Edit product {new_id}" in page
    assert paragraphs(page, "notice")[0][0] == (
        f"Added Jordan 1 Chicago, id {new_id}.")
    # A word typed into the address on another item says nothing.
    assert paragraphs(client.get(f"/products/{new_id}/edit?added=no").text,
                      "notice") == []


@pytest.mark.parametrize("typed, expected", [
    ({"partner_share_mode": "custom_percent", "partner_share_percent": "35.5"},
     ("custom_percent", 35.5, None, 0)),
    ({"partner_share_mode": "custom_amount", "partner_share_amount": "12.50"},
     ("custom_amount", None, 1250, 0)),
    ({"retail_discontinued": "yes", "retail_price": "",
      "partner_share_mode": "custom_amount", "partner_share_amount": "7.00"},
     ("custom_amount", None, 700, 1)),
])
def test_each_partner_share_is_stored(client, db, typed, expected):
    response = submit_add_form(client, **{**GOOD, **typed})

    assert response.status_code == 303
    assert tuple(db.execute(
        "SELECT partner_share_mode, partner_share_percent, "
        "partner_share_amount_cents, retail_discontinued FROM products"
    ).fetchone().values()) == expected


def test_the_form_stores_what_create_product_would(client, db):
    """Same values by both routes, same row apart from the id."""
    submit_add_form(client, **GOOD, notes="boxed")
    psells.create_product(
        db, category="Shoes", name="Jordan 1 Chicago", quantity_received=10,
        retail_discontinued=False, retail_price_cents=10000,
        listed_price_cents=9000, condition="Brand new", notes="boxed",
        partner_share_mode="default", partner_share_percent=None,
        partner_share_amount_cents=None,
    )

    first, second = [dict(row) for row in db.execute(
        "SELECT * FROM products ORDER BY id")]
    first.pop("id")
    second.pop("id")

    assert first == second


def test_an_empty_form_is_refused_with_422_and_nothing_stored(client, db):
    response = submit_add_form(client)

    assert response.status_code == 422
    assert products_stored(db) == 0
    assert "The product was not added." in response.text


def test_a_refused_form_keeps_everything_typed(client, db):
    """One typo, and every other field, the box and the dropdown come back."""
    typed = {**GOOD, "listed_price": "9O.00", "notes": "boxed, <10 only",
             "retail_discontinued": "yes", "retail_price": "",
             "partner_share_mode": "custom_amount",
             "partner_share_amount": "12.50"}

    response = submit_add_form(client, **typed)
    form = forms(response.text)[-1]

    assert response.status_code == 422
    assert form_data(form) == {**typed, "partner_share_percent": "",
                               "marketplace_price": "", "details": "",
                               "photos": ""}
    assert "checked" in field(form, "retail_discontinued")
    assert field(form, "partner_share_mode")["value"] == "custom_amount"
    assert field(form, "listed_price")["aria-invalid"] == "true"
    assert psells.MONEY_TEXT_PROBLEM in response.text


def test_markup_typed_into_the_form_stays_text_when_shown_again(client, db):
    response = submit_add_form(client, **{**GOOD, "listed_price": "abc",
                                          "name": '<script>alert("x")</script>'})

    assert response.status_code == 422
    assert "<script>" not in response.text
    assert field(forms(response.text)[-1], "name")["value"] == (
        '<script>alert("x")</script>')


def test_a_forged_mode_is_refused_as_bad_input_not_a_server_error(client, db):
    response = submit_add_form(client, **GOOD, partner_share_mode="everything")

    assert response.status_code == 422
    assert products_stored(db) == 0


def test_a_percentage_of_nan_is_refused(client, db):
    response = submit_add_form(client, **GOOD,
                               partner_share_mode="custom_percent",
                               partner_share_percent="nan")

    assert response.status_code == 422
    assert products_stored(db) == 0


def test_the_confirmation_names_only_a_product_that_exists(client, db):
    add_product(db, 1, quantity_received=1, name="Jordan 1 Chicago")

    for added in ["999", "abc", "", "1.0"]:
        page = client.get("/", params={"added": added})

        assert page.status_code == 200
        assert "Added " not in page.text, added

    assert "Added Jordan 1 Chicago, id 1." in client.get(
        "/", params={"added": "1"}).text


def test_an_add_from_another_site_is_refused(client, db):
    response = submit_add_form(client, **GOOD,
                               headers={"Origin": "https://evil.example"})

    assert response.status_code == 403
    assert products_stored(db) == 0


# Editing a product -----------------------------------------------------------

def product_form_in(html):
    """The product form on an Edit page, not the photo upload below it."""
    (form,) = [form for form in forms(html) if form["method"] == "post"
               and form["action"].endswith("/edit")]

    return form


def edit_form(client, product_id=1):
    return product_form_in(client.get(f"/products/{product_id}/edit").text)


def submit_edit_form(client, product_id=1, follow_redirects=False,
                     headers=None, **typed):
    """Submit the edit form as served, with what the test types on top."""
    form = edit_form(client, product_id)
    data = form_data(form)
    data.update(typed)

    return client.post(form["action"], data=data, headers=headers or {},
                       follow_redirects=follow_redirects)


def stored(db, product_id=1):
    return dict(db.execute("SELECT * FROM products WHERE id = %s",
                           (product_id,)).fetchone())


def test_every_row_links_to_its_edit_page(client, db):
    add_product(db, 7, quantity_received=1)

    page = client.get("/").text

    assert 'href="http://testserver/products/7/edit"' in page
    assert table_rows(page)[0][ACTIONS] == "Sell Return Edit"


def test_the_edit_form_opens_filled_with_the_product(client, db):
    add_product(db, 1, quantity_received=10, notes="boxed",
                partner_share_mode="custom_percent",
                partner_share_percent=33.333333,
                marketplace_price_cents=7550, details="With its box")

    data = form_data(edit_form(client))

    assert data == {
        "category": "Shoes", "name": "Product 1", "condition": "Brand new",
        "quantity_received": "10", "retail_price": "100.00",
        "listed_price": "90.00", "partner_share_mode": "custom_percent",
        "partner_share_percent": "33.333333", "partner_share_amount": "",
        "notes": "boxed", "marketplace_price": "75.50",
        "details": "With its box", "version": "1", "listed": "yes",
        "photos": "",
    }


@pytest.mark.parametrize("overrides", [
    {},
    {"partner_share_mode": "custom_percent", "partner_share_percent": 33.333333},
    {"partner_share_mode": "custom_amount", "partner_share_amount_cents": 1234},
    {"retail_discontinued": 1, "retail_price_cents": 0,
     "partner_share_mode": "custom_amount", "partner_share_amount_cents": 700},
    {"notes": ""},
    # An item not researched yet, and one researched but not listed.
    {"retail_price_cents": None, "listed_price_cents": None, "condition": None},
    {"listed_price_cents": None, "marketplace_price_cents": 6550,
     "details": "With box"},
    # A category hidden since: the edit keeps it.
    {"category": "Bags"},
    # Also on Instagram, which an unticked box would otherwise clear.
    {"on_instagram": True},
])
def test_saving_the_form_untouched_changes_nothing(client, db, overrides):
    """What the form shows must read back as exactly what is stored,
    including a percentage no short form would survive."""
    add_product(db, 1, quantity_received=10, **overrides)
    db.execute("UPDATE categories SET hidden = true WHERE name = 'Bags'")
    before = stored(db)

    response = submit_edit_form(client)

    assert response.status_code == 303
    after = stored(db)
    # Every save counts, for the check that refuses a stale one; nothing
    # else may change.
    assert after.pop("version") == before.pop("version") + 1
    assert after == before


def test_an_edit_answers_303_back_to_the_item_and_says_so(client, db):
    # Staying on the item's page, not the inventory (27 November 2026).
    add_product(db, 1, quantity_received=10)

    response = submit_edit_form(client, name="Renamed")

    assert response.status_code == 303
    assert response.headers["location"] == (
        "http://testserver/products/1/edit?saved=yes")
    page = client.get(response.headers["location"]).text
    assert [text for text, _ in paragraphs(page, "notice")] == ["Saved."]
    assert 'value="Renamed"' in page
    # Only that word says so.
    assert "Saved." not in client.get("/products/1/edit?saved=no").text


def test_an_edit_stores_every_field_typed(client, db):
    add_product(db, 1, quantity_received=10)

    submit_edit_form(client, category="Hats", quantity_received="12",
                     retail_price="80.00", listed_price="75.50",
                     partner_share_mode="custom_amount",
                     partner_share_amount="20.00", notes="new")

    row = stored(db)

    assert (row["category"], row["quantity_received"],
            row["retail_price_cents"], row["listed_price_cents"],
            row["partner_share_mode"], row["partner_share_amount_cents"],
            row["notes"]) == ("Hats", 12, 8000, 7550, "custom_amount",
                              2000, "new")


def test_emptied_notes_are_cleared(client, db):
    """Decided: on a form that opens filled in, empty means cleared."""
    add_product(db, 1, quantity_received=10, notes="boxed")

    submit_edit_form(client, notes="")

    assert stored(db)["notes"] == ""


def test_an_emptied_name_is_refused_not_kept(client, db):
    add_product(db, 1, quantity_received=10, name="Keep me")

    response = submit_edit_form(client, name="")

    assert response.status_code == 422
    assert stored(db)["name"] == "Keep me"
    assert "Name cannot be blank." in response.text
    assert field(product_form_in(response.text), "name")["value"] == ""


def test_the_intake_floor_is_enforced_from_the_page(client, db):
    add_product(db, 1, quantity_received=10)
    add_sale(db, 1, item_id=1, quantity=4)
    add_return(db, 1, item_id=1, quantity=1)

    response = submit_edit_form(client, quantity_received="4",
                                listed_price="abc")

    assert response.status_code == 422
    assert stored(db)["quantity_received"] == 10
    assert "cannot be less than 5" in response.text
    assert psells.MONEY_TEXT_PROBLEM in response.text


def test_a_refused_edit_keeps_what_was_typed(client, db):
    add_product(db, 1, quantity_received=10)

    response = submit_edit_form(client, name="New name", listed_price="9O",
                                partner_share_mode="custom_amount",
                                partner_share_amount="5.00")
    data = form_data(product_form_in(response.text))

    assert response.status_code == 422
    assert (data["name"], data["listed_price"], data["partner_share_mode"],
            data["partner_share_amount"]) == ("New name", "9O",
                                              "custom_amount", "5.00")


def test_an_edit_never_rewrites_a_sale_from_the_page(client, db):
    add_product(db, 1, quantity_received=10)
    add_sale(db, 1, item_id=1, quantity=2, sale_price_cents=9000,
             partner_share_cents=3500)
    before = figures(client.get("/").text)

    submit_edit_form(client, partner_share_mode="custom_amount",
                     partner_share_amount="1.00")

    assert db.execute("SELECT partner_share_cents FROM sales").fetchone()["partner_share_cents"] == 3500
    assert figures(client.get("/").text) == before


def test_editing_a_product_that_does_not_exist_is_a_404_page(client, db):
    for method in ("get", "post"):
        response = getattr(client, method)("/products/99/edit")

        assert response.status_code == 404
        assert "No product 99" in response.text


def test_an_id_that_is_not_a_number_does_not_match_the_route(client):
    """{product_id:int} in the path: "abc" matches no route and is a 404.
    Written as {product_id}, it would match and fail validation with a 422."""
    for method in ("get", "post"):
        assert getattr(client, method)("/products/abc/edit").status_code == 404


def test_an_edit_from_another_site_is_refused(client, db):
    add_product(db, 1, quantity_received=10, name="Keep me")

    response = submit_edit_form(client, name="Changed",
                                headers={"Origin": "https://evil.example"})

    assert response.status_code == 403
    assert stored(db)["name"] == "Keep me"


# Recording a sale ------------------------------------------------------------

def sale_form_of(client, product_id=1):
    page = client.get(f"/products/{product_id}/sell").text
    posts = [form for form in forms(page) if form["method"] == "post"]

    return page, (posts[0] if posts else None)


def submit_sale_form(client, product_id=1, follow_redirects=False,
                     headers=None, **typed):
    _, form = sale_form_of(client, product_id)
    data = form_data(form)
    data.update(typed)

    return client.post(form["action"], data=data, headers=headers or {},
                       follow_redirects=follow_redirects)


def sales_stored(db):
    return [dict(row) for row in db.execute("SELECT * FROM sales ORDER BY id")]


def test_only_a_product_with_stock_offers_sell(client, db):
    add_product(db, 1, quantity_received=2)
    add_product(db, 2, quantity_received=2)
    add_sale(db, 1, item_id=2, quantity=2)

    rows = {row[ID]: row for row in table_rows(client.get("/").text)}
    out = {row[ID]: row for row in table_rows(client.get("/out-of-stock").text)}

    assert rows.keys() == {"1"}
    assert rows["1"][ACTIONS] == "Sell Return Edit"
    assert out.keys() == {"2"}
    assert out["2"][OUT_ACTIONS] == "Edit"


def test_the_sale_form_offers_the_fields_the_reader_reads(client, db):
    add_product(db, 1, quantity_received=5)

    _, form = sale_form_of(client)

    assert form["action"].endswith("/products/1/sell")
    assert field_names(form) == set(psells.SALE_FORM_FIELDS)
    assert set(web.SaleForm.model_fields) == set(psells.SALE_FORM_FIELDS)
    assert form_data(form) == {"quantity": "1", "sale_price": "",
                               "date": date.today().isoformat()}
    assert field(form, "date")["type"] == "date"


def test_the_sale_form_shows_the_cut_the_api_serves(client, db):
    """The figure on the page is the one that will be frozen onto the sale."""
    add_product(db, 1, quantity_received=5, partner_share_mode="custom_percent",
                partner_share_percent=12.5, retail_price_cents=10003)

    page, _ = sale_form_of(client)
    served = client.get("/products").json()[0]

    assert figures(page)["Partner cut per unit"] == psells.format_cents(
        served["partner_share_cents"])
    assert figures(page)["Available"] == str(served["quantity_available"])


def test_a_sale_answers_303_and_is_stored_with_its_frozen_cut(client, db):
    add_product(db, 1, quantity_received=5)

    response = submit_sale_form(client, quantity="2", sale_price="85.50",
                                date="2026-09-20")

    assert response.status_code == 303
    assert response.headers["location"].endswith("/?sold=1")
    stored = sales_stored(db)
    assert stored == [{
        "id": stored[0]["id"], "date": date(2026, 9, 20), "item_id": 1,
        "quantity": 2, "sale_price_cents": 8550, "partner_share_cents": 4000,
    }]


def test_after_a_sale_the_stock_and_the_dashboard_move(client, db):
    add_product(db, 1, quantity_received=5, name="Jordan 1 Chicago")

    page = submit_sale_form(client, follow_redirects=True, quantity="2",
                            sale_price="90.00").text

    assert "Recorded a sale of Jordan 1 Chicago, id 1." in page
    assert table_rows(page)[0][AVAILABLE] == "3"
    assert figures(page)["Total revenue"] == "$180.00"


def test_the_form_records_what_the_api_would(client, db):
    """The same sale by both front doors, the same row apart from the id."""
    add_product(db, 1, quantity_received=5)

    submit_sale_form(client, quantity="2", sale_price="85.50",
                     date="2026-09-20")
    client.post("/sales", json={"item_id": 1, "quantity": 2,
                                "sale_price_cents": 8550,
                                "date": "2026-09-20"})

    first, second = sales_stored(db)
    first.pop("id")
    second.pop("id")

    assert first == second


def test_a_blank_date_means_today(client, db):
    add_product(db, 1, quantity_received=5)

    submit_sale_form(client, sale_price="90.00", date="")

    assert sales_stored(db)[0]["date"] == date.today()


def test_a_date_without_leading_zeros_is_stored_as_that_day(client, db):
    """2026-9-3 is a real date, and the page stores it as that day, as the
    command line does."""
    add_product(db, 1, quantity_received=5)

    response = submit_sale_form(client, sale_price="90.00", date="2026-9-3")

    assert response.status_code == 303
    assert sales_stored(db)[0]["date"] == date(2026, 9, 3)


@pytest.mark.parametrize("typed, field_name", [
    ({"sale_price": ""}, "sale_price"),
    ({"sale_price": "9O"}, "sale_price"),
    ({"sale_price": "-1.00"}, "sale_price"),
    ({"sale_price": "90", "quantity": "0"}, "quantity"),
    ({"sale_price": "90", "quantity": "two"}, "quantity"),
    ({"sale_price": "90", "date": "2026-02-30"}, "date"),
])
def test_input_wrong_in_itself_is_a_422(client, db, typed, field_name):
    add_product(db, 1, quantity_received=5)

    response = submit_sale_form(client, **typed)

    assert response.status_code == 422
    assert sales_stored(db) == []
    assert field(forms(response.text)[-1], field_name)["aria-invalid"] == "true"


def test_selling_more_than_is_available_is_a_409(client, db):
    """Well formed, and the stock disagrees: create_sale's own sentence,
    beside the quantity, with what was typed kept."""
    add_product(db, 1, quantity_received=3)

    response = submit_sale_form(client, quantity="5", sale_price="90.00")
    form = forms(response.text)[-1]

    assert response.status_code == 409
    assert sales_stored(db) == []
    assert "Only 3 available, so 5 cannot be sold." in response.text
    assert form_data(form)["quantity"] == "5"
    assert form_data(form)["sale_price"] == "90.00"


def test_a_sold_out_product_has_no_form_and_refuses_a_post(client, db):
    add_product(db, 1, quantity_received=1)
    add_sale(db, 1, item_id=1, quantity=1)

    page, form = sale_form_of(client)

    assert form is None
    assert "No stock available to sell." in page

    response = client.post("/products/1/sell",
                           data={"quantity": "1", "sale_price": "90"})

    assert response.status_code == 409
    assert len(sales_stored(db)) == 1


def test_selling_a_product_that_does_not_exist_is_a_404(client, db):
    for method in ("get", "post"):
        response = getattr(client, method)("/products/99/sell")

        assert response.status_code == 404
        assert "No product 99" in response.text

    assert client.get("/products/abc/sell").status_code == 404


def test_a_sale_from_another_site_is_refused(client, db):
    add_product(db, 1, quantity_received=5)

    response = submit_sale_form(client, sale_price="90.00",
                                headers={"Origin": "https://evil.example"})

    assert response.status_code == 403
    assert sales_stored(db) == []


# Recording a return ----------------------------------------------------------

def return_form_of(client, product_id=1):
    page = client.get(f"/products/{product_id}/return").text
    posts = [form for form in forms(page) if form["method"] == "post"]

    return page, (posts[0] if posts else None)


def submit_return_form(client, product_id=1, follow_redirects=False,
                       headers=None, **typed):
    _, form = return_form_of(client, product_id)
    data = form_data(form)
    data.update(typed)

    return client.post(form["action"], data=data, headers=headers or {},
                       follow_redirects=follow_redirects)


def returns_stored(db):
    return [dict(row) for row in db.execute("SELECT * FROM returns ORDER BY id")]


def test_the_return_form_offers_the_fields_the_reader_reads(client, db):
    add_product(db, 1, quantity_received=5)

    _, form = return_form_of(client)

    assert form["action"].endswith("/products/1/return")
    assert field_names(form) == set(psells.RETURN_FORM_FIELDS)
    assert set(web.ReturnForm.model_fields) == set(psells.RETURN_FORM_FIELDS)
    assert form_data(form) == {"quantity": "1",
                               "date": date.today().isoformat(), "notes": ""}


def test_a_return_answers_303_and_is_stored(client, db):
    add_product(db, 1, quantity_received=5, name="Jordan 1 Chicago")

    response = submit_return_form(client, quantity="2", date="2026-9-3",
                                  notes="damaged box")

    assert response.status_code == 303
    assert response.headers["location"].endswith("/?returned=1")
    stored = returns_stored(db)
    assert stored == [{"id": stored[0]["id"], "date": date(2026, 9, 3),
                       "item_id": 1, "quantity": 2, "notes": "damaged box"}]
    assert "Recorded a return of Jordan 1 Chicago, id 1." in client.get(
        response.headers["location"]).text


def test_a_return_moves_stock_and_no_money(client, db):
    add_product(db, 1, quantity_received=5)
    add_sale(db, 1, item_id=1, quantity=1, sale_price_cents=9000,
             partner_share_cents=3500)
    before = figures(client.get("/").text)

    page = submit_return_form(client, follow_redirects=True, quantity="2").text
    after = figures(page)

    assert table_rows(page)[0][AVAILABLE] == "2"
    assert after["Total returned"] == "2"
    assert after["Total available"] == "2"
    for label in ("Total revenue", "Total profit", "Total partner share earned",
                  "Total paid", "Balance owing", "Total received",
                  "Total sold"):
        assert after[label] == before[label], label


@pytest.mark.parametrize("typed, field_name", [
    ({"quantity": ""}, "quantity"),
    ({"quantity": "0"}, "quantity"),
    ({"quantity": "1.5"}, "quantity"),
    ({"date": "2026-02-30"}, "date"),
])
def test_return_input_wrong_in_itself_is_a_422(client, db, typed, field_name):
    add_product(db, 1, quantity_received=5)

    response = submit_return_form(client, **typed)

    assert response.status_code == 422
    assert returns_stored(db) == []
    assert field(forms(response.text)[-1], field_name)["aria-invalid"] == "true"


def test_returning_more_than_is_available_is_a_409(client, db):
    add_product(db, 1, quantity_received=3)

    response = submit_return_form(client, quantity="5", notes="kept")

    assert response.status_code == 409
    assert returns_stored(db) == []
    assert "Only 3 available, so 5 cannot be returned." in response.text
    assert form_data(forms(response.text)[-1])["notes"] == "kept"


def test_a_product_with_no_stock_has_no_return_form(client, db):
    add_product(db, 1, quantity_received=1)
    add_sale(db, 1, item_id=1, quantity=1)

    page, form = return_form_of(client)

    assert form is None
    assert "No stock available to return." in page
    assert client.post("/products/1/return",
                       data={"quantity": "1"}).status_code == 409


def test_returning_a_product_that_does_not_exist_is_a_404(client, db):
    for method in ("get", "post"):
        assert getattr(client, method)("/products/99/return").status_code == 404

    assert client.get("/products/abc/return").status_code == 404


def test_a_return_from_another_site_is_refused(client, db):
    add_product(db, 1, quantity_received=5)

    response = submit_return_form(client,
                                  headers={"Origin": "https://evil.example"})

    assert response.status_code == 403
    assert returns_stored(db) == []


# Recording a payment ---------------------------------------------------------

def payment_form_of(client):
    (form,) = [form for form in forms(client.get("/payments/new").text)
               if form["method"] == "post"]

    return form


def submit_payment_form(client, follow_redirects=False, headers=None,
                        **typed):
    form = payment_form_of(client)
    data = form_data(form)
    data.update(typed)

    return client.post(form["action"], data=data, headers=headers or {},
                       follow_redirects=follow_redirects)


def payments_stored(db):
    return [dict(row) for row in db.execute("SELECT * FROM payments ORDER BY id")]


def test_the_payment_page_is_linked_from_the_nav_and_the_panel(client):
    page = client.get("/").text

    assert page.count('href="http://testserver/payments/new"') == 2


def test_the_payment_form_offers_the_fields_the_reader_reads(client):
    form = payment_form_of(client)

    assert form["action"].endswith("/payments/new")
    assert field_names(form) == set(psells.PAYMENT_FORM_FIELDS)
    assert set(web.PaymentForm.model_fields) == set(psells.PAYMENT_FORM_FIELDS)
    assert form_data(form) == {"amount": "", "date": date.today().isoformat(),
                               "notes": ""}


def test_the_payment_page_shows_the_balance_the_api_serves(client, db):
    add_product(db, 1, quantity_received=5)
    add_sale(db, 1, item_id=1, quantity=2, sale_price_cents=9000,
             partner_share_cents=3500)
    add_payment(db, 1, amount_cents=2000)

    shown = figures(client.get("/payments/new").text)
    served = client.get("/dashboard").json()

    assert shown == {
        "Total partner share earned":
            psells.format_cents(served["total_partner_share_cents"]),
        "Total paid": psells.format_cents(served["total_paid_cents"]),
        "Balance owing": psells.format_cents(served["balance_owing_cents"]),
    }


def test_a_payment_answers_303_and_is_stored(client, db):
    response = submit_payment_form(client, amount="150.00", date="2026-9-14",
                                   notes="e-transfer")

    stored = payments_stored(db)
    payment_id = stored[0]["id"]

    assert response.status_code == 303
    assert response.headers["location"].endswith(f"/?paid={payment_id}")
    assert stored == [{"id": payment_id, "date": date(2026, 9, 14),
                       "amount_cents": 15000, "notes": "e-transfer"}]
    assert "Recorded a payment of $150.00 dated 2026-09-14." in client.get(
        response.headers["location"]).text


def test_a_payment_moves_only_paid_and_the_balance_on_the_page(client, db):
    add_product(db, 1, quantity_received=5)
    add_sale(db, 1, item_id=1, quantity=2, sale_price_cents=9000,
             partner_share_cents=3500)
    before = figures(client.get("/").text)

    after = figures(submit_payment_form(client, follow_redirects=True,
                                        amount="50.00").text)

    assert after["Total paid"] == "$50.00"
    assert after["Balance owing"] == "$20.00"
    for label in before:
        if label not in ("Total paid", "Balance owing"):
            assert after[label] == before[label], label


def test_an_overpayment_shows_a_negative_balance(client, db):
    add_product(db, 1, quantity_received=5)
    add_sale(db, 1, item_id=1, quantity=1, sale_price_cents=2000,
             partner_share_cents=500)

    page = submit_payment_form(client, follow_redirects=True,
                               amount="8.00").text

    assert figures(page)["Balance owing"] == "-$3.00"


def test_the_form_records_what_the_command_lines_function_would(client, db):
    submit_payment_form(client, amount="12.50", date="2026-09-14", notes="n")
    psells.create_payment(db, 1250, "2026-09-14", "n")

    first, second = payments_stored(db)
    first.pop("id")
    second.pop("id")

    assert first == second


def test_a_payment_of_zero_is_accepted_from_the_page(client, db):
    assert submit_payment_form(client, amount="0").status_code == 303
    assert payments_stored(db)[0]["amount_cents"] == 0


@pytest.mark.parametrize("typed, field_name", [
    ({"amount": ""}, "amount"),
    ({"amount": "abc"}, "amount"),
    ({"amount": "12.505"}, "amount"),
    ({"amount": "-5.00"}, "amount"),
    ({"amount": "5", "date": "2026-13-01"}, "date"),
])
def test_payment_input_wrong_in_itself_is_a_422(client, db, typed,
                                                field_name):
    response = submit_payment_form(client, notes="kept", **typed)
    form = forms(response.text)[-1]

    assert response.status_code == 422
    assert payments_stored(db) == []
    assert field(form, field_name)["aria-invalid"] == "true"
    assert form_data(form)["notes"] == "kept"


def test_the_payment_notice_names_only_a_payment_that_exists(client, db):
    """With a payment present, so the lookup actually runs for each value."""
    add_payment(db, 1, amount_cents=15000)

    for paid in ["999", "abc", "1.0", ""]:
        page = client.get("/", params={"paid": paid})

        assert page.status_code == 200, paid
        assert "Recorded a payment" not in page.text, paid

    assert "Recorded a payment of $150.00" in client.get(
        "/", params={"paid": "1"}).text


def test_a_payment_from_another_site_is_refused(client, db):
    response = submit_payment_form(client, amount="100.00",
                                   headers={"Origin": "https://evil.example"})

    assert response.status_code == 403
    assert payments_stored(db) == []


# Deleting a product ----------------------------------------------------------

def delete_form_of(client, product_id=1):
    page = client.get(f"/products/{product_id}/delete").text
    posts = [form for form in forms(page) if form["method"] == "post"]

    return page, (posts[0] if posts else None)


def test_delete_is_offered_from_the_edit_page_not_the_inventory(client, db):
    """Rare and permanent, so one step further away than Sell or Edit."""
    add_product(db, 1, quantity_received=1)

    assert "/products/1/delete" in client.get("/products/1/edit").text
    assert "/delete" not in client.get("/").text
    assert "/delete" not in client.get("/products/new").text


def test_a_product_with_no_history_is_offered_a_delete_button(client, db):
    add_product(db, 1, quantity_received=1)

    page, form = delete_form_of(client)

    assert form["action"].endswith("/products/1/delete")
    assert "there is no undo" in page


def test_deleting_answers_303_and_the_product_is_gone(client, db):
    add_product(db, 1, quantity_received=1, name="Typo product")
    add_product(db, 2, quantity_received=1, name="Keeper")
    _, form = delete_form_of(client)

    response = client.post(form["action"], data=form_data(form),
                           follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "http://testserver/"
    assert [row[NAME] for row in table_rows(client.get("/").text)] == ["Keeper"]


def test_a_product_with_history_gets_the_reason_and_no_button(client, db):
    add_product(db, 1, quantity_received=5)
    add_sale(db, 1, item_id=1, quantity=2)
    add_return(db, 1, item_id=1, quantity=1)

    page, form = delete_form_of(client)

    assert form is None
    assert ("This product has 1 sale and 1 return recorded against it."
            in page)


def test_posting_a_delete_for_a_product_with_history_is_a_409(client, db):
    """No button is offered, but a post can still arrive. It is refused with
    the same sentence, and the product and its sale remain."""
    add_product(db, 1, quantity_received=5)
    add_sale(db, 1, item_id=1, quantity=1)

    response = client.post("/products/1/delete")

    assert response.status_code == 409
    assert "This product has 1 sale recorded against it." in response.text
    assert db.execute("SELECT COUNT(*) AS n FROM products").fetchone()["n"] == 1
    assert db.execute("SELECT COUNT(*) AS n FROM sales").fetchone()["n"] == 1


def test_deleting_a_product_that_does_not_exist_is_a_404(client, db):
    for method in ("get", "post"):
        assert getattr(client, method)("/products/99/delete").status_code == 404

    assert client.get("/products/abc/delete").status_code == 404


def test_a_delete_from_another_site_is_refused(client, db):
    add_product(db, 1, quantity_received=1)

    response = client.post("/products/1/delete",
                           headers={"Origin": "https://evil.example"})

    assert response.status_code == 403
    assert db.execute("SELECT COUNT(*) AS n FROM products").fetchone()["n"] == 1


def test_a_delete_link_alone_deletes_nothing(client, db):
    """Visiting the page, which a prefetch or a link preview might, only
    shows the question."""
    add_product(db, 1, quantity_received=1)

    client.get("/products/1/delete")

    assert db.execute("SELECT COUNT(*) AS n FROM products").fetchone()["n"] == 1


# The dashboard panel ---------------------------------------------------------

# The labels the command line prints, paired with the key /dashboard serves
# each figure under. Money is in cents in the API and formatted on the page.
DASHBOARD = {
    "Total received": "total_received",
    "Total sold": "total_sold",
    "Total available": "total_available",
    "Total returned": "total_returned",
    "Total revenue": "total_revenue_cents",
    "Total profit": "total_profit_cents",
    "Total partner share earned": "total_partner_share_cents",
    "Total paid": "total_paid_cents",
    "Balance owing": "balance_owing_cents",
}


def test_the_dashboard_is_all_zeros_on_an_empty_database(client):
    shown = figures(client.get("/").text)

    assert shown == {
        "Total received": "0",
        "Total sold": "0",
        "Total available": "0",
        "Total returned": "0",
        "Total revenue": "$0.00",
        "Total profit": "$0.00",
        "Total partner share earned": "$0.00",
        "Total paid": "$0.00",
        "Balance owing": "$0.00",
    }


def test_the_dashboard_figures(client, db):
    """Ten received, four sold at 90.00 with a 35.00 cut, one returned, 50.00
    paid. Revenue 360.00, partner share 140.00, profit 220.00, owing 90.00."""
    add_product(db, 1, quantity_received=10)
    add_sale(db, 1, item_id=1, quantity=4,
             sale_price_cents=9000, partner_share_cents=3500)
    add_return(db, 1, item_id=1, quantity=1)
    add_payment(db, 1, amount_cents=5000)

    shown = figures(client.get("/").text)

    assert shown["Total received"] == "10"
    assert shown["Total sold"] == "4"
    assert shown["Total available"] == "5"
    assert shown["Total returned"] == "1"
    assert shown["Total revenue"] == "$360.00"
    assert shown["Total partner share earned"] == "$140.00"
    assert shown["Total profit"] == "$220.00"
    assert shown["Total paid"] == "$50.00"
    assert shown["Balance owing"] == "$90.00"


def test_an_overpaid_partner_shows_a_negative_balance(client, db):
    """The case the sign fix was for, now where a person will see it."""
    add_product(db, 1, quantity_received=1)
    add_sale(db, 1, item_id=1, quantity=1,
             sale_price_cents=2000, partner_share_cents=500)
    add_payment(db, 1, amount_cents=800)

    assert figures(client.get("/").text)["Balance owing"] == "-$3.00"


def test_the_dashboard_shows_the_figures_the_api_serves(client, db):
    """All nine, against /dashboard, on a database with something in it."""
    add_product(db, 1, quantity_received=10)
    add_product(db, 2, quantity_received=3,
                partner_share_mode="custom_amount",
                partner_share_amount_cents=1234)
    add_sale(db, 1, item_id=1, quantity=4,
             sale_price_cents=9001, partner_share_cents=3600)
    add_sale(db, 2, item_id=2, quantity=2,
             sale_price_cents=5000, partner_share_cents=1234)
    add_return(db, 1, item_id=1, quantity=1)
    add_payment(db, 1, amount_cents=20000)

    served = client.get("/dashboard").json()
    shown = figures(client.get("/").text)

    assert shown.keys() == DASHBOARD.keys()

    for label, key in DASHBOARD.items():
        if key.endswith("_cents"):
            assert shown[label] == psells.format_cents(served[key]), label
        else:
            assert shown[label] == str(served[key]), label


# The page and the API agree --------------------------------------------------

def test_the_page_shows_the_figures_the_api_serves(client, db):
    """Every product, one of each partner share mode, and a cut that rounds.

    The API is the published record of these figures and has its own tests
    tying it to psells. This ties the page to the API, so the page cannot drift
    from psells without one of the two failing. The API's cents go through
    format_cents here only to compare like with like.
    """
    add_product(db, 1, quantity_received=10)
    add_product(db, 2, quantity_received=5,
                retail_price_cents=10003,
                partner_share_mode="custom_percent",
                partner_share_percent=12.5)
    add_product(db, 3, quantity_received=4,
                partner_share_mode="custom_amount",
                partner_share_amount_cents=1234)
    add_product(db, 4, quantity_received=1,
                retail_price_cents=0, retail_discontinued=1,
                partner_share_mode="custom_amount",
                partner_share_amount_cents=700)
    add_product(db, 5, quantity_received=1)
    add_sale(db, 1, item_id=1, quantity=4)
    add_sale(db, 2, item_id=5, quantity=1)
    add_return(db, 1, item_id=3, quantity=1)

    served = {p["id"]: p for p in client.get("/products/in-stock").json()}
    shown = {int(row[ID]): row for row in table_rows(client.get("/").text)}

    assert shown.keys() == served.keys() == {1, 2, 3, 4}

    for product_id, product in served.items():
        row = shown[product_id]

        assert row[NAME] == product["name"]
        assert row[AVAILABLE] == str(product["quantity_available"])
        assert row[LISTED] == psells.format_cents(product["listed_price_cents"])
        assert row[PARTNER_CUT] == psells.format_cents(
            product["partner_share_cents"]
        )
        assert row[RETAIL] == ("Discontinued" if product["retail_discontinued"]
                               else psells.format_cents(product["retail_price_cents"]))


# Text from the database stays text -------------------------------------------

def test_markup_in_a_product_name_is_escaped(client, db):
    """A name that is a script must be shown as a name, never run.

    Autoescaping is what does this, and it is switched on by the template's
    file extension. This fails if a template is renamed away from .html, or if
    |safe is ever put on a field from the database.
    """
    name = '<script>alert("x")</script>'
    add_product(db, 1, quantity_received=1, name=name)

    page = client.get("/").text

    assert "<script>" not in page
    assert "&lt;script&gt;" in page
    assert table_rows(page)[0][NAME] == name


def test_a_less_than_sign_in_a_name_is_shown_as_typed(client, db):
    """The everyday case of the same thing: a size note, not an attack."""
    add_product(db, 1, quantity_received=1, name="Slides, size <10 only")

    assert table_rows(client.get("/").text)[0][NAME] == "Slides, size <10 only"


# Where the templates live, and what the API documents ------------------------

def test_the_templates_sit_beside_web_py_not_beside_the_shell(client, db,
                                                              tmp_path,
                                                              monkeypatch):
    """Started from any other directory, the page still renders."""
    add_product(db, 1, quantity_received=1)
    monkeypatch.chdir(tmp_path)

    assert client.get("/").status_code == 200
    assert web.templates.env.loader.searchpath == [
        os.path.join(os.path.dirname(os.path.abspath(web.__file__)),
                     "templates")
    ]


def test_pages_are_not_in_the_api_documentation(client):
    paths = client.get("/openapi.json").json()["paths"]

    assert "/" not in paths
    assert set(paths) == {"/products", "/products/in-stock",
                          "/products/out-of-stock", "/dashboard", "/sales",
                          "/returns", "/payments", "/session",
                          "/sales/{sale_id}", "/returns/{return_id}",
                          "/payments/{payment_id}"}


# Templates format and never compute -----------------------------------------
#
# The third rule, enforced by reading the templates the way Jinja2 does rather
# than by searching them as text. A template that recomputes a figure correctly
# passes every comparison against the API, because it agrees today; this is
# what stops the second copy existing at all.

ARITHMETIC = (nodes.Add, nodes.Sub, nodes.Mul, nodes.Div, nodes.FloorDiv,
              nodes.Mod, nodes.Pow, nodes.Neg)

# Every filter a template may use. Adding one here is a decision, and the
# question to ask is whether it formats or computes.
# percent is the analytics page's, psells.format_ratio: it turns a view's
# fraction into text, as money turns cents into text, and works out nothing.
ALLOWED_FILTERS = {"money", "percent"}


def every_template():
    """Each template's name and the tree Jinja2 parses it into."""
    environment = web.templates.env

    for name in environment.list_templates():
        source = environment.loader.get_source(environment, name)[0]
        yield name, environment.parse(source)


def test_there_are_templates_to_check():
    """So the two tests below cannot pass by finding nothing."""
    names = [name for name, _ in every_template()]

    assert "base.html" in names
    assert "inventory.html" in names
    assert "items.html" in names
    assert "product_form.html" in names
    assert "sale_form.html" in names
    assert "return_form.html" in names
    assert "payment_form.html" in names
    assert "delete_confirm.html" in names
    assert "out_of_stock.html" in names
    assert "sales_history.html" in names
    assert "returns_history.html" in names
    assert "payments_history.html" in names
    assert "record_edit.html" in names
    assert "record_delete.html" in names
    assert "record_not_found.html" in names
    assert "macros.html" in names
    assert "analytics.html" in names
    assert "settings.html" in names
    assert "pipeline.html" in names
    assert "price_drops.html" in names
    assert "home.html" in names


def test_no_template_does_arithmetic():
    for name, tree in every_template():
        found = [type(node).__name__ for node in tree.find_all(ARITHMETIC)]

        assert found == [], f"{name} computes: {found}"


def test_templates_use_only_the_allowed_filters():
    for name, tree in every_template():
        used = {node.name for node in tree.find_all(nodes.Filter)}

        assert used <= ALLOWED_FILTERS, (
            f"{name} uses {sorted(used - ALLOWED_FILTERS)}"
        )


# The demonstration's notice ------------------------------------------------------

NOTICE = 'class="demo-notice"'


def test_only_a_demo_setting_of_1_is_the_demo(monkeypatch):
    for value, expected in [("1", True), ("", False), ("0", False),
                            ("true", False), (None, False)]:
        if value is None:
            monkeypatch.delenv("PSELLS_DEMO", raising=False)
        else:
            monkeypatch.setenv("PSELLS_DEMO", value)
        assert web.is_demo() is expected, value


def test_the_demo_says_so_on_every_page_the_login_included(client, anonymous, monkeypatch):
    monkeypatch.setitem(web.templates.env.globals, "demo", True)

    assert NOTICE in anonymous.get("/login").text
    for path in ["/", "/analytics", "/sales-history", "/products/new"]:
        assert NOTICE in client.get(path).text, path


def test_anywhere_else_no_page_says_it_is_a_demo(client, anonymous):
    # The tests, like the Mac, set no PSELLS_DEMO.
    assert web.templates.env.globals["demo"] is False
    assert NOTICE not in anonymous.get("/login").text
    assert NOTICE not in client.get("/").text


# Settings ------------------------------------------------------------------------

def settings_form(client, action_end, name=None):
    """The settings page's form posting to an address ending action_end, for
    the value name when there is one per row."""
    found = [form for form in forms(client.get("/settings").text)
             if form["action"].endswith(action_end)
             and (name is None or form_data(form).get("name") == name)]
    assert len(found) == 1, (action_end, name)
    return found[0]


def submit(client, form, **changes):
    return client.post(form["action"], data=form_data(form) | changes)


def test_the_settings_page_lists_both_lists_with_their_products(client, db):
    add_product(db, 1, quantity_received=1, category="Hats")
    db.execute("UPDATE categories SET hidden = true WHERE name = 'Bags'")

    page = client.get("/settings")
    rows = table_rows(page.text)

    assert page.status_code == 200
    # The name is in a rename box, so the cells read its buttons.
    assert ["Rename", "1", "Yes", "Hide"] in rows
    assert ["Rename", "0", "Hidden", "Show Delete"] in rows
    assert len(rows) == len(psells.categories(db, include_hidden=True)) + 5


def test_a_value_is_added_renamed_hidden_shown_and_deleted_through_the_page(
        client, db):
    response = submit(client, settings_form(client, "/categories/add"),
                      name="Scarves")
    assert response.status_code == 200
    assert "<p class=\"notice\" role=\"status\">Added.</p>" in response.text
    assert "Scarves" in psells.categories(db)

    submit(client, settings_form(client, "/categories/rename", "Scarves"),
           new_name="Wraps")
    assert "Wraps" in psells.categories(db)

    submit(client, settings_form(client, "/categories/hide", "Wraps"))
    assert "Wraps" not in psells.categories(db)

    submit(client, settings_form(client, "/categories/show", "Wraps"))
    assert "Wraps" in psells.categories(db)

    response = submit(client, settings_form(client, "/categories/delete", "Wraps"))
    assert "Deleted." in response.text
    assert "Wraps" not in psells.categories(db, include_hidden=True)


def test_a_value_in_use_has_no_delete_button(client, db):
    add_product(db, 1, quantity_received=1, condition="Used")
    deletes = [form_data(form)["name"] for form in forms(client.get("/settings").text)
               if form["action"].endswith("/conditions/delete")]

    assert deletes == ["Brand new", "Open box", "Like new", "Damaged"]


def test_a_refused_value_comes_back_with_why_in_its_own_section(client, db):
    response = submit(client, settings_form(client, "/conditions/add"),
                      name="used")

    assert response.status_code == 422
    assert paragraphs(response.text, "form-error") == [
        ("There is already a condition named Used.", [])]
    (form,) = [form for form in forms(response.text)
               if form["action"].endswith("/conditions/add")]
    assert form_data(form)["name"] == "used"
    assert psells.conditions(db) == [
        "Brand new", "Open box", "Like new", "Used", "Damaged"]


def test_a_template_is_saved_and_shown_in_its_box(client, db):
    form = settings_form(client, "/templates/facebook")
    response = submit(client, form, body="{name}\r\nPrice: {price}")

    assert "Template saved." in response.text
    assert psells.listing_templates(db)["facebook"] == "{name}\nPrice: {price}"
    assert ">{name}\nPrice: {price}</textarea>" in response.text


def test_a_refused_template_keeps_what_was_typed(client, db):
    form = settings_form(client, "/templates/instagram")
    response = submit(client, form, body="{name} <b>{cost}</b>")

    assert response.status_code == 422
    assert paragraphs(response.text, "form-error") == [
        ("PSells cannot fill {cost}. The placeholders are {name}, {price}, "
         "{retail}, {condition}, {details}.", [])]
    # Escaped, and kept, so nothing typed is lost.
    assert ">{name} &lt;b&gt;{cost}&lt;/b&gt;</textarea>" in response.text
    assert psells.listing_templates(db)["instagram"] == ""


def test_the_notice_is_only_one_of_the_pages_own_sentences(client):
    for done in ["<script>", "Your account is locked", ""]:
        assert paragraphs(client.get("/settings", params={"done": done}).text,
                          "notice") == []


def test_a_list_or_platform_not_in_settings_is_not_found(client, db):
    before = psells.categories(db, include_hidden=True)

    assert client.post("/settings/products/add", data={"name": "x"}).status_code == 422
    assert client.post("/settings/templates/tiktok", data={"body": "x"}).status_code == 422
    assert psells.categories(db, include_hidden=True) == before


# An item that arrives before it is researched -----------------------------------

LIGHT = {"retail_price_cents": None, "listed_price_cents": None,
         "condition": None}


def test_the_add_form_chooses_category_and_condition_from_the_lists(client, db):
    db.execute("UPDATE categories SET hidden = true WHERE name = 'Bags'")
    form = add_form(client)

    category, condition = field(form, "category"), field(form, "condition")
    assert category["options"] == ["", *psells.categories(db)]
    assert "Bags" not in category["options"]
    assert condition["options"] == ["", *psells.conditions(db)]
    # Nothing chosen until someone chooses.
    assert category["value"] == condition["value"] == ""


def test_an_item_is_added_with_only_category_name_and_quantity(client, db):
    response = submit_add_form(client, category="Shoes", name="Boots",
                               quantity_received="2")

    assert response.status_code == 303
    row = db.execute("SELECT * FROM products_view").fetchone()
    assert (row["name"], row["condition"], row["retail_price_cents"],
            row["listed_price_cents"]) == ("Boots", None, None, None)


def test_an_unresearched_item_reads_not_yet_on_every_page(client, db):
    add_product(db, 1, quantity_received=2, **LIGHT)

    (row,) = table_rows(client.get("/").text)
    assert row[CONDITION] == "Not yet"
    assert row[LISTED] == "Not yet"
    assert row[PARTNER_CUT] == "Unknown"
    assert row[RETAIL] == "Not yet"

    add_product(db, 2, quantity_received=1, **LIGHT)
    add_return(db, 1, item_id=2, quantity=1)
    page = client.get("/out-of-stock")
    assert page.status_code == 200
    assert "Not yet" in page.text and "Unknown" in page.text


def test_an_item_with_an_unknown_payout_offers_no_sale_form(client, db):
    add_product(db, 1, quantity_received=2, **LIGHT)

    page = client.get("/products/1/sell")

    assert page.status_code == 200
    assert ("has no retail price yet, so the partner payout is unknown"
            in " ".join(page.text.split()))
    assert [form for form in forms(page.text) if form["method"] == "post"] == []



# Whether an item is worth listing ---------------------------------------------

def test_the_edit_page_shows_the_payout_and_the_profit(client, db,
                                                       listing_minimum):
    # The Marketplace price is no part of the profit any more.
    add_product(db, 1, quantity_received=2, listed_price_cents=6000,
                marketplace_price_cents=1000)

    page = client.get("/products/1/edit").text

    shown = figures(page)
    assert shown["Partner payout per unit"] == "$40.00"
    assert shown["Profit at the listed price"] == "$20.00"
    assert shown["Partner payout per unit"] == psells.format_cents(
        psells.listing_figures(psells.all_products(db)[0])["payout"])
    assert "Not worth listing" not in page
    (row,) = table_rows(client.get("/").text)
    assert row[NAME] == "Product 1"


def test_an_item_under_the_minimum_is_flagged_on_both_pages(client, db,
                                                            listing_minimum):
    add_product(db, 1, quantity_received=2, listed_price_cents=5499,
                marketplace_price_cents=99900)

    page = client.get("/products/1/edit").text

    assert figures(page)["Profit at the listed price"] == "$14.99"
    assert "Not worth listing." in page
    (row,) = table_rows(client.get("/").text)
    assert row[NAME] == "Product 1 Not worth listing"


def test_an_unresearched_item_shows_unknown_figures_and_no_flag(client, db):
    add_product(db, 1, quantity_received=2, **LIGHT)

    page = client.get("/products/1/edit").text

    assert figures(page) == {"Partner payout per unit": "Unknown",
                             "Profit at the listed price": "Unknown"}
    assert "Not worth listing" not in page


def test_the_add_form_shows_no_figures(client):
    assert figures(client.get("/products/new").text) == {}


# The pipeline page ------------------------------------------------------------

def test_the_pipeline_page_counts_every_stage_as_pipeline_does(client, db):
    add_product(db, 1, quantity_received=1, **LIGHT)
    add_product(db, 2, quantity_received=1, **LIGHT)
    add_product(db, 3, quantity_received=2)
    add_product(db, 4, quantity_received=1)
    add_sale(db, 1, 4, 1)

    page = client.get("/pipeline")

    assert page.status_code == 200
    assert figures(page.text) == {
        stage: str(count) for stage, count
        in psells.stage_counts(psells.pipeline(db)).items()}
    assert figures(page.text) == {"In progress": "2", "Needs photos": "0",
                                  "Ready to list": "0", "Listed": "1",
                                  "Sold": "1", "Returned": "0"}


def test_the_pipeline_page_lists_the_working_stages_item_by_item(client, db):
    add_product(db, 2, quantity_received=1, **LIGHT)
    add_product(db, 1, quantity_received=1, **LIGHT)
    add_product(db, 3, quantity_received=2)
    add_product(db, 4, quantity_received=1)
    add_sale(db, 1, 4, 1)

    page = client.get("/pipeline").text

    assert re.findall(r'<h2 id="[^"]*">([^<]*)</h2>', page) == [
        "In progress", "Needs photos", "Ready to list", "Listed"]
    assert [row[:4] + row[5:6] for row in table_rows(page)] == [
        ["1", "Product 1", "Shoes", "1",
         "condition, retail price, listed price"],
        ["2", "Product 2", "Shoes", "1",
         "condition, retail price, listed price"],
        ["No items at this stage."],
        ["No items at this stage."],
        # Listed from before: nothing asked of it.
        ["3", "Product 3", "Shoes", "2", ""],
    ]
    assert "Product 4" not in page
    assert 'href="http://testserver/products/1/edit"' in page


def test_the_pipeline_page_flags_an_item_not_worth_listing(client, db,
                                                           listing_minimum):
    add_product(db, 1, quantity_received=1, listed_price_cents=5499,
                listed=False, photos_required=True)
    add_product(db, 2, quantity_received=1, listed_price_cents=5500,
                listed=False, photos_required=True)

    rows = table_rows(client.get("/pipeline").text)

    assert ["1", "Product 1 Not worth listing", "Shoes", "1", "0 days",
            "photos", "Edit"] in rows
    assert ["2", "Product 2", "Shoes", "1", "0 days", "photos", "Edit"] in rows


# Two people editing one item ------------------------------------------------------

def test_a_save_from_a_page_opened_before_anothers_save_is_refused(client, db):
    add_product(db, 1, quantity_received=10, name="Boots")
    stale = form_data(edit_form(client))
    submit_edit_form(client, name="Boots, size 9")

    stale["name"] = "Boots, black"
    response = client.post("/products/1/edit", data=stale,
                           follow_redirects=False)

    assert response.status_code == 409
    assert stored(db)["name"] == "Boots, size 9"
    (sentence, _), *_ = paragraphs(response.text, "form-error")
    assert sentence == ("Someone changed this item since you opened it, so "
                        "nothing was saved. This is the item as it is now: "
                        "make your change again and save.")
    # The form now shows the other save, with its version, so the next save
    # from it goes through.
    fresh = form_data(product_form_in(response.text))
    assert fresh["name"] == "Boots, size 9"
    assert fresh["version"] == str(stored(db)["version"])
    fresh["name"] = "Boots, black"
    assert client.post("/products/1/edit", data=fresh,
                       follow_redirects=False).status_code == 303
    assert stored(db)["name"] == "Boots, black"


@pytest.mark.parametrize("version", ["abc", "-1", "0"])
def test_a_version_that_is_not_the_products_is_refused(client, db, version):
    add_product(db, 1, quantity_received=10, name="Boots")

    response = submit_edit_form(client, name="Other", version=version)

    assert response.status_code == 409
    assert stored(db)["name"] == "Boots"


def test_a_refused_edit_keeps_its_version(client, db):
    add_product(db, 1, quantity_received=10)

    response = submit_edit_form(client, name="")

    assert response.status_code == 422
    assert field(product_form_in(response.text), "version")["value"] == "1"


# The listing --------------------------------------------------------------------

def set_templates(db, facebook, instagram=""):
    for platform, body in (("facebook", facebook), ("instagram", instagram)):
        psells.save_listing_template(db, platform, body)


def listing_boxes(html):
    return {platform: " ".join(text.split()) for platform, text in re.findall(
        r'<textarea id="listing-(\w+)" rows="12" readonly>(.*?)</textarea>',
        html, re.S)}


def test_a_listed_item_shows_its_facebook_listing_ready_to_copy(client, db):
    set_templates(db, "{name}\n\nPrice: {price}\nRetail: {retail}",
                  "IG {name}")
    add_product(db, 1, quantity_received=1, name="Boots <b>9</b>")

    page = client.get("/products/1/edit").text

    raw = re.search(r'<textarea id="listing-facebook"[^>]*>(.*?)</textarea>',
                    page, re.S).group(1)
    # Line breaks kept, the name escaped, the figures psells formats.
    assert raw == ("Boots &lt;b&gt;9&lt;/b&gt;\n\nPrice: $90.00\n"
                   "Retail: $100.00")
    assert raw.replace("&lt;", "<").replace("&gt;", ">") == psells.listing_text(
        psells.all_products(db)[0], psells.listing_templates(db)["facebook"])
    # Not on Instagram yet: no Instagram box.
    assert set(listing_boxes(page)) == {"facebook"}


def test_ticking_also_on_instagram_saves_it_and_shows_its_listing(client, db):
    set_templates(db, "FB {name}", "IG {name}")
    add_product(db, 1, quantity_received=1)

    response = submit_edit_form(client, on_instagram="yes")

    assert response.status_code == 303
    assert stored(db)["on_instagram"] is True
    assert listing_boxes(client.get("/products/1/edit").text) == {
        "facebook": "FB Product 1", "instagram": "IG Product 1"}
    # And unticked, it is cleared.
    data = form_data(edit_form(client))
    data.pop("on_instagram")
    client.post("/products/1/edit", data=data)
    assert stored(db)["on_instagram"] is False


def test_an_item_not_listed_yet_shows_no_listing(client, db):
    set_templates(db, "FB {name}", "IG {name}")
    add_product(db, 1, quantity_received=1, listed_price_cents=None,
                on_instagram=True)

    page = client.get("/products/1/edit").text

    assert listing_boxes(page) == {}
    assert 'id="listing-heading"' not in page


def test_without_a_template_the_listing_says_where_to_write_one(client, db):
    add_product(db, 1, quantity_received=1)

    page = " ".join(client.get("/products/1/edit").text.split())

    assert listing_boxes(page) == {}
    assert ('No Facebook template yet. Write one in <a '
            'href="http://testserver/settings">Settings</a>.') in page


def test_also_on_instagram_is_ticked_or_not(client, db):
    add_product(db, 1, quantity_received=1)

    response = submit_edit_form(client, on_instagram="maybe")

    assert response.status_code == 422
    assert "Also on Instagram is either ticked or not." in response.text


def test_ticking_show_on_website_saves_it_and_unticking_clears_it(client, db):
    add_product(db, 1, quantity_received=1)
    assert 'id="on_website"' in client.get("/products/1/edit").text
    assert stored(db)["on_website"] is False

    response = submit_edit_form(client, on_website="yes")

    assert response.status_code == 303
    assert stored(db)["on_website"] is True
    data = form_data(edit_form(client))
    assert data["on_website"] == "yes"
    data.pop("on_website")
    client.post("/products/1/edit", data=data)
    assert stored(db)["on_website"] is False


def test_show_on_website_is_ticked_or_not(client, db):
    add_product(db, 1, quantity_received=1)

    response = submit_edit_form(client, on_website="maybe")

    assert response.status_code == 422
    assert "Show on website is either ticked or not." in response.text


# How long items have waited ----------------------------------------------------

def test_the_pipeline_shows_how_long_each_item_has_waited(client, db):
    on = psells.today(db)
    add_product(db, 1, quantity_received=1, listed_price_cents=None,
                retail_price_cents=None, condition=None,
                arrived_on=on - timedelta(days=12))
    add_product(db, 2, quantity_received=1, listed_price_cents=None,
                retail_price_cents=None, condition=None,
                arrived_on=on - timedelta(days=1))
    add_product(db, 3, quantity_received=1, listed_on=None)
    add_product(db, 4, quantity_received=1,
                listed_on=on - timedelta(days=30))

    rows = {row[0]: row for row in table_rows(client.get("/pipeline").text)}

    assert rows["1"][4] == "12 days"
    assert rows["2"][4] == "1 day"
    assert rows["3"][4] == "Unknown"
    assert rows["4"][1] == "Product 4 Not selling"
    assert rows["3"][1] == "Product 3"


def test_the_inventory_flags_a_listing_that_is_not_selling(client, db):
    on = psells.today(db)
    add_product(db, 1, quantity_received=1,
                listed_on=on - timedelta(days=45))
    add_product(db, 2, quantity_received=1,
                listed_on=on - timedelta(days=29))

    names = [row[NAME] for row in table_rows(client.get("/").text)]

    assert names == ["Product 1 Not selling", "Product 2"]


def test_the_edit_page_says_when_the_item_arrived_and_was_listed(client, db):
    add_product(db, 1, quantity_received=1, arrived_on=date(2026, 9, 1),
                listed_on=date(2026, 9, 19))
    add_product(db, 2, quantity_received=1, arrived_on=None, listed_on=None)
    add_product(db, 3, quantity_received=1, listed_price_cents=None,
                arrived_on=date(2026, 10, 2))

    def lead(product_id):
        return " ".join(paragraphs(client.get(f"/products/{product_id}/edit").text,
                                   "lead")[0][0].split())

    assert lead(1).startswith("Arrived 2026-09-01, listed 2026-09-19. Sold 0")
    assert lead(2).startswith("Arrived before PSells recorded it, listed before "
                              "PSells recorded it.")
    assert lead(3).startswith("Arrived 2026-10-02. Sold 0")


def test_the_edit_page_links_to_research_the_item(client, db):
    add_product(db, 1, quantity_received=1, name="Trail Runner")

    page = client.get("/products/1/edit").text

    found = re.findall(r'<a href="([^"]+)" target="_blank" rel="noopener '
                       r'noreferrer">([^<]+)</a>', page)
    assert found == [(address, site) for site, address in psells.research_links(
        psells.all_products(db)[0])]
    assert "Search for Trail Runner on" in " ".join(page.split())


def test_each_pipeline_count_opens_its_list(client, db):
    add_product(db, 1, quantity_received=1)

    page = client.get("/pipeline").text

    links = re.findall(r'<dt>([^<]*)</dt><dd class="num"><a href="([^"]+)">', page)
    assert links == [("In progress", "#in-progress"),
                     ("Needs photos", "#needs-photos"),
                     ("Ready to list", "#ready-to-list"), ("Listed", "#listed"),
                     ("Sold", "http://testserver/out-of-stock"),
                     ("Returned", "http://testserver/out-of-stock")]
    for anchor in ("in-progress", "needs-photos", "ready-to-list", "listed"):
        assert f'<section id="{anchor}"' in page


# The Listed tick -----------------------------------------------------------------

def test_listed_is_ticked_from_the_items_page_once_it_is_ready(client, db):
    add_product(db, 1, quantity_received=1, marketplace_price_cents=8000,
                listed=False, photos_required=True)

    refused = submit_edit_form(client, listed="yes")

    assert refused.status_code == 422
    assert "Tick Listed once the item has everything: it still needs photos." in (
        " ".join(refused.text.split()))
    assert stored(db)["listed"] is False

    db.execute("INSERT INTO photos (product_id, file_name) VALUES (1, 'a.jpg')")
    assert submit_edit_form(client, listed="yes").status_code == 303
    assert (stored(db)["listed"], stored(db)["listed_on"]) == (
        True, psells.today(db))
    assert ("listed " + str(psells.today(db))) in client.get(
        "/products/1/edit").text


def test_a_new_item_cannot_be_added_already_listed(client, db):
    response = submit_add_form(client, category="Shoes", name="Boots",
                               quantity_received="1", listed="yes")

    assert response.status_code == 422
    assert "A new item is not listed yet." in response.text
    assert db.execute("SELECT count(*) AS n FROM products").fetchone()["n"] == 0


# Photos with a new item ----------------------------------------------------------

def a_jpeg():
    import io
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (40, 30), (10, 120, 200)).save(out, "JPEG")
    return out.getvalue()


def test_an_item_is_added_with_its_photos_in_one_go(client, db, photo_dir):
    data = {**form_data(add_form(client)), **GOOD}
    data.pop("photos")

    response = client.post("/products/new", data=data, follow_redirects=False,
                           files=[("photos", ("a.jpg", a_jpeg(), "image/jpeg")),
                                  ("photos", ("b.jpg", a_jpeg(), "image/jpeg"))])

    assert response.status_code == 303
    new_id = db.execute("SELECT id FROM products").fetchone()["id"]
    assert len(photos.product_photos(db, new_id)) == 2
    page = client.get(response.headers["location"]).text
    assert page.count(f'/photos/') >= 2


def test_a_refused_photo_adds_no_item_either(client, db, photo_dir):
    data = {**form_data(add_form(client)), **GOOD}
    data.pop("photos")

    response = client.post("/products/new", data=data,
                           files=[("photos", ("a.jpg", b"not a photo", "image/jpeg"))])

    assert response.status_code == 422
    assert ("a.jpg is not a JPEG or PNG photo. Export it as JPEG and upload it "
            "again. Nothing was added; choose the photos again.") in (
        " ".join(response.text.split()))
    assert products_stored(db) == 0
    assert db.execute("SELECT count(*) AS n FROM photos").fetchone()["n"] == 0
    # What was typed comes back.
    assert field(product_form_in_add(response.text), "name")["value"] == (
        GOOD["name"])


def product_form_in_add(html):
    (form,) = [form for form in forms(html) if form["action"].endswith("/new")]
    return form


# Price drops ----------------------------------------------------------------------

def test_the_price_drops_page_shows_what_price_drops_finds(client, db):
    add_product(db, 1, quantity_received=1, name="Old Boots")
    # $25.00 of room, no more than the invented least: left out.
    add_product(db, 2, quantity_received=1, name="Tight", listed_price_cents=6500)

    page = client.get("/price-drops")

    assert page.status_code == 200
    assert "<th class=\"num\">Break-even price</th>" in page.text
    assert table_rows(page.text) == [
        ["1", "Old Boots", "Unknown", "$90.00", "$40.00", "$50.00",
         "Edit Reviewed"]]
    assert [psells.format_cents(d["room_cents"])
            for d in psells.price_drops(db)] == ["$50.00"]


def test_the_price_drops_page_says_when_there_is_nothing(client, db):
    rows = table_rows(client.get("/price-drops").text)

    assert rows == [["Nothing has sat long enough with room to come down."]]


# Generate listing -----------------------------------------------------------------

def generated_boxes(html):
    return {platform: text for platform, text in re.findall(
        r'<textarea id="generated-(\w+)" rows="12" readonly>(.*?)</textarea>',
        html, re.S)}


def test_generate_on_the_add_page_makes_the_listing_and_saves_nothing(client, db):
    set_templates(db, "{name}\nPrice: {price}", "IG {name}")
    data = {**form_data(add_form(client)), **GOOD, "marketplace_price": "80.00",
            "on_instagram": "yes", "generate": "yes"}
    data.pop("photos")

    response = client.post("/products/new", data=data)

    assert response.status_code == 200
    assert generated_boxes(response.text) == {
        "facebook": "Jordan 1 Chicago\nPrice: $90.00\nMultiple quantities available",
        # No price line in this template: the note ends the listing.
        "instagram": "IG Jordan 1 Chicago\n\nMultiple quantities available"}
    assert products_stored(db) == 0
    # Everything typed is still in the form, ready to add.
    form = product_form_in_add(response.text)
    assert field(form, "name")["value"] == "Jordan 1 Chicago"
    assert field(form, "marketplace_price")["value"] == "80.00"


def test_generate_says_what_is_still_missing(client, db):
    data = {**form_data(add_form(client)), "category": "Shoes", "name": "Boots",
            "quantity_received": "1", "generate": "yes"}
    data.pop("photos")

    response = client.post("/products/new", data=data)

    assert response.status_code == 200
    assert paragraphs(response.text, "form-error")[0][0] == (
        "Still needs condition, retail price, listed price "
        "before a listing can be made.")
    assert generated_boxes(response.text) == {}
    assert products_stored(db) == 0


def test_generate_marks_a_field_it_cannot_read(client, db):
    data = {**form_data(add_form(client)), **GOOD, "listed_price": "9O",
            "generate": "yes"}
    data.pop("photos")

    response = client.post("/products/new", data=data)

    assert field(product_form_in_add(response.text),
                 "listed_price")["aria-invalid"] == "true"
    assert "Fix the fields marked above first." in response.text
    assert products_stored(db) == 0


def test_generate_on_the_edit_page_uses_what_is_typed_not_what_is_saved(client, db):
    set_templates(db, "{name} {price}")
    add_product(db, 1, quantity_received=3, name="Boots", marketplace_price_cents=8000)
    add_sale(db, 1, 1, 2)  # one left: no "Multiple quantities"

    data = form_data(edit_form(client))
    data.update(name="Boots, size 9", listed_price="85.00", generate="yes")
    response = client.post("/products/1/edit", data=data)

    assert response.status_code == 200
    assert generated_boxes(response.text) == {"facebook": "Boots, size 9 $85.00"}
    assert stored(db)["name"] == "Boots"
    assert stored(db)["version"] == 1


def test_the_saving_button_comes_first(client, db):
    # Enter in a field presses the first: it must save, not generate.
    page = client.get("/products/new").text
    form = page[page.index('<form class="product-form"'):]
    buttons = re.findall(r'<button type="submit"[^>]*>([^<]*)</button>', form)

    assert buttons[:2] == ["Add product", "Generate listing"]


# The menu --------------------------------------------------------------------------

def menus(html):
    """Each drop-down menu: its heading, whether it is marked, its links."""
    found = []
    for summary, links in re.findall(
            r'<details class="menu" name="menu">\s*(<summary[^>]*>[^<]*</summary>)(.*?)</details>',
            html, re.S):
        marked = 'class="current"' in summary
        heading = re.search(r">([^<]*)</summary>", summary).group(1)
        found.append((heading, marked,
                      re.findall(r'<a href="[^"]*"[^>]*>([^<]*)</a>', links)))
    return found


def test_the_menu_groups_the_pages_under_three_headings(client, db):
    assert menus(client.get("/analytics").text) == [
        ("Products", False, ["In stock", "Pipeline", "Price drops", "Out of stock"]),
        ("Sales", False, ["Sales history", "Returns history"]),
        ("Payments", False, ["Record payment", "Payment history"]),
    ]


@pytest.mark.parametrize("path, heading", [
    ("/pipeline", "Products"), ("/returns-history", "Sales"),
    ("/payments/new", "Payments"),
])
def test_a_menus_heading_is_marked_on_its_own_pages(client, db, path, heading):
    marked = [h for h, is_marked, _ in menus(client.get(path).text) if is_marked]

    assert marked == [heading]


def test_add_product_is_a_button_and_settings_a_labelled_gear(client, db):
    page = client.get("/analytics").text

    assert '>Add product</a>' in page and 'class="button"' in page
    assert ('class="gear" title="Settings" aria-label="Settings">\u2699</a>'
            in page)


def test_the_menu_stays_at_the_top_of_the_window(client, db):
    style = re.search(r"<style>(.*?)</style>", client.get("/").text, re.S).group(1)
    header = re.search(r"header \{(.*?)\}", style, re.S).group(1)

    assert "position: sticky;" in header and "top: 0;" in header


# Home ------------------------------------------------------------------------------

def test_home_shows_what_needs_doing_and_this_month(client, db):
    on = psells.today(db)
    add_product(db, 1, quantity_received=1, **LIGHT, photos_required=True)
    add_product(db, 2, quantity_received=1, marketplace_price_cents=8000,
                listed=False, photos_required=True)
    add_product(db, 3, quantity_received=4,
                listed_on=on - timedelta(days=60))       # not selling
    add_product(db, 4, quantity_received=1,
                listed_on=on - timedelta(days=3))        # listed, selling
    add_sale(db, 1, 3, 2, sale_price_cents=9000, partner_share_cents=4000,
             date=str(on))
    add_sale(db, 2, 3, 1, sale_price_cents=9000, partner_share_cents=4000,
             date="2020-01-15")                            # not this month

    page = client.get("/home").text
    shown = figures(page)

    assert (shown["In progress"], shown["Needs photos"], shown["Ready to list"]) == (
        "1", "1", "0")
    assert shown["Not selling"] == "1"
    assert shown["Sales"] == "1" and shown["Units sold"] == "2"
    assert (shown["Revenue"], shown["Profit"]) == ("$180.00", "$100.00")
    assert shown["Balance owing"] == psells.format_cents(
        psells.dashboard_totals(db)["balance_owing"])
    assert f"{on.strftime('%B %Y')} so far" in page
    # Each count opens the list it counts.
    assert 'href="http://testserver/pipeline#needs-photos"' in page
    assert 'href="http://testserver/price-drops"' in page


def test_the_home_figures_are_home_summarys(client, db):
    add_product(db, 1, quantity_received=1)

    summary = psells.home_summary(db)
    shown = figures(client.get("/home").text)

    assert shown["Room for a price drop"] == str(summary["price_drops"])
    assert shown["Profit"] == psells.format_cents(summary["month"]["profit_cents"])


# The website sync's line ----------------------------------------------------------

def sync_row(db, result, minutes_ago, message="", item_count=None,
             applied_minutes_ago=None):
    """The status row as website.py leaves it, its times this long ago by
    the database's clock."""
    db.execute(
        "INSERT INTO website_sync_status "
        "(attempted_at, applied_at, result, message, item_count) VALUES "
        "(now() - make_interval(mins => %s), "
        "now() - make_interval(mins => %s), %s, %s, %s)",
        (minutes_ago, applied_minutes_ago, result, message, item_count))


def website_line(page):
    found = re.search(r'<p class="(lead|form-error)" role="status">(.*?)</p>',
                      page, re.S)
    return found and (found.group(1), " ".join(found.group(2).split()))


def test_home_says_the_sync_has_not_run_before_it_has(client, db):
    assert website_line(client.get("/home").text) == (
        "lead", "Website: the sync has not run yet.")


@pytest.mark.parametrize("row, expected", [
    ({"result": "applied", "minutes_ago": 3, "item_count": 2,
      "applied_minutes_ago": 3},
     ("lead", "Website: applied 3 min ago, 2 items.")),
    ({"result": "applied", "minutes_ago": 0, "item_count": 1,
      "applied_minutes_ago": 0},
     ("lead", "Website: applied just now, 1 item.")),
    ({"result": "applied", "minutes_ago": 1, "item_count": 5,
      "applied_minutes_ago": 1,
      "message": "left out #42: name over 120 characters"},
     ("lead", "Website: applied 1 min ago, 5 items. "
              "Left out #42: name over 120 characters.")),
    ({"result": "failed", "minutes_ago": 2, "message": "401 unauthorized",
      "applied_minutes_ago": 125},
     ("form-error", "Website: failed 2 min ago: 401 unauthorized. "
                    "Last applied 2 h ago.")),
    ({"result": "failed", "minutes_ago": 4,
      "message": "no answer from the site"},
     ("form-error", "Website: failed 4 min ago: no answer from the site.")),
    # Applied, but nothing since: the sync has stopped.
    ({"result": "applied", "minutes_ago": 21, "item_count": 2,
      "applied_minutes_ago": 21},
     ("form-error", "Website: applied 21 min ago, 2 items. The sync seems "
                    "to have stopped: it tries every 15 minutes.")),
    ({"result": "applied", "minutes_ago": 3 * 24 * 60, "item_count": 2,
      "applied_minutes_ago": 3 * 24 * 60},
     ("form-error", "Website: applied 3 days ago, 2 items. The sync seems "
                    "to have stopped: it tries every 15 minutes.")),
])
def test_home_shows_how_the_last_sync_went(client, db, row, expected):
    sync_row(db, **row)

    assert website_line(client.get("/home").text) == expected


def test_the_home_line_is_website_sync_status(client, db):
    sync_row(db, "failed", 2, "400 invalid_snapshot: items[0].name must be "
             "one line", applied_minutes_ago=30)

    status = psells.website_sync_status(db)

    assert website_line(client.get("/home").text) == (
        "form-error" if status["problem"] else "lead", status["text"])


def test_what_the_site_said_is_shown_as_text_never_markup(client, db):
    sync_row(db, "failed", 1, "400 invalid_snapshot: items[0].name <b>x</b>")

    page = client.get("/home").text

    assert "<b>x</b>" not in page
    assert "&lt;b&gt;x&lt;/b&gt;" in page


def test_the_demo_shows_no_website_line(client, db, monkeypatch):
    monkeypatch.setattr(web, "is_demo", lambda: True)
    sync_row(db, "applied", 1, item_count=1, applied_minutes_ago=1)

    assert website_line(client.get("/home").text) is None


@pytest.mark.parametrize("seconds, expected", [
    (0, "just now"), (59, "just now"), (60, "1 min ago"), (3599, "59 min ago"),
    (3600, "1 h ago"), (47 * 3600, "47 h ago"), (48 * 3600, "2 days ago"),
])
def test_how_long_ago_is_said_in_whole_units(seconds, expected):
    assert psells._ago(seconds) == expected


def test_the_psells_name_leads_home(client, db):
    assert '<a class="brand" href="http://testserver/home">PSells</a>' in (
        client.get("/analytics").text)


def test_the_boxes_that_apply_to_one_choice_hide_until_it_is_made(client, db):
    page = client.get("/products/new").text
    style = re.search(r"<style>(.*?)</style>", page, re.S).group(1)

    # Each box carries the class its rule hides.
    for key, only in (("retail_price", "only-retail"),
                      ("partner_share_percent", "only-percent"),
                      ("partner_share_amount", "only-amount")):
        assert re.search(rf'<div class="field {only}">\s*<label for="{key}">',
                         page), key
    # And the rules, by :has(), with no script.
    assert ".product-form:has(#retail_discontinued:checked) .only-retail" in style
    assert ('option[value="custom_percent"]:checked)) .only-percent' in style)
    assert ('option[value="custom_amount"]:checked)) .only-amount' in style)
    assert "<script" not in page


def test_a_box_with_a_problem_is_never_hidden(client, db):
    data = {**form_data(add_form(client)), **GOOD,
            "partner_share_mode": "custom_percent", "partner_share_percent": "abc"}
    data.pop("photos")

    page = client.post("/products/new", data=data).text

    assert re.search(r'<div class="field only-percent has-error">', page)
    style = re.search(r"<style>(.*?)</style>", page, re.S).group(1)
    assert ".only-percent:not(.has-error)" in style


def test_reviewed_takes_an_item_off_the_price_drops_page(client, db):
    add_product(db, 1, quantity_received=1, name="Old Boots")
    (form,) = [f for f in forms(client.get("/price-drops").text)
               if f["action"].endswith("/price-reviewed")]

    response = client.post(form["action"], follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"].endswith("/price-drops?done=reviewed")
    page = client.get(response.headers["location"]).text
    assert paragraphs(page, "notice")[0][0].startswith("Marked reviewed")
    assert table_rows(page) == [
        ["Nothing has sat long enough with room to come down."]]
    assert ("price last reviewed " + str(psells.today(db))) in client.get(
        "/products/1/edit").text


def test_reviewing_an_item_that_does_not_exist_is_a_404(client, db):
    assert client.post("/products/9/price-reviewed").status_code == 404


def test_a_notice_word_not_known_on_price_drops_shows_nothing(client, db):
    assert paragraphs(client.get("/price-drops?done=<b>x</b>").text,
                      "notice") == []


# Go to ID ---------------------------------------------------------------------

@pytest.mark.parametrize("typed", ["5", " 5 ", "#5"])
def test_go_to_id_opens_that_product_and_no_other(client, db, typed):
    add_product(db, 5, quantity_received=1, name="Watch 5")
    add_product(db, 15, quantity_received=1, name="Watch 15")
    add_product(db, 50, quantity_received=1, name="Model 5 Watch")

    response = client.get("/products/go", params={"id": typed},
                          follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"].endswith("/products/5/edit")


def test_go_to_id_opens_an_item_out_of_stock_too(client, db):
    add_product(db, 7, quantity_received=1)
    add_sale(db, 1, 7, 1)

    response = client.get("/products/go?id=7", follow_redirects=False)

    assert response.headers["location"].endswith("/products/7/edit")


@pytest.mark.parametrize("typed", ["9", "", "abc", "5x", "-5", "<b>5</b>"])
def test_go_to_an_id_that_is_no_product_says_so(client, db, typed):
    add_product(db, 5, quantity_received=1)

    response = client.get("/products/go", params={"id": typed},
                          follow_redirects=True)

    assert paragraphs(response.text, "form-error")[0][0] == (
        "No product has that ID.")
    assert "<b>5</b>" not in response.text


def test_the_inventory_has_the_go_to_id_box_beside_the_search(client, db):
    found = [form for form in forms(client.get("/").text)
             if form["action"].endswith("/products/go")]

    assert len(found) == 1 and found[0]["method"] == "get"
    assert [f["name"] for f in found[0]["inputs"]] == ["id"]


def test_only_the_go_to_word_shows_the_no_such_id_sentence(client, db):
    assert paragraphs(client.get("/?missing=no").text, "form-error") == []


# Back to Price drops after an edit -------------------------------------------------

def test_an_edit_opened_from_price_drops_goes_back_there(client, db):
    add_product(db, 1, quantity_received=1, name="Old Boots")
    page = client.get("/price-drops").text
    assert 'href="http://testserver/products/1/edit?back=price-drops"' in page

    form = edit_form_at(client, "/products/1/edit?back=price-drops")
    assert form["action"].endswith("/products/1/edit?back=price-drops")
    data = form_data(form)
    data["listed_price"] = "80.00"
    response = client.post(form["action"], data=data, follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"].endswith("/price-drops?done=saved")
    after = client.get(response.headers["location"]).text
    assert paragraphs(after, "notice")[0][0].startswith("Saved.")
    assert stored(db)["listed_price_cents"] == 8000


def test_cancel_goes_back_to_price_drops_too(client, db):
    add_product(db, 1, quantity_received=1)

    page = client.get("/products/1/edit?back=price-drops").text

    assert '<a href="http://testserver/price-drops">Cancel</a>' in page


@pytest.mark.parametrize("back", ["", "elsewhere", "https://example.com"])
def test_any_other_back_word_stays_on_the_item_as_any_edit_does(client, db,
                                                                back):
    add_product(db, 1, quantity_received=1)

    form = edit_form_at(client, f"/products/1/edit?back={back}")
    response = client.post(form["action"], data=form_data(form),
                           follow_redirects=False)

    assert response.headers["location"] == (
        "http://testserver/products/1/edit?saved=yes")
    assert "example.com" not in form["action"]


def edit_form_at(client, path):
    (form,) = [form for form in forms(client.get(path).text)
               if form["method"] == "post" and "/edit" in form["action"]]
    return form
