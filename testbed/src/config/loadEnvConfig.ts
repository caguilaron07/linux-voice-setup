/** Reads required settings from the environment and fails fast when one is missing. */
export function loadEnvConfig(env: Record<string, string | undefined> = process.env) {
  const databaseUrl = env.DATABASE_URL;
  const upstashRedisUrl = env.UPSTASH_REDIS_REST_URL;
  if (!databaseUrl) throw new Error("loadEnvConfig: DATABASE_URL is required");
  if (!upstashRedisUrl) throw new Error("loadEnvConfig: UPSTASH_REDIS_REST_URL is required");
  return { databaseUrl, upstashRedisUrl } as const;
}
