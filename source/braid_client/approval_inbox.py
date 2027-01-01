"""Local human review boundary for narrowly scoped, opt-in MCP requests.

MCP callers can enqueue untrusted text. Only the local, CSRF-protected human
facade may grant access, approve a draft, or explicitly send an approved handoff.
No method reachable through ``approval_tool`` publishes, executes, or sends.
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
import uuid

from .channel_protocol import canonical, text_label
from .context_workflow import validate_context_text

APPROVAL_TOOLS = (
    'discover_authorized', 'read_permitted_context', 'propose_note',
    'propose_handoff', 'request_status',
)
_ID = re.compile(r'^[0-9a-f]{32}$')
_TARGET = re.compile(r'^[0-9a-f]{64}$')
_KEY = re.compile(r'^[A-Za-z0-9_-]{1,80}$')
_ACTIVE_SQL = "('awaiting_approval','approved','preparing_draft','sending','outcome_unknown')"


def _confirmed(value):
    if value is not True:
        raise ValueError('Explicit human confirmation is required.')


def _identifier(value, pattern=_ID):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError('Invalid identifier.')
    return value


class ApprovalInboxMixin:
    def _init_approval_inbox(self):
        with self._db() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS ap20_clients (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL,
                    token_hash TEXT NOT NULL UNIQUE, tools TEXT NOT NULL,
                    channels TEXT NOT NULL, rigs TEXT NOT NULL,
                    created REAL NOT NULL, revoked INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS ap20_context (
                    id TEXT PRIMARY KEY, client TEXT NOT NULL,
                    channel TEXT NOT NULL, title TEXT NOT NULL, text TEXT NOT NULL,
                    created REAL NOT NULL, revoked INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS ap20_requests (
                    id TEXT PRIMARY KEY, client TEXT NOT NULL, request_key TEXT NOT NULL,
                    material_hash TEXT NOT NULL, kind TEXT NOT NULL, target TEXT NOT NULL,
                    title TEXT NOT NULL, text TEXT NOT NULL, state TEXT NOT NULL,
                    created REAL NOT NULL, updated REAL NOT NULL,
                    note_id TEXT NOT NULL DEFAULT '', delivery TEXT NOT NULL DEFAULT '{}',
                    UNIQUE(client, request_key));
                CREATE TABLE IF NOT EXISTS ap20_audit (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, request TEXT NOT NULL,
                    client TEXT NOT NULL, actor TEXT NOT NULL,
                    event TEXT NOT NULL, at REAL NOT NULL);
                CREATE TRIGGER IF NOT EXISTS ap20_audit_no_update
                    BEFORE UPDATE ON ap20_audit BEGIN
                    SELECT RAISE(ABORT, 'Audit events are append-only'); END;
                CREATE TRIGGER IF NOT EXISTS ap20_audit_no_delete
                    BEFORE DELETE ON ap20_audit BEGIN
                    SELECT RAISE(ABORT, 'Audit events are append-only'); END;
            ''')
            columns = {row['name'] for row in db.execute('PRAGMA table_info(ap20_requests)')}
            for column in ('acknowledged', 'archived'):
                if column not in columns:
                    db.execute('ALTER TABLE ap20_requests ADD COLUMN ' + column + ' INTEGER NOT NULL DEFAULT 0')
            # A process restart cannot establish whether an interrupted send arrived.
            for row in db.execute("SELECT id,client FROM ap20_requests WHERE state IN ('sending','preparing_draft')").fetchall():
                db.execute("UPDATE ap20_requests SET state='outcome_unknown',updated=? WHERE id=?", (time.time(), row['id']))
                self._approval_event(db, row['id'], row['client'], 'local_system', 'outcome_unknown')

    def _approval_event(self, db, request, client, actor, event):
        # Deliberately omit tokens, proposed text, paths, and arbitrary agent output.
        db.execute('INSERT INTO ap20_audit(request,client,actor,event,at) VALUES (?,?,?,?,?)',
                   (request, client, actor, event, time.time()))

    def _approval_client(self, token, db=None):
        if not isinstance(token, str) or not 32 <= len(token) <= 256:
            raise PermissionError('MCP access denied.')
        digest = hashlib.sha256(token.encode('utf-8')).hexdigest()
        if db is None:
            with self._db() as connection:
                return self._approval_client(token, connection)
        row = db.execute('SELECT * FROM ap20_clients WHERE token_hash=? AND revoked=0', (digest,)).fetchone()
        if not row:
            raise PermissionError('MCP access denied.')
        return self._approval_public_client(row)

    @staticmethod
    def _approval_public_client(row):
        return {k: json.loads(row[k]) if k in ('tools', 'channels', 'rigs') else bool(row[k]) if k == 'revoked' else row[k]
                for k in ('id', 'name', 'tools', 'channels', 'rigs', 'created', 'revoked')}

    def approval_clients(self):
        with self._db() as db:
            return [self._approval_public_client(row) for row in db.execute('SELECT * FROM ap20_clients ORDER BY created DESC')]

    def _approval_live_channels(self):
        return {c['id']: c for c in self.channel_list()
                if not c['policy'].get('archived') and not c['policy'].get('paused')}

    def _approval_live_rigs(self):
        return {c['id']: c for c in self.contacts() if not c.get('folio_only')}

    def approval_grant_client(self, name, tools=None, channels=None, rigs=None, *, confirmed=False):
        _confirmed(confirmed)
        name = text_label(name, 80)
        values = [tools if tools is not None else [], channels if channels is not None else [], rigs if rigs is not None else []]
        for value in values:
            if not isinstance(value, list) or len(value) > 64 or any(not isinstance(x, str) for x in value) or len(set(value)) != len(value):
                raise ValueError('Grants must be explicit, bounded lists without duplicates.')
        tools, channels, rigs = values
        if set(tools) - set(APPROVAL_TOOLS):
            raise ValueError('Unknown MCP tool; wildcard grants are not supported.')
        if set(channels) - set(self._approval_live_channels()) or set(rigs) - set(self._approval_live_rigs()):
            raise ValueError('Choose existing active Channels and approved rigs.')
        token, ident = secrets.token_urlsafe(48), uuid.uuid4().hex
        with self.lock, self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT COUNT(*) FROM ap20_clients WHERE revoked=0').fetchone()[0] >= 64:
                raise ValueError('Active MCP client limit reached.')
            db.execute('INSERT INTO ap20_clients VALUES (?,?,?,?,?,?,?,0)',
                       (ident, name, hashlib.sha256(token.encode()).hexdigest(), json.dumps(tools), json.dumps(channels), json.dumps(rigs), time.time()))
            self._approval_event(db, '', ident, 'human', 'client_granted')
        return {'client': next(c for c in self.approval_clients() if c['id'] == ident), 'token': token}

    def approval_revoke_client(self, ident, *, confirmed=False):
        _confirmed(confirmed)
        _identifier(ident)
        with self.lock, self._db() as db:
            if db.execute('UPDATE ap20_clients SET revoked=1 WHERE id=? AND revoked=0', (ident,)).rowcount:
                revoked_contexts = db.execute('UPDATE ap20_context SET revoked=1 WHERE client=? AND revoked=0', (ident,)).rowcount
                self._approval_event(db, '', ident, 'human', 'client_revoked')
                if revoked_contexts:
                    self._approval_event(db, '', ident, 'human', 'client_context_revoked')
        return {'revoked': True, 'id': ident}

    def approval_allowed_tools(self, token):
        return self._approval_client(token)['tools']

    def approval_grant_context(self, client_id, channel, title, text, *, confirmed=False):
        _confirmed(confirmed)
        _identifier(client_id)
        _identifier(channel, _TARGET)
        title, text = text_label(title, 80), validate_context_text(text, field='explicit MCP context')
        with self.lock, self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            client = db.execute('SELECT * FROM ap20_clients WHERE id=? AND revoked=0', (client_id,)).fetchone()
            if not client or channel not in json.loads(client['channels']) or 'read_permitted_context' not in json.loads(client['tools']):
                raise ValueError('Client has no context grant for this Channel.')
            if channel not in self._approval_live_channels():
                raise ValueError('This Channel is unavailable.')
            if db.execute('SELECT COUNT(*) FROM ap20_context WHERE client=? AND revoked=0', (client_id,)).fetchone()[0] >= 128:
                raise ValueError('Context grant limit reached.')
            ident = uuid.uuid4().hex
            db.execute('INSERT INTO ap20_context VALUES (?,?,?,?,?,?,0)', (ident, client_id, channel, title, text, time.time()))
            self._approval_event(db, '', client_id, 'human', 'context_granted')
        return {'id': ident, 'client_id': client_id, 'channel_id': channel, 'title': title}

    def approval_revoke_context(self, ident, *, confirmed=False):
        _confirmed(confirmed)
        _identifier(ident)
        with self.lock, self._db() as db:
            row = db.execute('SELECT * FROM ap20_context WHERE id=?', (ident,)).fetchone()
            if row and not row['revoked']:
                db.execute('UPDATE ap20_context SET revoked=1 WHERE id=?', (ident,))
                self._approval_event(db, '', row['client'], 'human', 'context_revoked')
        return {'revoked': True, 'id': ident}

    def approval_contexts(self):
        with self._db() as db:
            return [{'id': r['id'], 'client_id': r['client'], 'channel_id': r['channel'], 'title': r['title'], 'revoked': bool(r['revoked'])}
                    for r in db.execute('SELECT * FROM ap20_context ORDER BY created DESC')]

    def approval_tool(self, token, name, arguments):
        if not isinstance(arguments, dict) or not isinstance(name, str):
            raise ValueError('Invalid tool invocation.')
        with self.lock:
            client = self._approval_client(token)
            if name not in client['tools'] or name not in APPROVAL_TOOLS:
                raise PermissionError('MCP access denied.')
            required = {'discover_authorized': set(), 'read_permitted_context': {'context_id'},
                        'propose_note': {'channel_id', 'text', 'request_key'},
                        'propose_handoff': {'rig_id', 'text', 'request_key'}, 'request_status': {'request_id'}}[name]
            optional = {'title'} if name in ('propose_note', 'propose_handoff') else set()
            if set(arguments) - required - optional or required - set(arguments):
                raise ValueError('Unexpected or missing tool arguments.')
            channels, rigs = self._approval_live_channels(), self._approval_live_rigs()
            if name == 'discover_authorized':
                with self._db() as db:
                    contexts = [{'id': r['id'], 'channel_id': r['channel'], 'title': r['title']}
                                for r in db.execute('SELECT * FROM ap20_context WHERE client=? AND revoked=0 ORDER BY id', (client['id'],))
                                if r['channel'] in client['channels'] and r['channel'] in channels]
                return {'local_rig': {'id': self.fingerprint, 'name': self.settings['name']},
                        'rigs': [{'id': i, 'name': rigs[i].get('name', 'Approved rig')} for i in client['rigs'] if i in rigs],
                        'channels': [{'id': i, 'name': channels[i]['descriptor']['name']} for i in client['channels'] if i in channels],
                        'contexts': contexts}
            if name == 'read_permitted_context':
                ident = _identifier(arguments['context_id'])
                with self._db() as db:
                    row = db.execute('SELECT * FROM ap20_context WHERE id=? AND client=? AND revoked=0', (ident, client['id'])).fetchone()
                    if not row or row['channel'] not in client['channels'] or row['channel'] not in channels:
                        raise PermissionError('MCP access denied.')
                    self._approval_event(db, '', client['id'], 'mcp_client', 'context_read')
                return {'id': row['id'], 'channel_id': row['channel'], 'title': row['title'], 'text': row['text'],
                        'provenance': {'source': 'human_selected_context', 'rig_id': self.fingerprint}}
            if name == 'request_status':
                ident = _identifier(arguments['request_id'])
                with self._db() as db:
                    row = db.execute('SELECT * FROM ap20_requests WHERE id=? AND client=?', (ident, client['id'])).fetchone()
                    if not row:
                        raise PermissionError('MCP access denied.')
                    return self._approval_request(db, row, human=False)
            kind = 'note' if name == 'propose_note' else 'handoff'
            target = _identifier(arguments['channel_id' if kind == 'note' else 'rig_id'], _TARGET)
            if target not in client['channels' if kind == 'note' else 'rigs'] or target not in (channels if kind == 'note' else rigs):
                raise PermissionError('MCP access denied.')
            text = validate_context_text(arguments['text'], field='untrusted MCP proposal')
            title = text_label(arguments.get('title') or ('Proposed note' if kind == 'note' else 'Proposed handoff'), 80)
            key = _identifier(arguments['request_key'], _KEY)
            material_hash = hashlib.sha256(canonical([kind, target, title, text])).hexdigest()
            with self._db() as db:
                db.execute('BEGIN IMMEDIATE')
                # Recheck inside the write transaction, including concurrent revocation.
                self._approval_client(token, db)
                row = db.execute('SELECT * FROM ap20_requests WHERE client=? AND request_key=?', (client['id'], key)).fetchone()
                if row:
                    if row['material_hash'] != material_hash:
                        raise ValueError('Request key already binds different content.')
                    return self._approval_request(db, row, human=False)
                if (db.execute('SELECT COUNT(*) FROM ap20_requests').fetchone()[0] >= 5000
                        or db.execute('SELECT COUNT(*) FROM ap20_requests WHERE archived=0 AND acknowledged=0 AND state IN ' + _ACTIVE_SQL).fetchone()[0] >= 500
                        or db.execute("SELECT COUNT(*) FROM ap20_requests WHERE client=? AND state='awaiting_approval'", (client['id'],)).fetchone()[0] >= 100):
                    raise ValueError('Review inbox limit reached.')
                ident, now = uuid.uuid4().hex, time.time()
                db.execute('INSERT INTO ap20_requests(id,client,request_key,material_hash,kind,target,title,text,state,created,updated) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                           (ident, client['id'], key, material_hash, kind, target, title, text, 'awaiting_approval', now, now))
                self._approval_event(db, ident, client['id'], 'mcp_client', 'proposed')
                self._approval_event(db, ident, client['id'], 'local_system', 'awaiting_approval')
                row = db.execute('SELECT * FROM ap20_requests WHERE id=?', (ident,)).fetchone()
                return self._approval_request(db, row, human=False)

    def _approval_request(self, db, row, *, human):
        client = db.execute('SELECT name,revoked FROM ap20_clients WHERE id=?', (row['client'],)).fetchone()
        events = [dict(r) for r in db.execute('SELECT seq,actor,event,at FROM ap20_audit WHERE request=? ORDER BY seq', (row['id'],))]
        result = {k: row[k] for k in ('id', 'kind', 'target', 'title', 'state', 'created', 'updated', 'note_id')}
        result.update(approval_state=row['state'], acknowledged=bool(row['acknowledged']), archived=bool(row['archived']))
        result.update(events=events, delivery=json.loads(row['delivery']),
                      provenance={'source': 'mcp_client', 'client_id': row['client'], 'client_name': client['name'],
                                  'client_revoked': bool(client['revoked']), 'rig_id': self.fingerprint,
                                  'identity_assurance': 'locally_registered_label_only',
                                  'model_identity': 'unverified', 'agent_identity': 'unverified',
                                  'content_trust': 'untrusted_external_output'})
        if human:
            result['text'] = row['text']
        # Only actual persisted events. Absence means unobserved, never success.
        labels = {'proposed': 'Proposed', 'awaiting_approval': 'Awaiting approval'}
        if row['kind'] == 'note':
            labels['draft_created'] = 'Local draft'
            note = db.execute('SELECT state FROM c6_notes WHERE id=?', (row['note_id'],)).fetchone() if row['note_id'] else None
            result['note_state'] = note['state'] if note else None
            if row['state'] == 'approved_draft' and note:
                result['state'] = {'discarded':'draft_discarded', 'local':'note_local', 'shared':'note_shared',
                                   'attention':'note_attention', 'sending':'note_sending'}.get(note['state'], 'approved_draft')
        else:
            labels.update(sent='Sent', received='Received', accepted='Accepted', available_to_chat='Available to chat')
        result['handoff_steps'] = [{'label': name, 'observed': any(e['event'] == code for e in events)} for code, name in labels.items()]
        return result

    def approval_proposals(self):
        with self._db() as db:
            # Keep all bounded actionable requests visible even after a long
            # terminal history. Completed drafts remain in their Channel too.
            rows = db.execute('SELECT * FROM ap20_requests ORDER BY CASE WHEN archived=0 AND acknowledged=0 AND state IN ' + _ACTIVE_SQL + ' THEN 0 WHEN archived=0 THEN 1 ELSE 2 END, created DESC LIMIT 500')
            return [self._approval_request(db, row, human=True) for row in rows]

    def approval_history(self, *, limit=100, before=None):
        """Page retained completed/archived records without bloating live snapshots."""
        if type(limit) is not int or not 1 <= limit <= 200:
            raise ValueError('Choose a history page size from 1 through 200.')
        if before is not None and (type(before) is not int or not 1 <= before <= 9223372036854775807):
            raise ValueError('Invalid history cursor.')
        with self._db() as db:
            query = 'SELECT rowid AS history_cursor,* FROM ap20_requests WHERE (archived=1 OR acknowledged=1 OR state NOT IN ' + _ACTIVE_SQL + ')'
            args = []
            if before is not None:
                query += ' AND rowid<?'
                args.append(before)
            rows = db.execute(query + ' ORDER BY rowid DESC LIMIT ?', [*args, limit + 1]).fetchall()
            return {'proposals':[self._approval_request(db, row, human=True) for row in rows[:limit]],
                    'next_cursor':rows[limit - 1]['history_cursor'] if len(rows) > limit else None}

    def approval_review(self, ident, decision, *, confirmed=False):
        _confirmed(confirmed)
        _identifier(ident)
        if decision not in ('approve', 'reject'):
            raise ValueError('Choose approve or reject.')
        with self.lock:
            with self._db() as db:
                db.execute('BEGIN IMMEDIATE')
                row = db.execute('SELECT * FROM ap20_requests WHERE id=?', (ident,)).fetchone()
                if not row:
                    raise ValueError('Request not found.')
                if row['state'] != 'awaiting_approval':
                    if decision == 'reject' and row['kind'] == 'handoff' and row['state'] == 'approved':
                        db.execute("UPDATE ap20_requests SET state='cancelled',updated=? WHERE id=?", (time.time(), ident))
                        self._approval_event(db, ident, row['client'], 'human', 'cancelled')
                        return self._approval_request(db, db.execute('SELECT * FROM ap20_requests WHERE id=?', (ident,)).fetchone(), human=True)
                    if decision == 'reject' and row['state'] in ('rejected', 'cancelled') or decision == 'approve' and row['state'] in ('approved', 'approved_draft'):
                        return self._approval_request(db, row, human=True)
                    raise ValueError('Request is no longer awaiting approval.')
                if decision == 'approve':
                    client = db.execute('SELECT * FROM ap20_clients WHERE id=? AND revoked=0', (row['client'],)).fetchone()
                    tool = 'propose_note' if row['kind'] == 'note' else 'propose_handoff'
                    if not client or tool not in json.loads(client['tools']) or row['target'] not in json.loads(client['channels' if row['kind'] == 'note' else 'rigs']):
                        raise ValueError('Client permission was revoked. Reject this request or create a new grant.')
                    if row['target'] not in (self._approval_live_channels() if row['kind'] == 'note' else self._approval_live_rigs()):
                        raise ValueError('Destination permission is no longer available.')
                state = 'rejected' if decision == 'reject' else 'preparing_draft' if row['kind'] == 'note' else 'approved'
                db.execute('UPDATE ap20_requests SET state=?,updated=? WHERE id=?', (state, time.time(), ident))
                self._approval_event(db, ident, row['client'], 'human', 'rejected' if decision == 'reject' else 'approved')
            if state == 'preparing_draft':
                try:
                    note = self.new_note(row['target'], row['text'], row['title'], note_id=ident)
                    self._save_note_result(note['id'], 'draft', {**note['payload'], 'requires_review':True})
                except Exception:
                    with self._db() as db:
                        db.execute("UPDATE ap20_requests SET state='draft_failed',updated=? WHERE id=?", (time.time(), ident))
                        self._approval_event(db, ident, row['client'], 'local_system', 'draft_failed')
                    raise ValueError('Local draft could not be created. Inspect this Channel before proposing again.') from None
                with self._db() as db:
                    db.execute("UPDATE ap20_requests SET state='approved_draft',note_id=?,updated=? WHERE id=?", (note['id'], time.time(), ident))
                    self._approval_event(db, ident, row['client'], 'local_system', 'draft_created')
            with self._db() as db:
                return self._approval_request(db, db.execute('SELECT * FROM ap20_requests WHERE id=?', (ident,)).fetchone(), human=True)

    def approval_acknowledge(self, ident, *, confirmed=False):
        """Acknowledge an outcome without rewriting evidence or enabling retry."""
        _confirmed(confirmed)
        _identifier(ident)
        with self.lock, self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM ap20_requests WHERE id=?', (ident,)).fetchone()
            actual = self._approval_request(db, row, human=True) if row else None
            if not actual or actual['state'] not in ('outcome_unknown', 'failed', 'draft_failed', 'delivery_rejected', 'note_attention'):
                raise ValueError('Only an observed failure or unconfirmed outcome may be acknowledged.')
            if not row['acknowledged']:
                db.execute('UPDATE ap20_requests SET acknowledged=1,archived=1,updated=? WHERE id=?', (time.time(), ident))
                self._approval_event(db, ident, row['client'], 'human', 'acknowledged')
            return self._approval_request(db, db.execute('SELECT * FROM ap20_requests WHERE id=?', (ident,)).fetchone(), human=True)

    def approval_archive(self, ident, *, archived=True, confirmed=False):
        """Hide/restore completed review records while retaining original outcomes."""
        _confirmed(confirmed)
        _identifier(ident)
        if type(archived) is not bool:
            raise ValueError('Archive choice must be boolean.')
        with self.lock, self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM ap20_requests WHERE id=?', (ident,)).fetchone()
            if not row:
                raise ValueError('Request not found.')
            effective = self._approval_request(db, row, human=True)['state']
            if archived and (effective in ('awaiting_approval', 'approved', 'preparing_draft', 'sending', 'note_sending')
                             or effective in ('outcome_unknown', 'note_attention') and not row['acknowledged']):
                raise ValueError('Resolve or acknowledge this request before archiving it.')
            if bool(row['archived']) != archived:
                db.execute('UPDATE ap20_requests SET archived=?,updated=? WHERE id=?', (int(archived), time.time(), ident))
                self._approval_event(db, ident, row['client'], 'human', 'archived' if archived else 'restored')
            return self._approval_request(db, db.execute('SELECT * FROM ap20_requests WHERE id=?', (ident,)).fetchone(), human=True)

    def approval_send(self, ident, *, confirmed=False):
        """Separate local-human action. Approval alone never invokes transport."""
        _confirmed(confirmed)
        _identifier(ident)
        with self.lock:
            with self._db() as db:
                db.execute('BEGIN IMMEDIATE')
                row = db.execute('SELECT * FROM ap20_requests WHERE id=?', (ident,)).fetchone()
                if not row or row['kind'] != 'handoff' or row['state'] != 'approved':
                    raise ValueError('Only a newly approved handoff can be explicitly sent. No resend was started.')
                client = db.execute('SELECT * FROM ap20_clients WHERE id=? AND revoked=0', (row['client'],)).fetchone()
                if not client or row['target'] not in json.loads(client['rigs']) or row['target'] not in self._approval_live_rigs():
                    raise ValueError('Destination or client permission was revoked. Nothing was sent.')
                db.execute("UPDATE ap20_requests SET state='sending',updated=? WHERE id=?", (time.time(), ident))
                self._approval_event(db, ident, row['client'], 'human', 'send_requested')
        try:
            result = self.send(row['target'], row['text'], row['title'], handoff_id='mcp-' + ident)
        except Exception:
            # Recover our durable delivery record if available. A recorded
            # preparation failure is definitive; absence remains ambiguous.
            result = {'stage': 'outcome_unknown'}
            try:
                recorded = next((d for d in self.delivery_states('mcp-' + ident) if d['peer'] == row['target']), None)
                if recorded:
                    result = {**recorded['result'], 'stage': recorded['stage'], 'message_id': recorded['message_id']}
            except Exception:
                pass
        stage = result.get('stage', 'outcome_unknown')
        receipt = result.get('receipt') if isinstance(result.get('receipt'), dict) else {}
        # The existing signed-transfer receipt classifier remains authoritative;
        # contradictory/rejected receipts cannot be promoted by one true flag.
        committed = stage in ('accepted', 'indexed') and receipt.get('phase_b_committed') is True and receipt.get('accepted') is not False
        indexed = committed and stage == 'indexed'
        observed_received = committed or 'accepted' in receipt or 'stored' in receipt
        observed_sent = observed_received or receipt.get('transport_completed') is True or receipt.get('relay_stored') is True
        delivery = {'stage': stage, 'message_id': result.get('message_id', ''),
                    'receiver_committed': committed, 'receiver_indexed': committed and indexed,
                    'transport_confirmed': observed_sent,
                    'chat_availability': 'unobserved_receiver_permission'}
        state = 'delivery_rejected' if stage == 'rejected' else 'accepted' if committed else 'received' if observed_received else 'sent' if observed_sent else stage
        with self.lock, self._db() as db:
            db.execute('UPDATE ap20_requests SET state=?,delivery=?,updated=? WHERE id=?', (state, json.dumps(delivery), time.time(), ident))
            for event, observed in (('sent', observed_sent), ('received', observed_received), ('accepted', committed)):
                if observed:
                    self._approval_event(db, ident, row['client'], 'rig_receipt', event)
            self._approval_event(db, ident, row['client'], 'local_system', 'delivery_observed')
            return self._approval_request(db, db.execute('SELECT * FROM ap20_requests WHERE id=?', (ident,)).fetchone(), human=True)
