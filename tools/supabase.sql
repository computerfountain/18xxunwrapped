-- 18xx Unwrapped: player accounts, profile claims, avatars and the bulletin board.
-- Paste this whole file into the Supabase SQL editor and run it. It is safe to run again.
--
-- Who can do what (enforced here, by row-level security, not by the website):
--   * Anyone signed in can ask to claim one player profile. The league admin approves or declines it.
--   * A player with an approved claim can set their own avatar, read the board and post to it.
--   * Avatars can be read by anyone who has the site's (passcode-protected) Supabase key.
--   * Board posts and photos can only be read by approved players and the admin.
--   * Authors can delete their own posts; the admin can delete any post.
--   * A player with an approved claim can choose a display name; the admin can reset it.
--   * Train Points (10% of net worth per game, written from the workbook) buy cosmetics in the store; players can make invite links.

-- ---------- admins ----------
create table if not exists public.admins (
  user_id uuid primary key references auth.users on delete cascade
);

-- ---------- profile claims ----------
create table if not exists public.claims (
  id bigint generated always as identity primary key,
  user_id uuid not null default auth.uid() references auth.users on delete cascade,
  email text default (auth.jwt() ->> 'email'),
  player text not null check (char_length(player) between 1 and 60),
  status text not null default 'pending' check (status in ('pending', 'approved', 'declined')),
  created_at timestamptz not null default now(),
  decided_at timestamptz
);
create unique index if not exists claims_one_owner_per_player on public.claims (player) where status = 'approved';
create unique index if not exists claims_one_active_per_user on public.claims (user_id) where status in ('pending', 'approved');

create or replace function public.is_admin() returns boolean
  language sql stable security definer set search_path = public
  as $$ select exists (select 1 from admins where user_id = auth.uid()) $$;

create or replace function public.my_player() returns text
  language sql stable security definer set search_path = public
  as $$ select player from claims where user_id = auth.uid() and status = 'approved' limit 1 $$;

create or replace function public.taken_players() returns table (player text, status text)
  language sql stable security definer set search_path = public
  as $$ select player, status from claims where status in ('pending', 'approved') and auth.uid() is not null $$;

alter table public.admins enable row level security;
drop policy if exists "admins: read own row" on public.admins;
create policy "admins: read own row" on public.admins for select to authenticated using (user_id = auth.uid());

alter table public.claims enable row level security;
drop policy if exists "claims: read own or admin" on public.claims;
create policy "claims: read own or admin" on public.claims for select to authenticated
  using (user_id = auth.uid() or public.is_admin());
drop policy if exists "claims: ask" on public.claims;
create policy "claims: ask" on public.claims for insert to authenticated
  with check (user_id = auth.uid() and status = 'pending');
drop policy if exists "claims: admin decides" on public.claims;
create policy "claims: admin decides" on public.claims for update to authenticated
  using (public.is_admin()) with check (public.is_admin());
drop policy if exists "claims: withdraw own pending, or admin" on public.claims;
create policy "claims: withdraw own pending, or admin" on public.claims for delete to authenticated
  using ((user_id = auth.uid() and status = 'pending') or public.is_admin());

-- ---------- avatars ----------
create table if not exists public.player_avatars (
  player text primary key,
  url text not null,
  path text not null,
  user_id uuid not null default auth.uid() references auth.users on delete cascade,
  updated_at timestamptz not null default now()
);
alter table public.player_avatars enable row level security;
drop policy if exists "avatars: readable with the site key" on public.player_avatars;
create policy "avatars: readable with the site key" on public.player_avatars for select to anon, authenticated using (true);
drop policy if exists "avatars: owner sets" on public.player_avatars;
create policy "avatars: owner sets" on public.player_avatars for insert to authenticated
  with check (player = public.my_player() and user_id = auth.uid());
drop policy if exists "avatars: owner changes" on public.player_avatars;
create policy "avatars: owner changes" on public.player_avatars for update to authenticated
  using (player = public.my_player()) with check (player = public.my_player() and user_id = auth.uid());
drop policy if exists "avatars: owner or admin removes" on public.player_avatars;
create policy "avatars: owner or admin removes" on public.player_avatars for delete to authenticated
  using (player = public.my_player() or public.is_admin());

