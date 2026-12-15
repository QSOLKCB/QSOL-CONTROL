"""Closed operations for confirmed accounts. The authenticated database actor owns every row."""
from __future__ import annotations

import base64
import json
import re
from subprocess import TimeoutExpired
from uuid import UUID

from deployment import world_ark
from deployment.supabase_auth import AccessDenied, AuthUnavailable

LIMITS = {"/v1/directory": 2048, "/v1/mcp/access": 256, "/v1/workspace": 52000, "/v1/room": 8192, "/v1/arks": 1400000}
ERRORS = {"not_listed": 409, "archive_conflict": 409, "revision_conflict": 409, "not_found": 404,
          "record_limit": 409, "archive_limit": 409, "slow_down": 429, "daily_limit": 429}


class Refused(Exception):
    def __init__(self, code, status=400):
        self.code = code
        self.status = status


def require(condition):
    if not condition:
        raise Refused("invalid_request")


def parse(raw):
    def unique(pairs):
        value = dict(pairs)
        require(len(value) == len(pairs))
        return value
    value = json.loads(raw.decode(), object_pairs_hook=unique, parse_constant=lambda _: require(False))
    require(type(value) is dict)
    return value


def cursor(value):
    return (isinstance(value, str) and re.fullmatch('[0-9]{1,19}', value)
            and int(value) < 2**63)


def revision(value):
    return type(value) is int and 0 <= value < 2**53


class Storage:
    def __init__(self, config, token, account):
        self.config = config
        self.token = token
        self.account = account

    def call(self, action, **data):
        response = self.config.auth.persist(self.token, action, data)
        if "error" in response:
            error = response["error"]
            if error not in ERRORS:
                raise AuthUnavailable
            raise Refused(error, ERRORS[error])
        return response

    def start(self, operation, save=False):
        value = self.call("start", operation=operation, save=save)
        trace = value.get("trace")
        if not isinstance(trace, str) or not re.fullmatch("[0-9a-f-]{36}", trace):
            raise AuthUnavailable
        return trace

    def finish(self, trace, outcome, details=None):
        fields = {} if details is None else {"details": details}
        if self.call("finish", trace=trace, outcome=outcome, **fields).get("trace") != trace:
            raise AuthUnavailable

    def execute(self, path, request):
        action = request.pop('action', None)
        require(type(action) is str)
        fields = set(request)
        if path == '/v1/directory':
            from deployment.first_contact import directory
            return directory(self, action, request)
        if path == '/v1/room':
            if action == 'post':
                require(fields == {'kind','body'} and request['kind'] in ('human','ai'))
                body = request['body']
                require(isinstance(body, str) and 1 <= len(body) <= 500 and body.strip()
                        and all(c.isprintable() or c == '\n' for c in body))
            elif action == 'remove':
                require(fields == {'id'} and cursor(request['id']))
            elif action == 'read' and fields:
                require(fields == {'after'} and cursor(request['after']))
            else:
                require(not fields and action in ('join','leave','read'))
            return self.call('room.' + action, **request)
        if path == '/v1/workspace':
            if action == 'read' and not fields:
                return self.call('workspace.read')
            if action == 'save':
                require(fields == {'notes','revision'} and revision(request['revision']))
                notes = request['notes']
                require(isinstance(notes, str) and len(notes.encode()) <= 8192 and '\0' not in notes)
                return self.call('workspace.save', **request)
            if action == 'history':
                require(not fields or (fields == {'before'} and cursor(request['before'])))
                return self.call('history.list', **request)
            if action in ('open','delete'):
                if not self.account.operator:
                    raise AccessDenied(403)
                require(fields == {'id'} and isinstance(request['id'], str)
                        and str(UUID(request['id'])) == request['id'])
                return self.call('record.read' if action == 'open' else 'record.delete', **request)
            raise Refused('invalid_request')
        require(path == '/v1/arks')
        if not self.account.operator:
            raise AccessDenied(403)
        if action == 'checkpoint':
            require(fields == {'revision'} and revision(request['revision']))
        elif action == 'import':
            require(fields == {'payload'} and isinstance(request['payload'], str))
        else:
            require(action in ('export','restore') and fields == {'ref'} and
                    isinstance(request['ref'], str) and re.fullmatch('world-ark:[a-f0-9]{64}', request['ref']))
        trace = self.start('ark.' + action)
        try:
            result = self.ark(action, request)
        except (TimeoutExpired, ValueError, OSError, KeyError, RecursionError):
            self.finish(trace, 'error')
            raise Refused('invalid_or_damaged_ark', 422) from None
        except (AuthUnavailable, Refused):
            self.finish(trace, 'error')
            raise
        self.finish(trace, 'ok')
        return result

    def ark(self, action, request):
        vendor = self.config.vendor_root
        if action in ('checkpoint', 'import'):
            if action == 'checkpoint':
                saved = self.call('workspace.read')
                if saved['revision'] != request['revision']:
                    raise Refused('revision_conflict',409)
                data = world_ark.encode({'notes': saved['notes'], 'revision': saved['revision']})
            else:
                data = base64.b64decode(request['payload'], validate=True)
            info, blob = world_ark.verify(vendor, data, checkpoint=action == 'checkpoint')
            stored = self.call('ark.put', ref=info['ark_ref'], head=info['recognized_head_ref'],
                               payload=base64.b64encode(blob).decode())
        else:
            stored = self.call('ark.get', ref=request['ref'])
            blob = base64.b64decode(stored['payload'].replace('\n', ''), validate=True)
            info, _ = world_ark.verify(vendor, blob)
            if info['ark_ref'] != request['ref']:
                raise ValueError()
            if action == 'export':
                info['payload'] = base64.b64encode(blob).decode()
        if (stored['sha256'] != info['sha256'] or stored['ref'] != info['ark_ref']
                or stored['head'] != info['recognized_head_ref']):
            raise ValueError()
        return info
