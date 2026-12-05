PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS departments (
    department_id INTEGER PRIMARY KEY,
    name          TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS courses (
    course_id     INTEGER PRIMARY KEY,
    name          TEXT NOT NULL UNIQUE,
    department_id INTEGER NOT NULL REFERENCES departments(department_id),
    enrolled      INTEGER NOT NULL DEFAULT 0 CHECK (enrolled >= 0)
);

CREATE TABLE IF NOT EXISTS roles (
    role_id INTEGER PRIMARY KEY,
    name    TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS users (
    user_id       INTEGER PRIMARY KEY,
    university_id TEXT NOT NULL UNIQUE,
    full_name     TEXT NOT NULL,
    email         TEXT NOT NULL UNIQUE,
    role_id       INTEGER NOT NULL REFERENCES roles(role_id),
    course_id     INTEGER REFERENCES courses(course_id),
    password_hash TEXT NOT NULL,
    is_active     INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    graduated_on  TEXT,                 -- personal details are removed one year after this date
    anonymised_at TEXT                  -- when the personal details were removed
);

CREATE TABLE IF NOT EXISTS resource_types (
    type_id INTEGER PRIMARY KEY,
    name    TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS resources (
    resource_id   INTEGER PRIMARY KEY,
    name          TEXT NOT NULL UNIQUE,
    type_id       INTEGER NOT NULL REFERENCES resource_types(type_id),
    department_id INTEGER NOT NULL REFERENCES departments(department_id),
    location      TEXT NOT NULL,
    capacity      INTEGER NOT NULL CHECK (capacity > 0),
    units         INTEGER NOT NULL DEFAULT 1 CHECK (units > 0),
    accessible    INTEGER NOT NULL DEFAULT 1 CHECK (accessible IN (0, 1)),
    is_active     INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    audience      TEXT NOT NULL DEFAULT 'all' CHECK (audience IN ('all', 'students', 'staff'))
);

-- A resource with rows here can only be booked by students whose course is in one of these
-- departments. A resource with no rows is open to every department.
CREATE TABLE IF NOT EXISTS resource_access (
    resource_id   INTEGER NOT NULL REFERENCES resources(resource_id) ON DELETE CASCADE,
    department_id INTEGER NOT NULL REFERENCES departments(department_id),
    PRIMARY KEY (resource_id, department_id)
);

CREATE TABLE IF NOT EXISTS booking_statuses (
    status_id  INTEGER PRIMARY KEY,
    name       TEXT NOT NULL UNIQUE,
    holds_slot INTEGER NOT NULL CHECK (holds_slot IN (0, 1))
);

CREATE TABLE IF NOT EXISTS booking_reasons (
    reason_id INTEGER PRIMARY KEY,
    name      TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS bookings (
    booking_id  INTEGER PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(user_id),
    resource_id INTEGER NOT NULL REFERENCES resources(resource_id),
    status_id   INTEGER NOT NULL REFERENCES booking_statuses(status_id),
    reason_id   INTEGER NOT NULL REFERENCES booking_reasons(reason_id),
    start_at    TEXT NOT NULL,
    end_at      TEXT NOT NULL,
    notes       TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    checked_in_at TEXT,                   -- set when the person taps their card. Empty means not yet.
    CHECK (end_at > start_at)
);

CREATE INDEX IF NOT EXISTS idx_bookings_resource_time ON bookings(resource_id, start_at, end_at);

CREATE TABLE IF NOT EXISTS audit_log (
    audit_id   INTEGER PRIMARY KEY,
    actor_id   INTEGER REFERENCES users(user_id),      -- empty when the system made the change itself
    action     TEXT NOT NULL CHECK (action IN ('create', 'update', 'cancel', 'delete', 'check_in',
                                               'no_show', 'complete')),
    booking_id INTEGER NOT NULL,
    details    TEXT NOT NULL DEFAULT '',
    at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS app_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
-- People waiting for a slot that was taken. When the booking is cancelled or moved, the first
-- person waiting (oldest joined_at) is offered the slot. It is held for them until offer_expires_at
-- (30 minutes, or the start time if sooner). They accept or decline on the website or from the email.
-- No answer in time, or a decline, passes the offer to the next person.
CREATE TABLE IF NOT EXISTS waitlist (
    waitlist_id      INTEGER PRIMARY KEY,
    user_id          INTEGER NOT NULL REFERENCES users(user_id),
    resource_id      INTEGER NOT NULL REFERENCES resources(resource_id),
    reason_id        INTEGER NOT NULL REFERENCES booking_reasons(reason_id),
    start_at         TEXT NOT NULL,
    end_at           TEXT NOT NULL,
    joined_at        TEXT NOT NULL,
    state            TEXT NOT NULL DEFAULT 'waiting'
                     CHECK (state IN ('waiting', 'offered', 'booked', 'declined', 'expired', 'left')),
    booking_id       INTEGER REFERENCES bookings(booking_id),   -- the booking it turned into
    notified_at      TEXT,                                      -- when the offer email was written
    offer_expires_at TEXT,                                      -- the slot is held for them until then
    CHECK (end_at > start_at)
);

CREATE INDEX IF NOT EXISTS idx_waitlist_resource_time ON waitlist(resource_id, start_at, end_at);

-- Every email the system sends, kept so the administrator can see what went out. When no mail
-- server is set up (the prototype), emails stay here unsent and can be read on the Emails page.
CREATE TABLE IF NOT EXISTS email_outbox (
    email_id    INTEGER PRIMARY KEY,
    to_address  TEXT NOT NULL,
    subject     TEXT NOT NULL,
    body        TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    sent_at     TEXT,
    error       TEXT
);

-- Study friends. A row means user_id added the person with that university ID. Two people only see
-- each other on the friends board when both rows exist. The ID is kept as typed, so adding someone
-- never reveals whether that ID belongs to a real person.
CREATE TABLE IF NOT EXISTS study_friends (
    user_id     INTEGER NOT NULL REFERENCES users(user_id),
    friend_uid  TEXT NOT NULL,
    added_at    TEXT NOT NULL,
    PRIMARY KEY (user_id, friend_uid)
);

-- Sentences typed into Ask Washington Space that ended in a booking. The model learns from them, so the way
-- people really talk about a space (for example "the comfy one by the window") teaches it that space.
-- Only the sentence and the space are kept, never who typed it.
CREATE TABLE IF NOT EXISTS chat_examples (
    example_id  INTEGER PRIMARY KEY,
    text        TEXT NOT NULL,
    resource_id INTEGER NOT NULL REFERENCES resources(resource_id),
    created_at  TEXT NOT NULL
);

-- Friend requests the person said no to. The request is hidden from them, and the sender is not told.
CREATE TABLE IF NOT EXISTS friend_declines (
    user_id        INTEGER NOT NULL REFERENCES users(user_id),
    requester_uid  TEXT NOT NULL,
    declined_at    TEXT NOT NULL,
    PRIMARY KEY (user_id, requester_uid)
);