-- ---------- bulletin board ----------
create table if not exists public.posts (
  id bigint generated always as identity primary key,
  user_id uuid not null default auth.uid() references auth.users on delete cascade,
  player text not null default '',
  body text not null default '' check (char_length(body) <= 4000),
  image_path text,
  parent_id bigint references public.posts (id) on delete cascade,
  created_at timestamptz not null default now(),
  check (char_length(body) > 0 or image_path is not null)
);
create index if not exists posts_by_parent on public.posts (parent_id);
create index if not exists posts_by_time on public.posts (created_at desc);

-- The author's name and time come from the server, so nobody can post as someone else.
create or replace function public.posts_stamp() returns trigger
  language plpgsql security definer set search_path = public
  as $$ begin
    new.user_id := auth.uid();
    new.player := coalesce(public.my_player(), '');
    new.created_at := now();
    return new;
  end $$;
drop trigger if exists posts_stamp on public.posts;
create trigger posts_stamp before insert on public.posts for each row execute function public.posts_stamp();

alter table public.posts enable row level security;
drop policy if exists "posts: members read" on public.posts;
create policy "posts: members read" on public.posts for select to authenticated
  using (public.my_player() is not null or public.is_admin());
drop policy if exists "posts: members write" on public.posts;
create policy "posts: members write" on public.posts for insert to authenticated
  with check (public.my_player() is not null
              and (image_path is null or split_part(image_path, '/', 1) = auth.uid()::text));
drop policy if exists "posts: author or admin deletes" on public.posts;
create policy "posts: author or admin deletes" on public.posts for delete to authenticated
  using (user_id = auth.uid() or public.is_admin());

-- ---------- access for the website's key ----------
grant usage on schema public to anon, authenticated;
grant select on public.player_avatars to anon;
grant select, insert, update, delete on public.claims, public.player_avatars, public.posts to authenticated;
grant select on public.admins to authenticated;
grant usage on all sequences in schema public to authenticated;
revoke execute on function public.is_admin(), public.my_player(), public.taken_players(), public.posts_stamp() from public, anon;
revoke execute on function public.posts_stamp() from authenticated;
grant execute on function public.is_admin(), public.my_player(), public.taken_players() to authenticated;

-- ---------- display names ----------
-- An approved player can choose the name the website shows for them. League records keep the original
-- roster name (the "player" column), so stats never split. The admin can reset anyone's display name.
create table if not exists public.player_names (
  player text primary key,
  display_name text not null check (char_length(display_name) between 2 and 24
                                    and display_name ~ '^[[:alnum:]][[:alnum:] .''’_-]*$'),
  user_id uuid not null default auth.uid() references auth.users on delete cascade,
  updated_at timestamptz not null default now()
);
create unique index if not exists player_names_unique on public.player_names (lower(display_name));

-- The league's roster names, used only by the check below. Nobody can read it through the API.
-- It is filled from the workbook's roster (Start Here) when new players join; names are not kept in this file.
create table if not exists public.roster (player text primary key);
alter table public.roster enable row level security;
revoke all on public.roster from anon, authenticated;

-- Tidy the name, stamp who set it, and refuse a name that belongs to another player.
create or replace function public.player_names_stamp() returns trigger
  language plpgsql security definer set search_path = public
  as $$ begin
    new.display_name := btrim(regexp_replace(new.display_name, '\s+', ' ', 'g'));
    new.user_id := auth.uid();
    new.updated_at := now();
    if exists (select 1 from roster where lower(player) = lower(new.display_name) and player <> new.player)
       or exists (select 1 from claims where lower(player) = lower(new.display_name) and player <> new.player)
       or exists (select 1 from player_names where lower(player) = lower(new.display_name) and player <> new.player) then
      raise exception 'That name belongs to another player.' using errcode = '23505';
    end if;
    return new;
  end $$;
drop trigger if exists player_names_stamp on public.player_names;
create trigger player_names_stamp before insert or update on public.player_names for each row execute function public.player_names_stamp();

alter table public.player_names enable row level security;
drop policy if exists "names: readable with the site key" on public.player_names;
create policy "names: readable with the site key" on public.player_names for select to anon, authenticated using (true);
drop policy if exists "names: owner sets" on public.player_names;
create policy "names: owner sets" on public.player_names for insert to authenticated
  with check (player = public.my_player());
