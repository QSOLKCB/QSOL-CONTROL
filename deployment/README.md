# Render edge — reviewed read-only phase

The optional Render edge is isolated in `deployment/`; **QSOL-CONTROL core,
NEXUS/FED/ORACLE donors, and the existing NEXUS GitHub Pages site remain unchanged**.
This deployment is a preview of read-only integration, **not** a production
multi-tenant, persistent, federated Council environment.

## Real integration

- **CONTROL:** authenticates a random per-process bearer using
  the existing `qsol-control-remote-gateway/1` implementation on **loopback**.
  Only `control.health` and `control.capabilities` are allowlisted.
  The unmodified CONTROL dispatcher, principal mapping, rate counter and audit
  execute on the local boundary for `POST /v1/agent`.
- **NEXUS:** a bounded local JSONL process is spawned only for
  `system.health` / `system.operations` by the existing
  `adapters/nexus.py` discovery validator. No Council execution is exposed.
- **FED:** the pinned Python SDK independently verifies its Phase 6 conformance
  fixture. This is **not** a live federation node, membership, signature or
  network interoperability claim.
- **ORACLE:** existing `adapters/oracle.py` verifies the pinned ledger and
  supports exact-subject read-only evidence queries. Unknown is preserved.
- **Provenance:** build-time `git fetch` pins exact 40-hex source commits for
  NEXUS, FED and ORACLE. The start path verifies commit and origin identities.
  No runtime GitHub fetches. Source provenance pinning is not authorship or
  semantic-truth certification.

## Operator access

The public GitHub Pages observatory links to the Render sign-in page. Its HTML never handles credentials or calls this API. The gateway serves its own sign-in page at `/` and operator workspace at `/operator`. Static assets and `/healthz` are public. The health check reports only edge readiness.

1. The sign-in page sends the password directly to the configured Supabase Auth endpoint over HTTPS. Only the publishable key is used. The page exchanges the access token at `POST /auth/session` with an empty JSON object and discards the refresh token.
2. Supabase's Data API verifies the bearer on each exchange, protected page load and API call. The argument-free `public.qsol_current_operator()` runs as the caller under RLS. It returns only the approved user's UUID. A private predicate checks the session belongs to that user, remains active, and belongs to an eligible confirmed account. The predicate needs definer rights solely to read the Auth tables. Neither editable metadata nor being signed in grants operator access.
3. The browser receives a random handle in a Secure, HttpOnly, SameSite=Strict, host-only cookie. Render holds the token in process memory for at most one hour. Expiry or a process restart requires a new sign-in. The browser sends no token to GitHub Pages or into local storage.
4. `POST /auth/logout` removes the handle before attempting Supabase local-scope sign-out. If revocation fails the UI reports it. Remove the UUID to cut off access on the next check. Login and logout take exactly `{}`. They and all cookie-authenticated POSTs require the exact HTTPS origin.

The three protected POSTs are `/v1/snapshot`, `/v1/oracle/query` and `/v1/agent`. Non-browser API clients can send a current Supabase access token in the Authorization Bearer header. Keep it out of command histories, URLs and logs. The former shared operator token has no fallback. A missing or invalid credential gets 401, an unapproved account gets 403, and an unavailable verifier gets 503. A signed-out visit to `/operator` returns to sign-in.

No CORS. No browser-selected destinations. Responses are no-store. The read-only gateway keeps the existing operation allowlist, loopback isolation, bounded concurrency and source verification. The outer audit identifies the verified operator UUID. CONTROL audits the internal service principal separately. The Supabase database contains the access list, no FED memberships, ledger data, Council votes or inference credentials.

## Configure a deployment

