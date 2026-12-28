import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import ConnectAgent from '@/pages/ConnectAgent';
import { mcpApi } from '@/lib/api';
import { rememberPage, takeReturnPath } from '@/lib/returnTo';

vi.mock('@/contexts/AuthContext', () => ({ useAuth: () => ({ user: { email: 'me@example.com' }, logout: vi.fn() }) }));
vi.mock('@/lib/api', () => ({ mcpApi: { authorization: vi.fn(), decide: vi.fn() } }));

describe('ConnectAgent', () => {
  beforeEach(() => {
    vi.mocked(mcpApi.authorization).mockResolvedValue({
      data: { client_name: 'My agent', redirect_to: 'localhost:9999', scopes: ['mcp:read', 'mcp:propose', 'mcp:write'] },
    } as never);
    vi.mocked(mcpApi.decide).mockResolvedValue({ data: { redirect_url: '#done' } } as never);
  });

  it('grants direct writes only when they are ticked', async () => {
    render(<MemoryRouter initialEntries={['/connect?req=abc']}><ConnectAgent /></MemoryRouter>);
    expect(await screen.findByText('My agent')).toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: /directly/ })).not.toBeChecked();
    fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
    await waitFor(() => expect(mcpApi.decide).toHaveBeenCalledWith('abc', true, ['mcp:read', 'mcp:propose']));
    expect(await screen.findByText('Return to your agent')).toBeInTheDocument();
  });
});

describe('return path', () => {
  it('leads back to the approval once, and ignores other pages', () => {
    window.history.pushState({}, '', '/analytics');
    rememberPage();
    expect(takeReturnPath()).toBe('/');
    window.history.pushState({}, '', '/connect?req=abc');
    rememberPage();
    expect(takeReturnPath()).toBe('/connect?req=abc');
    expect(takeReturnPath()).toBe('/');
  });
});
