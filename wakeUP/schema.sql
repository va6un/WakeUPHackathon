-- Identity Management
CREATE TABLE users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL -- 'guest', 'staff', or 'responder'
);

-- Incident Rooms (The "Space" where chat happens)
CREATE TABLE incidents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT,
    created_by INTEGER,
    status TEXT DEFAULT 'open',
    FOREIGN KEY(created_by) REFERENCES users(id)
);

-- Unified Messaging Space
CREATE TABLE messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    incident_id INTEGER,
    sender_id INTEGER,
    content TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(incident_id) REFERENCES incidents(id),
    FOREIGN KEY(sender_id) REFERENCES users(id)
);