1. Apply the [operator migration](../supabase/migrations/20261215114618_qsol_operator_access.sql) once to the chosen Supabase project. Keep `qsol_private` outside exposed schemas. The public Data API must expose the invoker function. Enable email/password sign-in. For a dedicated project, consider turning off new sign-ups in Supabase. The gateway has no registration form.
2. Create and confirm the intended user in Authentication → Users. Verify their UUID independently. From the administrator SQL editor, replace the placeholder below with that UUID and check the returned row.

   ```sql
   insert into qsol_private.operators (user_id)
   select id from auth.users
   where id = '<verified-user-uuid>'::uuid and email_confirmed_at is not null
     and not is_anonymous and deleted_at is null
     and (banned_until is null or banned_until <= now())
   returning user_id;
   ```

   To revoke access, run `delete from qsol_private.operators where user_id = '<verified-user-uuid>'::uuid returning user_id` as an administrator. Never seed real operator identities in Git.

3. On the existing Render service save `SUPABASE_URL` (the exact hosted project URL without a trailing slash) and `SUPABASE_PUBLISHABLE_KEY` (the matching `sb_publishable_` key). No service key, database password or signing secret is needed. The Blueprint prompts for values on first creation only. Set them on an existing service before deployment. A missing or malformed setting prevents startup.
4. Verify CI and the exact reviewed revision. Deploy that revision from main on the Free service. Keep the managed hostname or set `QSOL_EDGE_PUBLIC_HOST` to the exact hostname. Confirm health, signed-out redirects and protected API denials. Sign in, inspect all components, query ORACLE and sign out. Check that reopening the operator page requires a new login.
5. If a deployment fails, preserve the allowlist and correct the configuration before retrying. Deploying the old version can reactivate the previous shared credential if its digest is still configured.

## Local checks

```sh
python3 -B -m unittest discover -s deployment -p 'test_*.py' -v
bun test ./deployment/test_operator.cjs
python3 -B tools/validate_control.py
python3 -B tools/validate_extensions.py
python3 -B -m deployment.pinned_sources   # explicitly downloads pinned public sources
python3 -B -m deployment.pinned_sources --verify
python3 -B -m deployment.edge --probe
```

To validate the Blueprint itself, run the Render CLI:

```sh
render blueprints validate render.yaml
```

The GitHub workflow runs focused adversarial HTTP tests and the real
read-only donor probe. Full CONTROL release CI remains separate.

## Operational boundaries and residual risk

- This Free Render instance has an **ephemeral filesystem**. CONTROL audit
  files and all process state are lost on restart/redeploy/idle spin-down.
  Hence it does **not** meet the durable-audit requirements of a production
  multi-user deployment, even though the reference gateway records
  per-request audit while the process runs.
- Free instances have monthly bandwidth/build limits and cold starts.
  Avoid paid plans or disks without a separate budget decision.
- The gateway does not allow public NEXUS `council.run`, FED peer transport,
  ORACLE ledger mutation, CONTROL File/Collection writes, replay execution,
  model inference, or provider credential enrollment.
- There is deliberately no untrusted forwarded-IP or shared proxy-socket IP
  quota. Only an approved operator UUID is charged the 35-request/minute
  per-process limit. Authentication failures cannot consume another operator's
  quota. Anonymous traffic is constrained only by bounded sockets/timeouts and
  Render's upstream controls; it may still cause denial of service.
- Process-local counters reset on restart. There is no distributed rate limit.
  Do not handle sensitive personal records or production operator workflows
  until stronger controls exist.
- Source pin verification compares **every tracked worktree blob** with its
  Git HEAD object identity, and rejects any extra file including ignored
  shadow modules or bytecode. Build/probe/runtime use Python `-B` to avoid
  writing `__pycache__` under pinned donor trees. The startup guard rejects
  drift rather than repairing it silently.
- The origin service delegates TLS to Render's managed edge and accepts only
  HTTPS-originated requests as indicated by Render's forwarding header; it
  must not be made directly accessible on a raw host port.
- A valid hash, signed envelope, recorded event, evidence search, FED
  conformance result, or unanimous Council vote creates **no semantic authority**.

```text
READONLY_GATEWAY != PERSISTENT_WORLD
SDK_CONFORMANCE != LIVE_FEDERATION
AUTHENTICATED != AUTHORITATIVE
AUDIT_ON_EPHEMERAL_FS != DURABLE_AUDIT
SOURCE_PIN != SEMANTIC_TRUTH
```
