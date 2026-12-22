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
