import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import ThemeSwitch from '@/components/ThemeSwitch';

const setTheme = vi.fn();
vi.mock('next-themes', () => ({ useTheme: () => ({ theme: 'dark', setTheme }) }));

it('marks the current theme and switches to the one picked', async () => {
  render(<ThemeSwitch />);
  expect(screen.getByRole('radio', { name: 'Dark' })).toBeChecked();
  await userEvent.click(screen.getByRole('radio', { name: 'Light' }));
  expect(setTheme).toHaveBeenCalledWith('light');
});
