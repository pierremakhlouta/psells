-- Items Pierre keeps off the website on purpose, such as ones he sells on
-- Facebook only. Applied once, by hand, after a backup, with psql's
-- --single-transaction; see RUNBOOK.md, "Apply a migration". schema.sql's
-- last section, Keep off website, is this file exactly, and
-- tests/test_schema.py holds the two equal.
--
-- keep_off_website: set by the Keep off website button on the Items page's
-- off-the-website views, or the tick on the item's page; such an item is in
-- neither view nor their counts. Setting it unticks Post on website, and
-- ticking Post on website clears it, so an item is never both: the CHECK
-- holds that. Every product, including every one that exists when this is
-- applied, starts without it.

ALTER TABLE products ADD COLUMN keep_off_website boolean NOT NULL DEFAULT false;
ALTER TABLE products ADD CONSTRAINT products_website_or_kept_off
    CHECK (NOT (on_website AND keep_off_website));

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
