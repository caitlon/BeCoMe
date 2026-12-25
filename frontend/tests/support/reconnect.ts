import { act } from '@testing-library/react';
import { onlineManager } from '@tanstack/react-query';

/** Brings the network back and lets whatever was held for it run. */
export const reconnect = () =>
  act(async () => {
    onlineManager.setOnline(true);
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