drop policy if exists "names: owner changes" on public.player_names;
create policy "names: owner changes" on public.player_names for update to authenticated
  using (player = public.my_player()) with check (player = public.my_player());
drop policy if exists "names: owner or admin removes" on public.player_names;
create policy "names: owner or admin removes" on public.player_names for delete to authenticated
  using (player = public.my_player() or public.is_admin());
grant select on public.player_names to anon;
grant select, insert, update, delete on public.player_names to authenticated;
revoke execute on function public.player_names_stamp() from public, anon, authenticated;

-- display colors: an approved player picks the color the site uses for them (cards, headers, avatars)
create table if not exists public.player_colors (
  player text primary key,
  color text not null check (color ~ '^#[0-9a-f]{6}$'),
  user_id uuid not null default auth.uid() references auth.users on delete cascade,
  updated_at timestamptz not null default now()
);
create or replace function public.player_colors_stamp() returns trigger
  language plpgsql security definer set search_path = public
  as $$ begin
    new.color := lower(new.color);
    new.user_id := auth.uid();
    new.updated_at := now();
    return new;
  end $$;
drop trigger if exists player_colors_stamp on public.player_colors;
create trigger player_colors_stamp before insert or update on public.player_colors for each row execute function public.player_colors_stamp();
alter table public.player_colors enable row level security;
drop policy if exists "colors: readable with the site key" on public.player_colors;
create policy "colors: readable with the site key" on public.player_colors for select to anon, authenticated using (true);
drop policy if exists "colors: owner sets" on public.player_colors;
create policy "colors: owner sets" on public.player_colors for insert to authenticated
  with check (player = public.my_player());
drop policy if exists "colors: owner changes" on public.player_colors;
create policy "colors: owner changes" on public.player_colors for update to authenticated
  using (player = public.my_player()) with check (player = public.my_player());
drop policy if exists "colors: owner or admin removes" on public.player_colors;
create policy "colors: owner or admin removes" on public.player_colors for delete to authenticated
  using (player = public.my_player() or public.is_admin());
grant select on public.player_colors to anon;
grant select, insert, update, delete on public.player_colors to authenticated;
revoke execute on function public.player_colors_stamp() from public, anon, authenticated;

-- ---------- Train Points, the store and invite links ----------
-- Train Points (TP): every player starts with 1,000 TP, and every game result earns 10% of that player's net worth, rounded. The rows are written
-- to points_ledger from the workbook (`build.py tp-sql`) each time a game is logged, keyed by game and player,
-- so a corrected result replaces its row instead of adding one. TP buys cosmetic items: styles (only the
-- buyer sees them), badges and card frames (shown to everyone). Prices, balances and ownership are all
-- checked here; the website can't award TP or skip a price. Approved players can also make invite links
-- (no TP for those).
alter table public.claims add column if not exists invite_code text;

create table if not exists public.invites (
  code text primary key default substr(md5(gen_random_uuid()::text), 1, 10),
  inviter text not null default public.my_player(),
  user_id uuid not null default auth.uid() references auth.users on delete cascade,
  created_at timestamptz not null default now(),
  used_by uuid references auth.users on delete set null,
  used_player text,
  used_at timestamptz
);

create table if not exists public.points_ledger (
  id bigint generated always as identity primary key,
  player text not null,
  delta integer not null,
  reason text not null default '',
  ref text unique,
  created_at timestamptz not null default now()
);
create index if not exists points_by_player on public.points_ledger (player);

create table if not exists public.store_items (
  id text primary key,
  kind text not null check (kind in ('style', 'badge', 'frame')),
  name text not null,
  blurb text not null default '',
  price integer not null check (price >= 0),
  active boolean not null default true,
  sort integer not null default 0
);

create table if not exists public.purchases (
  player text not null,
  item_id text not null references public.store_items (id),
  user_id uuid default auth.uid() references auth.users on delete set null,
  created_at timestamptz not null default now(),
  primary key (player, item_id)
);

create table if not exists public.player_cosmetics (
  player text primary key,
  style text references public.store_items (id),
  badge text references public.store_items (id),
  frame text references public.store_items (id),
  updated_at timestamptz not null default now()
);

