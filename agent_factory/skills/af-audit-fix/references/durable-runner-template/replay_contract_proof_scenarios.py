"""Inventory failures compare actual finding occurrences and complete entity coverage."""
import copy


def sc_contract_inventory_multiset_subset(e):
    try:m=e.mod("contract_proof_pair")
    except FileNotFoundError:raise AssertionError("old identity/set-only waiver has no strict inventory occurrence proof")
    line="games.score: 2 live site(s); proof kept 1, moved 0, deleted 0; not yet droppable"
    base=dict(problems=["games.score: reader A missing","games.score: reader B missing"],lines=[line])
    new=dict(problems=["games.score: reader A missing"],lines=[line])
    result=m.multiset_subset(base,new)
    assert result['candidate_findings']==1 and result['removed_findings']=={'games.score: reader B missing':1}
    # An excess duplicate is a new occurrence even though a set-subset test passes.
    try:m.multiset_subset(base,{**new,'problems':new['problems']*2});raise AssertionError('set-only duplicate waiver')
    except ValueError:pass


def sc_contract_inventory_unknown_changed_or_missing_coverage(e):
    m=e.mod("contract_proof_pair")
    line="games.score: 2 live site(s); proof kept 1, moved 0, deleted 0; not yet droppable"
    base=dict(problems=["games.score: reader missing"],lines=[line])
    changes=[dict(problems=['games.score: different reader'],lines=[line]),dict(problems=[],lines=[]),
             dict(problems=[],lines=[line,line]),dict(problems=[],lines=[line.replace('not yet droppable','zero live sites')]),
             dict(problems=['unknown: reader missing'],lines=[line]),dict(problems=[{}],lines=[line]),
             dict(problems=[],lines=[line],errors=['unknown runner error']),dict(problems=[],lines='not a census')]
    for bad in changes:
        try:m.multiset_subset(base,bad);raise AssertionError('unknown/changed/incomplete catalog accepted')
        except ValueError:pass


SCENARIOS=[sc_contract_inventory_multiset_subset,sc_contract_inventory_unknown_changed_or_missing_coverage]
