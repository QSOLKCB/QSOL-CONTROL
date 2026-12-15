-- Disposable, empty local database only. Requires psql with ON_ERROR_STOP.
begin;
create role anon;
create role authenticated;
create schema auth;
grant usage on schema auth to authenticated;
create table auth.users(id uuid primary key, email_confirmed_at timestamptz,is_anonymous boolean default false, deleted_at timestamptz,banned_until timestamptz);
create table auth.sessions(id uuid primary key,user_id uuid,not_after timestamptz,oauth_client_id uuid);
create function auth.jwt() returns jsonb language sql stable as $$ select current_setting('request.jwt.claims',true)::jsonb $$;
create function auth.uid() returns uuid language sql stable as $$ select (auth.jwt() ->> 'sub')::uuid $$;
\ir ../migrations/20261215114618_qsol_operator_access.sql
\ir ../migrations/20261215124818_nexus_persistence.sql
\ir ../migrations/20261216002000_first_contact.sql
insert into auth.users(id,email_confirmed_at) values ('00000000-0000-4000-8000-000000000001',now()),('00000000-0000-4000-8000-000000000002',now());
insert into auth.sessions(id,user_id) values ('00000000-0000-4000-8000-000000000003','00000000-0000-4000-8000-000000000001'),('00000000-0000-4000-8000-000000000004','00000000-0000-4000-8000-000000000002');
insert into qsol_private.operators values ('00000000-0000-4000-8000-000000000001');
insert into qsol_private.gateway_key(digest) values (sha256(convert_to('fixture-only','UTF8')));
set role anon;
do $$ begin
  assert not public.qsol_gateway_ready();
  assert not has_function_privilege('anon','public.qsol_persist(text,jsonb)','execute');
end $$;
set role authenticated;
set request.jwt.claims = '{"role":"authenticated","aud":"authenticated","sub":"00000000-0000-4000-8000-000000000001","session_id":"00000000-0000-4000-8000-000000000003","exp":2147483647}';
do $$ begin
  assert public.qsol_access()->>'operator'='true';
  begin perform public.qsol_persist('workspace.read','{}'); assert false;
    exception when insufficient_privilege then null; end;
  assert not has_table_privilege('authenticated','qsol_private.history','INSERT,SELECT,UPDATE,DELETE,TRUNCATE');
end $$;
set request.headers = '{"x-qsol-gateway":"fixture-only"}';
do $$
declare t uuid;
begin
  assert public.qsol_gateway_ready();
  assert public.qsol_persist('workspace.save','{"notes":"A","revision":0}')->>'revision'='1';
  assert public.qsol_persist('workspace.save','{"notes":"B","revision":0}')->>'error'='revision_conflict';
  assert public.qsol_persist('workspace.read','{}')->>'notes'='A';
  perform public.qsol_persist('room.join','{}');
  perform public.qsol_persist('room.post','{"kind":"human","body":"hello"}');
  t := (public.qsol_persist('start','{"operation":"edge.snapshot"}')->>'trace')::uuid;
  perform public.qsol_persist('finish', jsonb_build_object('trace',t,'outcome','ok','details','{"sample":true}'::jsonb));
  begin
    perform public.qsol_persist('finish', jsonb_build_object('trace',t,'outcome','error'));
    assert false;
  exception when unique_violation then null; end;
  assert jsonb_array_length(public.qsol_persist('workspace.read','{}')->'records')=1;
end $$;
set request.jwt.claims = '{"role":"authenticated","aud":"authenticated","sub":"00000000-0000-4000-8000-000000000002","session_id":"00000000-0000-4000-8000-000000000004","exp":2147483647}';
do $$ begin
  assert public.qsol_access()->>'operator'='false';
  assert public.qsol_persist('workspace.read','{}')->>'notes'='';
  assert public.qsol_persist('history.list','{}')->'events'='[]'::jsonb;
  begin perform public.qsol_persist('start','{"operation":"edge.agent"}'); assert false;
    exception when insufficient_privilege then null; end;
  begin perform public.qsol_persist('room.read','{}'); assert false;
    exception when insufficient_privilege then null; end;
  perform public.qsol_persist('room.join','{}');
  assert public.qsol_persist('room.read','{}')#>>'{messages,0,body}'='hello';
  assert public.qsol_persist('room.remove','{"id":"1"}')->>'error'='not_found';
  perform public.qsol_persist('room.post','{"kind":"ai","body":"hi"}');
  perform public.qsol_persist('room.leave','{}');
  begin perform public.qsol_persist('room.read','{}'); assert false;
    exception when insufficient_privilege then null; end;
end $$;
\ir first_contact.sql
reset role;
insert into qsol_private.operators values('00000000-0000-4000-8000-000000000002');
set role authenticated;
do $$ begin
  assert public.qsol_access()->>'operator'='true';
  assert public.qsol_persist('workspace.read','{}')->'records'='[]'::jsonb;
end $$;
reset role;
delete from auth.sessions;
set role authenticated;
do $$ begin
  assert public.qsol_access() is null;
  begin perform public.qsol_persist('workspace.read','{}'); assert false;
    exception when insufficient_privilege then null; end;
end $$;
rollback;
