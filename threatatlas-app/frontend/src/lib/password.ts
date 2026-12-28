// Same rules as _validate_password in backend/app/schemas/user.py.
const RULES: [string, RegExp][] = [
  ['8 characters', /^.{8,}$/su],
  ['an uppercase letter', /[A-Z]/],
  ['a lowercase letter', /[a-z]/],
  ['a number', /\d/],
  ['a special character', /[^A-Za-z0-9]/],
];

/** What a password still needs before the server accepts it. */
export const missingPasswordRules = (password: string) =>
  RULES.filter(([, rule]) => !rule.test(password)).map(([label]) => label);
