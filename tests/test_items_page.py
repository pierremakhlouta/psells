"""The Items page: /items, showing what psells.items returns."""

import re
from datetime import date

import psells
from helpers import add_product, add_return, add_sale, forms, paragraphs, table_rows
from test_items import a_shop, a_shop_with_drops, add_photo, off_the_website


def ids(page):
    return [int(row[0]) for row in table_rows(page) if row[0].isdigit()]


def test_the_page_lists_what_psells_items_returns(client, db):
    a_shop(db)

    for query, asked in [("", {}), ("?stock=all", {"stock": "all"}),
                         ("?stage=sold", {"stage": "sold"}),
                         ("?q=belt", {"q": "belt"}),
                         ("?stock=all&sort=waiting",
                          {"stock": "all", "sort": "waiting"})]:
        page = client.get("/items" + query)

        assert page.status_code == 200
        assert ids(page.text) == [row["product"]["id"] for row
                                  in psells.items(db, **asked)["rows"]], query


def test_with_nothing_asked_it_says_it_shows_the_items_in_stock(client, db):
    a_shop(db)

    page = client.get("/items").text

    assert "Items in stock." in page
    assert 5 not in ids(page)


def test_each_row_shows_its_figures(client, db):
    a_shop(db)

    rows = {row[0]: row for row in table_rows(client.get("/items?stock=all").text)}
    waited = (psells.today(db) - date(2026, 8, 1)).days

    assert rows["4"] == ["4", "Product 4 Not selling", "Shoes", "Brand new", "Listed", "2",
                         "$120.00", "$40.00", f"{waited} days", ""]
    assert rows["5"][4:6] == ["Sold", "0"]
    # No wait shown for an item with nothing left.
    assert rows["5"][8] == ""
    assert rows["2"][4] == "Needs photos"
    assert rows["2"][9] == "photos"
    # Not listed yet, so not waiting, though it arrived on 1 September.
    assert rows["1"][8] == ""
    assert rows["1"][3] == "Not set"
    assert rows["1"][9] == "condition retail price"


def test_a_mixed_out_of_stock_item_says_how_many_of_each(client, db):
    add_product(db, 1, 3)
    add_sale(db, 1, 1, 2)
    add_return(db, 1, 1, 1)

    [row] = table_rows(client.get("/items?stock=out").text)

    assert row[4] == "Sold 2 sold, 1 returned of 3"


def test_the_name_links_to_the_item(client, db):
    a_shop(db)

    page = client.get("/items").text

    # It carries the view it is in (here the default one) to come back to.
    assert 'href="http://testserver/products/4/edit?back=">Product 4</a>' in page


def test_a_bare_id_goes_to_the_item(client, db):
    a_shop(db)

    page = client.get("/items?q=%235", follow_redirects=False)

    assert page.status_code == 303
    assert page.headers["location"] == "http://testserver/products/5/edit"


def test_a_number_that_is_no_items_id_says_so(client, db):
    a_shop(db)

    page = client.get("/items?q=404").text

    assert [text for text, _ in paragraphs(page, "form-error")] == [
        "No item has that ID. These are the names and categories containing it."]
    assert table_rows(page) == [["No items match."]]


def test_the_search_is_put_back_in_the_box_escaped(client, db):
    page = client.get('/items?q=%22%3E%3Cb%3E').text

    assert 'value="&#34;&gt;&lt;b&gt;"' in page
    assert "<b>" not in page


def test_the_filters_are_one_get_form_holding_what_was_asked(client, db):
    a_shop(db)

    page = client.get("/items?stage=listed&stock=in&channel=website"
                      "&category=Shoes&condition=Brand+new&sort=price").text
    [form] = [f for f in forms(page) if f["action"].endswith("/items")]

    assert form["method"] == "get"
    for name, value in [("stage", "listed"), ("stock", "in"),
                        ("channel", "website"), ("category", "Shoes"),
                        ("condition", "Brand new"), ("sort", "price")]:
        assert re.search(rf'<select name="{name}">.*?<option value="{re.escape(value)}" selected>',
                         page, re.S), name
    assert ids(page) == [4]


def test_the_choices_are_the_values_items_have(client, db):
    a_shop(db)

    page = client.get("/items").text
    category = re.search(r'<select name="category">(.*?)</select>', page, re.S)

    assert re.findall(r'<option value="([^"]*)"', category.group(1)) == [
        "", "Bags", "Shoes"]


