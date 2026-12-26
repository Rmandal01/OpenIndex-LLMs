-- The model an agent uses in group chats. No provider means the model picked in the chat.
ALTER TABLE agents ADD COLUMN provider_id TEXT REFERENCES providers(id) ON DELETE SET NULL;
ALTER TABLE agents ADD COLUMN model TEXT NOT NULL DEFAULT '';

-- The agents in a group chat, in order; the first one leads. Other chats have no rows here.
CREATE TABLE conversation_agents (
  conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
  agent_id TEXT NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
  position INTEGER NOT NULL,
  PRIMARY KEY (conversation_id, agent_id)
);

-- Who wrote a reply in a group chat. The name is kept so the transcript still reads after an agent is deleted.
ALTER TABLE messages ADD COLUMN agent_id TEXT REFERENCES agents(id) ON DELETE SET NULL;
ALTER TABLE messages ADD COLUMN agent_name TEXT;
