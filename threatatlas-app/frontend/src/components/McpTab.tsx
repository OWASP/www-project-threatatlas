import { useCallback, useEffect, useRef, useState } from 'react';
import { format, formatDistanceToNow } from 'date-fns';
import { Activity, MonitorSmartphone, Plug, RefreshCw } from 'lucide-react';
import { toast } from 'sonner';
import { CodeBlock, SectionHeader } from '@/components/SettingsParts';
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from '@/components/ui/alert-dialog';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { Label } from '@/components/ui/label';
import { Skeleton } from '@/components/ui/skeleton';
import { Switch } from '@/components/ui/switch';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { useAuth } from '@/contexts/AuthContext';
import { mcpApi, type McpEvent, type McpSession } from '@/lib/api';

const PAGE = 50;

const ACTIONS: Record<string, string> = {
  signed_in: 'Signed in',
  access_revoked: 'Access revoked',
};

const accessLabel = (scopes: string[]) =>
  scopes.includes('mcp:write') ? 'Direct writes' : scopes.includes('mcp:propose') ? 'Read + propose' : 'Read only';

const ago = (date: string | null) => (date ? formatDistanceToNow(new Date(date), { addSuffix: true }) : 'Never');
const exact = (date: string | null) => (date ? format(new Date(date), 'MMM d, yyyy HH:mm:ss') : undefined);

function ConnectSection() {
  const [endpoint, setEndpoint] = useState('');
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    mcpApi.config().then(r => setEndpoint(r.data.endpoint)).catch(() => setFailed(true));
  }, []);

  const json = (headers?: Record<string, string>) =>
    JSON.stringify({ mcpServers: { threatatlas: { type: 'http', url: endpoint, headers } } }, null, 2);

  const clients = [
    {
      id: 'claude', label: 'Claude Code', language: 'bash',
      signIn: `claude mcp add --transport http threatatlas ${endpoint}`,
      token: `claude mcp add --transport http threatatlas ${endpoint} --header "Authorization: Bearer $THREATATLAS_TOKEN"`,
    },
    {
      id: 'codex', label: 'Codex', language: 'bash',
      signIn: `codex mcp add threatatlas --url ${endpoint}`,
      token: `codex mcp add threatatlas --url ${endpoint} --bearer-token-env-var THREATATLAS_TOKEN`,
    },
    {
      id: 'json', label: 'Other clients', language: 'json',
      signIn: json(),
      token: json({ Authorization: 'Bearer ta_your_token' }),
    },
  ];

  return (
    <Card>
      <SectionHeader
        icon={<Plug className="h-4 w-4" />}
        title="Connect an agent"
        description="Add ThreatAtlas to your AI agent, then ask it to threat model a repository."
      />
      <CardContent className="space-y-4">
        {failed ? (
          <p className="text-sm text-destructive">Couldn't load the MCP address. Reload the page to try again.</p>
        ) : !endpoint ? (
          <Skeleton className="h-32 w-full rounded-lg" />
        ) : (
          <>
            <div className="space-y-1.5">
              <p className="text-sm font-medium">Server address</p>
              <CodeBlock code={endpoint} language="url" />
              {new URL(endpoint).origin !== window.location.origin && (
                <p className="text-xs text-muted-foreground">
                  This differs from the address you're using now. If agents can't reach it, set{' '}
                  <code>BACKEND_BASE_URL</code> on the server.
                </p>
              )}
            </div>
            <Tabs defaultValue="claude">
              <TabsList>
                {clients.map(c => <TabsTrigger key={c.id} value={c.id}>{c.label}</TabsTrigger>)}
              </TabsList>
              {clients.map(c => (
                <TabsContent key={c.id} value={c.id} className="space-y-4 pt-2">
                  <div className="space-y-1.5">
                    <p className="text-sm font-medium">Sign in with your browser (recommended)</p>
                    <CodeBlock code={c.signIn} language={c.language} />
                  </div>
                  <div className="space-y-1.5">
                    <p className="text-sm font-medium">Use an API token</p>
                    <p className="text-xs text-muted-foreground">
                      For CI or agents without a browser. Create one under Integrations → Access Tokens.
                    </p>
                    <CodeBlock code={c.token} language={c.language} />
                  </div>
                </TabsContent>
              ))}
            </Tabs>
          </>
        )}
      </CardContent>
    </Card>
  );
}

function Empty({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="rounded-lg border border-dashed py-10 text-center">
      <p className="text-sm font-medium">{title}</p>
      <p className="text-sm text-muted-foreground">{children}</p>
    </div>
  );
}

