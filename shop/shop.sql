-- The shop's own data.
CREATE ROLE checkout LOGIN PASSWORD 'checkout-3f9a';
CREATE ROLE payments LOGIN PASSWORD 'payments-71cc';

CREATE TABLE orders (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    total INTEGER NOT NULL,
    paid BOOLEAN NOT NULL DEFAULT false
);
CREATE TABLE charges (
    order_id BIGINT PRIMARY KEY,
    amount INTEGER NOT NULL
);
GRANT SELECT, INSERT, UPDATE ON orders TO checkout;
GRANT SELECT, INSERT ON charges TO payments;
