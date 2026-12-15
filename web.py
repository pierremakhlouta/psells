"""The web pages for PSells.

Server-rendered HTML on top of the same functions the command line and the API
already call. A third front door onto one application, not a third application.

Three rules hold this file to that. They are recorded in DECISIONS.md, and
tests/test_web.py enforces them wherever a test can:

1. A route that renders a page calls psells functions and nothing else. No
   arithmetic on money, stock or partner share happens here. The analytics
   page is the one exception in where it reads: warehouse.py, for the
   warehouse's views, and charts.py, to place them; still nothing is worked
   out here.
2. Wherever a page shows a figure the API also serves, a test asserts that the
   two agree.
3. Templates, and the filters they use, format. They never compute.

Every route is a plain def, for the reason given in dependencies.py. None of
them appears in the API's generated documentation, because they return HTML
for a person rather than JSON for a program.

Every page needs a live session, except the login page. The rules about
passwords and sessions are in auth.py; this file only carries the cookie.
"""

import datetime
import os
import urllib.parse
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import (FileResponse, HTMLResponse, RedirectResponse,
                               Response)
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from starlette.datastructures import FormData, UploadFile

import psycopg

import auth
import charts
import photos
import psells
import warehouse
from dependencies import (
    SESSION_COOKIE, Connection, Session, check_form_token,
    require_page_session)


# Every page is on router, which refuses a request without a live session, or
# a write without the session's form token, before the route runs. The login
# page, which has to be reachable without either, is on public, and nothing
# else is.
router = APIRouter(include_in_schema=False,
                   dependencies=[Depends(require_page_session),
                                 Depends(check_form_token)])
public = APIRouter(include_in_schema=False)

# Beside this file, not beside the shell. A bare "templates" would be looked up
# from whatever directory uvicorn happened to be started in, which is the same
# failure the database and config paths had until Phase 03.
templates = Jinja2Templates(
    directory=os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "templates")
)

# The one money formatter, under a name a template can use. This is not a
# second implementation: it is the function the command line prints with.
templates.env.filters["money"] = psells.format_cents
# And the one ratio formatter, for the analytics page's margins and shares.
templates.env.filters["percent"] = psells.format_ratio
# And the one date formatter for tables, "Nov 26". The year is added for a
# date in another year, judged by the server's calendar: a date is only
# being shown here, never counted.
templates.env.filters["day"] = lambda day: psells.format_day(
    day, date.today().year)


def is_demo():
    """True on the AWS demonstration, whose compose.aws.yaml sets PSELLS_DEMO
    to 1, and nowhere else."""
    return os.environ.get("PSELLS_DEMO", "") == "1"


# Read once, at start: every page of the demo carries a notice saying so.
templates.env.globals["demo"] = is_demo()


async def parsed_form(request: Request):
    """The request's form, parsed, and closed once the route has answered.

    async because reading a body is, so the route itself stays a plain def.
    Starlette keeps the form it parsed, so the form token check and this read
    the body once between them. Each uploaded file is spooled to a temporary
    file, closed here whichever way the route returns.
    """
    form = await request.form()
    try:
        yield form
    finally:
        await form.close()


@router.post("/products/{product_id:int}/website", response_class=HTMLResponse)
def put_on_website_submit(request: Request, connection: Connection,
                          product_id: int):
    """Tick Post on website for an item, from the On Instagram, not website
    or the Not on website view, and go back to that view, saying so."""
    if not psells.put_on_website(connection, product_id):
        return not_found(request, product_id)

    return RedirectResponse(
        items_return(request,
                     came_from(request) or "channel=instagram-not-website",
                     website=product_id),
        status_code=303,
    )


# The pages the Items page replaced ------------------------------------------------
#
# Each old address sends the browser to the Items view that shows the same
# list, so a bookmark still works. 302, not 301: a browser keeps a 301 for
# good, and these may change again. The search and the notices a form leaves
# are carried along; nothing else in the old address is.

CARRIED = ("q", "sold", "returned", "paid", "done")


def moved(request, **view):
    carried = {name: request.query_params[name] for name in CARRIED
               if request.query_params.get(name)}
    return RedirectResponse(
        request.url_for("items_page").include_query_params(**view, **carried),
        status_code=302)


@router.get("/")
def inventory_moved(request: Request):
    """In stock, the old inventory."""
    return moved(request, stock="in")


@router.get("/pipeline")
def pipeline_moved(request: Request):
    """The pipeline listed the items in stock waiting longest first."""
    return moved(request, stock="in", sort="waiting")


@router.get("/out-of-stock")
def out_of_stock_moved(request: Request):
    return moved(request, stock="out")


@router.get("/price-drops")
def price_drops_moved(request: Request):
    return moved(request, view="price-drops")


@router.get("/products/go")
def go_to_product_moved(request: Request, id: str = ""):
    """The Go to ID box, now the Items search, which goes to a bare ID."""
    return RedirectResponse(
        request.url_for("items_page").include_query_params(q=id.strip()),
        status_code=302)


@router.get("/analytics", response_class=HTMLResponse)
def analytics_page(request: Request):
    """The analysis of the business, from the analytics warehouse.

    Every figure is a row of one of the warehouse's views, read by
    warehouse.py as its read-only role; charts.py places them as SVG, since no
    page runs scripts. Nothing is worked out here: the month labels are
    formatted and the view's columns picked out for the charts, nothing more.

    Not set up here, as on the demo and the cluster for now, is a sentence
    and a 200: nothing is wrong. Set up and not answering, or not built yet,
    is the same page with a 503, as a page without its database is.
    """
    def unavailable(error, status_code):
        return templates.TemplateResponse(
            request, "analytics.html", {"unavailable": str(error)},
            status_code=status_code)

    try:
        connection = warehouse.connect()
    except warehouse.WarehouseNotSetUp as error:
        return unavailable(error, 200)
    except warehouse.WarehouseUnavailable as error:
        return unavailable(error, 503)

    try:
        kpis = warehouse.kpis(connection)
        months = warehouse.sales_by_month(connection)
        categories = warehouse.category_performance(connection)
        top = warehouse.top_by_profit(connection)
    except psycopg.Error:
        return unavailable("The analytics warehouse could not be read. It may "
                           "not have been built yet.", 503)
    finally:
        connection.close()

    labels = [month["month"].strftime("%b %Y") for month in months]
    return templates.TemplateResponse(request, "analytics.html", {
        "kpis": kpis,
        "built_at": (kpis["built_at"].strftime("%-d %B %Y, %H:%M UTC")
                     if kpis["built_at"] else None),
        "monthly": charts.bar_chart(
            labels, [[month["revenue_cents"] for month in months],
                     [month["profit_cents"] for month in months]]),
        "cumulative": charts.line_chart(
            labels, [month["cumulative_revenue_cents"] for month in months]),
        "cumulative_profit": charts.line_chart(
            labels, [month["cumulative_profit_cents"] for month in months]),
        "categories": categories,
        "category_bars": charts.horizontal_bars(
            [category["category"] for category in categories],
            [category["profit_cents"] for category in categories]),
        "top": top,
    })


