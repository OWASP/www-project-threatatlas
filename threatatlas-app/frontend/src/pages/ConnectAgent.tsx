import { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import axios from 'axios';
import { AlertCircle, Loader2, Network } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { useAuth } from '@/contexts/AuthContext';
import { mcpApi, type McpAuthorization } from '@/lib/api';

const ACCESS = [
  { scope: 'mcp:read', label: 'Read', detail: 'Products, diagrams, threats and review branches. Always included.' },
  { scope: 'mcp:propose', label: 'Propose changes', detail: 'You review and approve them before anything changes.' },
  { scope: 'mcp:write', label: 'Make changes directly', detail: 'Create and delete without review. Diagrams still need review unless the product allows direct writes.' },
];

const errorText = (err: unknown) => {
  const detail = axios.isAxiosError(err) ? err.response?.data?.detail : null;
  return typeof detail === 'string' ? detail : 'Something went wrong. Connect again from your agent.';
};

/** Where an MCP client sends the browser to ask for access. Signing in is handled by ProtectedRoute. */
export default function ConnectAgent() {
  const [params] = useSearchParams();
  const req = params.get('req') ?? '';
  const { user, logout } = useAuth();
  const [request, setRequest] = useState<McpAuthorization | null>(null);
  const [granted, setGranted] = useState(['mcp:read', 'mcp:propose']);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);

  useEffect(() => {
    mcpApi.authorization(req).then(r => setRequest(r.data)).catch(err => setError(errorText(err)));
  }, [req]);

  const decide = async (approve: boolean) => {
    setBusy(true);
    try {
      const { data } = await mcpApi.decide(req, approve, granted);
      setDone(true);
      window.location.href = data.redirect_url;
    } catch (err) {
      setError(errorText(err));
      setBusy(false);
    }
  };

  const title = error ? "Couldn't connect" : done ? 'Return to your agent' : 'Connect an agent';

  return (
    <main className="min-h-screen flex items-center justify-center bg-background px-6 py-12">
      <div className="w-full max-w-sm">
        <div className="mb-8 flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-primary text-primary-foreground">
            <Network className="h-5 w-5" />
          </div>
          <span className="text-lg font-semibold tracking-tight">OWASP ThreatAtlas</span>
        </div>
        <h1 className="mb-1.5 text-3xl font-bold tracking-tight">{title}</h1>

        {error ? (
          <div className="space-y-5 pt-4">
            <div role="alert" className="flex items-center gap-2.5 text-sm text-destructive bg-destructive/10 p-3.5 rounded-lg border border-destructive/20">
              <AlertCircle className="h-4 w-4 shrink-0" />
              <span>{error}</span>
            </div>
            <Button asChild variant="outline" className="w-full h-11"><Link to="/">Open ThreatAtlas</Link></Button>
          </div>
        ) : done ? (
          <p className="text-muted-foreground">You can close this tab.</p>
        ) : !request ? (
          <Skeleton className="mt-4 h-64 w-full rounded-lg" />
        ) : (
          <div className="space-y-6">
            <p className="text-muted-foreground">
              <strong className="font-medium text-foreground break-words">{request.client_name}</strong> wants to use
              ThreatAtlas as <strong className="font-medium text-foreground break-words">{user?.email}</strong>.{' '}
              <button type="button" className="underline underline-offset-4 hover:text-foreground" onClick={logout} disabled={busy}>
                Switch account
              </button>
            </p>

            <fieldset className="space-y-2" disabled={busy}>
              <legend className="mb-2 text-sm font-medium">Allow it to</legend>
              {ACCESS.filter(a => request.scopes.includes(a.scope)).map(a => (
                <label key={a.scope} className="flex items-start gap-3 rounded-lg border p-3 text-sm">
                  <input
                    type="checkbox"
                    className="mt-0.5 h-4 w-4 accent-primary"
                    disabled={a.scope === 'mcp:read'}
                    checked={granted.includes(a.scope)}
                    onChange={e => setGranted(g => (e.target.checked ? [...g, a.scope] : g.filter(s => s !== a.scope)))}
                  />
                  <span>
                    <span className="font-medium">{a.label}</span>
                    <span className="block text-muted-foreground">{a.detail}</span>
                  </span>
                </label>
              ))}
            </fieldset>

            <div className="flex gap-2">
              <Button variant="outline" className="h-11 flex-1" onClick={() => decide(false)} disabled={busy}>Deny</Button>
              <Button className="h-11 flex-1" onClick={() => decide(true)} disabled={busy}>
                {busy && <Loader2 className="animate-spin" />}
                Approve
              </Button>
            </div>

            <p className="text-center text-sm text-muted-foreground">
              Only approve this if you just started it. You'll return to{' '}
              <span className="text-foreground break-all">{request.redirect_to}</span>.
            </p>
          </div>
        )}
      </div>
    </main>
  );
}
