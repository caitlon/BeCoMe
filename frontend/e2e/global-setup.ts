/**
 * Refuses to start outside CI when an API that this run did not start answers on the default port.
 * The dev server would proxy to it, so the run would test that API's code and write into its
 * database. A refused connection is fine, many specs mock the API. Anything else, a timeout
 * too, means that something is there: a busy API is still not this run's.
 */
export async function refuseForeignApi(env: Record<string, string | undefined>): Promise<void> {
  if (env.CI || env.E2E_API_PORT) return;
  const url = 'http://localhost:8000/';
  const refused = await fetch(url, { signal: AbortSignal.timeout(2_000) }).then(
    () => false,
    (error: { cause?: { code?: string } }) => error.cause?.code === 'ECONNREFUSED',
  );
  if (refused) return;
  throw new Error(
    `An API which this run did not start answers at ${url}. Run ` +
      './scripts/ci/e2e-local.sh playwright ... for an API of this checkout, or set ' +
      'E2E_API_PORT=8000 to test against the one that answers.',
  );
}

export default async function globalSetup(): Promise<void> {
  await refuseForeignApi(process.env);
}
