-- Kestrel Market, Book 01 schema (PostgreSQL 18; also runs on 16+)
CREATE TABLE users (
  id bigserial PRIMARY KEY,
  email text NOT NULL UNIQUE,
  name text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE sellers (
  id bigserial PRIMARY KEY,
  user_id bigint NOT NULL REFERENCES users(id),
  name text NOT NULL
);
CREATE TABLE products (
  id bigserial PRIMARY KEY,
  seller_id bigint NOT NULL REFERENCES sellers(id),
  title text NOT NULL,
  description text NOT NULL DEFAULT '',
  category text NOT NULL DEFAULT 'other',
  price_cents integer NOT NULL CHECK (price_cents > 0),
  stock integer NOT NULL CHECK (stock >= 0),
  review_count integer NOT NULL DEFAULT 0,
  rating_avg numeric(3,2) NOT NULL DEFAULT 0,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE product_photos (
  id bigserial PRIMARY KEY,
  product_id bigint NOT NULL REFERENCES products(id),
  object_key text NOT NULL,
  width integer NOT NULL,
  height integer NOT NULL
);
CREATE TABLE reviews (
  id bigserial PRIMARY KEY,
  product_id bigint NOT NULL REFERENCES products(id),
  buyer_id bigint NOT NULL REFERENCES users(id),
  stars smallint NOT NULL CHECK (stars BETWEEN 1 AND 5),
  text text NOT NULL DEFAULT '',
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE orders (
  id bigserial PRIMARY KEY,
  buyer_id bigint NOT NULL REFERENCES users(id),
  product_id bigint NOT NULL REFERENCES products(id),
  quantity integer NOT NULL CHECK (quantity > 0),
  amount_cents integer NOT NULL,
  status text NOT NULL DEFAULT 'confirmed',
  idempotency_key text UNIQUE,
  confirmation_sent_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE workshops (
  id bigserial PRIMARY KEY,
  seller_id bigint NOT NULL REFERENCES sellers(id),
  title text NOT NULL,
  price_cents integer NOT NULL
);
CREATE TABLE slots (
  id bigserial PRIMARY KEY,
  workshop_id bigint NOT NULL REFERENCES workshops(id),
  starts_at timestamptz NOT NULL,
  capacity integer NOT NULL CHECK (capacity > 0),
  seats_taken integer NOT NULL DEFAULT 0,
  version integer NOT NULL DEFAULT 0
);
CREATE TABLE holds (
  id bigserial PRIMARY KEY,
  slot_id bigint NOT NULL REFERENCES slots(id),
  buyer_id bigint NOT NULL REFERENCES users(id),
  seats integer NOT NULL DEFAULT 1,
  seat_no integer,
  expires_at timestamptz NOT NULL,
  status text NOT NULL DEFAULT 'active'
);
-- FIX=unique uses seat numbers; one active or converted hold per seat
CREATE UNIQUE INDEX holds_one_per_seat ON holds (slot_id, seat_no) WHERE seat_no IS NOT NULL AND status IN ('active', 'converted');
CREATE TABLE bookings (
  id bigserial PRIMARY KEY,
  slot_id bigint NOT NULL REFERENCES slots(id),
  buyer_id bigint NOT NULL REFERENCES users(id),
  seats integer NOT NULL DEFAULT 1,
  hold_id bigint REFERENCES holds(id),
  payment_ref text UNIQUE,
  idempotency_key text UNIQUE,
  status text NOT NULL DEFAULT 'confirmed',
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE links (
  code text PRIMARY KEY,
  long_url text NOT NULL,
  owner_id bigint NOT NULL REFERENCES users(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  deleted_at timestamptz
);
CREATE TABLE daily_clicks (
  code text NOT NULL,
  day date NOT NULL,
  clicks bigint NOT NULL DEFAULT 0,
  PRIMARY KEY (code, day)
);
CREATE TABLE link_counter (id int PRIMARY KEY DEFAULT 1, next_value bigint NOT NULL);

-- Indexes the important queries need (Chapter 6). products(seller_id) is added by `make add-index`.
CREATE INDEX reviews_product_created ON reviews (product_id, created_at);
CREATE INDEX orders_buyer ON orders (buyer_id);
CREATE INDEX slots_workshop ON slots (workshop_id, starts_at);
CREATE INDEX holds_active_expiry ON holds (expires_at) WHERE status = 'active';
