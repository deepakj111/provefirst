-- Versioned configuration, kept apart from the shop's data so that a broken shop can still be repaired.
CREATE TABLE history (
    service TEXT NOT NULL,
    revision INTEGER NOT NULL,
    content JSONB NOT NULL,
    good BOOLEAN NOT NULL DEFAULT false,
    changed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- Set when ProveFirst made this revision, and unique, so one action can't make two.
    action_id TEXT UNIQUE,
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

-- The action server's login. It can add a revision and point a service at it, and can't call one good.
CREATE ROLE fixer LOGIN PASSWORD 'fixer';
GRANT SELECT ON history, current TO fixer;
GRANT INSERT (service, revision, content, action_id) ON history TO fixer;
GRANT UPDATE (revision) ON current TO fixer;
