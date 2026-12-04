"""Required supplements are independent completion obligations (incident 185)."""
import copy
import json


def sc_required_supplements_cannot_hide_behind_done_parent(e):
    fp=e.fake(); p=e.core.Pipeline(fp.root)
    evidence=fp.root/'shared'/'supplement-proof.txt'; evidence.write_text('actual completed work')
    q=fp.root/'shared'/'consolidation-queue.jsonl'
    parent=dict(id='parent',key='concept:parent',reason='required work',cases=[],files=[],required=True,
                status='done',landed_sha=fp.pin,evidence=str(evidence))
    child=dict(id='required-supplement',required=True,status='pending')
    def check(rows):
        q.write_text(''.join(json.dumps(r)+'\n' for r in rows)); return p.consolidation_blockers()
    assert not check([parent]), 'legacy proven row must remain compatible'
    row={**parent,'supplementary_obligations':[child]}
    assert any('required-supplement' in x for x in check([row])), 'done parent hid pending required supplement'
    done={**child,'status':'done','landed_sha':fp.pin,'evidence':str(evidence)}
    assert not check([{**parent,'supplementary_obligations':[done]}]), 'own landed/evidence proof must settle supplement'
    for delta in ({'status':'pending'},{'landed_sha':'f'*40},{'landed_sha':None},{'evidence':[]},
                  {'evidence':'missing'},{'required':'true'},{'id':'parent'},{'id':' '},{'required':None}):
        assert check([{**parent,'supplementary_obligations':[{**done,**delta}]}]), delta
    assert check([{**parent,'supplementary_obligations':[{k:v for k,v in done.items() if k!='required'}]}])
    for bad in (None,{},'pending',[None]):
        assert check([{**parent,'supplementary_obligations':bad}]), bad
    assert check([parent,parent]), 'duplicate top-level ids accepted'
    assert check([{**parent,'supplementary_obligations':[done,done]}]), 'duplicate child ids accepted'
    assert check([{**parent,'required':False,'supplementary_obligations':[child]}]), 'optional parent hid required child'
    assert not check([{**parent,'supplementary_obligations':[{**child,'required':False}]}]), 'explicit optional supplement blocks'
    assert check([{**parent,'supplementary_obligations':[{**done,'supplementary_obligations':[child]}]}]), 'nested duplicate escaped'
    assert check([{**parent,'supplementary_obligations':[{**done,'supplementary_obligations':[{**child,'id':'grandchild'}]}]}]), 'nested required pending escaped'


SCENARIOS=[sc_required_supplements_cannot_hide_behind_done_parent]