export default function McpTab() {
  const { isAdmin } = useAuth();
  const [everyone, setEveryone] = useState(false);
  const [sessions, setSessions] = useState<McpSession[] | null>(null);
  const [events, setEvents] = useState<McpEvent[] | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [busy, setBusy] = useState(false);
  const [toRevoke, setToRevoke] = useState<McpSession | null>(null);
  const latest = useRef(0);

  const load = useCallback(async () => {
    const request = ++latest.current;
    setBusy(true);
    try {
      const [s, e] = await Promise.all([mcpApi.sessions(everyone), mcpApi.activity(everyone, PAGE)]);
      if (request !== latest.current) return; // the filter changed meanwhile
      setSessions(s.data);
      setEvents(e.data);
      setHasMore(e.data.length === PAGE);
    } catch {
      if (request === latest.current) toast.error('Failed to load MCP sessions and activity');
    } finally {
      if (request === latest.current) setBusy(false);
    }
  }, [everyone]);

  useEffect(() => { load(); }, [load]);

  const loadMore = async () => {
    if (!events?.length) return;
    const request = latest.current;
    setBusy(true);
    try {
      const { data } = await mcpApi.activity(everyone, PAGE, events[events.length - 1].id);
      if (request !== latest.current) return;
      setEvents([...events, ...data]);
      setHasMore(data.length === PAGE);
    } catch {
      toast.error('Failed to load more activity');
    } finally {
      if (request === latest.current) setBusy(false);
    }
  };

  const revoke = async (session: McpSession) => {
    try {
      await mcpApi.revoke(session);
      toast.success(`${session.client_name} no longer has access`);
    } catch {
      toast.error('Failed to revoke access');
    }
    load();
  };

  const loading = (
    <div className="space-y-2" role="status" aria-label="Loading">
      {[1, 2].map(i => <Skeleton key={i} className="h-12 w-full rounded-lg" />)}
    </div>
  );

  return (
    <div className="space-y-6">
      <ConnectSection />

      <div className="flex items-center justify-end gap-4">
        {isAdmin && (
          <div className="flex items-center gap-2">
            <Switch id="mcp-everyone" checked={everyone} onCheckedChange={setEveryone} />
            <Label htmlFor="mcp-everyone">Show all users</Label>
          </div>
        )}
        <Button size="sm" variant="outline" onClick={load} disabled={busy}>
          <RefreshCw className={busy ? 'animate-spin' : ''} />
          Refresh
        </Button>
      </div>

      <Card>
        <SectionHeader
          icon={<MonitorSmartphone className="h-4 w-4" />}
          title="Active sessions"
          description="Agents that can use ThreatAtlas right now. Revoke one to cut it off immediately."
        />
        <CardContent>
          {!sessions ? loading : sessions.length === 0 ? (
            <Empty title="No active sessions">Connect an agent and it will show up here.</Empty>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Agent</TableHead>
                  {everyone && <TableHead>User</TableHead>}
                  <TableHead>Access</TableHead>
                  <TableHead>Last used</TableHead>
                  <TableHead><span className="sr-only">Actions</span></TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {sessions.map(s => (
                  <TableRow key={`${s.kind}-${s.key}-${s.user_id}`}>
                    <TableCell className="whitespace-normal">
                      <div className="font-medium">{s.client_name}</div>
                      <div className="text-xs text-muted-foreground" title={exact(s.signed_in_at)}>
                        {s.kind === 'token' ? 'API token' : 'Browser sign-in'}
                        {s.signed_in_at && ` · ${s.kind === 'token' ? 'created' : 'signed in'} ${ago(s.signed_in_at)}`}
                      </div>
                    </TableCell>
                    {everyone && <TableCell>{s.user_name}</TableCell>}
                    <TableCell><Badge variant="outline">{accessLabel(s.scopes)}</Badge></TableCell>
                    <TableCell>
                      <div title={exact(s.last_used_at)}>{ago(s.last_used_at)}</div>
                      <div className="text-xs text-muted-foreground" title={exact(s.expires_at)}>
                        {s.expires_at ? `Expires ${ago(s.expires_at)}` : 'Never expires'}
                      </div>
                    </TableCell>
                    <TableCell className="text-right">
                      <Button size="sm" variant="ghost" className="text-destructive hover:text-destructive"
                        aria-label={`Revoke ${s.client_name}`} onClick={() => setToRevoke(s)}>
                        Revoke
                      </Button>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>

      <Card>
        <SectionHeader
          icon={<Activity className="h-4 w-4" />}
          title="Activity log"
          description="Sign-ins and every tool agents called in the last 90 days. The data they sent isn't stored here."
        />
        <CardContent className="space-y-3">
          {!events ? loading : events.length === 0 ? (
            <Empty title="No activity yet">Tool calls and sign-ins will show up here.</Empty>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Time</TableHead>
                  <TableHead>Agent</TableHead>
                  {everyone && <TableHead>User</TableHead>}
                  <TableHead>Action</TableHead>
                  <TableHead>Result</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {events.map(e => (
                  <TableRow key={e.id}>
                    <TableCell className="whitespace-nowrap text-muted-foreground">
                      {format(new Date(e.created_at), 'MMM d, HH:mm:ss')}
                    </TableCell>
                    <TableCell className="min-w-32 whitespace-normal">{e.client_name}</TableCell>
                    {everyone && <TableCell>{e.user_name ?? 'Deleted user'}</TableCell>}
                    <TableCell className="min-w-48 whitespace-normal">
                      {ACTIONS[e.action] ?? <code className="text-xs">{e.action}</code>}
                      {e.target && <span className="text-muted-foreground"> · {e.target}</span>}
                      {e.error && <p className="text-xs text-destructive">{e.error}</p>}
                    </TableCell>
                    <TableCell className={e.status === 'ok' ? 'text-muted-foreground' : 'text-destructive'}>
                      {e.status === 'ok' ? 'OK' : e.status === 'denied' ? 'Denied' : 'Error'}
                      {e.status === 'ok' && e.duration_ms != null && ` · ${e.duration_ms} ms`}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
          {hasMore && (
            <Button size="sm" variant="ghost" className="w-full" onClick={loadMore} disabled={busy}>Load more</Button>
          )}
        </CardContent>
      </Card>

      <AlertDialog open={!!toRevoke} onOpenChange={open => { if (!open) setToRevoke(null); }}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Revoke access for {toRevoke?.client_name}?</AlertDialogTitle>
            <AlertDialogDescription>
              {toRevoke?.kind === 'token'
                ? 'This deletes the API token, so anything else using it, such as a CI pipeline, stops working too.'
                : 'The agent stops working right away and has to sign in again.'}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              variant="destructive"
              onClick={() => { if (toRevoke) revoke(toRevoke); }}
            >
              Revoke access
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
