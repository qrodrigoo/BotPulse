-- Execute este script no SQL Editor do seu projeto Supabase:
-- https://supabase.com/dashboard/project/ubpoltnwkqmzfbdnpeqh/sql

create table if not exists public.device_control (
  device_id text primary key,
  enabled boolean not null default true,
  cpu_percent real,
  ram_percent real,
  current_action text default 'Aguardando início',
  last_heartbeat timestamptz not null default now()
);

create table if not exists public.task_logs (
  id bigint generated always as identity primary key,
  device_id text not null default 'centralrr',
  category text not null,
  task_ref text,
  title text,
  reward_usd numeric(10, 6) not null default 0,
  status text not null,
  details text,
  created_at timestamptz not null default now()
);

-- Registro inicial do Acer Aspire C20-820 (centralrr)
insert into public.device_control (device_id, enabled, current_action)
values ('centralrr', true, 'Pronto para iniciar')
on conflict (device_id) do nothing;

-- Habilita RLS e libera acesso básico para o painel e o worker via anon key.
-- (Opcional: depois você pode restringir update/insert usando Supabase Auth.)
alter table public.device_control enable row level security;
alter table public.task_logs enable row level security;

drop policy if exists "anon_all_device_control" on public.device_control;
create policy "anon_all_device_control"
  on public.device_control
  for all
  to anon
  using (true)
  with check (true);

drop policy if exists "anon_all_task_logs" on public.task_logs;
create policy "anon_all_task_logs"
  on public.task_logs
  for all
  to anon
  using (true)
  with check (true);
