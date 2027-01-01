-- Adds the profile fields PersistentUserInfo saves: gender, location, sizes and
-- a budget range. Only adds columns, so it is safe to run twice, and it leaves
-- the row level security policies from 0001 untouched.
--
-- budget_min / budget_max default to null, so "no budget" is distinct from 0.

alter table public.user_memory
  add column if not exists gender          text not null default '',
  add column if not exists city            text not null default '',
  add column if not exists country         text not null default '',
  add column if not exists size_top        text not null default '',
  add column if not exists size_bottom     text not null default '',
  add column if not exists size_shoe       text not null default '',
  add column if not exists budget_currency text not null default '',
  add column if not exists budget_min      numeric,
  add column if not exists budget_max      numeric;
