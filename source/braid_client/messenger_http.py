"""Loopback-only desktop HTTP facade. No network authority is granted by the UI."""
from __future__ import annotations
import json
import ipaddress
import secrets
import threading
from http.server import ThreadingHTTPServer
from socketserver import TCPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs
from . import __version__
from .messenger import MessengerService, MAX_CARD_BYTES, private_write
from .server import HardenedBraidHTTPHandler
from .context_workflow import summarize_context, list_approved_peers

STATIC = Path(__file__).parent / 'static'


class MessengerHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    block_on_close = True
    daemon_threads = False

    def server_bind(self):
        # HTTPServer otherwise reverse-resolves even 127.0.0.1 via getfqdn().
        # A slow/offline resolver must not prevent this numeric local UI from
        # opening. Host and Origin checks continue to use the actual request.
        TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name, self.server_port = str(host), port

    def server_close(self):
        if hasattr(self, 'folio'):
            self.folio.stop.set()
        super().server_close()  # Drain local HTTP work before Folio releases its lock.
        if hasattr(self, 'folio'):
            self.folio.close()
        if hasattr(self, 'messenger'):
            self.messenger.close()


class MessengerHandler(HardenedBraidHTTPHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    @property
    def desk(self) -> MessengerService:
        return self.server.messenger

    def _same_origin(self):
        if not self._enforce_local_browser_context():
            return False
        origin = self.headers.get('Origin')
        if origin and origin != 'http://' + self.headers.get('Host', ''):
            self._json({'error':'ERR_SAME_ORIGIN_REQUIRED'}, 403)
            return False
        if self.headers.get('Sec-Fetch-Site') == 'cross-site':
            self._json({'error':'ERR_CROSS_SITE_REQUEST'}, 403)
            return False
        return True

    def _json(self, value, code=200):
        payload = json.dumps(value, ensure_ascii=True, allow_nan=False).encode()
        self._set_security_headers('application/json; charset=utf-8', code, content_length=len(payload))
        try:
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _get_receiver_automation(self):
        handler = self
        desk = self.desk
        class ChannelIntake:
            def __getattr__(self, name):
                return getattr(super(MessengerHandler, handler)._get_receiver_automation(), name)
            def process_bytes(self, payload, **source):
                from .mcp_core.protocol import BraidFrame
                frame = BraidFrame.from_bytes(payload)
                if "braid_channel_note" in (frame.manifest.get("extensions") or {}):
                    return desk.receive(payload, **source)
                return super(MessengerHandler, handler)._get_receiver_automation().process_bytes(payload, **source)
        return ChannelIntake()

    def do_GET(self):
        path = urlparse(self.path).path
        if not self._same_origin():
            return
        if path == '/folio' or path.startswith('/folio/'):
            return self.server.folio.handle(self)
        try:
            static = {'/':'messenger.html', '/index.html':'messenger.html',
                '/static/messenger.css':'messenger.css', '/static/messenger.js':'messenger.js',
                '/static/channels.js':'channels.js', '/static/channels.css':'channels.css',
                '/static/wan.js':'wan.js', '/static/wan.css':'wan.css',
                '/static/folio.js':'folio.js', '/static/folio.css':'folio.css'}
            static.update({'/static/workspace20.js':'workspace20.js', '/static/workspace20.css':'workspace20.css'})
            static['/static/memory-capsules.js'] = 'memory-capsules.js'
            static.update({'/static/observe.js':'observe.js','/static/observe.css':'observe.css'})
            static.update({'/drop':'drop.html', '/static/drop.html':'drop.html', '/static/drop.js':'drop.js', '/static/drop.css':'drop.css'})
            if path in static:
                name = static[path]
                content = (STATIC / name).read_text('utf-8').replace('__BRAID_VERSION__', __version__)
                mime = 'text/html' if name.endswith('.html') else ('text/css' if name.endswith('.css') else 'application/javascript')
                self._set_security_headers(mime + '; charset=utf-8')
                self.wfile.write(content.encode())
            elif path == '/api/messenger/state':
                self._json(self.desk.snapshot())
            elif path == '/api/messenger/approvals':
                self._json({'clients':self.desk.approval_clients(), 'contexts':self.desk.approval_contexts(),
                            'proposals':self.desk.approval_proposals()})
            elif path == '/api/messenger/connections':
                from .connections import connections_snapshot
                self._json(connections_snapshot(self.desk, getattr(self.server, 'folio', None)))
            elif path == '/api/messenger/job':
                self._json(self.desk.job(parse_qs(urlparse(self.path).query).get('id',[''])[0]))
            elif path == '/api/messenger/inference/status':
                self._json(self.desk.inference_status())
            elif path == '/api/messenger/inference/models':
                self._json(self.desk.inference_models(parse_qs(urlparse(self.path).query).get('backend',[None])[0]))
            elif path == '/api/messenger/card':
                self._json(self.desk.export_card())
            elif path == '/api/messenger/folio/identity':
                self._json(self.desk.folio_identity())
            elif path == '/api/messenger/folio/state':
                self._json({'identity':self.desk.folio_identity(),
                    'requests':self.desk.folio_requests(),
                    'contacts':[c['id'] for c in self.desk.contacts()]})
            elif path == '/favicon.ico':
                self._set_security_headers('image/x-icon', 204)
            elif path == '/advanced':
                self.path = '/'
                super().do_GET()
            else:
                super().do_GET()
        except Exception as exc:
            self._json({'error':exc.__class__.__name__, 'message':str(exc)[:600]}, 400)

    def do_POST(self):
        path = urlparse(self.path).path
        if path in ('/api/mcp/invoke', '/api/mcp/tools'):
            return self._mcp_bridge(path)
        if path == '/folio' or path.startswith('/folio/'):
            if self._same_origin():
                return self.server.folio.handle(self)
            return
        if not path.startswith('/api/messenger/'):
            return super().do_POST()
        if not self._same_origin():
            return
        if not secrets.compare_digest(self.headers.get('X-Braid-CSRF',''), self.desk.csrf):
            self._json({'error':'ERR_SESSION_TOKEN_REQUIRED', 'message':'Reload Braid to refresh this local session.'}, 403)
            return
        try:
            length = int(self.headers.get('Content-Length','-1'))
            maximum = (3_100_000 if path in ('/api/messenger/observe/receipt','/api/messenger/observe/folio') else
                       11_200_000 if path == '/api/messenger/drop' else
                       MAX_CARD_BYTES if path == '/api/messenger/inspect-card' else
                       1_050_000 if path == '/api/messenger/memory' else 102400)
            if length < 0 or length > maximum:
                self._json({'error':'ERR_BODY_LIMIT'}, 413)
                return
            if self.headers.get_content_type() != 'application/json':
                self._json({'error':'ERR_JSON_REQUIRED'}, 415)
                return
            raw_body = self.rfile.read(length)
            if path == '/api/messenger/wan':
                from .wan_protocol import strict_json
                data = strict_json(raw_body, limit=102400)
            else:
                data = json.loads(raw_body, parse_constant=lambda value: (_ for _ in ()).throw(ValueError('Nonfinite JSON')))
            if not isinstance(data, dict):
                raise ValueError('JSON object required.')
            service = self.desk
            if path == '/api/messenger/shutdown':
                service.closed = True
                private_write(service.home/'shutdown-requested.json', b'{"requested":true}')
                result = {'shutting_down':True, 'message':'Receiving will stop; unfinished sends remain unconfirmed, never auto-retried.'}
                threading.Thread(target=self.server.shutdown, daemon=True).start()
            elif service.closed:
                raise ValueError('Archangel is shutting down. No new operation accepted.')
            elif path == '/api/messenger/approval':
                action = data.get('action')
                confirmed = data.get('confirmed') is True
                if action == 'grant-client':
                    result = service.approval_grant_client(data.get('name'), data.get('tools'), data.get('channels'), data.get('rigs'), confirmed=confirmed)
                elif action == 'revoke-client':
                    result = service.approval_revoke_client(data.get('id'), confirmed=confirmed)
                elif action == 'grant-context':
                    result = service.approval_grant_context(data.get('client_id'), data.get('channel'), data.get('title'), data.get('text'), confirmed=confirmed)
                elif action == 'revoke-context':
                    result = service.approval_revoke_context(data.get('id'), confirmed=confirmed)
                elif action == 'review':
                    result = service.approval_review(data.get('id'), data.get('decision'), confirmed=confirmed)
                elif action == 'acknowledge':
                    result = service.approval_acknowledge(data.get('id'), confirmed=confirmed)
                elif action == 'archive':
                    result = service.approval_archive(data.get('id'), archived=data.get('archived') is not False, confirmed=confirmed)
                elif action == 'history':
                    result = service.approval_history(limit=data.get('limit',100), before=data.get('before'))
                elif action == 'send':
                    result = service.submit('Sending reviewed proposal', lambda: service.approval_send(data.get('id'), confirmed=confirmed))
                else:
                    raise ValueError('Unknown approval action.')
            elif path == '/api/messenger/address':
                result = service.update_address(str(data.get('host','')))
            elif path == '/api/messenger/inference/settings':
                result = service.save_inference_settings(data)
            elif path == '/api/messenger/chat/stream':
                return self._stream_chat(data)
            elif path == '/api/messenger/settings':
                result = service.save_settings(data)
            elif path == '/api/messenger/prepare':
                result = service.submit('Preparing local route', service.prepare)
            elif path == '/api/messenger/inspect-card':
                result = service.submit('Checking rig card', lambda: service.inspect_card(data.get('card')))
            elif path == '/api/messenger/approve-card':
                result = service.approve_card(str(data.get('inspection_id','')), str(data.get('fingerprint','')), data.get('confirmed'))
            elif path == '/api/messenger/remove-peer':
                result = service.remove_contact(str(data.get('peer','')))
            elif path == '/api/messenger/listen':
                result = service.start_listener() if data.get('enabled') is True else service.stop_listener()
            elif path == '/api/messenger/summary':
                result = service.submit('Summarizing locally', lambda: summarize_context(data.get('text'),
                    completion_model=service.settings.get('completion_model') or None))
            elif path == '/api/messenger/send':
                if not data.get('handoff_id'):
                    raise ValueError('A durable handoff identity is required. Reload Archangel before sending.')
                result = service.submit('Sharing state', lambda: service.send(str(data.get('peer','')),
                    data.get('text'), str(data.get('title') or 'Shared summary'), str(data.get('kind') or 'summary'), str(data.get('object_digest') or ''), str(data.get('handoff_id') or '')))
            elif path == '/api/messenger/message':
                result = service.message_action(str(data.get('id','')), str(data.get('action','')))
            elif path == '/api/messenger/draft':
                draft = data.get('draft')
                if draft is not None and (not isinstance(draft, dict) or len(json.dumps(draft).encode()) > 50000):
                    raise ValueError('Draft is too large.')
                service.set_value('draft', draft)
                result = {'saved':True}
            elif path == '/api/messenger/probe':
                result = service.submit('Checking approved rigs', service.probe)
            elif path == '/api/messenger/models':
                result = service.submit('Finding local models', service.models)
            elif path == '/api/messenger/wan':
                from .wan_protocol import strict_json
                data = strict_json(json.dumps(data), limit=102400)
                action = str(data.get('action', 'status'))
                if action in ('activate', 'peers', 'inspect-peer', 'publish-card', 'ask', 'check', 'check-query'):
                    result = service.submit('Away from home: ' + action, lambda: service.wan.action(action, data))
                else:
                    result = service.wan.action(action, data)
            elif path == '/api/messenger/relay':
                result = service.submit('Checking Managed Relay', lambda: list_approved_peers(probe=True))
            elif path == '/api/messenger/channel':
                action = str(data.get('action','list'))
                if action in ('publish','import-frame','export-reel','reconcile'):
                    result = service.submit('Channel: ' + action, lambda: service.channel_action(action, data))
                else:
                    result = service.channel_action(action, data)
            elif path == '/api/messenger/observe/receipt':
                from .observe_receipts import action as receipt_action
                result = receipt_action(service, data)
            elif path == '/api/messenger/observe/folio':
                result = self.server.folio.handoff({'kind':'observe', 'receipt':data['receipt']})
            elif path == '/api/messenger/observe/stream':
                return self._stream_observe(data)
            elif path == '/api/messenger/observe':
                from .observe import compare
                result = compare(service, data)
            elif path == '/api/messenger/drop':
                from .drop import drop_action
                result = drop_action(service, data)
            elif path == '/api/messenger/memory':
                result = service.memory_action(str(data.get('action', 'list')), data)
            elif path == '/api/messenger/chat':
                action = str(data.get('action','view'))
                result = service.submit('Chat: thinking locally', lambda: service.chat_action(action, data)) if action == 'turn' else service.chat_action(action, data)
            elif path == '/api/messenger/field':
                action = str(data.get('action','status'))
                result = service.submit('Shared field: ' + action, lambda: service.field_action(action, data))
            elif path == '/api/messenger/folio/draft':
                result = self.server.folio.handoff(data)
            elif path == '/api/messenger/folio/publication':
                result = service.folio_publication(data)
            elif path == '/api/messenger/folio/import-referral':
                result = service.folio_import_referral(data.get('referral'))
            elif path == '/api/messenger/folio/import-link':
                result = service.submit('Opening Folio invitation',lambda: service.folio_import_link(data))
            elif path == '/api/messenger/folio/readiness':
                result = service.folio_readiness(data)
            elif path == '/api/messenger/folio/request':
                result = service.submit('Sending Folio connection request', lambda: service.folio_send_request(data))
            elif path == '/api/messenger/folio/inbox':
                result = service.submit('Checking Folio requests', service.folio_refresh_inbox)
            elif path == '/api/messenger/folio/decision':
                result = service.submit('Sending Folio decision', lambda: service.folio_decide(data))
            elif path == '/api/messenger/folio/status':
                result = service.submit('Checking Folio request', lambda: service.folio_check_request(str(data.get('request_id',''))))
            elif path == '/api/messenger/folio/share-card':
                result = service.submit('Sharing reviewed rig card', lambda: service.folio_share_card(
                    str(data.get('request_id','')), confirmed=data.get('confirmed') is True))
            elif path == '/api/messenger/folio/inspect-peer-card':
                result = service.submit('Inspecting peer rig card', lambda: service.folio_inspect_peer_card(
                    str(data.get('request_id',''))))
            elif path == '/api/messenger/folio/approve-peer-card':
                result = service.folio_approve_peer_card(
                    str(data.get('request_id','')), str(data.get('inspection_id','')),
                    str(data.get('fingerprint','')), data.get('confirmed') is True)
            else:
                self._json({'error':'ERR_UNKNOWN_ACTION'}, 404)
                return
            self._json(result)
        except Exception as exc:
            self._json({'error':exc.__class__.__name__, 'message':str(exc)[:600]}, 400)


    def _drain_rejected_mcp_body(self):
        # Closing with unread POST bytes can reset a valid 403 on Linux. Drain
        # only a bounded, unambiguous body; never parse it or grant authority.
        lengths = self.headers.get_all('Content-Length', [])
        if self.headers.get('Transfer-Encoding') or len(lengths) != 1:
            return
        raw = lengths[0]
        if len(raw) > 10 or not raw.isascii() or not raw.isdecimal():
            return
        length = int(raw)
        if not 0 < length <= 32768:
            return
        previous = self.connection.gettimeout()
        try:
            self.connection.settimeout(0.25)
            self.rfile.read(length)
        except (OSError, ValueError):
            pass
        finally:
            self.connection.settimeout(previous)

    def _mcp_error(self, value, code, *, drain_body=True):
        # Send denial before waiting for an incomplete unauthenticated body.
        self._json(value, code)
        try:
            self.wfile.flush()
        except OSError:
            pass
        if drain_body:
            self._drain_rejected_mcp_body()

    def _mcp_bridge(self, path):
        # This private desktop bridge is not an MCP HTTP transport. The separate
        # stdio process owns protocol framing; it never receives the UI capability.
        self.close_connection = True
        body_read = False
        try:
            if (not ipaddress.ip_address(self.client_address[0]).is_loopback
                    or self.headers.get('Origin') is not None
                    or self.headers.get('Sec-Fetch-Site') is not None):
                return self._mcp_error({'error':'MCP access denied.'}, 403)
            if not self._same_origin():
                self._drain_rejected_mcp_body()
                return
            authorization = self.headers.get('Authorization', '')
            if not authorization.startswith('Bearer '):
                raise PermissionError()
            token = authorization[7:]
            # Authenticate before reading any client-supplied body.
            allowed = self.desk.approval_allowed_tools(token)
            if self.desk.closed:
                return self._mcp_error({'error':'Local workspace is closing.'}, 503)
            length = int(self.headers.get('Content-Length', '-1'))
            if self.headers.get('Transfer-Encoding') or length < 0 or length > 32768:
                return self._mcp_error({'error':'Invalid request size.'}, 413)
            if self.headers.get_content_type() != 'application/json':
                return self._mcp_error({'error':'JSON required.'}, 415)
            from .wan_protocol import strict_json
            raw_body = self.rfile.read(length)
            body_read = True
            data = strict_json(raw_body, limit=32768)
            if not isinstance(data, dict):
                raise ValueError()
            if path == '/api/mcp/tools':
                if data:
                    raise ValueError()
                return self._json({'tools':allowed})
            if set(data) != {'tool','arguments'}:
                raise ValueError()
            return self._json(self.desk.approval_tool(token, data['tool'], data['arguments']))
        except PermissionError:
            return self._mcp_error({'error':'MCP access denied.'}, 403, drain_body=not body_read)
        except (ValueError, TypeError, KeyError):
            return self._mcp_error({'error':'Invalid or unavailable MCP request.'}, 400, drain_body=not body_read)
        except Exception:
            return self._mcp_error({'error':'Local MCP request failed.'}, 500, drain_body=not body_read)

    def _stream_observe(self, data):
        import select
        from .observe import compare
        from .observe_cancel import Cancellation, Cancelled
        self.close_connection = True
        self.connection.settimeout(30)
        self._set_security_headers('text/event-stream; charset=utf-8')
        cancel = Cancellation()
        done = threading.Event()

        def watch():
            # No further request bytes are expected on this one-shot connection.
            while not done.is_set():
                try:
                    if self.desk.closed or select.select([self.connection], [], [], .15)[0]:
                        cancel.cancel()
                        return
                except (ValueError, OSError):
                    cancel.cancel()
                    return

        def event(name, value):
            cancel.check()
            payload = json.dumps(value, ensure_ascii=True, allow_nan=False)
            self.wfile.write(f'event: {name}\ndata: {payload}\n\n'.encode())
            self.wfile.flush()

        listener = threading.Thread(target=watch, daemon=True)
        listener.start()
        try:
            result = compare(self.desk, data, emit=event, cancel=cancel)
            event('result', result)
        except (Cancelled, BrokenPipeError, ConnectionResetError):
            cancel.cancel()
        except Exception as exc:
            try:
                event('error', {'error': str(exc)[:600]})
            except (Cancelled, OSError):
                cancel.cancel()
        finally:
            done.set()
            listener.join(timeout=.4)

    def _stream_chat(self, data):
        # The normal facade has already enforced loopback, origin, CSRF and size.
        self.close_connection = True
        self.connection.settimeout(30)
        self._set_security_headers('text/event-stream; charset=utf-8')
        def event(name, value):
            payload = ('event: '+name+'\ndata: '+json.dumps(value,ensure_ascii=True,allow_nan=False)+'\n\n').encode('utf-8')
            self.wfile.write(payload)
            self.wfile.flush()
        try:
            event('status', {'message':'Preparing your conversation.'})
            turn = self.desk.chat_turn(data, on_token=lambda text:event('token',{'text':text}),
                                      on_status=lambda value:event('status',value))
            event('result', {'turn':turn})
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            # Inference callbacks fail closed and the durable turn is marked error.
            return
        except Exception as exc:
            try:
                event('error', {'error':str(exc)[:600]})
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                pass


def create_messenger_server(address, signing_key, inbox):
    service = MessengerService(signing_key, inbox)
    try:
        server = MessengerHTTPServer(address, MessengerHandler)
        server.messenger = service
        from folio.integration import FolioSurface
        server.folio = FolioSurface(service, server.server_port)
        return server
    except Exception:
        if 'server' in locals():
            server.server_close()
        else:
            service.close()
        raise
