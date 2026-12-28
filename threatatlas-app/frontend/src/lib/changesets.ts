// Pure helpers for the review-branch UI.
import type { ChangeItem } from '@/lib/api';

export type ItemGroup = 'Diagram' | 'Threats' | 'Mitigations' | 'Models';
export const GROUP_ORDER: ItemGroup[] = ['Diagram', 'Threats', 'Mitigations', 'Models'];

export function itemGroup(op: string): ItemGroup {
  if (op.includes('node') || op.includes('edge')) return 'Diagram';
  if (op.includes('threat')) return 'Threats';
  if (op.includes('mitigation')) return 'Mitigations';
  return 'Models';
}

export function groupItems(items: ChangeItem[]): { group: ItemGroup; items: ChangeItem[] }[] {
  return GROUP_ORDER.map(group => ({ group, items: items.filter(i => itemGroup(i.op) === group) }))
    .filter(g => g.items.length > 0);
}

export interface Names {
  threats?: Record<number, string>;
  mitigations?: Record<number, string>;
}

const VERB: Record<string, string> = {
  upsert: 'Add/update', delete: 'Delete', add: 'Add', update: 'Update', remove: 'Remove',
};

export function itemTitle(item: ChangeItem, names: Names = {}): string {
  const p = item.payload ?? {};
  const verb = VERB[item.op.split('_')[0]] ?? item.op;
  switch (item.op) {
    case 'upsert_node': return `${verb} node "${p.node?.data?.label ?? p.node?.id ?? '?'}"`;
    case 'delete_node': return `${verb} node ${p.node_id}`;
    case 'upsert_edge': return `${verb} flow "${p.edge?.data?.label ?? p.edge?.label ?? p.edge?.id ?? '?'}"`;
    case 'delete_edge': return `${verb} flow ${p.edge_id}`;
    case 'add_model': return `${verb} model "${p.name}"`;
    case 'add_threat':
      return `${verb} threat "${names.threats?.[p.threat_id] ?? `Threat #${p.threat_id}`}" on ${p.element_id}`;
    case 'add_mitigation':
      return `${verb} mitigation "${names.mitigations?.[p.mitigation_id] ?? `Mitigation #${p.mitigation_id}`}" on ${p.element_id}`;
    case 'update_threat': return `${verb} threat #${p.diagram_threat_id}`;
    case 'remove_threat': return `${verb} threat #${p.diagram_threat_id}`;
    case 'update_mitigation':
    case 'remove_mitigation': return `${verb} mitigation #${p.diagram_mitigation_id}`;
    default: return item.op;
  }
}

/** Warning for delete items that take threats or mitigations with them. */
export function removesText(item: ChangeItem): string | null {
  const { threats = 0, mitigations = 0 } = item.also_removes ?? {};
  const parts = [
    threats && `${threats} threat${threats === 1 ? '' : 's'}`,
    mitigations && `${mitigations} mitigation${mitigations === 1 ? '' : 's'}`,
  ].filter(Boolean);
  return parts.length ? `Also deletes ${parts.join(' and ')} attached to it` : null;
}

/** Link to the evidence file when the repo is a github/gitlab https URL. */
export function evidenceUrl(repo: string | null, commit: string | null, path: string, line?: number): string | null {
  if (!repo || !commit || !/^https:\/\/(github|gitlab)\.com\//.test(repo)) return null;
  const base = repo.replace(/\.git$/, '').replace(/\/$/, '');
  const sep = base.includes('gitlab.com') ? '/-/blob/' : '/blob/';
  return `${base}${sep}${commit}/${path}${line ? `#L${line}` : ''}`;
}

export function repoShortName(url: string): string {
  return url.replace(/\.git$/, '').replace(/\/$/, '').split('/').slice(-2).join('/');
}
