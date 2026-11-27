"""The HTTP API for PSells.

A second front door onto the same application, not a second application. Every
figure served here is produced by the functions psells.py already uses: stock
comes from products_view, the partner cut from partner_share_for, the dashboard
from dashboard_totals, and a sale is recorded by create_sale. Nothing in this
file works out a business figure for itself, and nothing in it should.

The same application serves the web pages in web.py, included at the bottom
of this file, so one uvicorn command runs both. They are a separate file
because they return HTML for a person rather than JSON for a program, and they
do not appear in the generated documentation at /docs.

Money crosses the wire as a whole number of cents, never as dollars and never
as a formatted string. That matches how it is stored, keeps every value exact,
and leaves formatting to whatever is showing it to a person.

It runs in the Compose stack, which sets the two things it reads from its
environment: PSELLS_DATABASE_URL, the PostgreSQL database, and PSELLS_CONFIG,
the configuration file.

    docker compose up --build -d --wait

The database has no default, so running it anywhere else means naming one, and
pointing it at a copy rather than the real records is always a deliberate act:

    PSELLS_DATABASE_URL=postgresql://... PSELLS_CONFIG=/path/to/config.json uvicorn api:app
"""

import datetime
import logging

import psycopg
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Response
from fastapi.responses import PlainTextResponse, RedirectResponse
from pydantic import BaseModel, Field

import cross_site
import psells
import web
from dependencies import (
    Connection, FormTokenRefused, LoginRequired, Session, check_form_token,
    require_api_session)


