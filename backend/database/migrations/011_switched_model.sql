-- For a reply that another model wrote than the chosen one, because that one took no more requests: which one was chosen,
-- and why it didn't answer ("limit" or "busy"). `model` is the one that wrote the reply.
ALTER TABLE messages ADD COLUMN chosen_model TEXT;
ALTER TABLE messages ADD COLUMN switch_reason TEXT;
