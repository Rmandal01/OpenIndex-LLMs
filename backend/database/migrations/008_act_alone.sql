-- The addresses of Google's apps that the user turned off for an agent. It can't turn them on again by itself.
ALTER TABLE agents ADD COLUMN apps_off TEXT NOT NULL DEFAULT '[]';

-- What a chat has got to see: the user's data in Google's apps, and anything that others may have written. An agent has
-- the marks of the chats in which it saved a memory.
ALTER TABLE conversations ADD COLUMN saw_private INTEGER NOT NULL DEFAULT 0;
ALTER TABLE conversations ADD COLUMN saw_outside INTEGER NOT NULL DEFAULT 0;
ALTER TABLE agents ADD COLUMN saw_private INTEGER NOT NULL DEFAULT 0;
ALTER TABLE agents ADD COLUMN saw_outside INTEGER NOT NULL DEFAULT 0;

-- Nobody kept which app it was in the chats so far
UPDATE conversations SET saw_private = 1, saw_outside = 1 WHERE EXISTS (
  SELECT 1 FROM messages m, json_each(m.tools) t WHERE m.conversation_id = conversations.id AND json_extract(t.value, '$.app') != 'Index'
);
UPDATE conversations SET saw_outside = 1 WHERE EXISTS (
  SELECT 1 FROM messages m, json_each(m.tools) t WHERE m.conversation_id = conversations.id
  AND json_extract(t.value, '$.tool') IN ('run_command', 'read_file')
);
UPDATE agents SET (saw_private, saw_outside) = (
  SELECT coalesce(max(c.saw_private), 0), coalesce(max(c.saw_outside), 0) FROM conversations c
  WHERE c.agent_id = agents.id OR c.id IN (SELECT conversation_id FROM conversation_agents WHERE agent_id = agents.id)
) WHERE id IN (SELECT agent_id FROM memories);