def test_the_chips_count_and_link_each_quick_view(client, db):
    a_shop(db)
    chips = psells.items(db)["chips"]

    page = client.get("/items").text
    found = re.findall(
        r'<li><a href="http://testserver/items\?([^"]*)"[^>]*>([^<]*)'
        r'<span class="count">(\d+)</span>', page)

    assert [(query, label.strip(), int(count)) for query, label, count
            in found] == [
        ("stage=needs-photos", "Needs photos", chips["needs-photos"]),
        ("stage=ready", "Ready to list", chips["ready"]),
        ("stage=listed", "Listed", chips["listed"]),
        ("view=price-drops", "Price drops", chips["price-drops"]),
        ("view=partner-cut", "Partner share review", chips["partner-cut"]),
        ("channel=instagram-not-website", "On Instagram, not website",
         chips["instagram-not-website"]),
        ("channel=not-website", "Not on website", chips["not-website"]),
    ]


def test_the_chip_being_shown_is_marked(client, db):
    page = client.get("/items?stage=listed").text
    chips = re.search(r'<ul class="chips".*?</ul>', page, re.S).group(0)

    assert re.findall(r'<a href="[^"]*" aria-current="page">([^<]*)<', chips) == [
        "Listed "]


def test_on_instagram_not_on_website_shows_why(client, db):
    off_the_website(db)

    page = client.get("/items?channel=instagram-not-website").text

    assert "<th>Not on website</th>" in page
    assert ids(page) == [8]
    assert table_rows(page)[0][9] == "not selected no photo"


def test_not_on_website_shows_why(client, db):
    off_the_website(db)

    page = client.get("/items?channel=not-website").text

    assert "<th>Not on website</th>" in page
    assert ids(page) == [9, 8]
    assert [row[9] for row in table_rows(page)] == [
        "no photo", "not selected no photo"]


def test_the_channel_offers_each_choice(client, db):
    page = client.get("/items").text
    body = re.search(r'<select name="channel">(.*?)</select>', page, re.S)

    assert re.findall(r'<option value="([^"]*)"[^>]*>([^<]*)<',
                      body.group(1)) == [
        ("", "Any"), ("instagram", "On Instagram"), ("website", "On website"),
        ("instagram-not-website", "On Instagram, not on website"),
        ("not-website", "Not on website")]


def test_the_price_drops_view_shows_the_room_and_a_reviewed_button(client, db):
    a_shop_with_drops(db)

    page = client.get("/items?view=price-drops").text
    rows = table_rows(page)
    drop = psells.price_drops(db)[0]

    assert ids(page) == [2, 1]
    # The break-even price is the partner share, already a column.
    assert "Break-even" not in page and "Still needs" not in page
    assert rows[0][7] == psells.format_cents(drop["break_even_cents"])
    assert rows[0][9] == psells.format_cents(drop["room_cents"])
    reviewed = [f for f in forms(page) if "price-reviewed" in f["action"]]
    # Each carries the view, to come back to it, and is there twice: under
    # the name for narrow screens and in the last column for wide ones.
    assert [f["action"] for f in reviewed] == [
        "http://testserver/products/2/price-reviewed?back=view%3Dprice-drops",
        "http://testserver/products/2/price-reviewed?back=view%3Dprice-drops",
        "http://testserver/products/1/price-reviewed?back=view%3Dprice-drops",
        "http://testserver/products/1/price-reviewed?back=view%3Dprice-drops"]
    assert all(f["method"] == "post" for f in reviewed)
    # The view stays when the filters are changed.
    assert '<input type="hidden" name="view" value="price-drops">' in page


def test_an_empty_list_says_so(client, db):
    assert table_rows(client.get("/items").text) == [["No items in stock."]]
    assert table_rows(client.get("/items?stock=out").text) == [["No items match."]]


def test_the_page_runs_no_script_and_has_no_style_attribute(client, db):
    a_shop(db)

    for query in ("", "?view=price-drops", "?view=partner-cut",
                  "?channel=instagram-not-website",
                  "?channel=not-website"):
        page = client.get("/items" + query).text

        assert "<script" not in page
        assert " style=" not in page


def test_the_page_is_behind_the_login(anonymous):
    page = anonymous.get("/items", follow_redirects=False)

    assert page.status_code in (302, 303)
    assert "/login" in page.headers["location"]


# Rows open the item -------------------------------------------------------------

