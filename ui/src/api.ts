import type { UIMessage } from "ai";

export type Mode = "auto" | "light" | "heavy";
export type Tier = "light" | "heavy";

/** What the router decided for one model call. Token counts arrive once the call ends. */
export type Route = {
  request: string;
  tier: Tier;
  model: string;
  reason: string;
  input?: number;
  cached?: number;
  output?: number;
};

export type ChatMessage = UIMessage<unknown, { route: Route }>;

export type State = {
  version: string;
  provider: string;
  keyPage: string | null;
  keySource: string | null;
  heavy: string;
  light: string;
  routing: boolean;
  classifier: "loading" | "trained" | "words";
  claudeCode: boolean;
  folder: string;
  config: string;
};

export type RequestRow = {
  id: number;
  at: number;
  session: string | null;
  tier: Tier;
  sent: string;
  requested: string;
  reason: string;
  category: string | null;
  confidence: number | null;
  status: number;
  complete: number;
  seconds: number;
  input: number;
  cache_write: number;
  cache_read: number;
  output: number;
};

export class SignedOut extends Error {}

/** modelgear reports problems in the same shape as model providers do. */
export async function problem(response: Response): Promise<string> {
  try {
    return (await response.json()).error.message;
  } catch {
    return `modelgear answered with error ${response.status}.`;
  }
}

export async function call<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/ui/api/${path}`, init);
  } catch {
    throw new Error("modelgear is not running. Start it again with: modelgear chat");
  }
  if (response.status === 401) throw new SignedOut();
  if (!response.ok) throw new Error(await problem(response));
  return (response.status === 204 ? undefined : await response.json()) as T;
}

export const saveKey = (key: string) =>
  call<void>("key", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ key }),
  });
