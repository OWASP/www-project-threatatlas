import type { Edge, EdgeChange, Node, NodeChange } from '@xyflow/react';

export function filterNodeChangesForPermission(
  changes: NodeChange<Node>[],
  canEdit: boolean,
): NodeChange<Node>[] {
  if (canEdit) return changes;
  return changes.filter(change => change.type === 'select' || change.type === 'dimensions');
}

export function filterEdgeChangesForPermission(
  changes: EdgeChange<Edge>[],
  canEdit: boolean,
): EdgeChange<Edge>[] {
  if (canEdit) return changes;
  return changes.filter(change => change.type === 'select');
}

/** True for changes a person made. React Flow also reports a `dimensions`
 *  change whenever it measures a node on screen, which must not trigger a save;
 *  only a resize carries `resizing`. */
export function isCanvasEdit(change: NodeChange<Node> | EdgeChange<Edge>): boolean {
  if (change.type === 'dimensions') return change.resizing !== undefined;
  return change.type !== 'select';
}
