import '@/i18n/english/all';
import i18n, { resources } from '@/i18n';
import cs from '@/i18n/cs';

type Texts = typeof cs;

/** Every English text by namespace, as the app holds it once all its pages have been open. */
export const english = Object.fromEntries(
  Object.keys(i18n.store.data.en)
    .filter((namespace) => namespace !== 'assistant')
    .map((namespace) => [namespace, i18n.getResourceBundle('en', namespace)]),
) as { [N in keyof Texts]: N extends 'common' ? typeof resources.en.common : Texts[N] };
