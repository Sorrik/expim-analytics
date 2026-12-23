-- One row per sale; aggregate each one-to-many relationship before joining,
-- otherwise multiple FIFO lots x multiple expense lines inflate the totals.
-- Period applies AFTER FIFO has been calculated for the complete ledger.
WITH selected AS (
    SELECT id, day, listing_id, quantity, unit_price
    FROM sales WHERE day BETWEEN :start AND :end
), costs AS (
    SELECT a.sale_id, SUM(a.quantity * r.unit_cost) AS cogs
    FROM selected s JOIN fifo_allocations a ON a.sale_id = s.id
    JOIN receipts r ON r.id = a.receipt_id
    GROUP BY a.sale_id
), fees AS (
    SELECT sale_id,
           SUM(CASE WHEN kind = 'commission' THEN amount ELSE 0 END) AS commission,
           SUM(CASE WHEN kind = 'logistics' THEN amount ELSE 0 END) AS logistics,
           SUM(CASE WHEN kind = 'advertising' THEN amount ELSE 0 END) AS advertising
    FROM selected s JOIN expenses e ON e.sale_id = s.id
    GROUP BY sale_id
)
SELECT s.id, s.day, p.id AS product_id, p.name AS product,
       m.id AS marketplace_id, m.name AS marketplace,
       s.quantity, s.unit_price, s.quantity * s.unit_price AS revenue,
       COALESCE(c.cogs, 0) AS cogs,
       COALESCE(f.commission, 0) AS commission,
       COALESCE(f.logistics, 0) AS logistics,
       COALESCE(f.advertising, 0) AS advertising
FROM selected s JOIN listings l ON l.id = s.listing_id
JOIN products p ON p.id = l.product_id
JOIN marketplaces m ON m.id = l.marketplace_id
LEFT JOIN costs c ON c.sale_id = s.id LEFT JOIN fees f ON f.sale_id = s.id
ORDER BY s.day, s.id;
