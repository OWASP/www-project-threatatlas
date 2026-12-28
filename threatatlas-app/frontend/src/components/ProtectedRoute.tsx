import { Navigate } from 'react-router-dom';
import { useAuth } from '@/contexts/AuthContext';
import { PasswordChangeForm } from '@/components/PasswordChangeDialog';
import { Button } from '@/components/ui/button';
import { rememberPage } from '@/lib/returnTo';

export function ProtectedRoute({ children }: { children: React.ReactNode }) {
  const { isAuthenticated, isLoading, user, token, loginWithToken, logout } = useAuth();

  if (isLoading) {
    return (
      <div className="min-h-screen flex items-center justify-center">
        <div className="text-center">
          <div className="animate-spin rounded-full h-12 w-12 border-b-2 border-primary mx-auto mb-4"></div>
          <p className="text-muted-foreground">Loading...</p>
        </div>
      </div>
    );
  }

  if (!isAuthenticated) {
    rememberPage();
    return <Navigate to="/login" replace />;
  }

  if (user?.must_change_password) {
    return (
      <main className="min-h-screen flex items-center justify-center bg-background p-6">
        <div className="w-full max-w-sm space-y-4">
          <div className="space-y-1.5">
            <h1 className="text-2xl font-bold tracking-tight">Choose a new password</h1>
            <p className="text-sm text-muted-foreground">
              This account still has the default password, which is published in the documentation. Change it to continue.
            </p>
          </div>
          <PasswordChangeForm onChanged={() => { if (token) loginWithToken(token); }} />
          <Button variant="link" className="px-0 text-muted-foreground" onClick={logout}>Sign out</Button>
        </div>
      </main>
    );
  }

  return <>{children}</>;
}