app = FastAPI(
    title="PSells API",
    description=(
        "Read the inventory, the dashboard and the history of sales, "
        "returns and payments, record a sale, and correct a sale, return "
        "or payment. "
        "All money is in whole cents."
    ),
    version="0.1.0",
    # No /docs and no /redoc. FastAPI builds both from JavaScript loaded from
    # a CDN and pinned only to a major version, and it would run on the same
    # origin as the forms, which the cross-site check trusts. The strict
    # Content-Security-Policy nginx sends would refuse it anyway. The same
    # description of the API is served as plain JSON at /openapi.json, by a
    # route of its own below, so that it too needs a session.
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


# Every endpoint is on this router, which answers 401 without a live session,
# and 403 to a write without the session's form token, before the endpoint
# runs. The reasoning is in dependencies.py.
protected = APIRouter(dependencies=[Depends(require_api_session),
                                    Depends(check_form_token)])


@app.exception_handler(LoginRequired)
def send_to_the_login_page(request, exc):
    """A page asked for without a session: go and log in.

    303, so a form posted after the session ended is followed by a GET of the
    login page rather than the post being sent there again.
    """
    return RedirectResponse(request.url_for("login_page"), status_code=303)


@app.exception_handler(FormTokenRefused)
def refuse_without_the_form_token(request, exc):
    """A write without the right form token: refused in plain text, as the
    cross-site check refuses, for pages and the API alike."""
    return PlainTextResponse(
        "Refused: the form token is missing or wrong. "
        "Reload the page and try again.",
        status_code=403,
    )


logger = logging.getLogger("psells")


@app.exception_handler(psells.DatabaseUnavailable)
@app.exception_handler(psycopg.OperationalError)
def answer_without_the_database(request, exc):
    """The database cannot be reached: 503, for pages and the API alike.

    Found by Phase 10's deliberate failure: with the demo's database stopped,
    every request ended in an unhandled exception, a bare 500 "Internal Server
    Error" and a full traceback in the log, one per request. Now a visitor
    reads what is wrong and when to try again (Retry-After), and the log gets
    one line naming the error. DatabaseUnavailable is psells.connect failing
    to connect; OperationalError is a connection lost partway through a
    request. Neither message reaches the visitor: it names hosts and users.
    """
    logger.warning("database unavailable, answered 503: %s", exc)
    return PlainTextResponse(
        "PSells cannot reach its database right now. "
        "Please try again in a minute.",
        status_code=503,
        headers={"Retry-After": "60"},
    )


# Cross-site writes -------------------------------------------------------------
#
# Checked once, here, for every route the application has or will have, so a new
# form cannot be added without it. The reasoning is in cross_site.py.
#
# This is async where every endpoint is a plain def, and that is not a
# contradiction: middleware wraps every request and must be async, and nothing
# here waits on the database. It reads two headers and either answers at once or
# hands the request on.

@app.middleware("http")
async def refuse_cross_site_writes(request, call_next):
    reason = cross_site.refusal(
        request.method,
        request.headers,
        request.url.scheme,
        request.headers.get("host", ""),
    )

    if reason is not None:
        return PlainTextResponse(
            f"Refused: a write from another site. {reason}", status_code=403
        )

    return await call_next(request)


# What the API sends back -----------------------------------------------------
#
# These say what a caller receives, rather than letting whatever columns
# products_view happens to have become the published contract by accident.
# Renaming a column in schema.sql now breaks this file loudly instead of
# changing what every client receives silently.

class Product(BaseModel):
    id: int
    category: str
    name: str
    condition: str | None = Field(description="None until researched.")
    notes: str

    quantity_received: int = Field(description="Units originally taken in.")
    quantity_sold: int
    quantity_returned: int
    quantity_available: int = Field(
        description="received minus sold minus returned."
    )

    retail_price_cents: int | None = Field(
        description="None until researched; 0 when discontinued at retail.")
    listed_price_cents: int | None = Field(description="None until listed.")
    marketplace_price_cents: int | None = Field(
        description="The average Facebook Marketplace price; None until "
                    "researched.")
    details: str = Field(description="What a listing says beyond its template.")
    on_instagram: bool = Field(description="Also posted on Instagram.")
    on_website: bool = Field(
        description="Chosen for the public website. It is sent there only "
                    "while also listed, with a unit available and a photo.")
    listed: bool = Field(description="Ticked when the item is posted.")
    retail_discontinued: bool = Field(
        description=(
            "Discontinued at retail. The product is still held, still listed "
            "and still sellable."
        )
    )

    partner_share_mode: str
    partner_share_percent: float | None
    partner_share_amount_cents: int | None
    partner_share_cents: int | None = Field(
        description=(
            "The partner's cut for one unit, as it stands today; None while "
            "a percentage has no retail price to apply to."
        )
    )


class NewSale(BaseModel):
    """One sale, as a caller sends it.

    Every bound here is checked before the endpoint runs, so a malformed request
    is answered with a 422 naming the field rather than reaching the database.
    create_sale checks the same things again, because it is also called from the
    CLI and must not depend on who its caller happens to be.

    date is a real date, so 2026-02-30 is refused here rather than by a CHECK
    constraint. Leave it out and today is used, the same as pressing Enter at
    the CLI's date prompt.
    """

    item_id: int
    quantity: int = Field(ge=1)
    sale_price_cents: int = Field(ge=0, description="Price per unit, in cents.")
    date: datetime.date | None = Field(
        default=None, description="Defaults to today."
    )


class Sale(BaseModel):
    id: int
    date: datetime.date
    item_id: int
    quantity: int
    sale_price_cents: int
    partner_share_cents: int = Field(
        description=(
            "The partner's cut per unit, frozen onto this sale. Changing the "
            "default rate later does not alter it."
        )
    )
    quantity_available: int = Field(
        description="The product's remaining stock after this sale."
    )


class Dashboard(BaseModel):
    total_received: int
    total_sold: int
    total_available: int
    total_returned: int

    total_revenue_cents: int
    total_profit_cents: int
    total_partner_share_cents: int
    total_paid_cents: int
    balance_owing_cents: int = Field(
        description="Partner share earned minus paid. Negative if overpaid."
    )


class OutOfStockProduct(Product):
    reason: str = Field(
        description=(
            'Why none is available: "Sold out", "Returned", or a mix such as '
            '"2 sold, 1 returned of 3".'
        )
    )


class SaleRecord(BaseModel):
    """A sale as recorded, with what it came to. Every figure is worked out
    from the sale's own frozen columns, never from the product as it is now."""

    id: int
    date: datetime.date
    item_id: int
    name: str
    category: str
    quantity: int
    sale_price_cents: int = Field(description="Price per unit, in cents.")
    partner_share_cents: int = Field(
        description="The partner's cut per unit, frozen onto this sale."
    )
    sale_total_cents: int = Field(description="quantity times the price.")
    partner_cut_cents: int = Field(
        description="quantity times the frozen per-unit cut."
    )
    profit_cents: int = Field(description="Sale total minus partner cut.")


class ReturnRecord(BaseModel):
    id: int
    date: datetime.date
    item_id: int
    name: str
    category: str
    quantity: int
    notes: str


class PaymentRecord(BaseModel):
    id: int
    date: datetime.date
    amount_cents: int
    notes: str


class SaleChange(BaseModel):
    """A sale's corrected values: every field it can change, all of them.

    The product and the per-unit partner cut frozen when it sold are not
    here, because they cannot change: delete the sale and record it again to
    move it to another product.
    """

    quantity: int = Field(ge=1)
    sale_price_cents: int = Field(ge=0, description="Price per unit, in cents.")
    date: datetime.date


class ReturnChange(BaseModel):
    """A return's corrected values. The product cannot change."""

    quantity: int = Field(ge=1)
    date: datetime.date
    notes: str = ""


class PaymentChange(BaseModel):
    """A payment's corrected values. Zero is allowed, as when recorded."""

    amount_cents: int = Field(ge=0)
    date: datetime.date
    notes: str = ""


def to_product(row):
    """One row of products_view as the API describes a product.

    partner_share_cents is not in the row. It is worked out by the same
    partner_share_for the CLI calls, so the figure here and the Partner Cut the
    CLI prints cannot disagree.
    """
    return Product(
        **dict(row),
        partner_share_cents=psells.partner_share_for(row),
    )


# Endpoints -------------------------------------------------------------------

@protected.get("/products", response_model=list[Product], tags=["products"])
def read_products(connection: Connection):
    """Every product, in id order, with its derived quantities."""
    return [to_product(row) for row in psells.all_products(connection)]


@protected.get("/products/in-stock", response_model=list[Product],
               tags=["products"])
def read_products_in_stock(connection: Connection):
    """Every product with at least one unit available, in id order. The
    inventory page's list."""
    return [to_product(row) for row in psells.in_stock_products(connection)]


@protected.get("/products/out-of-stock", response_model=list[OutOfStockProduct],
               tags=["products"])
def read_products_out_of_stock(connection: Connection):
    """Every product with none available, in id order, with the reason.
    Together with /products/in-stock, every product exactly once."""
    return [
        OutOfStockProduct(**to_product(row).model_dump(),
                          reason=psells.out_of_stock_reason(row))
        for row in psells.out_of_stock_products(connection)
    ]


@protected.get("/dashboard", response_model=Dashboard, tags=["dashboard"])
def read_dashboard(connection: Connection):
    """The nine dashboard figures. Quantities are counts, money is cents."""
    totals = psells.dashboard_totals(connection)

    return Dashboard(
        total_received=totals["total_received"],
        total_sold=totals["total_sold"],
        total_available=totals["total_available"],
        total_returned=totals["total_returned"],
        total_revenue_cents=totals["total_revenue"],
        total_profit_cents=totals["total_profit"],
        total_partner_share_cents=totals["total_partner_share"],
        total_paid_cents=totals["total_paid"],
        balance_owing_cents=totals["balance_owing"],
    )


@protected.get("/sales", response_model=list[SaleRecord], tags=["sales"])
def read_sales(connection: Connection):
    """Every sale, newest first; on the same date, newest id first."""
    return [SaleRecord(**dict(row)) for row in psells.sales_history(connection)]


# Correcting a record ---------------------------------------------------------
#
# The same psells functions the web pages and the command line call, which
# write the change and its row in corrections in one transaction. PUT sends
# every field that can change, DELETE removes the record. A malformed body is
# a 422 before anything runs; an id that names nothing is a 404; a quantity
# the stock cannot hold is a 409, as for POST /sales. Each needs the session's
# form token, as every write does.

CORRECTION_RESPONSES = {
    404: {"description": "No record with that id."},
    409: {"description": "The change conflicts with the stock on hand."},
}


@protected.put("/sales/{sale_id:int}", response_model=SaleRecord,
               tags=["sales"], responses=CORRECTION_RESPONSES)
def correct_sale(sale_id: int, change: SaleChange, connection: Connection):
    """Correct a sale's quantity, price each and date, keeping its frozen
    per-unit cut, and return it as GET /sales lists it."""
    try:
        psells.update_sale(connection, sale_id, change.quantity,
                           change.sale_price_cents, change.date.isoformat())
    except psells.SaleNotFound as error:
        raise HTTPException(status_code=404, detail=str(error))
    except psells.SaleError as error:
        raise HTTPException(status_code=409, detail=str(error))

    return SaleRecord(**dict(psells.find_sale(connection, sale_id)))


@protected.delete("/sales/{sale_id:int}", status_code=204, tags=["sales"],
                  responses=CORRECTION_RESPONSES)
def remove_sale(sale_id: int, connection: Connection):
    """Delete a sale, giving its units back to stock."""
    try:
        psells.delete_sale(connection, sale_id)
    except psells.SaleNotFound as error:
        raise HTTPException(status_code=404, detail=str(error))

    return Response(status_code=204)


@protected.put("/returns/{return_id:int}", response_model=ReturnRecord,
               tags=["returns"], responses=CORRECTION_RESPONSES)
def correct_return(return_id: int, change: ReturnChange,
                   connection: Connection):
    """Correct a return's quantity, date and notes."""
    try:
        psells.update_return(connection, return_id, change.quantity,
                             change.date.isoformat(), change.notes)
    except psells.ReturnNotFound as error:
        raise HTTPException(status_code=404, detail=str(error))
    except psells.ReturnError as error:
        raise HTTPException(status_code=409, detail=str(error))

    return ReturnRecord(**dict(psells.find_return(connection, return_id)))


@protected.delete("/returns/{return_id:int}", status_code=204,
                  tags=["returns"], responses=CORRECTION_RESPONSES)
def remove_return(return_id: int, connection: Connection):
    """Delete a return, giving its units back to stock."""
    try:
        psells.delete_return(connection, return_id)
    except psells.ReturnNotFound as error:
        raise HTTPException(status_code=404, detail=str(error))

    return Response(status_code=204)


@protected.put("/payments/{payment_id:int}", response_model=PaymentRecord,
               tags=["payments"], responses=CORRECTION_RESPONSES)
def correct_payment(payment_id: int, change: PaymentChange,
                    connection: Connection):
    """Correct a payment's amount, date and notes."""
    try:
        psells.update_payment(connection, payment_id, change.amount_cents,
                              change.date.isoformat(), change.notes)
    except psells.PaymentNotFound as error:
        raise HTTPException(status_code=404, detail=str(error))
    except psells.PaymentError as error:
        raise HTTPException(status_code=409, detail=str(error))

    return PaymentRecord(**dict(psells.find_payment(connection, payment_id)))


@protected.delete("/payments/{payment_id:int}", status_code=204,
                  tags=["payments"], responses=CORRECTION_RESPONSES)
def remove_payment(payment_id: int, connection: Connection):
    """Delete a payment."""
    try:
        psells.delete_payment(connection, payment_id)
    except psells.PaymentNotFound as error:
        raise HTTPException(status_code=404, detail=str(error))

    return Response(status_code=204)


@protected.get("/returns", response_model=list[ReturnRecord], tags=["returns"])
def read_returns(connection: Connection):
    """Every return to the partner, newest first; on the same date, newest id
    first."""
    return [ReturnRecord(**dict(row))
            for row in psells.returns_history(connection)]


@protected.get("/payments", response_model=list[PaymentRecord],
               tags=["payments"])
def read_payments(connection: Connection):
    """Every payment to the partner, newest first; on the same date, newest id
    first."""
    return [PaymentRecord(**dict(row))
            for row in psells.payments_history(connection)]


@protected.post(
    "/sales",
    response_model=Sale,
    status_code=201,
    tags=["sales"],
    responses={
        404: {"description": "No product with that id."},
        409: {"description": "The sale conflicts with the stock on hand."},
    },
)
def record_sale(new_sale: NewSale, connection: Connection):
    """Record one sale and return it, including the partner cut it froze.

    The work is create_sale, which is what the CLI calls once its prompts have
    collected the same five values. This function translates a refusal into a
    status code and reads the stored row back; it decides nothing.

    404 and 409 are different on purpose. A missing product means correct the
    id. A stock conflict means the request was well formed and the world
    disagrees with it, so correct the quantity.
    """
    sale_date = (new_sale.date or datetime.date.today()).isoformat()

    try:
        psells.create_sale(
            connection,
            new_sale.item_id,
            new_sale.quantity,
            new_sale.sale_price_cents,
            sale_date,
        )
    except psells.ProductNotFound as error:
        raise HTTPException(status_code=404, detail=str(error))
    except psells.SaleError as error:
        raise HTTPException(status_code=409, detail=str(error))

    # lastval() is the id the sales sequence last handed to this connection,
    # and this request has its own connection, so it cannot pick up a row
    # inserted by anybody else. create_sale's insert is the last thing on this
    # connection to draw from any sequence.
    stored = connection.execute(
        "SELECT * FROM sales WHERE id = lastval()"
    ).fetchone()

    return Sale(
        **dict(stored),
        quantity_available=connection.execute(
            "SELECT quantity_available FROM products_view WHERE id = %s",
            (new_sale.item_id,)
        ).fetchone()["quantity_available"],
    )


class SessionInfo(BaseModel):
    form_token: str = Field(
        description="Send this in an X-Form-Token header with every write."
    )


@protected.get("/session", response_model=SessionInfo, tags=["session"])
def read_session(session: Session):
    """The form token of the session this request belongs to.

    A program logged in with the cookie needs it for POST /sales; a page gets
    it in its forms. Another site cannot read this answer: a browser shows a
    cross-site response to the page that asked only if the server allows it,
    and PSells never does.
    """
    return SessionInfo(form_token=session["form_token"])


@protected.get("/openapi.json", include_in_schema=False)
def read_openapi():
    """The description of the API as JSON, for someone logged in.

    FastAPI's own /openapi.json is turned off above, because it is not a route
    a router's dependencies reach. This serves the same description.
    """
    return app.openapi()


app.include_router(protected)


# The web pages ---------------------------------------------------------------
#
# Included rather than written here. web.py takes its connection from
# dependencies.py rather than from this file, which is what lets this file
# import web.py without web.py having to import this one back.

app.include_router(web.router)
app.include_router(web.public)