# The Items page ----------------------------------------------------------------

# The quick views above the table: a label, the filter it sets, and the key
# of its count in psells.items' chips.
ITEM_CHIPS = (
    ("Needs photos", {"stage": "needs-photos"}, "needs-photos"),
    ("Ready to list", {"stage": "ready"}, "ready"),
    ("Listed", {"stage": "listed"}, "listed"),
    ("Price drops", {"view": "price-drops"}, "price-drops"),
    ("Partner share review", {"view": "partner-cut"}, "partner-cut"),
    ("On Instagram, not website", {"channel": "instagram-not-website"},
     "instagram-not-website"),
    ("Not on website", {"channel": "not-website"}, "not-website"),
)

# The words each filter's choices are offered under, in the order offered.
ITEM_STOCK_LABELS = {"in": "In stock", "out": "Out of stock", "all": "All"}
ITEM_CHANNEL_LABELS = {"instagram": "On Instagram", "website": "On website",
                       "instagram-not-website": "On Instagram, not on website",
                       "not-website": "Not on website"}
ITEM_SORT_LABELS = {"newest": "Newest", "waiting": "Waiting longest",
                    "price": "Price, highest first",
                    "share-high": "Partner share, highest first",
                    "share-low": "Partner share, lowest first"}


@router.get("/items", response_class=HTMLResponse)
def items_page(request: Request, connection: Connection, q: str = "",
               stage: str = "", stock: str = "", channel: str = "",
               category: str = "", condition: str = "", view: str = "",
               sort: str = "", sold: str = "", returned: str = "",
               paid: str = "", done: str = "", saved: str = "",
               website: str = ""):
    """Every item, searched and filtered: the one list that replaces In
    stock, Pipeline, Out of stock and Price drops.

    The list, the counts and the choices are psells.items'; nothing is
    worked out here. A search that is an item's bare ID goes straight to
    that item. The filters are a GET form, so a view is an address that can
    be bookmarked, and the page runs no script.

    sold and returned are the id of an item just sold or returned, paid the
    id of a payment just recorded, and done a fixed word after a price was
    reviewed or an edit from the Price drops view saved: each carried by the
    redirect after a form. Each is matched against what exists, so a typed
    ?sold=abc, or an id that is no item's, shows nothing rather than an
    error or a false message.
    """
    found = psells.items(connection, q=q, stage=stage, stock=stock,
                         channel=channel, category=category,
                         condition=condition, view=view, sort=sort)

    if found["jump"] is not None:
        return RedirectResponse(
            request.url_for("edit_product_page", product_id=found["jump"]),
            status_code=303)

    filters = found["filters"]
    base = request.url_for("items_page")

    def named(product_id):
        return (find_product(connection, int(product_id))
                if product_id.isdigit() else None)

    sold_item, returned_item = named(sold), named(returned)
    saved_item = named(saved)
    ticked_item = named(website)
    gone = next((item for item in (sold_item, returned_item)
                 if item is not None and not item["quantity_available"] > 0),
                None)

    return templates.TemplateResponse(request, "items.html", {
        **found,
        "chips": [
            {"label": label, "count": found["chips"][key],
             "href": base.include_query_params(**chosen),
             "current": all(filters[name] == value
                            for name, value in chosen.items())}
            for label, chosen, key in ITEM_CHIPS
        ],
        "stage_slugs": {name: value
                        for value, name in psells.ITEM_STAGES.items()},
        "stage_choices": psells.ITEM_STAGES,
        "stock_choices": ITEM_STOCK_LABELS,
        "channel_choices": ITEM_CHANNEL_LABELS,
        "sort_choices": ITEM_SORT_LABELS,
        "price_drops": filters["view"] == "price-drops",
        "partner_cut": filters["view"] == "partner-cut",
        "website_reasons_shown": filters["channel"] in (
            "instagram-not-website", "not-website"),
        "filtered": not found["defaulted"],
        "sold": sold_item,
        "returned": returned_item,
        "now_out_of_stock": gone,
        "out_of_stock_href": base.include_query_params(stock="out"),
        "paid": next((payment for payment in psells.all_payments(connection)
                      if str(payment["id"]) == paid), None) if paid else None,
        "reviewed": done == "reviewed",
        "cut_reviewed": done == "cut-reviewed",
        "saved": saved_item,
        "put_on_website": ticked_item,
        # The demo never syncs, so its notice says nothing about a sync.
        "syncs": not is_demo(),
        # This view, for each row's link to carry, so the item comes back here.
        "back_query": item_view(urllib.parse.urlencode(
            {key: value for key, value in filters.items() if value})),
    })


@router.get("/home", response_class=HTMLResponse)
def home_page(request: Request, connection: Connection):
    """What needs doing and how things stand, on one screen: home_summary's
    figures, each linking to the page that lists them. The page logging in
    lands on, and where the PSells name leads."""
    return templates.TemplateResponse(request, "home.html", {
        "summary": psells.home_summary(connection),
        # The public demo never syncs, so it has no line to show.
        "website": None if is_demo() else psells.website_sync_status(connection),
    })


@router.post("/products/{product_id:int}/price-reviewed",
             response_class=HTMLResponse)
def price_reviewed_submit(request: Request, connection: Connection,
                          product_id: int):
    """Take an item off the Price drops list until it has gone another
    stale_listing_days without selling, and go back to the list."""
    if not psells.mark_price_reviewed(connection, product_id):
        return not_found(request, product_id)

    return RedirectResponse(
        items_return(request, came_from(request) or "view=price-drops",
                     done="reviewed"),
        status_code=303,
    )


@router.post("/products/{product_id:int}/partner-cut-reviewed",
             response_class=HTMLResponse)
