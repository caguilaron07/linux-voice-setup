const unitMs = { h: 3_600_000, m: 60_000, s: 1_000, ms: 1 } as const;

type Unit = keyof typeof unitMs;

/**
 * Parses a compact duration such as "1h30m" or "250ms" into milliseconds.
 * @throws {Error} when the input is empty or contains an unknown unit.
 */
export function parseDuration(input: string): number {
  const trimmed = input.trim();
  if (trimmed.length === 0) throw new Error("parseDuration: empty input");
  const pattern = /(\d+)(ms|h|m|s)/g;
  let total = 0;
  let consumed = 0;
  for (const match of trimmed.matchAll(pattern)) {
    total += Number(match[1]) * unitMs[match[2] as Unit];
    consumed += match[0].length;
  }
  if (consumed !== trimmed.length) throw new Error(`parseDuration: invalid input "${input}"`);
  return total;
}
