-- The role the website sync reads the business database as: psells_website.
-- The sync is the one part of PSells that talks to the internet, so it can
-- read only the columns a website item is made from, and write only its own
-- status row. Not notes, not the partner's share, not a sale, a return, a
-- payment, a research price, the login or the corrections log; and no
-- change to any record, so a bug, or a compromised package in the sync,
-- cannot reach what the website must never show.
--
-- Run by the database's owner, and safe to run again: it creates the role if
-- it is missing and sets its grants to exactly these, whatever they were.
-- It sets no password and cannot log in until one is set;
-- website-sync/create-role.sh does both, from .env, after this file.
--
-- A migration that makes products_view again drops these column grants with
-- the old view: run create-role.sh again after applying one.

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'psells_website') THEN
        CREATE ROLE psells_website NOLOGIN;
    END IF;
END
$$;

-- Exactly these grants: whatever else it was given is taken away first.
-- Revoking a privilege on a table takes away the same privilege on each of
-- its columns too, so a column grant does not survive this.
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM psells_website;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM psells_website;
GRANT USAGE ON SCHEMA public TO psells_website;

-- website.py's WEBSITE_PRODUCTS: the nine columns the ten fields come from,
-- and the two it chooses by.
GRANT SELECT (id, name, category, condition, listed_price_cents,
              retail_price_cents, retail_discontinued, details,
              quantity_available, on_website, listed)
    ON products_view TO psells_website;

-- website.py's WEBSITE_PHOTOS and the photo test in WEBSITE_PRODUCTS.
GRANT SELECT (id, product_id, file_name, added_at) ON photos TO psells_website;

-- Its one status row, which the home page reads.
GRANT SELECT, INSERT, UPDATE ON website_sync_status TO psells_website;