def partner_cut_reviewed_submit(request: Request, connection: Connection,
                                product_id: int):
    """Take an item off the Partner cut review list for good, and go back to
    the list."""
    if not psells.mark_partner_cut_reviewed(connection, product_id):
        return not_found(request, product_id)

    return RedirectResponse(
        items_return(request, came_from(request) or "view=partner-cut",
                     done="cut-reviewed"),
        status_code=303,
    )


# The history pages -----------------------------------------------------------
#
# Every sale, return and payment, newest first, each read from one psells
# function and shown as it comes back. A sale's total, partner cut and profit
# are sales_history's, worked out from the sale's own frozen columns, so an
# edit to a product never changes a row here. With nothing recorded, each page
# says so instead of showing an empty table.

#
# edited and deleted are the id of a record just corrected, carried by the
# redirect after the form, as the inventory's notices are. An edited id is
# looked for among the rows shown, and a deleted one in the corrections log,
# so a typed id that names nothing shows nothing.

def history_page(request, connection, template, kind, rows, edited, deleted):
    edited_row = next((row for row in rows if str(row["id"]) == edited), None)
    deleted_row = (psells.deleted_record(connection, kind, int(deleted))
                   if deleted.isdigit() else None)

    return templates.TemplateResponse(
        request, template,
        {"rows": rows, "edited": edited_row, "deleted": deleted_row})


@router.get("/sales-history", response_class=HTMLResponse)
def sales_history_page(request: Request, connection: Connection,
                       edited: str = "", deleted: str = ""):
    """Every sale, with what it came to."""
    return history_page(request, connection, "sales_history.html", "sale",
                        psells.sales_history(connection), edited, deleted)


@router.get("/returns-history", response_class=HTMLResponse)
def returns_history_page(request: Request, connection: Connection,
                         edited: str = "", deleted: str = ""):
    """Every return to the partner, with its notes."""
    return history_page(request, connection, "returns_history.html", "return",
                        psells.returns_history(connection), edited, deleted)


@router.get("/payments-history", response_class=HTMLResponse)
def payments_history_page(request: Request, connection: Connection,
                          edited: str = "", deleted: str = ""):
    """Every payment to the partner, with its notes."""
    return history_page(request, connection, "payments_history.html",
                        "payment", psells.payments_history(connection),
                        edited, deleted)


# Adding a product ------------------------------------------------------------

class ProductForm(BaseModel):
    """The add form's fields, every one text, every one optional.

    Optional because FastAPI treats a blank form field as not sent, and a
    required one would answer a blank with a JSON error rather than the form.
    PSells decides what blank means, in read_product_text. Text because money
    must reach parse_money as typed: a float here would be converted by the
    framework before any PSells code ran.
    """

    category: str = ""
    name: str = ""
    quantity_received: str = ""
    retail_discontinued: str = ""
    retail_price: str = ""
    listed_price: str = ""
    condition: str = ""
    notes: str = ""
    partner_share_mode: str = ""
    partner_share_percent: str = ""
    partner_share_amount: str = ""
    marketplace_price: str = ""
    details: str = ""
    on_instagram: str = ""
    on_website: str = ""
    listed: str = ""
    version: str = ""


BLANK_PRODUCT = ProductForm(partner_share_mode="default").model_dump()

# What the Add form shows at once: what an arriving item needs, and the
# condition and price almost every item gets. The rest is under More details.
ADD_BASICS = ("category", "name", "quantity_received", "condition",
              "listed_price")


def more_details_open(values, problems, photo_problem):
    """Whether the Add form's More details starts open: when anything under
    it was refused, or holds something other than the blank form's value,
    as after a refusal or Generate listing. A problem is never hidden."""
    hidden = [key for key in BLANK_PRODUCT if key not in ADD_BASICS]
    return (bool(photo_problem)
            or any(key in problems for key in hidden)
            or any((values.get(key) or "") != (BLANK_PRODUCT[key] or "")
                   for key in hidden if key != "version"))


# Keeping the Items view ---------------------------------------------------------
#
# An item opened from Items carries the view it was opened from in its
# address, as ?back= and the view's own query, and every way out of the item
# (save, cancel, sell, return, delete) goes back to that view, at the item's
# row. Only the Items page's own filters, with values they accept, travel:
# the way back is always /items, so the address cannot send anyone elsewhere.

ITEM_VIEW_KEYS = ("q", "stage", "stock", "channel", "category", "condition",
                  "view", "sort")


def item_view(raw):
    """The Items view in a ?back=: its known filters with valid values, as a
    query in a fixed order; "" for the default view; None when there is no
    back at all, for an item opened some other way. The word price-drops,
    which these addresses carried before 28 November 2026, is that view."""
    if raw is None:
        return None
    if raw == "price-drops":
        raw = "view=price-drops"
    asked = {key: value for key, value in urllib.parse.parse_qsl(raw)
             if key in ITEM_VIEW_KEYS}
    filters = psells.item_filters(**asked)
    return urllib.parse.urlencode({key: value for key, value in filters.items()
                                   if value})


def came_from(request):
    """The Items view this request was opened from, or None."""
    return item_view(request.query_params.get("back"))


def items_return(request, back, product_id=None, **notice):
    """The address of the Items view back describes, with a notice's word,
    at product_id's row when one is given."""
    query = dict(urllib.parse.parse_qsl(back or ""))
    query.update({key: str(value) for key, value in notice.items()})
    url = request.url_for("items_page")
    if query:
        url = url.include_query_params(**query)
    return str(url) + (f"#item-{product_id}" if product_id else "")


def keep(request, url):
    """url with the Items view this page was opened from, if any, carried on,
    for a template's links and forms."""
    back = came_from(request)
    return url if back is None else url.include_query_params(back=back)


def way_back(request, product_id=None):
    """Where a Cancel on an item's page or form leads: the Items view it was
    opened from, at its row, or the default Items view."""
    return items_return(request, came_from(request) or "", product_id)


templates.env.globals["keep"] = keep
templates.env.globals["way_back"] = way_back


# What a photo change reports on the Edit page, by a fixed word in the address.
PHOTO_NOTICES = {
    "added": "Photos added.",
    "deleted": "Photo deleted.",
}


