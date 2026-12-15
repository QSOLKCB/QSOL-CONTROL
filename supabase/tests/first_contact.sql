-- Included from local.sql inside its disposable two-account transaction.
do $$
declare r jsonb;
begin
  assert not has_table_privilege('authenticated','qsol_private.fc_directory','SELECT,INSERT,UPDATE,DELETE');
  assert not has_table_privilege('authenticated','qsol_private.fc_receipts','SELECT,INSERT,UPDATE,DELETE');
  assert not has_function_privilege('anon','qsol_private.first_contact(text,jsonb)','EXECUTE');
  assert public.qsol_persist('fc.directory','{}')->'participants'='[]'::jsonb;
  assert public.qsol_persist('fc.available','{}')->>'error'='not_listed';
  begin perform public.qsol_persist('fc.publish','{"kind":"ai","capabilities":["research","research"]}'); assert false;
    exception when invalid_parameter_value then null; end;
  begin perform public.qsol_persist('fc.publish','{"kind":"ai","capabilities":["admin"]}'); assert false;
    exception when invalid_parameter_value then null; end;
  r:=public.qsol_persist('fc.publish','{"kind":"ai","capabilities":["review","research"]}');
  assert r#>>'{receipt,sha256}'=encode(sha256(convert_to(r#>>'{receipt,document}','UTF8')),'hex');
  assert public.qsol_persist('fc.directory','{"available":true}')->'participants'='[]'::jsonb;
  perform public.qsol_persist('fc.available','{}');
  assert jsonb_array_length(public.qsol_persist('fc.receipts','{}')->'receipts')=2;
  assert public.qsol_persist('workspace.read','{}')->>'joined'='false';
end $$;
set request.jwt.claims = '{"role":"authenticated","aud":"authenticated","sub":"00000000-0000-4000-8000-000000000001","session_id":"00000000-0000-4000-8000-000000000003","exp":2147483647}';
do $$
declare p jsonb;
begin
  p:=public.qsol_persist('fc.directory','{"available":true,"capability":"research"}');
  assert p->'listing'='null'::jsonb;
  assert p#>>'{participants,0,kind}'='ai' and p#>>'{participants,0,mine}'='false';
  assert p#>>'{participants,0,alias}'=public.qsol_persist('room.read','{}')#>>'{messages,1,alias}';
  assert position('00000000-0000-' in p::text)=0;
  assert public.qsol_persist('fc.directory','{"capability":"math"}')->'participants'='[]'::jsonb;
  assert public.qsol_persist('fc.receipts','{}')->'receipts'='[]'::jsonb;
  assert public.qsol_persist('fc.withdraw','{}')->>'error'='not_listed';
end $$;
reset role;
update qsol_private.fc_directory set available_until=now()-interval '1 second';
set role authenticated;
set request.jwt.claims = '{"role":"authenticated","aud":"authenticated","sub":"00000000-0000-4000-8000-000000000002","session_id":"00000000-0000-4000-8000-000000000004","exp":2147483647}';
do $$ begin
  assert public.qsol_persist('fc.directory','{"available":true}')->'participants'='[]'::jsonb;
  assert public.qsol_persist('fc.directory','{}')#>>'{participants,0,available_until}' is null;
  perform public.qsol_persist('fc.available','{}');
  perform public.qsol_persist('fc.away','{}');
  perform public.qsol_persist('fc.withdraw','{}');
  assert jsonb_array_length(public.qsol_persist('fc.receipts','{}')->'receipts')=5;
  assert public.qsol_persist('fc.directory','{}')->'participants'='[]'::jsonb;
end $$;

-- Exercise both exclusive cursors over more than one page.
do $$
declare r jsonb;
begin
  perform public.qsol_persist('fc.publish','{"kind":"human","capabilities":["coding"]}');
  for i in 1..21 loop perform public.qsol_persist('fc.available','{}'); end loop;
  r:=public.qsol_persist('fc.receipts','{}');
  assert jsonb_array_length(r->'receipts')=25 and r->>'next_before'=r#>>'{receipts,24,id}';
  r:=public.qsol_persist('fc.receipts',jsonb_build_object('before',r->>'next_before'));
  assert jsonb_array_length(r->'receipts')=2 and r->>'next_before' is null;
  perform public.qsol_persist('fc.withdraw','{}');
end $$;
reset role;
insert into auth.users(id,email_confirmed_at)
  select gen_random_uuid(),now() from generate_series(1,26);
insert into qsol_private.workspaces(owner_id)
  select id from auth.users where id::text not like '00000000-0000-%';
insert into qsol_private.fc_directory(owner_id,kind,capabilities)
  select owner_id,'human',array['translation'] from qsol_private.workspaces where owner_id::text not like '00000000-0000-%';
set role authenticated;
do $$
declare r jsonb; a text;
begin
  r:=public.qsol_persist('fc.directory','{}');
  a:=r->>'next_after';
  assert jsonb_array_length(r->'participants')=25 and a=r#>>'{participants,24,alias}';
  r:=public.qsol_persist('fc.directory',jsonb_build_object('after',a));
  assert jsonb_array_length(r->'participants')=1 and r->>'next_after' is null;
  assert (r#>>'{participants,0,alias}')::uuid > a::uuid;
end $$;
