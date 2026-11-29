import fs from "node:fs";
import path from "node:path";

export type RunMetrics = {
  startedAt: string;
  finishedAt?: string;
  stamp: string;
  counts: Record<string, number>;
  timingsMs: Record<string, number>;
  checks: Record<string, string | number | boolean | null>;
  notes: string[];
};

export const metrics: RunMetrics = {
  startedAt: new Date().toISOString(),
  stamp: "",
  counts: {},
  timingsMs: {},
  checks: {},
  notes: [],
};

export async function timed<T>(name: string, fn: () => Promise<T>): Promise<T> {
  const started = Date.now();
  try {
    return await fn();
  } finally {
    metrics.timingsMs[name] = Date.now() - started;
  }
}

export function writeMetrics(): void {
  metrics.finishedAt = new Date().toISOString();
  writeResults("metrics.json", metrics);
}

/** A fresh metrics record for a spec that keeps its own results file. */
export function newRunMetrics(): RunMetrics {
  return { startedAt: new Date().toISOString(), stamp: "", counts: {}, timingsMs: {}, checks: {}, notes: [] };
}

export function writeResults(fileName: string, data: RunMetrics): void {
  data.finishedAt = new Date().toISOString();
  const dir = path.join(process.cwd(), "results");
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(path.join(dir, fileName), JSON.stringify(data, null, 2));
}
