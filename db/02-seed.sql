-- Seed data: about 60,000 products, a few with thousands of reviews (Chapter 4's slow tail).
INSERT INTO users (email, name)
SELECT 'user' || g || '@kestrel.example', 'User ' || g FROM generate_series(1, 5000) g;
INSERT INTO sellers (user_id, name)
SELECT g, CASE g WHEN 9 THEN 'Clay & Kiln' ELSE 'Seller ' || g END FROM generate_series(1, 40) g;

INSERT INTO products (seller_id, title, description, category, price_cents, stock)
SELECT 1 + (g % 40),
       'Product ' || g,
       'A handmade item, number ' || g || '. Lovely for gifts.',
       (ARRAY['mugs','bowls','aprons','candles','prints','jewellery','toys','other'])[1 + g % 8],
       500 + (g * 37) % 9500,
       (g * 13) % 50
FROM generate_series(1, 10000) g;
UPDATE products SET seller_id = 9, title = 'Hand-thrown tea bowl', category = 'bowls', price_cents = 2500, stock = 7 WHERE id = 42;
UPDATE products SET title = 'Hand-painted teapot', price_cents = 4800, stock = 30 WHERE id = 1;

-- Seller 9 is large (used by Mystery 1): 50,000 more products.
INSERT INTO products (seller_id, title, category, price_cents, stock)
SELECT 9, 'Clay & Kiln piece ' || g,
       (ARRAY['mugs','bowls','vases','plates','other'])[1 + g % 5],
       900 + (g * 31) % 6000, (g * 7) % 30
FROM generate_series(1, 50000) g;

-- 10 reviews for each of the first 1,000 products ...
INSERT INTO reviews (product_id, buyer_id, stars, text)
SELECT p, 1 + (p * 7 + r) % 5000, 1 + (p + r) % 5, 'Nice piece.' FROM generate_series(1, 1000) p, generate_series(1, 10) r;
-- ... and 6,000 for every hundredth one: popular products with slow review summaries.
INSERT INTO reviews (product_id, buyer_id, stars, text)
SELECT p, 1 + (p * 11 + r) % 5000, 3 + (p + r) % 3, 'Love it! ' || repeat('Great quality. ', 5)
FROM generate_series(100, 1000, 100) p, generate_series(1, 6000) r;
UPDATE products p SET review_count = s.c, rating_avg = s.a
FROM (SELECT product_id, count(*) c, round(avg(stars), 2) a FROM reviews GROUP BY product_id) s WHERE s.product_id = p.id;

INSERT INTO product_photos (product_id, object_key, width, height)
SELECT g, 'products/' || g || '/1.jpg', 1200, 1200 FROM generate_series(1, 1000) g;

-- Workshops and slots (Chapter 14).
INSERT INTO workshops (seller_id, title, price_cents) VALUES (9, 'Saturday pottery class', 6500), (12, 'Candle making', 3500);
INSERT INTO slots (workshop_id, starts_at, capacity, seats_taken)
SELECT 1 + (g % 2), now() + (g || ' days')::interval, 20, 0 FROM generate_series(1, 20) g;

INSERT INTO link_counter (id, next_value) VALUES (1, 1000);
ANALYZE;
