-- No seed users. Only an administrator can enrol a confirmed account by UUID.
create schema qsol_private;
revoke all on schema qsol_private from public, anon, authenticated;
grant usage on schema qsol_private to authenticated;

create table qsol_private.operators (
  user_id uuid primary key references auth.users (id) on delete cascade
);
alter table qsol_private.operators enable row level security;
revoke all on qsol_private.operators from public, anon, authenticated;
grant select on qsol_private.operators to authenticated;

-- Only this private, argument-free predicate can read the Auth tables.
-- A still-signed access token must lose access as soon as its session disappears.
create function qsol_private.active_session()
returns boolean
language sql stable security definer
set search_path = ''
as $$
  select exists (
    select 1
    from auth.sessions s
    join auth.users u on u.id = s.user_id
    where u.id = (select auth.uid())
      and s.id = nullif((select auth.jwt()) ->> 'session_id', '')::uuid
      and (select auth.jwt()) ->> 'aud' = 'authenticated'
      and (select auth.jwt()) ->> 'role' = 'authenticated'
      and ((select auth.jwt()) ->> 'exp')::bigint > extract(epoch from now())
      and s.oauth_client_id is null
      and (s.not_after is null or s.not_after > now())
      and u.email_confirmed_at is not null
      and u.is_anonymous is false and u.deleted_at is null
      and (u.banned_until is null or u.banned_until <= now())
  );
$$;
revoke all on function qsol_private.active_session() from public, anon, authenticated;
grant execute on function qsol_private.active_session() to authenticated;

create policy operator_reads_self on qsol_private.operators
  for select to authenticated
  using (user_id = (select auth.uid()) and (select qsol_private.active_session()));

-- PostgREST verifies the project JWT before this invoker runs under RLS.
-- No user ID, role or other client assertion is accepted as an argument.
create function public.qsol_current_operator()
returns uuid
language sql stable security invoker
set search_path = ''
as $$
  select user_id from qsol_private.operators where user_id = (select auth.uid());
$$;
revoke all on function public.qsol_current_operator() from public, anon, authenticated;
grant execute on function public.qsol_current_operator() to authenticated;