-- New invites: only approved players, at most 5 unused at a time.
create or replace function public.invites_stamp() returns trigger
  language plpgsql security definer set search_path = public
  as $$ begin
    new.inviter := public.my_player();
    new.user_id := auth.uid();
    new.used_by := null; new.used_player := null; new.used_at := null;
    if new.inviter is null then raise exception 'Only approved players can invite people.'; end if;
    if (select count(*) from invites where user_id = auth.uid() and used_at is null) >= 5 then
      raise exception 'You already have 5 unused invites. Share those first.';
    end if;
    return new;
  end $$;
drop trigger if exists invites_stamp on public.invites;
create trigger invites_stamp before insert on public.invites for each row execute function public.invites_stamp();

-- A claim keeps its invite code only if the invite exists, is unused and isn't the claimer's own.
create or replace function public.claims_invite_check() returns trigger
  language plpgsql security definer set search_path = public
  as $$ begin
    if new.invite_code is not null and not exists (
      select 1 from invites where code = new.invite_code and used_at is null and user_id <> new.user_id) then
      new.invite_code := null;
    end if;
    return new;
  end $$;
drop trigger if exists claims_invite_check on public.claims;
create trigger claims_invite_check before insert on public.claims for each row execute function public.claims_invite_check();

-- When the admin approves an invited claim, the invite is marked used (it earns no TP).
create or replace function public.claims_invite_reward() returns trigger
  language plpgsql security definer set search_path = public
  as $$ begin
    if new.status = 'approved' and old.status is distinct from 'approved' and new.invite_code is not null then
      update invites set used_by = new.user_id, used_player = new.player, used_at = now()
        where code = new.invite_code and used_at is null and user_id <> new.user_id;
    end if;
    return new;
  end $$;
drop trigger if exists claims_invite_reward on public.claims;
create trigger claims_invite_reward after update on public.claims for each row execute function public.claims_invite_reward();

-- Who sent an invite (for the welcome message). Only for unused invites.
create or replace function public.invite_info(c text) returns text
  language sql stable security definer set search_path = public
  as $$ select inviter from invites where code = c and used_at is null $$;

-- A badge can be worn by only one player at a time. While someone wears it, nobody else can buy or wear it.
create unique index if not exists player_cosmetics_badge_once on public.player_cosmetics (badge) where badge is not null;

create or replace function public.badge_holder(item text, me text) returns text
  language sql stable security definer set search_path = public
  as $$ select player from player_cosmetics where badge = item and player <> me limit 1 $$;

-- Buy an item: checks the price, the balance and (for badges) that nobody else wears it, in one locked step.
-- The admin has everything unlocked, so the admin never buys.
create or replace function public.buy_item(item text) returns integer
  language plpgsql security definer set search_path = public
  as $$ declare p text := public.my_player(); cost integer; label text; bal integer; k text; holder text; begin
    if p is null then raise exception 'Only approved players can shop.'; end if;
    if public.is_admin() then raise exception 'Everything in the store is already unlocked for you.'; end if;
    select price, name, kind into cost, label, k from store_items where id = item and active;
    if not found then raise exception 'That item isn''t for sale.'; end if;
    perform pg_advisory_xact_lock(hashtext('points:' || p));
    if exists (select 1 from purchases where player = p and item_id = item) then raise exception 'You already own that.'; end if;
    if k = 'badge' then
      holder := public.badge_holder(item, p);
      if holder is not null then raise exception '% is wearing that badge right now.', holder; end if;
    end if;
    select coalesce(sum(delta), 0) into bal from points_ledger where player = p;
    if bal < cost then raise exception 'Not enough Train Points.'; end if;
    insert into purchases (player, item_id, user_id) values (p, item, auth.uid());
    if cost > 0 then
      insert into points_ledger (player, delta, reason, ref) values (p, -cost, 'Bought ' || label, 'buy:' || p || ':' || item);
    end if;
    return bal - cost;
  end $$;

