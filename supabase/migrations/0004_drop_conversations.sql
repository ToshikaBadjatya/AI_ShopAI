-- Removes the Supabase conversation transcript: the app no longer reads or writes it.
-- Not applied automatically. Run it in the Supabase SQL editor when you are ready;
-- it deletes every stored conversation and cannot be undone.

begin;

drop function if exists public.append_conversation_message(uuid, text, text);
drop table if exists public.conversations;
drop table if exists public.conversation;

commit;
