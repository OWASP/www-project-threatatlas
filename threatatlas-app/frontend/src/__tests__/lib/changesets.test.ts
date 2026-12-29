import { describe, it, expect } from 'vitest';
import { groupItems, itemTitle, evidenceUrl, removesText } from '@/lib/changesets';
import type { ChangeItem } from '@/lib/api';

const item = (op: string, payload: any): ChangeItem => ({
  id: 1, op, payload, rationale: null, evidence: null, status: 'pending',
  review_note: null, reviewer_name: null, reviewed_at: null, result_id: null, error: null,
});

describe('changesets helpers', () => {
  it('groups items by kind in fixed order', () => {
    const g = groupItems([item('add_threat', {}), item('upsert_node', {}), item('add_model', {})]);
    expect(g.map(x => x.group)).toEqual(['Diagram', 'Threats', 'Models']);
  });
  it('resolves names with fallback', () => {
    const t = item('add_threat', { threat_id: 3, element_id: 'n1' });
    expect(itemTitle(t, { threats: { 3: 'Spoofing' } })).toContain('Spoofing');
    expect(itemTitle(t)).toContain('Threat #3');
    expect(itemTitle(item('upsert_node', { node: { id: 'a', data: { label: 'API' } } }))).toContain('API');
  });
  it('warns only when a delete takes threats or mitigations with it', () => {
    const del = item('delete_node', { node_id: 'a' });
    expect(removesText(del)).toBeNull();
    expect(removesText({ ...del, also_removes: { threats: 0, mitigations: 0 } })).toBeNull();
    expect(removesText({ ...del, also_removes: { threats: 2, mitigations: 1 } })).toBe('Also deletes 2 threats and 1 mitigation attached to it');
  });
  it('builds github evidence links only for known hosts', () => {
    expect(evidenceUrl('https://github.com/o/r.git', 'abc', 'a/b.py', 4)).toBe('https://github.com/o/r/blob/abc/a/b.py#L4');
    expect(evidenceUrl('git@host:o/r', 'abc', 'a')).toBeNull();
  });
});
