import { describe, it, expect, beforeEach, afterAll } from 'vitest';
import i18n from '@/i18n';
import { registerAssistantI18n } from '@/components/assistant/i18n';

describe('registerAssistantI18n', () => {
  beforeEach(() => {
    i18n.removeResourceBundle('en', 'assistant');
  });

  afterAll(() => {
    registerAssistantI18n();
  });

  it('adds the English texts, and leaves the Czech ones to the other Czech texts', () => {
    expect(i18n.hasResourceBundle('en', 'assistant')).toBe(false);

    registerAssistantI18n();

    expect(i18n.getResource('en', 'assistant', 'trigger.header')).toBe('Assistant');
    expect(i18n.hasResourceBundle('cs', 'assistant')).toBe(false);
  });

  it('is idempotent and leaves a bundle that is already there alone', () => {
    i18n.addResourceBundle('en', 'assistant', { trigger: { header: 'kept' } });

    registerAssistantI18n();
    registerAssistantI18n();

    expect(i18n.getResource('en', 'assistant', 'trigger.header')).toBe('kept');
  });
});