def product_form(request, connection, values, problems, status_code=200,
                 product=None, photo_problem=None, changed_meanwhile=False,
                 preview=None, photos_dropped=False):
    """The product form, for adding or for editing one product.

    Empty, filled from the stored product, or as it was typed, with a sentence
    per problem. One template for adding and editing and for both the first
    showing and a refusal, so there is one copy of the form.

    When editing, figures is listing_figures for the product as stored, not as
    typed: the payout and profit shown are the ones saved. preview is
    listing_preview's answer when Generate listing was pressed: the listing
    the typed text would make, nothing saved. The page also
    carries the product's photos and photo_problem, the sentence for photos
    refused; photos_dropped says photos were chosen with a save refused for
    its fields, so they were not kept either. saved and a photo notice are
    chosen by fixed words in the address after a save or a photo change.
    """
    back = came_from(request)
    stored_photos = ([] if product is None
                     else photos.product_photos(connection, product["id"]))
    if product is None:
        action = request.url_for("add_product_submit")
    else:
        action = request.url_for("edit_product_submit",
                                 product_id=product["id"])
        if back is not None:
            action = action.include_query_params(back=back)

    return templates.TemplateResponse(
        request,
        "product_form.html",
        {"values": values, "errors": problems, "product": product,
         "action": action,
         "choices": psells.form_choices(connection, product),
         "figures": None if product is None
         else psells.listing_figures(product),
         "research_links": [] if product is None
         else psells.research_links(product),
         "listings": {} if product is None
         else psells.listings(connection, product),
         "photos": stored_photos,
         # As saved, not as typed: the sync sends what is stored.
         "website_reasons": None if product is None
         else psells.website_reasons(product, bool(stored_photos)),
         "more_open": product is None
         and more_details_open(values, problems, photo_problem),
         "photo_problem": photo_problem,
         "photos_dropped": photos_dropped,
         "saved": product is not None
         and request.query_params.get("saved") == "yes",
         "changed_meanwhile": changed_meanwhile,
         "back": back,
         "preview": preview,
         "added": product is not None
         and request.query_params.get("added") == "yes",
         "photo_limits": {"count": photos.MAX_PHOTOS_PER_UPLOAD,
                          "megabytes": photos.MAX_PHOTO_MB},
         "photo_notice": PHOTO_NOTICES.get(
             request.query_params.get("photos", ""))},
        status_code=status_code,
    )


def not_found(request, product_id):
    return templates.TemplateResponse(
        request, "not_found.html", {"product_id": product_id},
        status_code=404,
    )


@router.get("/products/new", response_class=HTMLResponse)
def add_product_page(request: Request, connection: Connection):
    return product_form(request, connection, BLANK_PRODUCT, {})


@router.post("/products/new", response_class=HTMLResponse)
def add_product_submit(request: Request, connection: Connection,
                       form: Annotated[ProductForm, Form()],
                       sent: Annotated[FormData, Depends(parsed_form)]):
    """Add the product and any photos chosen with it, or show the form again
    with every problem.

    The product and its photos are kept together or not at all: one
    transaction holds both, so a photo refused leaves no product behind
    either. Success redirects with 303 to the new item's page, where its
    photos and, once it has a listed price, its listing are; so the page left
    on screen came from a GET and refreshing it cannot add the product twice.
    RedirectResponse defaults to 307, which would re-send the post, so the
    code is always written out.

    A refusal writes nothing and answers 422 with everything as it was typed,
    so one mistake costs one correction. The photos have to be chosen again:
    a browser never refills a file input.
    """
    fields = form.model_dump()
    if sent.get("generate") == "yes":
        return generated(request, connection, fields)
    uploads = chosen_photos(sent)

    try:
        with connection.transaction():
            product_id = psells.create_product_from_text(connection, fields)
            if uploads:
                photos.add_photos(connection, product_id, uploads)
    except psells.ProductError as refused:
        return product_form(request, connection, fields, refused.problems,
                            status_code=422)
    except photos.PhotoError as refused:
        return product_form(request, connection, fields, {}, status_code=422,
                            photo_problem=str(refused))

    return RedirectResponse(
        request.url_for("edit_product_page", product_id=product_id)
        .include_query_params(added="yes"),
        status_code=303,
    )


def generated(request, connection, fields, product=None):
    """The form again, as typed, with the listing it would make: Generate
    listing saves nothing, so the page is the form, with a 200."""
    gone = 0 if product is None else (product["quantity_sold"]
                                      + product["quantity_returned"])
    preview = psells.listing_preview(connection, fields, gone)
    preview["missing_text"] = ", ".join(preview["missing"])
    return product_form(request, connection, fields, preview["problems"],
                        product=product, preview=preview)


def chosen_photos(sent):
    """The files a form's photo input sent, as (name, bytes). A file input
    with nothing chosen still sends one empty part with no file name, which
    Starlette reads as text rather than a file, so only files with a name are
    photos. Each is read only to one byte past the limit, so an oversized
    photo is refused without being read whole."""
    return [(upload.filename, upload.file.read(photos.MAX_PHOTO_BYTES + 1))
            for upload in sent.getlist("photos")
            if isinstance(upload, UploadFile) and upload.filename]


# Editing a product -----------------------------------------------------------
#
# {product_id:int} in the path means a URL whose id is not a whole number does
# not match this route at all and is a plain 404, rather than matching it and
# failing validation with a JSON 422.

def find_product(connection, product_id):
    """The product with this id from products_view, or None."""
    return next((product for product in psells.all_products(connection)
                 if product["id"] == product_id), None)


@router.get("/products/{product_id:int}/edit", response_class=HTMLResponse)
def edit_product_page(request: Request, connection: Connection,
                      product_id: int):
    """The product form, filled with the product as it is stored.

    The text comes from product_form_text, which reads back as exactly the
    stored values, so saving without touching anything changes nothing.
    """
    product = find_product(connection, product_id)

    if product is None:
        return not_found(request, product_id)

    return product_form(request, connection, psells.product_form_text(product),
                        {}, product=product)