def test_each_row_is_one_link_to_its_item_stretched_over_the_row(client, db):
    a_shop(db)

    page = client.get("/items?stock=all").text
    links = re.findall(r'<a class="row-link" href="http://testserver/products/(\d+)/edit\?back=[^"]*">',
                       page)

    # 6 is Returned, shown only under stage=returned.
    assert sorted(int(i) for i in links) == [1, 2, 3, 4, 5, 7]
    # The stretch is CSS alone: the link's ::after covers its row.
    assert ".row-link::after" in page and "inset: 0" in page
    assert "tbody tr:has(.row-link) { position: relative" in page


def test_a_button_in_a_row_sits_above_the_rows_link(client, db):
    a_shop_with_drops(db)

    page = client.get("/items?view=price-drops").text

    assert "tbody tr:has(.row-link) form { position: relative; z-index: 1; }" in page
    assert 'href="http://testserver/products/2/edit?back=view%3Dprice-drops"' in page


def test_the_item_page_offers_sell_and_return_while_there_is_stock(client, db):
    add_product(db, 1, 2)
    add_product(db, 2, 1)
    add_sale(db, 1, 2, 1)

    in_stock = client.get("/products/1/edit").text
    sold_out = client.get("/products/2/edit").text

    assert 'href="http://testserver/products/1/sell">Sell</a>' in in_stock
    assert 'href="http://testserver/products/1/return">Return</a>' in in_stock
    assert "/products/2/sell" not in sold_out
    assert "/products/2/return" not in sold_out


# The look -----------------------------------------------------------------------

def test_a_table_date_is_short_and_says_the_year_only_when_another():
    assert psells.format_day(date(2026, 11, 26), 2026) == "Nov 26"
    assert psells.format_day(date(2026, 9, 3), 2026) == "Sep 3"
    assert psells.format_day(date(2025, 11, 26), 2026) == "Nov 26, 2025"


def test_a_history_date_keeps_the_full_date_for_the_machine(client, db):
    add_product(db, 1, 2)
    add_sale(db, 1, 1, 1, date="2026-09-10")

    page = client.get("/sales-history").text

    assert '<time datetime="2026-09-10">' in page


def test_every_stage_has_a_colour_of_its_own(client, db):
    a_shop(db)

    page = client.get("/items?stock=all").text
    colours = dict(re.findall(r"\.stage-([a-z-]+) \{ (color: [^;]+; background: [^;]+);",
                              page))

    assert set(colours) == set(psells.ITEM_STAGES)
    assert len(set(colours.values())) == len(colours)
    for value, stage in psells.ITEM_STAGES.items():
        row_tags = re.findall(rf'<span class="tag stage-{value}">([^<]*)</span>', page)
        assert set(row_tags) <= {stage}


def test_the_table_heading_sticks_below_the_menu(client):
    page = client.get("/items").text

    assert "--header-height: 3.25rem;" in page
    assert "header { height: var(--header-height);" in page
    assert "top: var(--header-height);" in page
    # Where a table scrolls inside itself it is the heading's frame, and an
    # offset there would leave a gap above the heading.
    assert "table.items th { top: 0; }" in page
    assert re.search(r"@media \(max-width: 760px\) \{[^}]*\}\s*th \{ top: 0; \}", page)


def test_a_name_keeps_to_two_lines(client):
    page = client.get("/items").text

    assert "-webkit-line-clamp: 2;" in page and "line-clamp: 2;" in page


# The sort --------------------------------------------------------------------------

def sort_options(page):
    """The Sort select's options, as (value, label, selected)."""
    body = re.search(r'<select name="sort">(.*?)</select>', page, re.S).group(1)
    return [(value, label, bool(chosen)) for value, chosen, label in re.findall(
        r'<option value="([^"]*)"( selected)?>([^<]*)</option>', body)]


def test_the_sort_offers_each_order_once_and_newest_by_default(client, db):
    options = sort_options(client.get("/items").text)

    assert [label for _, label, _ in options] == [
        "Newest", "Waiting longest", "Price, highest first",
        "Partner share, highest first", "Partner share, lowest first"]
    assert [value for value, _, chosen in options if chosen] == ["newest"]


def test_the_sort_shows_the_order_asked_for(client, db):
    options = sort_options(client.get("/items?sort=price").text)

    assert [value for value, _, chosen in options if chosen] == ["price"]