-- Wear an owned item (or take one off with item = null). The admin can wear any store item.
-- A badge someone else is wearing can't be put on.
create or replace function public.equip_item(slot text, item text) returns void
  language plpgsql security definer set search_path = public
  as $$ declare p text := public.my_player(); holder text; begin
    if p is null then raise exception 'Only approved players can do that.'; end if;
    if slot not in ('style', 'badge', 'frame') then raise exception 'Unknown slot.'; end if;
    if item is not null and not (
      (public.is_admin() and exists (select 1 from store_items where id = item and kind = slot))
      or exists (select 1 from purchases pu join store_items s on s.id = pu.item_id where pu.player = p and pu.item_id = item and s.kind = slot)) then
      raise exception 'You don''t own that.';
    end if;
    if slot = 'badge' and item is not null then
      holder := public.badge_holder(item, p);
      if holder is not null then raise exception '% is wearing that badge right now.', holder; end if;
    end if;
    insert into player_cosmetics (player) values (p) on conflict (player) do nothing;
    begin
      execute format('update player_cosmetics set %I = $1, updated_at = now() where player = $2', slot) using item, p;
    exception when unique_violation then
      raise exception 'Someone just put that badge on. Pick another.';
    end;
  end $$;

alter table public.invites enable row level security;
drop policy if exists "invites: own or admin reads" on public.invites;
create policy "invites: own or admin reads" on public.invites for select to authenticated using (user_id = auth.uid() or public.is_admin());
drop policy if exists "invites: approved players make" on public.invites;
create policy "invites: approved players make" on public.invites for insert to authenticated with check (public.my_player() is not null);
drop policy if exists "invites: cancel own unused, or admin" on public.invites;
create policy "invites: cancel own unused, or admin" on public.invites for delete to authenticated
  using ((user_id = auth.uid() and used_at is null) or public.is_admin());

alter table public.points_ledger enable row level security;
drop policy if exists "points: own or admin reads" on public.points_ledger;
create policy "points: own or admin reads" on public.points_ledger for select to authenticated
  using (player = public.my_player() or public.is_admin());
drop policy if exists "points: admin grants" on public.points_ledger;
create policy "points: admin grants" on public.points_ledger for insert to authenticated with check (public.is_admin());

alter table public.store_items enable row level security;
drop policy if exists "store: readable with the site key" on public.store_items;
create policy "store: readable with the site key" on public.store_items for select to anon, authenticated using (true);

alter table public.purchases enable row level security;
drop policy if exists "purchases: own or admin reads" on public.purchases;
create policy "purchases: own or admin reads" on public.purchases for select to authenticated
  using (player = public.my_player() or public.is_admin());

alter table public.player_cosmetics enable row level security;
drop policy if exists "cosmetics: readable with the site key" on public.player_cosmetics;
create policy "cosmetics: readable with the site key" on public.player_cosmetics for select to anon, authenticated using (true);

grant select on public.store_items, public.player_cosmetics to anon;
grant select, insert, delete on public.invites to authenticated;
grant select, insert on public.points_ledger to authenticated;
grant select on public.store_items, public.purchases, public.player_cosmetics to authenticated;
revoke execute on function public.invites_stamp(), public.claims_invite_check(), public.claims_invite_reward(), public.badge_holder(text, text) from public, anon, authenticated;
revoke execute on function public.buy_item(text), public.equip_item(text, text), public.invite_info(text) from public, anon;
grant execute on function public.buy_item(text), public.equip_item(text, text) to authenticated;
grant execute on function public.invite_info(text) to anon, authenticated;

