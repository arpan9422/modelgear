import type { UIMessage } from "ai";

export type Mode = "auto" | "light" | "heavy";
/** The group that answered: light, heavy, one of the person's own, or "pinned" for one named model. */
export type Tier = string;

/** What the router decided for one model call. Token counts arrive once the call ends. */
export type Route = {
  request: string;
  tier: Tier;
  provider: string;
  model: string;
  reason: string;
  input?: number;
  cached?: number;
  output?: number;
};

export type ChatMessage = UIMessage<unknown, { route: Route }>;

export type Provider = {
  name: string;
  label: string;
  address: string;
  format: "anthropic" | "openai";
  needsKey: boolean;
  keySource: string | null;
  keyPage: string | null;
  ready: boolean;
  groups: string[];
};

export type Kind = "maker" | "gateway" | "host" | "cloud" | "local";

export type KnownProvider = {
  name: string;
  label: string;
  note: string;
  kind: Kind;
  /** Has models that cost nothing, within limits. */
  free: boolean;
  keyPage: string | null;
  needsKey: boolean;
  /** The same service in other countries, besides the usual one. */
  places: { label: string; keyPage: string }[];
  /** Parts of the address that differ for each person. */
  blanks: { name: string; label: string; hint: string; default: string }[];
};

/** A provider's models. `keyWorks` is null when it does not say whether the key is right. */
export type ModelList = {
  models: { id: string; free: boolean; images: boolean | null }[];
  keyWorks: boolean | null;
  hint: string;
};

export type Session = { password: boolean; signedIn: boolean };

export type GroupModel = {
  id: string;
  provider: string;
  model: string;
  // Whether it can see images. null when modelgear cannot tell.
  images: boolean | null;
  ready: boolean;
  resting: { status: number; seconds: number; why: string } | null;
  allowance: string | null;
};

export type HelperRun = {
  at: number;
  edits: number;
  status: "done" | "unfinished" | "failed" | "timeout" | "cancelled";
  seconds: number | null;
  tokens: number | null;
};

/** Another company's own agent that Claude Code can hand a whole task to. */
export type Helper = {
  name: string;
  label: string;
  company: string;
  program: string;
  installed: boolean;
  connected: boolean;
  install: string;
  rules: string;
  edits: boolean;
  commands: boolean;
  minutes: number;
  /** How long it thinks, or null if it has no such option. */
  effort: "own" | "low" | "medium" | "high" | null;
  allowed: string;
  sandboxed: boolean;
  signIn: string;
  runs: number;
  last: HelperRun | null;
};

export type Group = {
  name: string;
  use: "order" | "turns";
  models: GroupModel[];
};
export type Task = { name: string; examples: string[]; group: string };

/** One free allowance, and the models in use that draw on it. */
export type FreePool = {
  provider: string;
  models: string[];
  windows: {
    what: "requests" | "tokens";
    left: number;
    limit: number;
    daily: boolean;
    /** Until it is full again, or null when it is. */
    seconds: number | null;
  }[];
  /** Why its models are skipped for now. */
  short: { why: string; seconds: number } | null;
  replied: boolean;
};

export type State = {
  version: string;
  providers: Provider[];
  catalog: KnownProvider[];
  kinds: Record<Kind, string>;
  groups: Group[];
  free: FreePool[];
  tasks: Task[];
  corrections: Correction[];
  routing: boolean;
  keepWarm: number; // minutes; 0 when off
  classifier: "loading" | "trained" | "words";
  claudeCode: boolean;
  helpers: Helper[];
  images: { describeWith: string | null; ready: boolean };
  logs: { text: boolean };
  folder: string;
  config: string;
};

export type RequestRow = {
  id: number;
  at: number;
  tier: Tier;
  provider: string | null;
  sent: string;
  reason: string;
  status: number;
  complete: number;
  seconds: number;
  input: number;
  cache_write: number;
  cache_read: number;
  output: number;
  thinking: number | null;
  first: number | null;
  correctTo: "light" | "heavy" | null;
};

/** A task the user said went to the wrong group. Only its fingerprint is kept, never its text. */
export type Correction = {
  id: string;
  at: number;
  tier: "light" | "heavy";
  was: "light" | "heavy";
  category: string;
};

/** A request as the live view sees it: while it runs, and for a while after. */
export type LiveRequest = {
  id: number;
  at: number;
  kind: string | null;
  tier: Tier;
  chosen: Tier;
  reason: string;
  requested: string;
  provider: string;
  model: string;
  tried: { model: string; status: number }[];
  phase: "waiting" | "thinking" | "writing" | "tool" | "done" | "failed";
  tool: string;
  status: number | null;
  seconds: number | null;
  first: number | null;
  complete: boolean;
  input: number;
  cacheRead: number;
  cacheWrite: number;
  output: number;
  thinking: number;
  estimated: boolean;
  cost: number | null;
  prompt: string;
  reply: string;
};

export type LiveView = { running: LiveRequest[]; finished: LiveRequest[] };

export type Total = {
  tier: Tier;
  provider: string | null;
  sent: string;
  requests: number;
  failed: number;
  input: number;
  cached: number | null;
  output: number;
  seconds: number | null;
};

export type Tried = { tier: Tier; reason: string; model: string };

export class SignedOut extends Error {
  constructor() {
    super("Sign in again.");
  }
}

/** modelgear reports problems in the same shape as model providers do. */
export async function problem(response: Response): Promise<string> {
  try {
    const data = await response.json();
    return (
      data.error?.message ??
      "Check what you typed. Something in it is not allowed."
    );
  } catch {
    return `modelgear answered with error ${response.status}.`;
  }
}

export const call = <T>(path: string, method = "GET", body?: unknown) =>
  ask<T>(`/ui/api/${path}`, method, body);

/** Signing in and out, and the password itself. */
export const session = (path = "session", method = "GET", body?: unknown) =>
  ask<Session>(`/ui/${path}`, method, body);

async function ask<T>(
  path: string,
  method: string,
  body?: unknown,
): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      method,
      ...(body !== undefined && {
        headers: { "content-type": "application/json" },
        body: JSON.stringify(body),
      }),
    });
  } catch {
    throw new Error(
      "modelgear is not running. Start it again with: modelgear ui",
    );
  }
  if (response.status === 401) throw new SignedOut();
  if (!response.ok) throw new Error(await problem(response));
  return (await response.json()) as T;
}

/** The names people type become simple ones that also work in the config file. */
export const slug = (text: string) =>
  text
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+/, "")
    .slice(0, 32)
    .replace(/-+$/, "");

export const title = (name: string) =>
  name.charAt(0).toUpperCase() + name.slice(1).replaceAll("-", " ");

export const modelName = (model: string) =>
  model === "*" ? "Whatever your agent asks for" : model;

/** Colour means one thing on every page: which group of models. */
export const tone = (tier: Tier) =>
  tier === "light"
    ? { text: "text-light", wash: "bg-light-wash", line: "var(--light)" }
    : tier === "heavy"
      ? { text: "text-heavy", wash: "bg-heavy-wash", line: "var(--heavy)" }
      : tier === "pinned"
        ? {
            text: "text-foreground",
            wash: "bg-muted",
            line: "var(--muted-foreground)",
          }
        : { text: "text-other", wash: "bg-other-wash", line: "var(--other)" };

export type PageProps = {
  state: State;
  /** Makes a change and shows the settings it leads to. Rejects with a message to show. */
  change: (path: string, method: string, body?: unknown) => Promise<State>;
};
