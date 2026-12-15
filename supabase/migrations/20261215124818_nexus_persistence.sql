-- NEXUS-DB-001..003. No credentials or users are seeded.
-- The REST principal has no table access to the new data. Every operation
-- requires both a live user and a server proof. Keep qsol_private unexposed.
create table qsol_private.gateway_key (
  singleton boolean primary key default true check (singleton),
  digest bytea not null check (octet_length(digest) = 32)
);
create table qsol_private.workspaces (
  owner_id uuid primary key references auth.users on delete cascade,
  revision bigint not null default 0 check (revision >= 0),
  notes text not null default '' check (octet_length(notes) <= 8192),
  alias uuid unique not null default gen_random_uuid(),
  joined boolean not null default false
);
create table qsol_private.history (
  -- Retain operational metadata across account deletion. No payload columns.
  id bigint generated always as identity primary key,
  owner_id uuid not null, occurred timestamptz not null default clock_timestamp(),
  trace uuid not null, operation text not null check (length(operation) <= 40),
  outcome text not null check (outcome in ('started','ok','partial','error','denied')),
  unique (trace, outcome)
);
create unique index history_finished on qsol_private.history(trace) where outcome <> 'started';
create index history_owner on qsol_private.history(owner_id, id desc);
create index history_recent on qsol_private.history(owner_id, occurred desc);
create table qsol_private.records (
  id uuid primary key, owner_id uuid not null references auth.users on delete cascade,
  saved timestamptz not null default clock_timestamp(),
  kind text not null check (kind in ('edge.snapshot','edge.oracle.query')),
  details jsonb not null check (octet_length(details::text) <= 98304)
);
create index records_owner on qsol_private.records(owner_id, saved desc);
create table qsol_private.arks (
  owner_id uuid not null references auth.users on delete cascade,
  ref text not null check (ref ~ '^world-ark:[a-f0-9]{64}$'),
  saved timestamptz not null default clock_timestamp(),
  head text not null check (head ~ '^world-manifest:[a-f0-9]{64}$'),
  payload bytea not null check (octet_length(payload) between 1 and 1048576),
  digest text generated always as (encode(sha256(payload),'hex')) stored,
  primary key (owner_id, ref)
);
create table qsol_private.messages (
  id bigint generated always as identity primary key,
  owner_id uuid not null references qsol_private.workspaces on delete cascade,
  sent timestamptz not null default clock_timestamp(),
  kind text not null check (kind in ('human','ai')),
  body text not null check (length(btrim(body)) between 1 and 500)
);
create index messages_owner on qsol_private.messages(owner_id, sent desc);

do $$
declare tab text;
begin
  foreach tab in array array['gateway_key','workspaces','history','records','arks','messages'] loop
    execute format('alter table qsol_private.%I enable row level security', tab);
    execute format('revoke all on qsol_private.%I from public, anon, authenticated', tab);
    -- Deny even accidental future grants. Only the private, fixed-query owner
    -- function below can touch these tables, with explicit owner predicates.
    execute format('create policy gateway_only on qsol_private.%I using (false) with check (false)', tab);
  end loop;
end $$;

create function public.qsol_access() returns jsonb
language sql stable security invoker set search_path = '' as $$
  select case when qsol_private.active_session() then
    jsonb_build_object('id',auth.uid(),'operator',public.qsol_current_operator() is not null)
  end
$$;
revoke all on function public.qsol_access() from public, anon, authenticated;
grant execute on function public.qsol_access() to authenticated;

create function qsol_private.gateway_verified() returns boolean
language sql stable security definer set search_path = '' as $$
  select exists (
    select 1 from qsol_private.gateway_key
    where digest = sha256(convert_to(nullif(current_setting('request.headers',true),'')::jsonb
                                      ->> 'x-qsol-gateway','UTF8'))
  )
$$;
revoke all on function qsol_private.gateway_verified() from public, anon, authenticated;
-- The deployment self-check can only report whether its header was accepted.
grant usage on schema qsol_private to anon;
grant execute on function qsol_private.gateway_verified() to anon, authenticated;
create function public.qsol_gateway_ready() returns boolean
language sql stable security invoker set search_path = '' as $$
  select qsol_private.gateway_verified()
