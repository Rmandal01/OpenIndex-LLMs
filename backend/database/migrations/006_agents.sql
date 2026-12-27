-- What agents remember. No agent means every agent knows it.
CREATE TABLE memories (
  id TEXT PRIMARY KEY,
  agent_id TEXT REFERENCES agents(id) ON DELETE CASCADE,
  content TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX memories_by_agent ON memories(agent_id);

-- Reusable instructions, shared by all agents.
CREATE TABLE skills (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL COLLATE NOCASE UNIQUE,
  description TEXT NOT NULL DEFAULT '',
  instructions TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

-- Work an agent does on a schedule: {"every_minutes": n} or {"time": "HH:MM", "days": [0-6, Monday is 0]}.
CREATE TABLE routines (
  id TEXT PRIMARY KEY,
  agent_id TEXT NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  task TEXT NOT NULL,
  schedule TEXT NOT NULL,
  timezone TEXT NOT NULL,
  paused INTEGER NOT NULL DEFAULT 0,
  next_run_at TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE TABLE routine_runs (
  id TEXT PRIMARY KEY,
  routine_id TEXT NOT NULL REFERENCES routines(id) ON DELETE CASCADE,
  status TEXT NOT NULL CHECK (status IN ('running', 'succeeded', 'failed')),
  error TEXT,
  started_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  finished_at TEXT
);
CREATE INDEX routine_runs_by_routine ON routine_runs(routine_id, started_at);

-- Plain-language rules for Auto review.
CREATE TABLE approval_rules (
  id TEXT PRIMARY KEY,
  effect TEXT NOT NULL CHECK (effect IN ('allow', 'ask')),
  content TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

-- Who a 'user' message really came from: the user, a routine, or another agent.
ALTER TABLE messages ADD COLUMN source TEXT NOT NULL DEFAULT 'user' CHECK (source IN ('user', 'routine', 'agent'));
ALTER TABLE messages ADD COLUMN source_name TEXT;

-- A short line under the agent's name, such as its job.
ALTER TABLE agents ADD COLUMN label TEXT NOT NULL DEFAULT '';
