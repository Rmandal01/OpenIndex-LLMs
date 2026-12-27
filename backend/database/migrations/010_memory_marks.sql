-- What the chat had got to see when the agent saved something, as in 008. An agent's own memories take it into its other
-- chats for as long as they exist. The marks on `agents` are only still written, for older versions of Index. Those
-- don't write the ones here, so what they save counts as marked. Shared memories don't carry marks: see memory.py.
ALTER TABLE memories ADD COLUMN saw_private INTEGER NOT NULL DEFAULT 1;
ALTER TABLE memories ADD COLUMN saw_outside INTEGER NOT NULL DEFAULT 1;

-- Nobody kept which chat the ones so far came from
UPDATE memories SET (saw_private, saw_outside) = (SELECT a.saw_private, a.saw_outside FROM agents a WHERE a.id = memories.agent_id)
WHERE agent_id IS NOT NULL;
