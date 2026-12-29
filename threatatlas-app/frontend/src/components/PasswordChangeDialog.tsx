import { type ReactNode, useState } from 'react';
import { api } from '@/lib/api';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog';
import { Key, Loader2, Lock } from 'lucide-react';
import { Field, FieldLabel, FieldError } from '@/components/ui/field';
import { InputGroup, InputGroupAddon, InputGroupInput } from '@/components/ui/input-group';
import { PasswordHint } from '@/components/PasswordHint';
import { missingPasswordRules } from '@/lib/password';

/** The password form itself, also shown full-page when a change is required. */
export function PasswordChangeForm({ onChanged, onCancel }: { onChanged: () => void; onCancel?: () => void }) {
  const [currentPassword, setCurrentPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [error, setError] = useState('');
  const [success, setSuccess] = useState(false);
  const [loading, setLoading] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError('');
    setSuccess(false);

    // Validate passwords match
    if (newPassword !== confirmPassword) {
      setError('New passwords do not match');
      return;
    }

    setLoading(true);

    try {
      await api.put('/users/me/password', {
        current_password: currentPassword,
        new_password: newPassword,
      });

      setSuccess(true);
      setCurrentPassword('');
      setNewPassword('');
      setConfirmPassword('');
      onChanged();
    } catch (err: any) {
      // Rule violations come back as a list of { msg }.
      const detail = err.response?.data?.detail;
      const message = Array.isArray(detail) ? detail[0]?.msg?.replace(/^Value error, /, '') : detail;
      setError(message || 'Failed to change password');
    } finally {
      setLoading(false);
    }
  };

  return (
    <form onSubmit={handleSubmit}>
      <div className="space-y-4 py-4">
        <Field>
          <FieldLabel htmlFor="current-password">Current Password *</FieldLabel>
          <InputGroup>
            <InputGroupAddon>
              <Lock className="h-4 w-4" />
            </InputGroupAddon>
            <InputGroupInput
              id="current-password"
              type="password"
              value={currentPassword}
              onChange={(e) => setCurrentPassword(e.target.value)}
              placeholder="Enter current password"
              required
              disabled={loading}
            />
          </InputGroup>
        </Field>

        <Field>
          <FieldLabel htmlFor="new-password">New Password *</FieldLabel>
          <InputGroup>
            <InputGroupAddon>
              <Lock className="h-4 w-4" />
            </InputGroupAddon>
            <InputGroupInput
              id="new-password"
              type="password"
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
              placeholder="Enter new password"
              aria-describedby="new-password-rules"
              required
              disabled={loading}
            />
          </InputGroup>
          <PasswordHint id="new-password-rules" password={newPassword} />
          <FieldError>{error.includes('New password') ? error : ''}</FieldError>
        </Field>

        <Field>
          <FieldLabel htmlFor="confirm-password">Confirm New Password *</FieldLabel>
          <InputGroup>
            <InputGroupAddon>
              <Lock className="h-4 w-4" />
            </InputGroupAddon>
            <InputGroupInput
              id="confirm-password"
              type="password"
              value={confirmPassword}
              onChange={(e) => setConfirmPassword(e.target.value)}
              placeholder="Re-enter new password"
              required
              disabled={loading}
            />
          </InputGroup>
        </Field>

        {error && !error.includes('New password') && (
          <div className="text-sm text-destructive bg-destructive/10 p-3 rounded-lg border border-destructive/20 duration-200">
            {error}
          </div>
        )}
        {success && (
          <div className="text-sm p-3 rounded-lg duration-200" style={{
            color: 'var(--element-mitigation)',
            backgroundColor: 'color-mix(in srgb, var(--element-mitigation) 5%, transparent)',
            borderWidth: '1px',
            borderColor: 'color-mix(in srgb, var(--element-mitigation) 30%, transparent)'
          }}>
            Password changed successfully!
          </div>
        )}
      </div>
      <DialogFooter>
        {onCancel && (
          <Button
            type="button"
            variant="outline"
            onClick={onCancel}
            disabled={loading}
          >
            Cancel
          </Button>
        )}
        <Button
          type="submit"
          disabled={loading || !currentPassword || missingPasswordRules(newPassword).length > 0 || !confirmPassword}
        >
          {loading ? (
            <>
              <Loader2 className="mr-2 h-4 w-4 animate-spin" />
              Changing...
            </>
          ) : (
            'Change Password'
          )}
        </Button>
      </DialogFooter>
    </form>
  );
}

interface PasswordChangeDialogProps {
  collapsed?: boolean;
  trigger?: ReactNode;
}

export default function PasswordChangeDialog({ collapsed = false, trigger }: PasswordChangeDialogProps) {
  const [open, setOpen] = useState(false);

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        {trigger ?? (
          <Button variant="ghost" size="sm" className={collapsed ? "h-8 w-8 p-0" : "w-full justify-start"}>
            <Key className={`h-4 w-4 ${collapsed ? "" : "mr-2"}`} />
            {!collapsed && "Change Password"}
          </Button>
        )}
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Change Password</DialogTitle>
          <DialogDescription>
            Update your account password. Make sure to use a strong password.
          </DialogDescription>
        </DialogHeader>
        <PasswordChangeForm onChanged={() => setTimeout(() => setOpen(false), 2000)} onCancel={() => setOpen(false)} />
      </DialogContent>
    </Dialog>
  );
}
