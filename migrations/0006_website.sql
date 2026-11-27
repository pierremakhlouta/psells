-- The public website, psells.ca. Applied once, by hand, after a backup, with
-- psql's --single-transaction; see RUNBOOK.md, "Apply a migration".
-- schema.sql's last section, Website, is this file exactly, and
-- tests/test_schema.py holds the two equal.
--
-- on_website: ticked when an item should be on the website. Every product,
-- including every one that exists when this is applied, starts unticked, so
-- nothing reaches the website until it is chosen. Ticked is not enough on its
-- own: website.py also needs it listed, with a unit available and a photo.

ALTER TABLE products ADD COLUMN on_website boolean NOT NULL DEFAULT false;

-- What the website sync last did, for the status line on the home page. One
-- row at most, written by website.py after every attempt: when it tried,
-- whether the site applied the snapshot, the error when it did not, and how
-- many items went. message never holds the shared secret or a record's
-- figures, only the site's error code and PSells' own sentence.
CREATE TABLE website_sync_status (
    id            boolean     PRIMARY KEY DEFAULT true CHECK (id),
    attempted_at  timestamptz NOT NULL,
    applied_at    timestamptz,
    result        text        NOT NULL CHECK (result IN ('applied', 'failed')),
    message       text        NOT NULL DEFAULT '',
    item_count    integer     CHECK (item_count >= 0)
);

-- products_view is made again to carry the new column, and its grant to the
-- ETL's read-only role given back where that role exists, as in 0003.
DROP VIEW products_view;

CREATE VIEW products_view AS
SELECT
    p.*,
    COALESCE(s.sold, 0)     AS quantity_sold,
    COALESCE(r.returned, 0) AS quantity_returned,
    p.quantity_received - COALESCE(s.sold, 0) - COALESCE(r.returned, 0)
                            AS quantity_available
FROM products p
LEFT JOIN (
    SELECT item_id, SUM(quantity) AS sold
    FROM sales
    GROUP BY item_id
) s ON s.item_id = p.id
LEFT JOIN (
    SELECT item_id, SUM(quantity) AS returned
    FROM returns
    GROUP BY item_id
) r ON r.item_id = p.id;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'psells_etl') THEN
        GRANT SELECT ON products_view TO psells_etl;
    END IF;
END
$$;