@router.post("/products/{product_id:int}/edit", response_class=HTMLResponse)
def edit_product_submit(request: Request, connection: Connection,
                        product_id: int,
                        form: Annotated[ProductForm, Form()],
                        sent: Annotated[FormData, Depends(parsed_form)]):
    """Save every field and any photos chosen with them, or show the form
    again with every problem.

    A field that arrives empty was emptied on purpose, because the form opened
    filled in: emptied notes are cleared, and an emptied required field is
    refused. That is the opposite of the command line, where Enter keeps the
    current value, and it was decided that way.

    The photos travel in this form, not one of their own, since a separate
    upload lost whatever had been typed and not saved (27 November 2026).
    They and the fields are kept together or not at all, the photos first so
    that ticking Listed in the same save sees them; see add_photos'
    along_with. A refusal of either keeps nothing, and the photos have to be
    chosen again: a browser never refills a file input.

    Success redirects with 303 back to this item's page, saying so, or to the
    page the edit was opened from when the address names one (came_from).
    """
    product = find_product(connection, product_id)

    if product is None:
        return not_found(request, product_id)

    fields = form.model_dump()
    if sent.get("generate") == "yes":
        return generated(request, connection, fields, product)
    uploads = chosen_photos(sent)

    def save():
        psells.update_product_from_text(connection, product_id, fields)

    try:
        if uploads:
            photos.add_photos(connection, product_id, uploads, along_with=save)
        else:
            save()
    except psells.ProductError as refused:
        return product_form(request, connection, fields, refused.problems,
                            status_code=422, product=product,
                            photos_dropped=bool(uploads))
    except photos.PhotoError as refused:
        return product_form(request, connection, fields, {}, status_code=422,
                            product=product, photo_problem=str(refused))
    except psells.ChangedMeanwhile:
        # The form again, as the product is now, with the newer version: a
        # save from it is checked against what was just shown.
        return product_form(request, connection,
                            psells.product_form_text(product), {},
                            status_code=409, product=product,
                            changed_meanwhile=True)

    back = came_from(request)
    if back is not None:
        return RedirectResponse(
            items_return(request, back, product_id, saved=product_id),
            status_code=303)

    saved = request.url_for("edit_product_page", product_id=product_id)
    saved = (saved.include_query_params(saved="yes", photos="added")
             if uploads else saved.include_query_params(saved="yes"))
    return RedirectResponse(saved, status_code=303)


# Recording a sale ------------------------------------------------------------

class SaleForm(BaseModel):
    """The sale form's fields: text, optional, for the reasons ProductForm
    gives. The date is text too, even from a date picker, and is read by
    read_sale_text as the command line reads it."""

    quantity: str = ""
    sale_price: str = ""
    date: str = ""


def sale_form(request, product, values, problems, status_code=200):
    """The sale form for one product, with the partner cut it would freeze.

    The cut is partner_share_for, the same call create_sale makes when the sale
    is recorded, so the figure on the page is the figure that will be frozen.
    """
    return templates.TemplateResponse(
        request,
        "sale_form.html",
        {
            "product": product,
            "partner_cut": psells.partner_share_for(product),
            "values": values,
            "errors": problems,
        },
        status_code=status_code,
    )


@router.get("/products/{product_id:int}/sell", response_class=HTMLResponse)
def sell_product_page(request: Request, connection: Connection,
                      product_id: int):
    """The sale form, starting at one unit, dated today, price blank.

    The price is left blank on purpose: the command line has no default price,
    so the page does not invent one. The listed price is shown beside it.
    """
    product = find_product(connection, product_id)

    if product is None:
        return not_found(request, product_id)

    values = {"quantity": "1", "sale_price": "",
              "date": datetime.date.today().isoformat()}

    return sale_form(request, product, values, {})


@router.post("/products/{product_id:int}/sell", response_class=HTMLResponse)
def sell_product_submit(request: Request, connection: Connection,
                        product_id: int, form: Annotated[SaleForm, Form()]):
    """Record the sale, or show the form again saying why not.

    422 when what was typed is wrong in itself, 409 when it was fine and the
    stock disagrees, the same split the API makes. Success redirects with 303,
    which matters most here: a sale repeated by a refresh is a second sale,
    with a second partner cut frozen onto it.
    """
    product = find_product(connection, product_id)

    if product is None:
        return not_found(request, product_id)

    fields = form.model_dump()

    try:
        psells.create_sale_from_text(connection, product_id, fields)
    except psells.SaleInputError as refused:
        return sale_form(request, product, fields, refused.problems,
                         status_code=422)
    except psells.ProductNotFound:
        return not_found(request, product_id)
    except psells.SaleError as refused:
        return sale_form(request, product, fields,
                         {"quantity": str(refused)}, status_code=409)

    back = came_from(request)
    return RedirectResponse(
        items_return(request, back, product_id if back is not None else None,
                     sold=product_id),
        status_code=303,
    )


# Recording a return ----------------------------------------------------------

class ReturnForm(BaseModel):
    """The return form's fields, text and optional, as for a sale."""

    quantity: str = ""
    date: str = ""
    notes: str = ""


def return_form(request, product, values, problems, status_code=200):
    return templates.TemplateResponse(
        request,
        "return_form.html",
        {"product": product, "values": values, "errors": problems},
        status_code=status_code,
    )


@router.get("/products/{product_id:int}/return", response_class=HTMLResponse)
def return_product_page(request: Request, connection: Connection,
                        product_id: int):
    """The return form, starting at one unit, dated today, no notes."""
    product = find_product(connection, product_id)

    if product is None:
        return not_found(request, product_id)

    values = {"quantity": "1", "date": datetime.date.today().isoformat(),
              "notes": ""}

    return return_form(request, product, values, {})


@router.post("/products/{product_id:int}/return", response_class=HTMLResponse)
def return_product_submit(request: Request, connection: Connection,
                          product_id: int,
                          form: Annotated[ReturnForm, Form()]):
    """Record the return, or show the form again saying why not.

    422 for text wrong in itself, 409 when the stock disagrees, 303 on success,
    as for a sale.
    """
    product = find_product(connection, product_id)

    if product is None:
        return not_found(request, product_id)

    fields = form.model_dump()

    try:
        psells.create_return_from_text(connection, product_id, fields)
    except psells.ReturnInputError as refused:
        return return_form(request, product, fields, refused.problems,
                           status_code=422)
    except psells.ProductNotFound:
        return not_found(request, product_id)
    except psells.ReturnError as refused:
        return return_form(request, product, fields,
                           {"quantity": str(refused)}, status_code=409)

    back = came_from(request)
    return RedirectResponse(
        items_return(request, back, product_id if back is not None else None,
                     returned=product_id),
        status_code=303,
    )


# Recording a payment to the partner ------------------------------------------

class PaymentForm(BaseModel):
    """The payment form's fields, text and optional, as for the others."""

    amount: str = ""
    date: str = ""
    notes: str = ""


def payment_form(request, connection, values, problems, status_code=200):
    """The payment form, under what is owed. The three figures are
    dashboard_totals', the same the dashboard panel shows."""
    return templates.TemplateResponse(
        request,
        "payment_form.html",
        {"totals": psells.dashboard_totals(connection), "values": values,
         "errors": problems},
        status_code=status_code,
    )


