/**
 * Refuses to start outside CI when an API that this run did not start answers on the default port.
 * The dev server would proxy to it, so the run would test that API's code and write into its
 * database. Nothing answering is fine: many specs mock the API.
 */
export async function refuseForeignApi(
  env: Record<string, string | undefined>,
  url = 'http://localhost:8000/',
): Promise<void> {
  if (env.CI || env.E2E_API_PORT) return;
  const answered = await fetch(url, { signal: AbortSignal.timeout(2_000) }).then(
    () => true,
    () => false,
  );
  if (!answered) return;
  throw new Error(
    `An API which this run did not start answers at ${url}. Run ` +
      './scripts/ci/e2e-local.sh playwright ... for an API of this checkout, or set ' +
      'E2E_API_PORT=8000 to test against the one that answers.',
  );
}

export default async function globalSetup(): Promise<void> {
  await refuseForeignApi(process.env);
}
