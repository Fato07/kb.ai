-- Performance indexes for KB Intelligence database

-- Event queries optimization
CREATE INDEX IF NOT EXISTS idx_events_timestamp ON events(timestamp);
CREATE INDEX IF NOT EXISTS idx_events_type_timestamp ON events(type, timestamp);
CREATE INDEX IF NOT EXISTS idx_events_type ON events(type);

-- Problem lookups optimization
CREATE INDEX IF NOT EXISTS idx_problems_signature ON problems(signature);
CREATE INDEX IF NOT EXISTS idx_problems_first_seen ON problems(first_seen);
CREATE INDEX IF NOT EXISTS idx_problems_last_seen ON problems(last_seen);
CREATE INDEX IF NOT EXISTS idx_problems_status ON problems(status);
CREATE INDEX IF NOT EXISTS idx_problems_severity ON problems(severity);

-- Correlation queries optimization
CREATE INDEX IF NOT EXISTS idx_correlations_problem_id ON correlations(problem_id);
CREATE INDEX IF NOT EXISTS idx_correlations_event_id ON correlations(event_id);
CREATE INDEX IF NOT EXISTS idx_correlations_created_at ON correlations(created_at);

-- Solutions queries optimization
CREATE INDEX IF NOT EXISTS idx_solutions_problem_id ON solutions(problem_id);
CREATE INDEX IF NOT EXISTS idx_solutions_success_rate ON solutions(success_rate);
CREATE INDEX IF NOT EXISTS idx_solutions_created_at ON solutions(created_at);