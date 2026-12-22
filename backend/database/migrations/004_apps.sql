-- MCP servers ("apps"). Secrets (environment values, tokens) live in the OS credential store, OAuth tokens in an
-- encrypted file whose key is in the credential store. Nothing secret is stored here.
CREATE TABLE apps (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  transport TEXT NOT NULL CHECK (transport IN ('stdio', 'http')),
  command TEXT NOT NULL DEFAULT '',
  args TEXT NOT NULL DEFAULT '[]',
  url TEXT NOT NULL DEFAULT '',
  auth TEXT NOT NULL DEFAULT 'none' CHECK (auth IN ('none', 'token', 'oauth')),
  always_allow TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

-- Which apps an agent may use, as a JSON list of app ids.
ALTER TABLE agents ADD COLUMN apps TEXT NOT NULL DEFAULT '[]';

-- The tool calls made while writing a reply: [{id, name, app, tool, args, status, result, at}],
-- where `at` is the position in the reply's text where the call happened.
ALTER TABLE messages ADD COLUMN tools TEXT NOT NULL DEFAULT '[]';