-- The catalog, priced in TP. Change prices or add items here (or in the Supabase table editor).
insert into public.store_items (id, kind, name, blurb, price, sort) values
  ('style-wood',        'style', 'Wood Burned',       'Scorched wood grain, burnt orange and Western wood-type headings.', 1250, 10),
  ('style-blueprint',   'style', 'Blueprint',         'Drafting-paper blue with a white grid and monospace capitals.', 1250, 20),
  ('style-certificate', 'style', 'Stock Certificate', 'Banknote green with gold engraving and engraved serif capitals.', 1250, 30),
  ('style-neon',        'style', 'Neon Night',        'Black with hot pink, cyan and lime. Everything glows.', 1250, 40),
  ('style-newsprint',   'style', 'Newsprint',         'Black ink on newspaper gray, with bold serif headlines.', 1250, 50),
  ('style-comic',       'style', 'Comic Sans',        'Comic-book colors, halftone dots and Comic Sans everywhere.', 1250, 60),
  ('style-msdos',       'style', 'MS-DOS',            'Blue panels on a black screen, terminal type and a blinking cursor. C:\>', 1250, 70),
  ('style-morpheus',    'style', 'Morpheus',          'Falling green code behind every page. Wake up.', 1250, 80),
  ('frame-platinum',    'frame', 'Platinum Leaf',     'Bright platinum with an icy shine.', 1250, 10),
  ('frame-rose',        'frame', 'Rose Gold',         'Warm rose gold, polished to a glow.', 1250, 20),
  ('frame-gold',        'frame', 'Gold Leaf',         'Gilded like a first-edition share.', 1250, 30),
  ('frame-holo',        'frame', 'Holo Foil',         'Rainbow foil that shimmers like a rare pull.', 1250, 40),
  ('badge-illest-villain', 'badge', 'Illest Villain', '', 1000, 10),
  ('badge-accordion', 'badge', 'Accordion', '', 1000, 20),
  ('badge-meat-grinder', 'badge', 'Meat Grinder', '', 1000, 30),
  ('badge-bistro', 'badge', 'Bistro', '', 1000, 40),
  ('badge-raid', 'badge', 'Raid', '', 1000, 50),
  ('badge-most-blunted', 'badge', 'Most Blunted', '', 1000, 60),
  ('badge-sickfit', 'badge', 'Sickfit', '', 1000, 70),
  ('badge-rainbows', 'badge', 'Rainbows', '', 1000, 80),
  ('badge-curls', 'badge', 'Curls', '', 1000, 90),
  ('badge-do-not-fire', 'badge', 'Do Not Fire!', '', 1000, 100),
  ('badge-money-folder', 'badge', 'Money Folder', '', 1000, 110),
  ('badge-shadows-of-tomorrow', 'badge', 'Shadows of Tomorrow', '', 1000, 120),
  ('badge-operation-lifesaver', 'badge', 'Operation Lifesaver', '', 1000, 130),
  ('badge-mint-test', 'badge', 'Mint Test', '', 1000, 140),
  ('badge-figaro', 'badge', 'Figaro', '', 1000, 150),
  ('badge-hardcore-hustle', 'badge', 'Hardcore Hustle', '', 1000, 160),
  ('badge-strange-ways', 'badge', 'Strange Ways', '', 1000, 170),
  ('badge-fancy-clown', 'badge', 'Fancy Clown', '', 1000, 180),
  ('badge-all-caps', 'badge', 'All Caps', '', 1000, 190),
  ('badge-great-day', 'badge', 'Great Day Today', '', 1000, 200),
  ('badge-rhinestone-cowboy', 'badge', 'Rhinestone Cowboy', '', 1000, 210),
  ('badge-bad-character', 'badge', 'Bad Character', '', 1000, 220),
  ('badge-microphone-mathematics', 'badge', 'Microphone Mathematics', '', 1000, 230),
  ('badge-basic-instinct', 'badge', 'Basic Instinct', '', 1000, 240),
  ('badge-discipline-99', 'badge', 'Discipline 99', '', 1000, 250),
  ('badge-loop-digga', 'badge', 'Loop Digga', '', 1000, 260),
  ('badge-come-on-feet', 'badge', 'Come on Feet', '', 1000, 270),
  ('badge-bluffin', 'badge', 'Bluffin', '', 1000, 280),
  ('badge-boom-music', 'badge', 'Boom Music', '', 1000, 290),
  ('badge-astro-black', 'badge', 'Astro Black', '', 1000, 300),
  ('badge-green-power', 'badge', 'Green Power', '', 1000, 310),
  ('badge-jazz-cats', 'badge', 'Jazz Cats', '', 1000, 320),
  ('badge-24-7', 'badge', '24-7', '', 1000, 330),
  ('badge-the-unseen', 'badge', 'The Unseen', '', 1000, 340),
  ('badge-phony-game', 'badge', 'Phony Game', '', 1000, 350),
  ('badge-astro-travellin', 'badge', 'Astro Travellin', '', 1000, 360),
  ('badge-blitz', 'badge', 'Blitz', '', 1000, 370),
  ('badge-axe-puzzles', 'badge', 'Axe Puzzles', '', 1000, 380),
  ('badge-beef-rapp', 'badge', 'Beef Rapp', '', 1000, 390),
  ('badge-hoe-cakes', 'badge', 'Hoe Cakes', '', 1000, 400),
  ('badge-potholderz', 'badge', 'Potholderz', '', 1000, 410),
  ('badge-one-beer', 'badge', 'One Beer', '', 1000, 420),
  ('badge-deep-fried-frenz', 'badge', 'Deep Fried Frenz', '', 1000, 430),
  ('badge-poo-putt-platter', 'badge', 'Poo-Putt Platter', '', 1000, 440),
  ('badge-fillet-o-rapper', 'badge', 'Fillet-O-Rapper', '', 1000, 450),
  ('badge-gumbo', 'badge', 'Gumbo', '', 1000, 460),
  ('badge-fig-leaf-bi-carbonate', 'badge', 'Fig Leaf Bi-Carbonate', '', 1000, 470),
  ('badge-kon-karne', 'badge', 'Kon Karne', '', 1000, 480),
  ('badge-guinnessez', 'badge', 'Guinnessez', '', 1000, 490),
  ('badge-kon-queso', 'badge', 'Kon Queso', '', 1000, 500),
  ('badge-rapp-snitch-knishes', 'badge', 'Rapp Snitch Knishes', '', 1000, 510),
  ('badge-vomitspit', 'badge', 'Vomitspit', '', 1000, 520),
  ('badge-kookies', 'badge', 'Kookies', '', 1000, 530),
  ('badge-vaudeville-villain', 'badge', 'Vaudeville Villain', '', 1000, 540),
  ('badge-rhymes-like-dimes', 'badge', 'Rhymes Like Dimes', '', 1000, 550),
  ('badge-hud-dreem', 'badge', 'Hud Dreem', '', 1000, 560),
  ('badge-daydreaming', 'badge', 'Daydreaming', '', 1000, 570),
  ('badge-yes-lawd', 'badge', 'Yes Lawd', '', 1000, 580),
  ('badge-lyk-dis', 'badge', 'Lyk Dis', '', 1000, 590),
  ('badge-suede', 'badge', 'Suede', '', 1000, 600)
