#!/usr/bin/env python3
"""Validate confirmed synthetic development cases without using any model or external data."""
import json
from pathlib import Path
BASE=Path(__file__).parent

def load(name):
    return [json.loads(line) for line in (BASE/name).read_text(encoding='utf-8').splitlines() if line.strip()]

def main():
    m=json.loads((BASE/'manifest.json').read_text(encoding='utf-8'))
    cases=load('cases.jsonl'); variants=load('variants.jsonl'); refs=load('review_references.jsonl')
    cids=[x['case_id'] for x in cases]
    assert len(cids)==len(set(cids))==m['case_count']==8, 'case count/duplicate mismatch'
    assert set(cids)==set(m['case_ids'])
    assert len(variants)==m['variant_count']==16
    assert len(refs)==8 and set(x['case_id'] for x in refs)==set(cids)
    byid={c['case_id']:c for c in cases}
    assert len(set(x['variant_id'] for x in variants))==16
    for cid,c in byid.items():
        assert c['dataset_kind']=='development'
        assert set(c['initial_context'])=={'anonymous_id','self_reported_gender'}
        facts=c['hidden_profile']['facts']
        fids=[x['fact_id'] for x in facts]
        assert len(fids)==len(set(fids)),f'duplicate facts: {cid}'
        for x in facts:
            assert x['status'] in {'known','unknown','declined','not_applicable','not_obtained','unresolved','not_defined','superseded'}
        for rp in c['patient_response_catalog']:
            assert set(rp.get('reveals',[])).issubset(set(fids)),f'unknown reveal: {cid}'
        pair=[v for v in variants if v['case_id']==cid]
        assert {x['variant_type'] for x in pair}=={'concentrated','distributed'},cid
        for v in pair:
            assert set(v['initially_revealed_fact_ids']).issubset(set(fids)),cid
            assert v['first_patient_message']
            for se in v['scripted_spontaneous_events']:
                assert set(se.get('reveal_fact_ids',[])).issubset(set(fids)),cid
        rr=[r for r in refs if r['case_id']==cid][0]
        assert rr['reference_status']=='researcher_provisional_not_clinician_gold'
    assert all(x['dataset_kind']=='development' for x in refs)
    print('OK: 8 development cases, 16 variants, 8 provisional review references, unique IDs and valid fact references.')

if __name__=='__main__':main()
