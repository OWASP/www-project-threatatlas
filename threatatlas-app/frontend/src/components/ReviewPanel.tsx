import { useEffect, useMemo, useState, useCallback } from 'react';
import { Sheet, SheetContent, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Textarea } from '@/components/ui/textarea';
import { ReactFlow, ReactFlowProvider, Background, Controls, type Node, type Edge } from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import DiagramNode from '@/components/DiagramNode';
import DiagramEdge from '@/components/DiagramEdge';
import { ArrowLeft, Check, X, Undo2, GitBranch, Eye } from 'lucide-react';
import {
  changesetsApi, threatsApi, mitigationsApi,
  type ChangeSet, type ChangeSetSummary, type ChangeItem,
} from '@/lib/api';
import { groupItems, itemTitle, evidenceUrl, removesText, type Names } from '@/lib/changesets';
import { nodeLabel } from '@/lib/diff';
import { toast } from 'sonner';
import { formatDistanceToNow } from 'date-fns';

const nodeTypes = { custom: DiagramNode };
const edgeTypes = { custom: DiagramEdge };

const STATUS_CLASS: Record<string, string> = {
  pending: 'bg-muted text-muted-foreground',
  approved: 'bg-green-500/15 text-green-700 dark:text-green-400',
  rejected: 'bg-red-500/15 text-red-700 dark:text-red-400',
  applied: 'bg-blue-500/15 text-blue-700 dark:text-blue-400',
  failed: 'bg-red-500/15 text-red-700 dark:text-red-400',
};

const errMsg = (e: any, fallback: string) => e?.response?.data?.detail ?? fallback;

interface Props {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  diagramId: number;
  canEdit: boolean;
  /** Current main canvas, used to tell new/changed/deleted apart in the preview. */
  currentNodes: any[];
  currentEdges: any[];
  /** Bumped by the page on websocket changeset_updated. */
  refreshKey: number;
  /** Saves pending canvas edits; resolves to false when the merge shouldn't go ahead. */
  beforeMerge?: () => Promise<boolean>;
  onMerged: () => void;
  onChanged?: () => void;
}

