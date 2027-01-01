"""Human-readable handoff evidence. Presentation never advances a receipt."""
import re


def handoff_status(stage, payload=None, *, direction='out', chat_available=None):
    payload=payload or {}
    receipt=payload.get('receipt') if isinstance(payload.get('receipt'),dict) else payload
    accepted=stage in ('indexed','accepted')
    legacy=stage=='accepted_legacy'
    indexed=stage=='indexed'
    sent=accepted or legacy or receipt.get('transport_completed') is True or receipt.get('relay_stored') is True
    received=direction=='in' or accepted or legacy or stage=='rejected' and ('accepted' in receipt or 'stored' in receipt)
    sent=sent or received
    def step(label,state,detail):return {'label':label,'state':state,'detail':detail}
    steps=[step('Sent','confirmed' if sent else 'blocked' if stage in ('failed','blocked') else 'pending',
                'Transport confirmed.' if sent else 'No network send started.' if stage in ('failed','blocked') else 'Delivery is still unconfirmed.'),
           step('Received','confirmed' if received else 'pending',
                'Receiver response recorded.' if received else 'Waiting for a response from the receiving rig.'),
           step('Accepted','confirmed' if accepted else 'blocked' if stage=='rejected' else 'pending',
                'Receiver committed this handoff.' if accepted else 'Legacy acceptance claim; commit and index not proven.' if legacy else 'Receiver declined this handoff.' if stage=='rejected' else 'Receiver commitment is not confirmed.'),
           step('Available to chat','confirmed' if indexed and chat_available is True else 'blocked' if indexed and chat_available is False else 'pending',
                'Indexed and permitted in this Channel. Enable shared notes for the next chat.' if indexed and chat_available is True else 'Indexed, but current Channel permissions exclude it from chat.' if indexed and chat_available is False else 'Index confirmed; the receiving rig controls its chat permissions.' if indexed else 'Indexing has not been confirmed.')]
    messages={
        'indexed':'The receiver accepted and indexed this handoff. An answer can still select different notes according to relevance and permissions.',
        'accepted':'The receiver accepted this handoff. Indexing is not confirmed; inspect Shared field on that rig and reindex if needed.',
        'accepted_legacy':'An older receiver reported acceptance without a commit/index receipt. Inspect that rig’s inbox before using the note.',
        'queued':'Sent to the WAN relay. The receiving rig has not confirmed arrival or acceptance. Check WAN receipt without resending.',
        'sending':'The send is in progress. Waiting for the receiving rig’s receipt.',
        'outcome_unknown':'A receipt is missing. The receiving rig may already have accepted this handoff. Check its inbox before sending again.',
        'failed':'Preparation failed before a network send. Correct the issue below, then try again.',
        'blocked':'Channel permissions changed before sending. Review the destination and Channel settings.',
        'rejected':'The receiver declined this handoff. Review the reason below before making another attempt.'}
    reason=' '.join(str(x) for x in (payload.get('error'),payload.get('reason'),receipt.get('error'),receipt.get('reason')) if x)
    guidance=''
    if re.search('ERR_FUTURE_TIMESTAMP|ERR_EXPIRED',reason):guidance='Check automatic time synchronization on both rigs, then inspect the existing receipt.'
    elif re.search('CHANNEL_PUBLISHER|CHANNEL_DESCRIPTOR|FOLIO_PUBLICATION_SCOPE',reason):guidance='Import the same Channel card and approve this publisher and its allowed scope on the receiving rig.'
    elif re.search('TLS|certificate|fingerprint',reason,re.I):guidance='Compare the receiving rig’s fingerprint and refresh its approved rig card.'
    elif re.search('ollama|embedding|model|INDEX',reason,re.I):guidance='Check the local embedding model and Shared field on the receiving rig.'
    elif re.search('timed? ?out|refused|unreachable|network',reason,re.I):guidance='Check the receiving listener and connection. Inspect its inbox before another send.'
    return {'steps':steps,'message':messages.get(stage,'Inspect this handoff’s recorded receipt.'),'guidance':guidance,
            'model_use_confirmed':False}