on conflict (id) do update set name = excluded.name, price = excluded.price, sort = excluded.sort;

-- ---------- photo storage ----------
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types) values
  ('avatars', 'avatars', true, 2097152, array['image/jpeg', 'image/png', 'image/webp']),
  ('board', 'board', false, 5242880, array['image/jpeg', 'image/png', 'image/webp'])
on conflict (id) do nothing;

drop policy if exists "avatars bucket: player uploads to own folder" on storage.objects;
create policy "avatars bucket: player uploads to own folder" on storage.objects for insert to authenticated
  with check (bucket_id = 'avatars' and (storage.foldername(name))[1] = auth.uid()::text and public.my_player() is not null);
drop policy if exists "avatars bucket: owner sees own files" on storage.objects;
create policy "avatars bucket: owner sees own files" on storage.objects for select to authenticated
  using (bucket_id = 'avatars' and ((storage.foldername(name))[1] = auth.uid()::text or public.is_admin()));
drop policy if exists "avatars bucket: owner or admin deletes" on storage.objects;
create policy "avatars bucket: owner or admin deletes" on storage.objects for delete to authenticated
  using (bucket_id = 'avatars' and ((storage.foldername(name))[1] = auth.uid()::text or public.is_admin()));

drop policy if exists "board bucket: members read" on storage.objects;
create policy "board bucket: members read" on storage.objects for select to authenticated
  using (bucket_id = 'board' and (public.my_player() is not null or public.is_admin()));
drop policy if exists "board bucket: members upload to own folder" on storage.objects;
create policy "board bucket: members upload to own folder" on storage.objects for insert to authenticated
  with check (bucket_id = 'board' and (storage.foldername(name))[1] = auth.uid()::text and public.my_player() is not null);
drop policy if exists "board bucket: owner or admin deletes" on storage.objects;
create policy "board bucket: owner or admin deletes" on storage.objects for delete to authenticated
  using (bucket_id = 'board' and ((storage.foldername(name))[1] = auth.uid()::text or public.is_admin()));

-- ---------- make yourself the admin ----------
-- After you have signed in on the site once, run this with your own email address:
--   insert into public.admins select id from auth.users where email = 'you@example.com' on conflict do nothing;