@router.get("/payments/new", response_class=HTMLResponse)
def add_payment_page(request: Request, connection: Connection):
    """Dated today, amount blank: there is no default amount to pay."""
    values = {"amount": "", "date": datetime.date.today().isoformat(),
              "notes": ""}

    return payment_form(request, connection, values, {})


@router.post("/payments/new", response_class=HTMLResponse)
def add_payment_submit(request: Request, connection: Connection,
                       form: Annotated[PaymentForm, Form()]):
    """Record the payment, or show the form again with every problem.

    Success redirects with 303 carrying the new payment's id. A refresh that
    repeated this post would pay the partner twice on paper, which is the one
    mistake here that would change the balance owing.
    """
    fields = form.model_dump()

    try:
        payment_id = psells.create_payment_from_text(connection, fields)
    except psells.PaymentInputError as refused:
        return payment_form(request, connection, fields, refused.problems,
                            status_code=422)

    return RedirectResponse(
        request.url_for("items_page").include_query_params(
            paid=payment_id),
        status_code=303,
    )


# Photos ----------------------------------------------------------------------

@router.get("/photos/{photo_id:int}")
def photo_file(connection: Connection, photo_id: int):
    """One photo, behind the login like every page. private: a browser may
    keep it, a shared cache may not."""
    photo = photos.find_photo(connection, photo_id)

    if photo is None or not os.path.exists(photos.path_of(photo)):
        return HTMLResponse("No such photo.", status_code=404)

    return FileResponse(photos.path_of(photo), media_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=86400"})


@router.get("/photos/{photo_id:int}/download")
def download_photo(connection: Connection, photo_id: int):
    """One photo as a file to save, named by its item and its place."""
    photo = photos.find_photo(connection, photo_id)

    if photo is None or not os.path.exists(photos.path_of(photo)):
        return HTMLResponse("No such photo.", status_code=404)

    position = [row["id"] for row in photos.product_photos(
        connection, photo["product_id"])].index(photo_id) + 1

    return FileResponse(
        photos.path_of(photo), media_type="image/jpeg",
        filename=photos.download_name(photo["product_id"], position),
        headers={"Cache-Control": "private, no-store"})


@router.get("/products/{product_id:int}/photos.zip")
def download_all_photos(connection: Connection, product_id: int):
    """Every photo of one item, in one zip to save."""
    rows = photos.product_photos(connection, product_id)

    if not rows:
        return HTMLResponse("This item has no photos.", status_code=404)

    return Response(
        photos.zip_of(product_id, rows), media_type="application/zip",
        headers={"Content-Disposition":
                 f'attachment; filename="psells-{product_id}-photos.zip"',
                 "Cache-Control": "private, no-store"})


def photo_delete_page(request, connection, photo):
    return templates.TemplateResponse(
        request, "photo_delete.html",
        {"photo": photo,
         "product": find_product(connection, photo["product_id"])})


@router.get("/photos/{photo_id:int}/delete", response_class=HTMLResponse)
def delete_photo_page(request: Request, connection: Connection,
                      photo_id: int):
    """The confirmation; the photo is deleted only when its form is posted."""
    photo = photos.find_photo(connection, photo_id)

    if photo is None:
        return HTMLResponse("No such photo.", status_code=404)

    return photo_delete_page(request, connection, photo)


@router.post("/photos/{photo_id:int}/delete", response_class=HTMLResponse)
def delete_photo_submit(request: Request, connection: Connection,
                        photo_id: int):
    photo = photos.delete_photo(connection, photo_id)

    if photo is None:
        return HTMLResponse("No such photo.", status_code=404)

    return RedirectResponse(
        str(keep(request, request.url_for("edit_product_page",
                                          product_id=photo["product_id"]))
            .include_query_params(photos="deleted")) + "#photos",
        status_code=303,
    )


# Deleting a product ----------------------------------------------------------

def delete_page(request, product, blocker, photo_blocker=None,
                status_code=200):
    """The confirmation page. It is the confirmation: the delete happens only
    when its form is posted. A product with history gets the reason instead
    of a button, so nobody confirms a delete that is then refused."""
    return templates.TemplateResponse(
        request,
        "delete_confirm.html",
        {"product": product, "blocker": blocker,
         "photo_blocker": photo_blocker},
        status_code=status_code,
    )


@router.get("/products/{product_id:int}/delete", response_class=HTMLResponse)
def delete_product_page(request: Request, connection: Connection,
                        product_id: int):
    product = find_product(connection, product_id)

    if product is None:
        return not_found(request, product_id)

    return delete_page(request, product,
                       psells.deletion_blocker(connection, product_id),
                       psells.photo_blocker(connection, product_id))


@router.post("/products/{product_id:int}/delete", response_class=HTMLResponse)
def delete_product_submit(request: Request, connection: Connection,
                          product_id: int):
    """Delete, or show why not with a 409.

    Success redirects with 303 to the inventory, with no message: the product
    no longer exists to be named, and a message built from an id in the address
    bar could not be checked against anything. The row is simply gone.
    """
    product = find_product(connection, product_id)

    if product is None:
        return not_found(request, product_id)

    try:
        psells.delete_product(connection, product_id)
    except psells.ProductNotFound:
        return not_found(request, product_id)
    except psells.DeleteRefused as refused:
        photo_blocker = psells.photo_blocker(connection, product_id)
        return delete_page(
            request, product,
            None if photo_blocker else str(refused), photo_blocker,
            status_code=409)

    return RedirectResponse(items_return(request, came_from(request)),
                            status_code=303)


# Correcting a sale, return or payment -------------------------------------------
#
# Edit and Delete from each row of a history page. The rules are psells':
# what may change, the stock rule, the frozen cut, and the corrections log the
# change is written to. These routes only read the form, call the one psells
# function, and choose the answer: 303 back to the history with a notice on
# success, 422 for text wrong in itself, 409 when the stock disagrees, 404 for
# an id that names nothing. A delete happens only when its confirmation page
# posts, as a product's does.

# What differs between the three kinds, so one set of routes serves them all.
CORRECTABLE = {
    "sale": {
        "find": psells.find_sale, "form_text": psells.sale_form_text,
        "update": psells.update_sale_from_text, "delete": psells.delete_sale,
        "input_error": psells.SaleInputError, "error": psells.SaleError,
        "not_found": psells.SaleNotFound, "conflict_field": "quantity",
        "history": "sales_history_page",
    },
    "return": {
        "find": psells.find_return, "form_text": psells.return_form_text,
        "update": psells.update_return_from_text,
        "delete": psells.delete_return,
        "input_error": psells.ReturnInputError, "error": psells.ReturnError,
        "not_found": psells.ReturnNotFound, "conflict_field": "quantity",
        "history": "returns_history_page",
    },
    "payment": {
        "find": psells.find_payment, "form_text": psells.payment_form_text,
        "update": psells.update_payment_from_text,
        "delete": psells.delete_payment,
        "input_error": psells.PaymentInputError, "error": psells.PaymentError,
        "not_found": psells.PaymentNotFound, "conflict_field": "amount",
        "history": "payments_history_page",
    },
}


def record_not_found(request, kind, record_id):
    return templates.TemplateResponse(
        request, "record_not_found.html",
        {"kind": kind, "record_id": record_id,
         "history": CORRECTABLE[kind]["history"]},
        status_code=404,
    )


def record_page(request, connection, template, kind, record, values=None,
                problems=None, status_code=200):
    """The edit form or the delete confirmation for one record.

    A sale or return is shown with its product as products_view has it now,
    for the units available, which bound how far its quantity can rise.
    """
    product = (find_product(connection, record["item_id"])
               if "item_id" in record else None)

    return templates.TemplateResponse(
        request, template,
        {"kind": kind, "record": record, "product": product,
         "values": values or {}, "errors": problems or {},
         "history": CORRECTABLE[kind]["history"]},
        status_code=status_code,
    )


def edit_record_page(request, connection, kind, record_id):
    rules = CORRECTABLE[kind]
    record = rules["find"](connection, record_id)

    if record is None:
        return record_not_found(request, kind, record_id)

    return record_page(request, connection, "record_edit.html", kind, record,
                       rules["form_text"](record))


def edit_record_submit(request, connection, kind, record_id, fields):
    rules = CORRECTABLE[kind]
    record = rules["find"](connection, record_id)

    if record is None:
        return record_not_found(request, kind, record_id)

    try:
        rules["update"](connection, record_id, fields)
    except rules["input_error"] as refused:
        return record_page(request, connection, "record_edit.html", kind,
                           record, fields, refused.problems, status_code=422)
    except rules["not_found"]:
        return record_not_found(request, kind, record_id)
    except rules["error"] as refused:
        return record_page(request, connection, "record_edit.html", kind,
                           record, fields,
                           {rules["conflict_field"]: str(refused)},
                           status_code=409)

    return RedirectResponse(
        request.url_for(rules["history"]).include_query_params(
            edited=record_id),
        status_code=303,
    )


def delete_record_page(request, connection, kind, record_id):
    record = CORRECTABLE[kind]["find"](connection, record_id)

    if record is None:
        return record_not_found(request, kind, record_id)

    return record_page(request, connection, "record_delete.html", kind,
                       record)


def delete_record_submit(request, connection, kind, record_id):
    rules = CORRECTABLE[kind]

    try:
        rules["delete"](connection, record_id)
    except rules["not_found"]:
        return record_not_found(request, kind, record_id)

    return RedirectResponse(
        request.url_for(rules["history"]).include_query_params(
            deleted=record_id),
        status_code=303,
    )


@router.get("/sales-history/{record_id:int}/edit",
            response_class=HTMLResponse)
def edit_sale_page(request: Request, connection: Connection, record_id: int):
    return edit_record_page(request, connection, "sale", record_id)


@router.post("/sales-history/{record_id:int}/edit",
             response_class=HTMLResponse)
def edit_sale_submit(request: Request, connection: Connection, record_id: int,
                     form: Annotated[SaleForm, Form()]):
    return edit_record_submit(request, connection, "sale", record_id,
                              form.model_dump())


@router.get("/sales-history/{record_id:int}/delete",
            response_class=HTMLResponse)
def delete_sale_page(request: Request, connection: Connection,
                     record_id: int):
    return delete_record_page(request, connection, "sale", record_id)


@router.post("/sales-history/{record_id:int}/delete",
             response_class=HTMLResponse)
def delete_sale_submit(request: Request, connection: Connection,
                       record_id: int):
    return delete_record_submit(request, connection, "sale", record_id)


@router.get("/returns-history/{record_id:int}/edit",
            response_class=HTMLResponse)
def edit_return_page(request: Request, connection: Connection,
                     record_id: int):
    return edit_record_page(request, connection, "return", record_id)


@router.post("/returns-history/{record_id:int}/edit",
             response_class=HTMLResponse)
def edit_return_submit(request: Request, connection: Connection,
                       record_id: int, form: Annotated[ReturnForm, Form()]):
    return edit_record_submit(request, connection, "return", record_id,
                              form.model_dump())


@router.get("/returns-history/{record_id:int}/delete",
            response_class=HTMLResponse)
def delete_return_page(request: Request, connection: Connection,
                       record_id: int):
    return delete_record_page(request, connection, "return", record_id)


@router.post("/returns-history/{record_id:int}/delete",
             response_class=HTMLResponse)
def delete_return_submit(request: Request, connection: Connection,
                         record_id: int):
    return delete_record_submit(request, connection, "return", record_id)


@router.get("/payments-history/{record_id:int}/edit",
            response_class=HTMLResponse)
def edit_payment_page(request: Request, connection: Connection,
                      record_id: int):
    return edit_record_page(request, connection, "payment", record_id)


@router.post("/payments-history/{record_id:int}/edit",
             response_class=HTMLResponse)
def edit_payment_submit(request: Request, connection: Connection,
                        record_id: int, form: Annotated[PaymentForm, Form()]):
    return edit_record_submit(request, connection, "payment", record_id,
                              form.model_dump())


@router.get("/payments-history/{record_id:int}/delete",
            response_class=HTMLResponse)
def delete_payment_page(request: Request, connection: Connection,
                        record_id: int):
    return delete_record_page(request, connection, "payment", record_id)


@router.post("/payments-history/{record_id:int}/delete",
             response_class=HTMLResponse)
def delete_payment_submit(request: Request, connection: Connection,
                          record_id: int):
    return delete_record_submit(request, connection, "payment", record_id)


# Settings: the category and condition lists, and the listing templates -------

# A list's place in an address, and the kind psells calls it by.
LIST_KINDS = {"categories": "category", "conditions": "condition"}
ListPath = Literal["categories", "conditions"]

# What a change reports, by a fixed word in the address, so the sentence shown
# is never text from the address itself.
SETTINGS_NOTICES = {
    "added": "Added.",
    "renamed": "Renamed, on every product that had it.",
    "hidden": "Hidden: no longer offered for a new item.",
    "shown": "Shown: offered for a new item again.",
    "deleted": "Deleted.",
    "template": "Template saved.",
}


def settings_page_for(request, connection, problem=None, status_code=200):
    """The settings page. problem, for a change refused, is (section,
    sentence, what was typed), the section being categories, conditions or
    a platform, so the sentence and the typed text go back where they came
    from."""
    templates_now = psells.listing_templates(connection)
    if problem is not None and problem[0] in templates_now:
        templates_now[problem[0]] = problem[2]

    return templates.TemplateResponse(
        request,
        "settings.html",
        {"lists": {path: psells.list_entries(connection, kind)
                   for path, kind in LIST_KINDS.items()},
         "listing_templates": templates_now,
         "placeholders": psells.TEMPLATE_PLACEHOLDERS,
         "notice": SETTINGS_NOTICES.get(request.query_params.get("done", "")),
         "problem": problem},
        status_code=status_code,
    )


def settings_change(request, connection, section, typed, change, done):
    """Make one change and go back to the page, or show the page again with
    a 422 and why not."""
    try:
        change()
    except psells.ListError as refused:
        return settings_page_for(request, connection,
                                 (section, str(refused), typed),
                                 status_code=422)

    return RedirectResponse(
        request.url_for("settings_page").include_query_params(done=done),
        status_code=303,
    )


@router.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, connection: Connection):
    return settings_page_for(request, connection)


