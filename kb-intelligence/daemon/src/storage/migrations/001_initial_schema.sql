-- Initial schema for KB Intelligence SQLite database

-- Events table: stores all captured events
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    type TEXT NOT NULL,
    timestamp REAL NOT NULL,
    content TEXT,
    metadata JSON,
    created_at REAL DEFAULT (julianday('now') * 86400.0)
);

-- Problems table: stores unique problems/errors
CREATE TABLE IF NOT EXISTS problems (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    signature TEXT UNIQUE NOT NULL,
    first_seen REAL NOT NULL,
    last_seen REAL,
    occurrences INTEGER DEFAULT 1,
    severity TEXT DEFAULT 'medium' CHECK (severity IN ('low', 'medium', 'high', 'critical')),
    status TEXT DEFAULT 'active' CHECK (status IN ('active', 'resolved', 'ignored'))
);

-- Solutions table: stores solutions for problems
CREATE TABLE IF NOT EXISTS solutions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    problem_id INTEGER NOT NULL,
    solution_content TEXT NOT NULL,
    created_at REAL NOT NULL,
    success_count INTEGER DEFAULT 0,
    failure_count INTEGER DEFAULT 0,
    -- Generated column for success rate (SQLite 3.31.0+)
    success_rate REAL GENERATED ALWAYS AS 
        (CAST(success_count AS REAL) / NULLIF(success_count + failure_count, 0)) STORED,
    FOREIGN KEY (problem_id) REFERENCES problems(id) ON DELETE CASCADE
);

-- Correlations table: links events to problems
CREATE TABLE IF NOT EXISTS correlations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id INTEGER NOT NULL,
    problem_id INTEGER NOT NULL,
    correlation_score REAL DEFAULT 1.0,
    created_at REAL DEFAULT (julianday('now') * 86400.0),
    FOREIGN KEY (event_id) REFERENCES events(id) ON DELETE CASCADE,
    FOREIGN KEY (problem_id) REFERENCES problems(id) ON DELETE CASCADE,
    UNIQUE(event_id, problem_id)
);