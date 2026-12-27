-- One row per conversation, holding every message of the chat.
-- A plan call without a runId starts a conversation; its UUID is conversation_id.
-- Replaces the one-row-per-message table from 0002.
--
-- Apply by pasting into the Supabase SQL editor (Dashboard -> SQL Editor).
-- It runs in one transaction: if the copy does not match, nothing is dropped.

begin;

create table if not exists public.conversations (
    conversation_id uuid        primary key,
    user_id         uuid        not null references auth.users (id) on delete cascade,
    messages        jsonb       not null default '[]'::jsonb
                                check (jsonb_typeof(messages) = 'array'),
    created_at      timestamptz not null default now(),
    updated_at      timestamptz not null default now()
);

comment on table public.conversations is
    'One row per conversation. messages is an ordered array of {sender, message, created_at}; sender is user or agent. Clarity scoring reads the user turns.';

-- A chat list reads "this user's conversations, newest first".
create index if not exists conversations_user_updated_idx
    on public.conversations (user_id, updated_at desc);

alter table public.conversations enable row level security;

drop policy if exists "conversations_select_own" on public.conversations;
create policy "conversations_select_own" on public.conversations
    for select using (auth.uid() = user_id);

drop policy if exists "conversations_insert_own" on public.conversations;
create policy "conversations_insert_own" on public.conversations
    for insert with check (auth.uid() = user_id);

drop policy if exists "conversations_update_own" on public.conversations;
create policy "conversations_update_own" on public.conversations
    for update using (auth.uid() = user_id) with check (auth.uid() = user_id);

drop policy if exists "conversations_delete_own" on public.conversations;
create policy "conversations_delete_own" on public.conversations
    for delete using (auth.uid() = user_id);

-- Add one turn, creating the conversation on its first turn. Done in the
-- database so concurrent writes cannot overwrite each other. Runs as the
-- caller (security invoker), so row level security still applies: naming
-- another user's conversation fails instead of writing to it.
create or replace function public.append_conversation_message(
    p_conversation_id uuid,
    p_sender          text,
    p_message         text
) returns uuid
language plpgsql
security invoker
as $$
declare
    v_id uuid;
begin
    if p_sender not in ('user', 'agent') then
        raise exception 'Unknown sender %', p_sender;
    end if;

    insert into public.conversations as c (conversation_id, user_id, messages)
    values (
        p_conversation_id,
        auth.uid(),
        jsonb_build_array(jsonb_build_object(
            'sender', p_sender, 'message', p_message, 'created_at', now()
        ))
    )
    on conflict on constraint conversations_pkey do update
        set messages   = c.messages || excluded.messages,
            updated_at = now()
    returning c.conversation_id into v_id;

    return v_id;
end;
$$;

-- Copy the old transcripts, one row per run, oldest message first.
insert into public.conversations (conversation_id, user_id, messages, created_at, updated_at)
select run_id,
       min(user_id::text)::uuid,
       jsonb_agg(
           jsonb_build_object('sender', sender, 'message', message, 'created_at', created_at)
           order by created_at
       ),
       min(created_at),
       max(created_at)
from public.conversation
group by run_id
on conflict (conversation_id) do nothing;

-- The copy must account for every old run before the old table goes.
do $$
declare
    old_runs integer;
    new_rows integer;
begin
    select count(distinct run_id) into old_runs from public.conversation;
    select count(*) into new_rows
    from public.conversations
    where conversation_id in (select run_id from public.conversation);

    if old_runs <> new_rows then
        raise exception 'Backfill mismatch: % old runs, % copied. Nothing dropped.', old_runs, new_rows;
    end if;
end;
$$;

drop table public.conversation;

commit;