def test_price_drops_offers_most_room_first_and_once(client, db):
    options = sort_options(client.get("/items?view=price-drops").text)

    assert [label for _, label, _ in options] == [
        "Most room to drop", "Newest", "Waiting longest", "Price, highest first",
        "Partner share, highest first", "Partner share, lowest first"]
    assert [label for _, label, chosen in options if chosen] == ["Most room to drop"]


def test_newest_asked_for_by_name_is_the_default_list(client, db):
    """Sending sort=newest, as the form now does, changes nothing."""
    a_shop(db)

    assert ids(client.get("/items?sort=newest").text) == ids(
        client.get("/items").text)
    assert "Clear</a>" not in client.get("/items?sort=newest").text


# Row buttons on narrow screens ----------------------------------------------------
#
# Below 1100 pixels the Items table scrolls inside itself, so a button in its
# last column is out of reach without a sideways scroll. Each row's button
# is there twice: under the name, shown on narrow screens, and in the last
# column, shown on wide ones; CSS shows one. No script.

def row_button_places(page, action_part):
    """For each form whose action has action_part: 'name' when it sits in the
    name cell's narrow-only block, 'column' when in the wide-only cell."""
    places = []
    for cell in re.findall(r"<td[^>]*>.*?</td>", page, re.S):
        if action_part not in cell:
            continue
        if 'class="row-buttons narrow-only"' in cell:
            places.append("name")
        elif 'class="row-actions wide-only"' in cell:
            places.append("column")
    return places


def test_reviewed_is_under_the_name_and_in_the_last_column(client, db):
    a_shop_with_drops(db)

    page = client.get("/items?view=price-drops").text

    assert row_button_places(page, "/price-reviewed") == [
        "name", "column", "name", "column"]
    assert '<th class="wide-only"><span class="visually-hidden">Actions</span></th>' in page


def test_put_on_website_is_under_the_name_and_in_the_last_column(client, db):
    add_product(db, 1, 1, on_instagram=True)
    add_photo(db, 1)

    page = client.get("/items?channel=instagram-not-website").text

    assert row_button_places(page, "/website") == ["name", "column"]


def test_css_shows_one_of_the_two_by_the_width(client):
    page = client.get("/items").text

    assert ".items .narrow-only { display: none; }" in page
    assert re.search(r"@media \(max-width: 1100px\) \{[^@]*"
                     r"\.items \.narrow-only \{ display: block;[^}]*\}\s*"
                     r"\.items \.wide-only \{ display: none; \}", page)


def test_the_partner_cut_view_shows_the_cut_the_profit_and_a_button(client,
                                                                     db):
    a_shop_with_drops(db)

    page = client.get("/items?view=partner-cut").text
    rows = table_rows(page)
    first = psells.partner_cut_review(db)[0]

    assert ids(page) == [e["product"]["id"]
                         for e in psells.partner_cut_review(db)] == [1, 3, 2]
    assert '<th class="num">Profit</th>' in page and "Still needs" not in page
    # The cut is the Partner share column, beside the profit.
    assert rows[0][7] == psells.format_cents(first["payout_cents"])
    assert rows[0][9] == psells.format_cents(first["profit_cents"])
    assert rows[0][10] == "Mark reviewed"
    reviewed = [f for f in forms(page) if "partner-cut-reviewed" in f["action"]]
    assert [f["action"] for f in reviewed][:2] == [
        "http://testserver/products/1/partner-cut-reviewed?back=view%3Dpartner-cut",
        "http://testserver/products/1/partner-cut-reviewed?back=view%3Dpartner-cut"]
    assert len(reviewed) == 6
    assert all(f["method"] == "post" for f in reviewed)
    assert not [f for f in forms(page) if "price-reviewed" in f["action"]]
    assert '<input type="hidden" name="view" value="partner-cut">' in page


def test_the_partner_cut_view_says_when_there_is_nothing(client, db):
    assert table_rows(client.get("/items?view=partner-cut").text) == [
        ["No listed items to review."]]


def test_partner_cut_offers_lowest_profit_first_and_once(client, db):
    options = sort_options(client.get("/items?view=partner-cut").text)

    assert [label for _, label, _ in options] == [
        "Lowest profit", "Newest", "Waiting longest", "Price, highest first",
        "Partner share, highest first", "Partner share, lowest first"]
    assert [label for _, label, chosen in options if chosen] == ["Lowest profit"]
