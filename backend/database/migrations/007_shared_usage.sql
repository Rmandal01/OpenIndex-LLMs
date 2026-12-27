-- How much of a model provider that the owner of a hosted Index pays for was used, per day in UTC.
CREATE TABLE shared_usage (
  day TEXT PRIMARY KEY,
  requests INTEGER NOT NULL DEFAULT 0,
  input_tokens INTEGER NOT NULL DEFAULT 0,
  output_tokens INTEGER NOT NULL DEFAULT 0
);
