"""Read-only relationships from saved permissions and recorded observations.

Building this view performs no network probes, model discovery, publication or
permission changes. A configured relationship is never presented as live traffic.
"""
from __future__ import annotations

import time


def connections_snapshot(service, folio=None):
    nodes, edges = [], []
    local = 'rig:' + service.fingerprint

    def node(ident, kind, name, status, **facts):
        nodes.append(dict(id=ident, kind=kind, name=name, status=status, **facts))

    def edge(source, target, relation, **facts):
        edges.append(dict(source=source, target=target, relation=relation, **facts))

    node(local, 'rig', service.settings['name'], 'This rig', listener_running=service.listener is not None)
    for peer in service.contacts():
        ident = 'rig:' + peer['id']
        observed = service.probe_cache.get(peer['id'], {})
        checked = observed.get('checked')
        status = 'Approved · unchecked'
        if checked is not None:
            status = 'Reachable at last check' if observed.get('reachable') else 'Unreachable at last check'
        node(ident, 'rig', peer.get('name', 'Approved rig'), status, checked_at=checked)
        edge(local, ident, 'Approved trust', observed_at=peer.get('approved_at'))

    channels = service.channel_list()
    known = {n['id'] for n in nodes}
    for channel in channels:
        ident = 'channel:' + channel['id']
        policy = channel['policy']
        status = 'Archived' if policy['archived'] else 'Sharing paused' if policy['paused'] else 'Local Channel'
        node(ident, 'channel', '#' + channel['descriptor']['name'], status,
             shared_context_allowed=bool(policy['use_in_chat']))
        edge(local, ident, 'Local Channel')
        for peer in policy['send_to']:
            if 'rig:' + peer in known:
                relation = 'Saved send scope · archived' if policy['archived'] else 'Saved send scope · paused' if policy['paused'] else 'Send permitted · manual review' if policy['mode'] != 'automatic_marked' else 'Marked-note rule permitted'
                edge(ident, 'rig:' + peer, relation)
        for peer in policy['receive_from']:
            if 'rig:' + peer in known:
                edge('rig:' + peer, ident, 'Saved receive scope · archived' if policy['archived'] else 'Receive permitted')

    # Selected inference settings are useful on a single rig. They are a
    # configuration fact, not evidence that the model/server is currently online.
    config = service.inference_status()
    for backend in ('ollama', 'openai'):
        model = config[backend]['model']
        if model:
            ident = 'model:' + backend
            status = 'Selected · availability unchecked' if backend == config['default_backend'] else 'Configured · availability unchecked'
            node(ident, 'model', model, status, backend=backend)
            edge(local, ident, 'Configured inference backend')

    known = {n['id'] for n in nodes}
    for client in service.approval_clients():
        ident = 'client:' + client['id']
        node(ident, 'mcp_client', client['name'], 'Revoked' if client['revoked'] else 'Authorized · session unobserved',
             tools=client['tools'], application_identity='Human-assigned label; application identity unverified')
        if client['revoked']:
            continue
        edge(ident, local, 'Scoped MCP grant')
        for channel in client['channels']:
            if 'channel:' + channel in known:
                edge(ident, 'channel:' + channel, 'Channel scope granted')
        for peer in client['rigs']:
            if 'rig:' + peer in known:
                edge(ident, 'rig:' + peer, 'May propose handoff · no send authority')

    if folio is not None:
        for item in folio.store.list():
            ident = 'folio:' + item['id']
            count = item.get('editions', 0)
            status = 'Reviewed · ready to export' if item['approved'] else 'Awaiting human review'
            if count:
                status += ' · ' + str(count) + ' local export(s)'
            node(ident, 'folio', item['title'], status)
            edge(local, ident, 'Local Folio artifact · public hosting unobserved')

    return {'generated_at':time.time(), 'nodes':nodes, 'edges':edges,
            'notice':'Saved permissions and last observed facts. Lines do not indicate live traffic. No background probes.'}
