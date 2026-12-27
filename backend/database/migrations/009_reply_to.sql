-- The earlier message of the same chat that the user replies to with this one.
ALTER TABLE messages ADD COLUMN reply_to_id TEXT;