$$;
revoke all on function public.qsol_gateway_ready() from public, anon, authenticated;
grant execute on function public.qsol_gateway_ready() to anon, authenticated;

create function qsol_private.persist(action text, data jsonb) returns jsonb
language plpgsql security definer set search_path = '' as $$
declare
  actor uuid := auth.uid();
  op boolean;
  w qsol_private.workspaces;
  ark qsol_private.arks;
  result jsonb := '{}';
  doc bytea;
  trace_id uuid := gen_random_uuid();
  verb text := action;
  state text := 'ok';
  num bigint;
  used bigint;
begin
  if not qsol_private.gateway_verified() or actor is null or not qsol_private.active_session() then
    raise insufficient_privilege;
  end if;
  select exists(select from qsol_private.operators where user_id=actor) into op;
  if action is null or data is null or jsonb_typeof(data) <> 'object' then
    raise invalid_parameter_value;
  end if;
  if not op and action not in ('workspace.read','workspace.save','history.list',
      'room.join','room.leave','room.read','room.post','room.remove') then
    raise insufficient_privilege;
  end if;
  -- Serialize per-account revisions, append limits, room membership and quotas.
  insert into qsol_private.workspaces(owner_id) values (actor) on conflict do nothing;
  select * into strict w from qsol_private.workspaces where owner_id=actor for update;
  if action='history.list' then
    select coalesce(jsonb_agg(to_jsonb(h)), '[]') into result from (
      select id::text as cursor, occurred, trace, operation, outcome
      from qsol_private.history where owner_id=actor
        and (data->>'before' is null or id < (data->>'before')::bigint)
      order by id desc limit 50
    ) h;
    return jsonb_build_object('events',result);
  end if;
  if action='workspace.read' then
    result := jsonb_build_object('revision',w.revision,'notes',w.notes,'operator',op,
      'joined',w.joined,'alias',w.alias,'notes_bytes',octet_length(w.notes));
    if op then
      result := result || jsonb_build_object(
        'records',coalesce((select jsonb_agg(jsonb_build_object('id',id,'saved',saved,
          'kind',kind,'bytes',octet_length(details::text)) order by saved desc)
          from qsol_private.records where owner_id=actor),'[]'),
        'arks',coalesce((select jsonb_agg(jsonb_build_object('ref',ref,'head',head,
          'sha256',digest,'saved',saved,'bytes',octet_length(payload)) order by saved desc)
          from qsol_private.arks where owner_id=actor),'[]'),
        'database_bytes',pg_database_size(current_database()));
    end if;
    return result;
  end if;
  if action='room.read' then
    if not w.joined then raise insufficient_privilege; end if;
    select coalesce(jsonb_agg(to_jsonb(m) order by m.seq), '[]') into result from (
      select msg.id as seq, msg.id::text as id, msg.sent, a.alias,
        msg.owner_id=actor as mine, msg.kind, msg.body
      from qsol_private.messages msg join qsol_private.workspaces a on msg.owner_id=a.owner_id
      where msg.id > coalesce((data->>'after')::bigint,0)
      order by msg.id desc limit 100
    ) m;
    return jsonb_build_object('messages',result);
  end if;
  if action <> 'finish' and (select count(*) from qsol_private.history
      where owner_id=actor and occurred >= now()-interval '24 hours') >=
      (case when op then 5000 else 500 end) then
    return jsonb_build_object('error','daily_limit');
  end if;
  case action
    when 'workspace.save' then
      if w.revision is distinct from (data->>'revision')::bigint then
        return jsonb_build_object('error','revision_conflict');
      end if;
      update qsol_private.workspaces set notes=data->>'notes', revision=revision+1
        where owner_id=actor returning revision into num;
      result := jsonb_build_object('revision',num);
    when 'room.join','room.leave' then
      update qsol_private.workspaces set joined=(action='room.join') where owner_id=actor;
    when 'room.post' then
      if not w.joined then raise insufficient_privilege; end if;
      if exists(select from qsol_private.messages where owner_id=actor
                and sent > clock_timestamp()-interval '5 seconds') then
        return jsonb_build_object('error','slow_down');
      end if;
      -- One room, one commit order for polling clients, 100 visible entries.
      perform pg_advisory_xact_lock(912003);
      insert into qsol_private.messages(owner_id,kind,body)
        values (actor,data->>'kind',data->>'body') returning id into num;
      delete from qsol_private.messages where id <= (
        select id from qsol_private.messages order by id desc offset 100 limit 1);
      result := jsonb_build_object('id',num::text);
    when 'room.remove' then
      if not w.joined then raise insufficient_privilege; end if;
      delete from qsol_private.messages where id=(data->>'id')::bigint and (owner_id=actor or op);
      if not found then return jsonb_build_object('error','not_found'); end if;
    when 'record.read','record.delete' then
      select jsonb_build_object('details',details) into result from qsol_private.records
        where owner_id=actor and id=(data->>'id')::uuid;
      if not found then return jsonb_build_object('error','not_found'); end if;
      if action='record.delete' then
        delete from qsol_private.records where owner_id=actor and id=(data->>'id')::uuid;
        result := '{}';
      end if;
    when 'ark.put' then
      doc := decode(data->>'payload','base64');
      select * into ark from qsol_private.arks where owner_id=actor and ref=data->>'ref';
      if found then
        if ark.payload is distinct from doc then
          return jsonb_build_object('error','archive_conflict');
        end if;
      else
        select count(*),coalesce(sum(octet_length(payload)),0) into num,used
          from qsol_private.arks where owner_id=actor;
        if num>=32 or used+octet_length(doc)>8388608 then
          return jsonb_build_object('error','archive_limit');
        end if;
        insert into qsol_private.arks(owner_id,ref,head,payload)
          values (actor,data->>'ref',data->>'head',doc) returning * into ark;
      end if;
      result := jsonb_build_object('sha256',ark.digest,'ref',ark.ref,'head',ark.head);
    when 'ark.get' then
      select * into ark from qsol_private.arks where owner_id=actor and ref=data->>'ref';
      if not found then return jsonb_build_object('error','not_found'); end if;
      result := jsonb_build_object('sha256',ark.digest,'payload',encode(ark.payload,'base64'),
                                  'head',ark.head,'ref',ark.ref);
    when 'start' then
      verb := data->>'operation';
      if verb not in ('edge.agent','edge.snapshot','edge.oracle.query',
                      'ark.import','ark.checkpoint','ark.restore','ark.export') then
        raise invalid_parameter_value;
      end if;
      if data->>'save'='true' and (select count(*) from qsol_private.records
          where owner_id=actor)>=20 then return jsonb_build_object('error','record_limit'); end if;
      state := 'started';
    when 'finish' then
      trace_id := (data->>'trace')::uuid;
      select operation into strict verb from qsol_private.history
        where owner_id=actor and trace=trace_id and outcome='started';
      state := data->>'outcome';
      if state='started' then raise invalid_parameter_value; end if;
      if data ? 'details' and state in ('ok','partial') then
        if (select count(*) from qsol_private.records where owner_id=actor)>=20 then
          state := 'error';
          result := jsonb_build_object('error','record_limit');
        else
          insert into qsol_private.records(id,owner_id,kind,details)
            values(trace_id,actor,verb,data->'details');
        end if;
      end if;
    else raise invalid_parameter_value;
  end case;
  insert into qsol_private.history(owner_id,trace,operation,outcome)
    values(actor,trace_id,verb,state);
  return result || jsonb_build_object('trace',trace_id);
end $$;
revoke all on function qsol_private.persist(text,jsonb) from public, anon, authenticated;
grant execute on function qsol_private.persist(text,jsonb) to authenticated;

create function public.qsol_persist(action text, data jsonb) returns jsonb
language sql security invoker set search_path = '' as $$
  select qsol_private.persist(action,data)
$$;
revoke all on function public.qsol_persist(text,jsonb) from public, anon, authenticated;
grant execute on function public.qsol_persist(text,jsonb) to authenticated;
