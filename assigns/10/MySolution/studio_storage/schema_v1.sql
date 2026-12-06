CREATE TABLE accounts (
    id TEXT NOT NULL PRIMARY KEY,
    username TEXT NOT NULL COLLATE NOCASE UNIQUE,
    password_verifier TEXT NOT NULL
);

CREATE TABLE programs (
    sequence INTEGER PRIMARY KEY,
    owner_id TEXT NOT NULL REFERENCES accounts(id),
    id TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    source TEXT NOT NULL,
    description TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    UNIQUE (owner_id, id),
    UNIQUE (owner_id, name)
);

CREATE TABLE collections (
    sequence INTEGER PRIMARY KEY,
    owner_id TEXT NOT NULL REFERENCES accounts(id),
    id TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    description TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    UNIQUE (owner_id, id),
    UNIQUE (owner_id, name)
);

CREATE TABLE cases (
    owner_id TEXT NOT NULL,
    collection_id TEXT NOT NULL,
    id TEXT NOT NULL,
    position INTEGER NOT NULL CHECK (position >= 0),
    name TEXT NOT NULL,
    source TEXT NOT NULL,
    description TEXT NOT NULL,
    expected_kind TEXT NOT NULL,
    expected_text TEXT NOT NULL,
    CHECK (expected_kind = 'value' OR (expected_kind = 'error' AND expected_text IN ('syntax', 'type'))),
    PRIMARY KEY (owner_id, collection_id, id),
    UNIQUE (owner_id, collection_id, name),
    UNIQUE (owner_id, collection_id, position),
    FOREIGN KEY (owner_id, collection_id) REFERENCES collections(owner_id, id) ON DELETE CASCADE
);

PRAGMA user_version = 1;
