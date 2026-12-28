-- The apps that the runs of a routine may use, as a JSON list of ids. NULL, as in older routines: those that are on for the agent.
ALTER TABLE routines ADD COLUMN apps TEXT;

-- For times that older versions of Index can't read (once, or on a day of the month), what counts: {schedule, paused, next_run_at}.
-- The columns that they know then say that the routine is paused and would run once a year, so they do nothing with it.
ALTER TABLE routines ADD COLUMN plan TEXT;

-- Every routine as it is meant. next_run_at is NULL once it has run for the last time.
CREATE VIEW routine_plans AS
SELECT rowid AS number, id, agent_id, name, task, timezone, created_at, apps,
  CASE WHEN plan IS NULL THEN schedule ELSE json_extract(plan, '$.schedule') END AS schedule,
  CASE WHEN plan IS NULL THEN paused ELSE json_extract(plan, '$.paused') END AS paused,
  CASE WHEN plan IS NULL THEN next_run_at ELSE json_extract(plan, '$.next_run_at') END AS next_run_at
FROM routines;

-- The chat where a run asked for the user's OK and got no answer, until the user has seen to it
ALTER TABLE routine_runs ADD COLUMN needs_you TEXT REFERENCES conversations(id) ON DELETE SET NULL;
