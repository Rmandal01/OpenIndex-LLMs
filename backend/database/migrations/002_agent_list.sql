ALTER TABLE agents ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0;
ALTER TABLE agents ADD COLUMN group_name TEXT NOT NULL DEFAULT '';
-- When the conversation was last opened. '' means never, so any reply in it is unread.
ALTER TABLE conversations ADD COLUMN read_at TEXT NOT NULL DEFAULT '';
UPDATE conversations SET read_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now');
