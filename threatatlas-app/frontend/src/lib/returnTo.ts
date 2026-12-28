// Approving an agent (/connect) starts outside the app, so signing in has to lead back to it.
// Kept in sessionStorage, not the URL: it survives single sign-on and can't be set by a link.
const KEY = 'return_to';

export function rememberPage() {
  const { pathname, search } = window.location;
  if (pathname === '/connect') sessionStorage.setItem(KEY, pathname + search);
}

/** Where to go after signing in. */
export function takeReturnPath(): string {
  const path = sessionStorage.getItem(KEY) ?? '/';
  sessionStorage.removeItem(KEY);
  return path;
}
