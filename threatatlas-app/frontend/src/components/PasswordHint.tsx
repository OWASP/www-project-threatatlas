import { missingPasswordRules } from '@/lib/password';

export function PasswordHint({ id, password }: { id: string; password: string }) {
  const missing = missingPasswordRules(password);
  return (
    <p id={id} aria-live="polite" className="text-xs text-muted-foreground">
      {missing.length ? `${password ? 'Still needs' : 'Needs at least'} ${missing.join(', ')}.` : 'Meets the password rules.'}
    </p>
  );
}