@router.post("/settings/{path}/add", response_class=HTMLResponse)
def add_list_entry_submit(request: Request, connection: Connection,
                          path: ListPath,
                          name: Annotated[str, Form()] = ""):
    return settings_change(
        request, connection, path, name,
        lambda: psells.add_list_entry(connection, LIST_KINDS[path], name),
        "added")


@router.post("/settings/{path}/rename", response_class=HTMLResponse)
def rename_list_entry_submit(request: Request, connection: Connection,
                             path: ListPath,
                             name: Annotated[str, Form()] = "",
                             new_name: Annotated[str, Form()] = ""):
    return settings_change(
        request, connection, path, new_name,
        lambda: psells.rename_list_entry(connection, LIST_KINDS[path], name,
                                         new_name),
        "renamed")


@router.post("/settings/{path}/hide", response_class=HTMLResponse)
def hide_list_entry_submit(request: Request, connection: Connection,
                           path: ListPath,
                           name: Annotated[str, Form()] = ""):
    return settings_change(
        request, connection, path, "",
        lambda: psells.set_list_entry_hidden(connection, LIST_KINDS[path],
                                             name, True),
        "hidden")


@router.post("/settings/{path}/show", response_class=HTMLResponse)
def show_list_entry_submit(request: Request, connection: Connection,
                           path: ListPath,
                           name: Annotated[str, Form()] = ""):
    return settings_change(
        request, connection, path, "",
        lambda: psells.set_list_entry_hidden(connection, LIST_KINDS[path],
                                             name, False),
        "shown")