export default function ReviewPanel({
  open, onOpenChange, diagramId, canEdit, currentNodes, currentEdges, refreshKey, beforeMerge, onMerged, onChanged,
}: Props) {
  const [list, setList] = useState<ChangeSetSummary[]>([]);
  const [selected, setSelected] = useState<number | null>(null);
  const [cs, setCs] = useState<ChangeSet | null>(null);
  const [names, setNames] = useState<Names>({});
  const [rejecting, setRejecting] = useState<number | 'all' | null>(null);
  const [note, setNote] = useState('');
  const [resolutions, setResolutions] = useState<Record<string, 'branch' | 'main'>>({});
  const [busy, setBusy] = useState(false);
  const [preview, setPreview] = useState<{ nodes: any[]; edges: any[] } | null>(null);
  const [showPreview, setShowPreview] = useState(false);

  const loadList = useCallback(async () => {
    try { setList((await changesetsApi.list(diagramId)).data); }
    catch { toast.error('Failed to load review branches'); }
  }, [diagramId]);

  const loadDetail = useCallback(async (id: number) => {
    try { setCs((await changesetsApi.get(diagramId, id)).data); }
    catch { toast.error('Failed to load branch'); }
  }, [diagramId]);

  useEffect(() => {
    if (!open) return;
    loadList();
    if (selected) loadDetail(selected);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, diagramId, refreshKey]);

  useEffect(() => {
    if (!open || names.threats) return;
    Promise.all([threatsApi.list(), mitigationsApi.list()]).then(([t, m]) => setNames({
      threats: Object.fromEntries(t.data.map((x: any) => [x.id, x.name])),
      mitigations: Object.fromEntries(m.data.map((x: any) => [x.id, x.name])),
    })).catch(() => {});
  }, [open, names.threats]);

  useEffect(() => {
    if (!showPreview || !selected) { setPreview(null); return; }
    changesetsApi.preview(diagramId, selected).then(r => setPreview(r.data))
      .catch(() => toast.error('Failed to load preview'));
  }, [showPreview, selected, diagramId, cs?.items]);

  const select = (id: number | null) => {
    setSelected(id); setCs(null); setResolutions({}); setShowPreview(false); setRejecting(null);
    if (id) loadDetail(id);
  };

  const review = async (decision: 'approved' | 'rejected' | 'pending', ids?: number[], reviewNote?: string) => {
    if (!cs) return;
    setBusy(true);
    try {
      await changesetsApi.review(diagramId, cs.id, { item_ids: ids, decision, note: reviewNote || undefined });
      setRejecting(null); setNote('');
      await Promise.all([loadDetail(cs.id), loadList()]);
      onChanged?.();
    } catch (e) { toast.error(errMsg(e, 'Review failed')); }
    finally { setBusy(false); }
  };

  const approvedCount = cs?.items.filter(i => i.status === 'approved').length ?? 0;
  const pending = cs?.items.filter(i => i.status === 'pending') ?? [];
  const unresolved = (cs?.conflicts ?? []).filter(c => !resolutions[c.element_id]);
  const isOpen = cs?.status === 'open';

  const merge = async () => {
    if (!cs) return;
    setBusy(true);
    try {
      if (beforeMerge && !(await beforeMerge())) {
        toast.error('Save your canvas edits before merging');
        return;
      }
      const { data } = await changesetsApi.merge(diagramId, cs.id, resolutions);
      if (data.failed) {
        toast.warning(`${data.applied} applied, ${data.failed} failed. The branch stays open so you can retry or reject the failed items.`);
      } else {
        toast.success(`Merged: ${data.applied} applied (v${data.version})`);
      }
      setCs(data.changeset);
      loadList();
      onMerged();
    } catch (e) { toast.error(errMsg(e, 'Merge failed')); }
    finally { setBusy(false); }
  };

  const close = async () => {
    if (!cs) return;
    setBusy(true);
    try {
      await changesetsApi.close(diagramId, cs.id);
      toast.success('Branch closed');
      select(null); loadList(); onChanged?.();
    } catch (e) { toast.error(errMsg(e, 'Close failed')); }
    finally { setBusy(false); }
  };

  const open_ = list.filter(c => c.status === 'open');
  const done = list.filter(c => c.status !== 'open');

  const byLine = (c: ChangeSetSummary) => c.agent_name ? `by ${c.agent_name} via ${c.author_name}` : `by ${c.author_name}`;

  const BranchRow = ({ c }: { c: ChangeSetSummary }) => (
    <button className="w-full text-left border rounded-lg p-3 hover:border-primary/30" onClick={() => select(c.id)}>
      <div className="flex items-center gap-2">
        <GitBranch className="h-4 w-4 text-muted-foreground" />
        <span className="font-semibold text-sm flex-1 truncate">{c.name}</span>
        {c.status === 'open' && (c.counts.pending ?? 0) > 0 && <Badge>{c.counts.pending} pending</Badge>}
        {c.status !== 'open' && <Badge variant="outline">{c.status}</Badge>}
      </div>
      <p className="text-xs text-muted-foreground mt-1">
        {byLine(c)} · {formatDistanceToNow(new Date(c.created_at), { addSuffix: true })}
      </p>
      <p className="text-[11px] text-muted-foreground mt-1">
        {Object.entries(c.counts).filter(([, n]) => n).map(([k, n]) => `${n} ${k}`).join(' · ') || 'no items'}
      </p>
    </button>
  );

  const ItemRow = ({ item }: { item: ChangeItem }) => (
    <div className="border rounded-lg p-3 space-y-1.5">
      <div className="flex items-start gap-2">
        <span className="text-sm font-medium flex-1">{itemTitle(item, names)}</span>
        <Badge className={STATUS_CLASS[item.status]} variant="secondary">{item.status}</Badge>
      </div>
      {item.rationale && <p className="text-xs text-muted-foreground">{item.rationale}</p>}
      {removesText(item) && <p className="text-xs text-amber-700 dark:text-amber-400">{removesText(item)}</p>}
      {item.evidence && item.evidence.length > 0 && (
        <ul className="text-[11px] font-mono space-y-0.5">
          {item.evidence.map((ev, i) => {
            const url = cs && evidenceUrl(cs.source_repo_url, cs.source_commit, ev.path, ev.line);
            const label = ev.line ? `${ev.path}:${ev.line}` : ev.path;
            return (
              <li key={i}>
                {url ? <a href={url} target="_blank" rel="noreferrer" className="text-primary underline">{label}</a> : label}
                {ev.note && <span className="font-sans text-muted-foreground"> — {ev.note}</span>}
              </li>
            );
          })}
        </ul>
      )}
      {item.error && <p className="text-xs text-red-600">{item.error}</p>}
      {item.review_note && (
        <p className="text-xs italic text-muted-foreground">"{item.review_note}" — {item.reviewer_name}</p>
      )}
      {isOpen && canEdit && item.status !== 'applied' && (
        <div className="flex gap-1.5 pt-1">
          {item.status !== 'approved' && (
            <Button size="sm" variant="outline" disabled={busy} onClick={() => review('approved', [item.id])}>
              <Check className="h-3.5 w-3.5 mr-1" />Approve
            </Button>
          )}
          {item.status !== 'rejected' && (
            <Button size="sm" variant="outline" disabled={busy} onClick={() => { setRejecting(item.id); setNote(''); }}>
              <X className="h-3.5 w-3.5 mr-1" />Reject
            </Button>
          )}
          {item.status !== 'pending' && (
            <Button size="sm" variant="ghost" disabled={busy} onClick={() => review('pending', [item.id])}>
              <Undo2 className="h-3.5 w-3.5 mr-1" />Undo
            </Button>
          )}
        </div>
      )}
      {rejecting === item.id && (
        <RejectNote note={note} setNote={setNote} onCancel={() => setRejecting(null)}
          onConfirm={() => review('rejected', [item.id], note)} />
      )}
    </div>
  );

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent className="!w-full sm:!max-w-[760px] p-0 flex flex-col">
        <div className="px-4 pt-4 pb-4 border-b">
          <SheetHeader>
            <SheetTitle className="text-2xl font-bold flex items-center gap-2">
              {selected && (
                <Button size="icon" variant="ghost" className="h-8 w-8" onClick={() => select(null)}>
                  <ArrowLeft className="h-4 w-4" />
                </Button>
              )}
              {cs ? cs.name : 'Review branches'}
            </SheetTitle>
          </SheetHeader>
          {cs && (
            <p className="text-xs text-muted-foreground mt-1">
              {byLine(cs)} · based on v{cs.base_version}{cs.source_commit ? ` · commit ${cs.source_commit.slice(0, 7)}` : ''}
            </p>
          )}
        </div>

        <div className="flex-1 overflow-y-auto px-4 py-4 space-y-4">
          {!selected && (
            <>
              {open_.length === 0 && <p className="text-sm text-muted-foreground">No open review branches.</p>}
              {open_.map(c => <BranchRow key={c.id} c={c} />)}
              {done.length > 0 && (
                <details>
                  <summary className="text-sm text-muted-foreground cursor-pointer mb-2">
                    Merged / closed ({done.length})
                  </summary>
                  <div className="space-y-2">{done.map(c => <BranchRow key={c.id} c={c} />)}</div>
                </details>
              )}
            </>
          )}

          {selected && !cs && <p className="text-sm text-muted-foreground">Loading…</p>}

          {cs && (
            <>
              {cs.summary && <p className="text-sm">{cs.summary}</p>}

              <div className="flex gap-2 flex-wrap">
                <Button size="sm" variant={showPreview ? 'secondary' : 'outline'} onClick={() => setShowPreview(v => !v)}>
                  <Eye className="h-3.5 w-3.5 mr-1" />Preview on canvas
                </Button>
                {isOpen && canEdit && pending.length > 0 && (
                  <>
                    <Button size="sm" variant="outline" disabled={busy} onClick={() => review('approved')}>
                      Approve all pending
                    </Button>
                    <Button size="sm" variant="outline" disabled={busy} onClick={() => { setRejecting('all'); setNote(''); }}>
                      Reject all pending
                    </Button>
                  </>
                )}
              </div>
              {rejecting === 'all' && (
                <RejectNote note={note} setNote={setNote} onCancel={() => setRejecting(null)}
                  onConfirm={() => review('rejected', undefined, note)} />
              )}

              {showPreview && (
                <PreviewCanvas preview={preview} cs={cs} currentNodes={currentNodes} currentEdges={currentEdges} />
              )}

              {isOpen && cs.conflicts.length > 0 && (
                <div className="border border-amber-500/40 rounded-lg p-3 space-y-3">
                  <p className="text-sm font-semibold">Conflicts: main changed since this branch started</p>
                  {cs.conflicts.map(c => (
                    <div key={c.element_id} className="text-sm space-y-1">
                      <p className="font-mono text-xs">{c.element_id}</p>
                      <p className="text-xs text-muted-foreground">
                        main: {nodeLabel(c.main)} · branch base: {nodeLabel(c.base)}
                      </p>
                      {(['main', 'branch'] as const).map(v => (
                        <label key={v} className="flex items-center gap-2 text-xs">
                          <input type="radio" name={`conf-${c.element_id}`} checked={resolutions[c.element_id] === v}
                            onChange={() => setResolutions(r => ({ ...r, [c.element_id]: v }))} />
                          {v === 'main' ? 'Keep main' : 'Take branch'}
                        </label>
                      ))}
                    </div>
                  ))}
                </div>
              )}

              {groupItems(cs.items).map(({ group, items }) => (
                <section key={group} className="space-y-2">
                  <h3 className="text-xs font-bold uppercase tracking-wide text-muted-foreground">{group}</h3>
                  {items.map(i => <ItemRow key={i.id} item={i} />)}
                </section>
              ))}
            </>
          )}
        </div>

        {cs && isOpen && (
          <div className="border-t px-4 py-3 flex justify-between gap-2">
            <Button variant="outline" disabled={busy || !canEdit} onClick={close}>Close branch</Button>
            <Button disabled={busy || !canEdit || approvedCount === 0 || unresolved.length > 0} onClick={merge}>
              Merge {approvedCount} approved
            </Button>
          </div>
        )}
      </SheetContent>
    </Sheet>
  );
}

