import { describe, it, expect } from 'vitest';
import { renderHook } from '@testing-library/react';
import { usePasswordChecklist } from '@/hooks/usePasswordChecklist';

const t = (key: string) => key;

const renderChecklist = (password: string) =>
  renderHook((value: string) => usePasswordChecklist(value, t), { initialProps: password });

describe('usePasswordChecklist', () => {
  it('lists every requirement as unmet for an empty password, and hides the list', () => {
    const { result } = renderChecklist('');

    expect(result.current.requirements).toHaveLength(5);
    expect(result.current.requirements.every((requirement) => !requirement.met)).toBe(true);
    expect(result.current.shown).toBe(false);
  });

  it('shows the list while a typed password misses a requirement', () => {
    const { result } = renderChecklist('abc');

    expect(result.current.shown).toBe(true);
  });

  it('hides the list once every requirement is met', () => {
    const { result } = renderChecklist('TestPass123!@#');

    expect(result.current.requirements.every((requirement) => requirement.met)).toBe(true);
    expect(result.current.shown).toBe(false);
  });

  it('keeps one id while the password changes', () => {
    const { result, rerender } = renderChecklist('a');
    const { id } = result.current;

    rerender('ab');

    expect(id).toBeTruthy();
    expect(result.current.id).toBe(id);
  });
});
