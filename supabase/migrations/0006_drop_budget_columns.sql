-- The profile no longer stores a budget (removed 2027-01-01). Drops the columns
-- 0005 added. The table held no rows when this was written, so no data is lost.
alter table public.user_memory
  drop column if exists budget_min,
  drop column if exists budget_max,
  drop column if exists budget_currency;
