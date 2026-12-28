-- Drafts that Index has tried to send from the user's Gmail, written before the request, so none is ever sent twice.
-- 'trying' stays if nobody knows how it ended. Older versions of Index don't know this table, and can't send.
CREATE TABLE sent_drafts (
  draft_id TEXT PRIMARY KEY,
  state TEXT NOT NULL CHECK (state IN ('trying', 'sent')),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
