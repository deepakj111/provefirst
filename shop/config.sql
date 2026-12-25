-- Versioned configuration, kept apart from the shop's data so that a broken shop can still be repaired.
CREATE TABLE history (
    service TEXT NOT NULL,
    revision INTEGER NOT NULL,
    content JSONB NOT NULL,
    good BOOLEAN NOT NULL DEFAULT false,
    changed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (service, revision)
);
-- The revision each service should be running. Changing it is what deploys it.
CREATE TABLE current (
    service TEXT PRIMARY KEY,
    revision INTEGER NOT NULL,
    FOREIGN KEY (service, revision) REFERENCES history
);

INSERT INTO history (service, revision, content) VALUES
('checkout', 1, '{"release": "1.0", "port": 8000, "pool_size": 10,
                  "db_host": "shop-db", "db_user": "checkout", "db_password": "checkout-3f9a"}'),
('payments', 1, '{"release": "1.0", "port": 8000, "pool_size": 10,
                  "db_host": "shop-db", "db_user": "payments", "db_password": "payments-71cc"}');
INSERT INTO current VALUES ('checkout', 1), ('payments', 1);

CREATE ROLE reader LOGIN PASSWORD 'reader';
GRANT SELECT ON history, current TO reader;
