import { describe, expect, it } from 'vitest';
import { missingPasswordRules } from './password';

describe('missingPasswordRules', () => {
  it('names only what is still missing', () => {
    expect(missingPasswordRules('')).toHaveLength(5);
    expect(missingPasswordRules('weakpass1')).toEqual(['an uppercase letter', 'a special character']);
    expect(missingPasswordRules('Ab1!')).toEqual(['8 characters']);
    expect(missingPasswordRules('Better@5678')).toEqual([]);
  });
});
