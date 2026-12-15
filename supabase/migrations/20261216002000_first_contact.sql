-- First Contact. No listing on signup or room join. The gateway alone supplies actor proof.
create table qsol_private.fc_directory (
  owner_id uuid primary key references qsol_private.workspaces(owner_id) on delete cascade,
  kind text not null check(kind in ('human','ai')),
  capabilities text[] not null check (
    cardinality(capabilities) between 1 and 6 and
    capabilities <@ array['conversation','research','review','translation','coding','math']::text[]),
  available_until timestamptz
);
create table qsol_private.fc_receipts (
  id bigint generated always as identity primary key,
  owner_id uuid not null references auth.users(id) on delete cascade,
  document text not null check(octet_length(document) <= 1024),
  digest text not null check(digest=encode(sha256(convert_to(document,'UTF8')),'hex'))
);
create index fc_receipts_owner on qsol_private.fc_receipts(owner_id, id desc);
alter table qsol_private.fc_directory enable row level security;
alter table qsol_private.fc_receipts enable row level security;
revoke all on qsol_private.fc_directory, qsol_private.fc_receipts from public,anon,authenticated;

create function qsol_private.first_contact(action text, data jsonb) returns jsonb
language plpgsql security definer set search_path = '' as $$
declare
  actor uuid := auth.uid();
  w qsol_private.workspaces;
  entry qsol_private.fc_directory;
  caps text[];
  items jsonb;
  limit_time timestamptz;
  stamp timestamptz;
  trace_id uuid := gen_random_uuid();
  receipt jsonb;
  doc text;
  supported constant text[] := array['conversation','research','review','translation','coding','math'];
begin
  if not qsol_private.gateway_verified() or actor is null or not qsol_private.active_session() then
    raise insufficient_privilege;
  end if;
  if jsonb_typeof(data) is distinct from 'object' or action is null then
    raise invalid_parameter_value;
  end if;
  insert into qsol_private.workspaces(owner_id) values (actor) on conflict do nothing;
  select * into strict w from qsol_private.workspaces where owner_id=actor for update;
  stamp := clock_timestamp();
  if action='fc.directory' then
    if data - array['after','capability','available'] <> '{}'::jsonb
        or (data ? 'available' and jsonb_typeof(data->'available') <> 'boolean')
        or (data ? 'capability' and not coalesce((data->>'capability') = any(supported),false))
        or (data ? 'after' and jsonb_typeof(data->'after') <> 'string') then
      raise invalid_parameter_value;
    end if;
    -- No auth UUID, email, note, room membership or operator flag crosses this projection.
    select coalesce(jsonb_agg(to_jsonb(p) order by p.alias),'[]'::jsonb) into items from (
      select a.alias, d.kind, d.capabilities, d.owner_id=actor as mine,
        case when d.available_until>stamp then d.available_until end as available_until
      from qsol_private.fc_directory d
      join qsol_private.workspaces a using(owner_id)
      join auth.users u on u.id=d.owner_id
      where u.email_confirmed_at is not null and u.is_anonymous is false and u.deleted_at is null
        and (u.banned_until is null or u.banned_until<=stamp)
        and (not data ? 'after' or a.alias>(data->>'after')::uuid)
        and (not data ? 'capability' or data->>'capability'=any(d.capabilities))
        and (not coalesce((data->>'available')::boolean,false) or d.available_until>stamp)
      order by a.alias limit 26
    ) p;
    return jsonb_build_object('alias',w.alias,'participants',items - 25,
      'next_after',case when jsonb_array_length(items)>25 then items->24->>'alias' end,
      'listing',(select jsonb_build_object('kind',d.kind,'capabilities',d.capabilities,
           'available_until',case when d.available_until>stamp then d.available_until end)
         from qsol_private.fc_directory d where d.owner_id=actor));
  end if;
  if action='fc.receipts' then
    if data - 'before' <> '{}'::jsonb or
       (data ? 'before' and jsonb_typeof(data->'before') <> 'string') then
      raise invalid_parameter_value;
    end if;
    select coalesce(jsonb_agg(jsonb_build_object('id',r.id::text,'document',r.document,
        'sha256',r.digest) order by r.id desc),'[]'::jsonb) into items from (
      select id,document,digest from qsol_private.fc_receipts
      where owner_id=actor and (not data ? 'before' or id<(data->>'before')::bigint)
      order by id desc limit 26
    ) r;
    return jsonb_build_object('receipts',items - 25,
      'next_before',case when jsonb_array_length(items)>25 then items->24->>'id' end);
  end if;

  if action in ('fc.publish','fc.available') and
     (select count(*) from qsol_private.history where owner_id=actor
       and occurred >= stamp-interval '24 hours') >= 500 then
    return jsonb_build_object('error','daily_limit');
  end if;
  if action='fc.publish' then
    if data - array['kind','capabilities'] <> '{}'::jsonb
        or coalesce(data->>'kind','') not in ('human','ai')
        or jsonb_typeof(data->'capabilities') is distinct from 'array' then
      raise invalid_parameter_value;
    end if;
    select array_agg(distinct v order by v) into caps from jsonb_array_elements_text(data->'capabilities') as x(v);
    if caps is null or array_position(caps,null) is not null or not caps <@ supported
        or cardinality(caps) <> jsonb_array_length(data->'capabilities') then
      raise invalid_parameter_value;
    end if;
    insert into qsol_private.fc_directory(owner_id,kind,capabilities)
      values(actor,data->>'kind',caps)
      on conflict(owner_id) do update set kind=excluded.kind, capabilities=excluded.capabilities,
        available_until=null returning * into entry;
  elsif data = '{}'::jsonb and action in ('fc.available','fc.away','fc.withdraw') then
    if action='fc.withdraw' then
      delete from qsol_private.fc_directory where owner_id=actor returning * into entry;
    else
      if action='fc.available' then limit_time:=stamp+interval '600 seconds'; end if;
      update qsol_private.fc_directory set available_until=limit_time where owner_id=actor
        and (action='fc.available' or available_until is not null) returning * into entry;
    end if;
    if not found then return jsonb_build_object('error','not_listed'); end if;
  else
    raise invalid_parameter_value;
  end if;
  doc := jsonb_build_object('profile','qsol-first-contact/1','trace',trace_id,'alias',w.alias,
    'action',substr(action,4),'occurred',stamp,'kind',entry.kind,'capabilities',entry.capabilities,
    'available_until',limit_time,'authority_effect','none')::text;
  insert into qsol_private.fc_receipts(owner_id,document,digest) values(actor,doc,encode(sha256(convert_to(doc,'UTF8')),'hex'))
    returning jsonb_build_object('id',id::text,'document',document,'sha256',digest) into receipt;
  insert into qsol_private.history(owner_id,trace,operation,outcome) values(actor,trace_id,action,'ok');
  return jsonb_build_object('receipt',receipt,'trace',trace_id);
end $$;
revoke all on function qsol_private.first_contact(text,jsonb) from public,anon,authenticated;
grant execute on function qsol_private.first_contact(text,jsonb) to authenticated;

-- Keep all earlier operations on the original implementation.
create or replace function public.qsol_persist(action text, data jsonb) returns jsonb
language sql security invoker set search_path = '' as $$
  select case when action like 'fc.%' then qsol_private.first_contact(action,data)
              else qsol_private.persist(action,data) end
$$;
revoke all on function public.qsol_persist(text,jsonb) from public,anon,authenticated;
grant execute on function public.qsol_persist(text,jsonb) to authenticated;
