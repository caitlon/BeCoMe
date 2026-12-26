import type { TestInfo } from '@playwright/test';

/** The key that visits every control. Safari on a Mac skips links and buttons unless Option is held. */
export const tabKey = ({ project }: TestInfo) =>
  project.name === 'webkit' && process.platform === 'darwin' ? 'Alt+Tab' : 'Tab';