@router.post("/settings/{path}/delete", response_class=HTMLResponse)
def delete_list_entry_submit(request: Request, connection: Connection,
                             path: ListPath,
                             name: Annotated[str, Form()] = ""):
    return settings_change(
        request, connection, path, "",
        lambda: psells.delete_list_entry(connection, LIST_KINDS[path], name),
        "deleted")


@router.post("/settings/templates/{platform}", response_class=HTMLResponse)
def save_template_submit(request: Request, connection: Connection,
                         platform: Literal["facebook", "instagram"],
                         body: Annotated[str, Form()] = ""):
    return settings_change(
        request, connection, platform, body,
        lambda: psells.save_listing_template(connection, platform, body),
        "template")


# Logging in and out ------------------------------------------------------------

def login_form(request, username="", problem="", status_code=200):
    return templates.TemplateResponse(
        request, "login.html",
        {"values": {"username": username, "password": ""},
         "errors": {}, "problem": problem},
        status_code=status_code,
    )


@public.get("/login", response_class=HTMLResponse)
def login_page(request: Request, session: Session):
    """The login form, or Home for someone already logged in."""
    if session is not None:
        return RedirectResponse(request.url_for("home_page"),
                                status_code=303)
    return login_form(request)


@public.post("/login", response_class=HTMLResponse)
def login_submit(request: Request, connection: Connection,
                 username: Annotated[str, Form()] = "",
                 password: Annotated[str, Form()] = ""):
    """Log in and go to the inventory, or show the form again with a 401.

    A wrong password and an unknown username get the same sentence, so the
    page does not say which usernames exist. The username comes back as it
    was typed; the password never does.

    Any session the browser already had is ended first, and the new one gets
    new values, so a cookie someone planted before the login is worthless
    after it.

    The cookie lasts as long as the longest a session can, so the browser
    forgets it no later than the server would. HttpOnly keeps it from any
    script; SameSite=Lax keeps it off another site's form posts.
    """
    user_id = auth.check_login(connection, username, password)

    if user_id is None:
        return login_form(request, username,
                          "The username or password is wrong.",
                          status_code=401)

    auth.end_session(connection, request.cookies.get(SESSION_COOKIE))
    cookie_value, _ = auth.start_session(connection, user_id, auth.now())

    response = RedirectResponse(request.url_for("home_page"),
                                status_code=303)
    response.set_cookie(
        SESSION_COOKIE, cookie_value,
        max_age=int(auth.ABSOLUTE_LIMIT.total_seconds()),
        path="/", secure=True, httponly=True, samesite="lax",
    )
    return response


@router.post("/logout")
def logout(request: Request, connection: Connection):
    """End this session and go back to the login page.

    POST rather than a link, so that nothing another page can load, an image
    or a link followed in the background, can log anyone out. The cookie is
    deleted with the same attributes it was set with, or a browser keeps the
    __Host- one.
    """
    auth.end_session(connection, request.cookies.get(SESSION_COOKIE))

    response = RedirectResponse(request.url_for("login_page"),
                                status_code=303)
    response.delete_cookie(SESSION_COOKIE, path="/", secure=True,
                           httponly=True, samesite="lax")
    return response
