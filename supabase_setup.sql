-- Supabase → SQL Editor → New query → Run (qayta ishga tushirish xavfsiz)
create table if not exists products (
  id bigint primary key,
  emoji text default '🎮',
  grp text not null default 'cheap',
  price bigint not null default 0,
  level int not null default 0,
  skins int not null default 0,
  sold boolean not null default false,
  img text default '',
  name_uz text not null,
  name_ru text not null,
  desc_uz text default '',
  desc_ru text default '',
  updated_at timestamptz default now()
);

create table if not exists orders (
  id bigint generated always as identity primary key,
  customer_name text,
  username text,
  telegram_id text,
  items jsonb,
  total bigint,
  created_at timestamptz default now()
);

-- updated_at avtomatik yangilansin
create or replace function set_updated_at() returns trigger as $$
begin new.updated_at = now(); return new; end; $$ language plpgsql;
drop trigger if exists products_updated on products;
create trigger products_updated before update on products
  for each row execute function set_updated_at();

-- RLS yoqilgan, policy yo'q: faqat sizning serveringiz (service_role) o'qiy/yoza oladi
alter table products enable row level security;
alter table orders enable row level security;
