-- Files that the user attached to a message. Until the message is sent they have none, and go after a day.
-- Older versions of Index don't know this table: they show the message without its files, and deleting it deletes them.
CREATE TABLE files (
  id TEXT PRIMARY KEY,
  message_id TEXT REFERENCES messages(id) ON DELETE CASCADE,
  position INTEGER NOT NULL DEFAULT 0,
  name TEXT NOT NULL DEFAULT '',
  kind TEXT NOT NULL CHECK (kind IN ('image', 'pdf', 'text')),
  type TEXT NOT NULL,
  size INTEGER NOT NULL,
  cut INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  data BLOB NOT NULL
);
CREATE INDEX files_by_message ON files(message_id, position);

-- For a reply: the files (id and name) that the model answered without, or NULL
ALTER TABLE messages ADD COLUMN left_out TEXT;