function RejectNote({ note, setNote, onCancel, onConfirm }: {
  note: string; setNote: (s: string) => void; onCancel: () => void; onConfirm: () => void;
}) {
  return (
    <div className="space-y-2">
      <Textarea value={note} onChange={e => setNote(e.target.value)} placeholder="Reason (optional)" rows={2} />
      <div className="flex gap-2">
        <Button size="sm" onClick={onConfirm}>Confirm reject</Button>
        <Button size="sm" variant="ghost" onClick={onCancel}>Cancel</Button>
      </div>
    </div>
  );
}

function PreviewCanvas({ preview, cs, currentNodes, currentEdges }: {
  preview: { nodes: any[]; edges: any[] } | null; cs: ChangeSet; currentNodes: any[]; currentEdges: any[];
}) {
  const { nodes, edges } = useMemo(() => {
    if (!preview) return { nodes: [] as Node[], edges: [] as Edge[] };
    const touched = new Map<string, string>(); // id -> op
    const deleted = new Set<string>();
    for (const i of cs.items) {
      const p = i.payload ?? {};
      const id = p.node?.id ?? p.edge?.id;
      if (id) touched.set(id, i.op);
      if (p.node_id) deleted.add(p.node_id);
      if (p.edge_id) deleted.add(p.edge_id);
    }
    const prevIds = new Set([...currentNodes, ...currentEdges].map(x => x.id));
    const ring = (id: string): React.CSSProperties => {
      const color = touched.has(id)
        ? (prevIds.has(id) ? 'var(--risk-medium)' : 'var(--element-mitigation)') : null;
      return color ? { outline: `2px solid ${color}`, outlineOffset: 3, borderRadius: 10 } : {};
    };
    const previewIds = new Set([...preview.nodes, ...preview.edges].map(x => x.id));
    const ghostStyle = { outline: '2px dashed var(--element-threat)', outlineOffset: 3, borderRadius: 10, opacity: 0.5 };
    const ns: Node[] = [
      ...preview.nodes.map(n => ({ ...n, type: 'custom', draggable: false, selectable: false, style: { ...(n.style ?? {}), ...ring(n.id) } })),
      ...currentNodes.filter(n => deleted.has(n.id) && !previewIds.has(n.id))
        .map(n => ({ ...n, type: 'custom', draggable: false, selectable: false, style: { ...(n.style ?? {}), ...ghostStyle } })),
    ];
    const es: Edge[] = [
      ...preview.edges.map(e => ({ ...e, type: 'custom', style: { ...(e.style ?? {}), ...(touched.has(e.id) ? { stroke: prevIds.has(e.id) ? 'var(--risk-medium)' : 'var(--element-mitigation)', strokeWidth: 2.5 } : {}) } })),
      ...currentEdges.filter(e => deleted.has(e.id) && !previewIds.has(e.id))
        .map(e => ({ ...e, type: 'custom', style: { ...(e.style ?? {}), stroke: 'var(--element-threat)', strokeDasharray: '6 4', opacity: 0.5 } })),
    ];
    return { nodes: ns, edges: es };
  }, [preview, cs.items, currentNodes, currentEdges]);

  if (!preview) return <p className="text-sm text-muted-foreground">Loading preview…</p>;
  return (
    <div className="relative h-[360px] w-full rounded-lg border overflow-hidden">
      <ReactFlowProvider>
        <ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} edgeTypes={edgeTypes} fitView
          nodesDraggable={false} nodesConnectable={false} elementsSelectable={false}
          proOptions={{ hideAttribution: true }}>
          <Background />
          <Controls showInteractive={false} />
        </ReactFlow>
      </ReactFlowProvider>
      <div className="absolute top-2 right-2 z-10 rounded-md border bg-card/90 px-2 py-1.5 text-[10px] space-y-0.5">
        <div style={{ color: 'var(--element-mitigation)' }}>■ new</div>
        <div style={{ color: 'var(--risk-medium)' }}>■ changed</div>
        <div style={{ color: 'var(--element-threat)' }}>■ deleted</div>
      </div>
    </div>
  );
}
