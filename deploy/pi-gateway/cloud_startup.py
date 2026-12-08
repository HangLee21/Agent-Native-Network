"""Non-claiming connectivity probe against the actual cloud control poll."""
def probe(cloud,identity):
    reply=cloud.post('/gateways/'+identity['gateway_id']+'/poll?wait_ms=0',
                     {'site_id':identity['site_id'],'capabilities':[],'nodes':[]},timeout=8)
    if not isinstance(reply,dict) or 'command' not in reply or reply['command'] is not None:
        raise ValueError('empty-capability poll returned an invalid response or claim')
    return True
