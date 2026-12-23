import {
  BrainIcon,
  CircleAlertIcon,
  CircleCheckIcon,
  HourglassIcon,
  type LucideIcon,
  PenLineIcon,
  WrenchIcon,
} from "lucide-react";
import { motion, useReducedMotion } from "motion/react";
import { useEffect, useState } from "react";
import { cn } from "@/lib/utils";
import { call, type LiveRequest, type LiveView, type PageProps, type State, tone } from "./api";
import { Logo } from "./logos";
import { labelOf } from "./overview";
import { Fault, GroupName, Info, Mark, useAction } from "./parts";
import { share } from "./requests";

/** Polls the router once a second while the page is in view. */
function useLive() {
  const [view, setView] = useState<LiveView | null>(null);
  useEffect(() => {
    let live = true;
    const load = () => {
      if (document.visibilityState !== "visible") return;
      call<LiveView>("live").then(
        (found) => live && setView(found),
        () => {},
      );
    };
    load();
    const timer = setInterval(load, 1000);
    document.addEventListener("visibilitychange", load);
    return () => {
      live = false;
      clearInterval(timer);
      document.removeEventListener("visibilitychange", load);
    };
  }, []);
  return view;
}

const DOING: Record<string, string> = {
  waiting: "waiting for its first word",
  thinking: "thinking",
  writing: "writing",
  done: "answered",
};

const PHASES: Record<LiveRequest["phase"], LucideIcon> = {
  waiting: HourglassIcon,
  thinking: BrainIcon,
  writing: PenLineIcon,
  tool: WrenchIcon,
  done: CircleCheckIcon,
  failed: CircleAlertIcon,
};

function Phase({ request }: { request: LiveRequest }) {
  const Icon = PHASES[request.phase];
  return <Icon aria-hidden="true" className="mr-1 inline size-3.5 align-[-2px]" />;
}

const doing = (request: LiveRequest) =>
  request.phase === "tool"
    ? `calling ${request.tool}`
    : request.phase === "failed"
      ? `error ${request.status}`
      : DOING[request.phase];

const seconds = (value: number | null) => (value === null ? "" : `${value.toFixed(1)} s`);
const tokens = (value: number) => value.toLocaleString();

function ago(at: number) {
  const gone = Math.max(0, Date.now() / 1000 - at);
  if (gone < 60) return "just now";
  if (gone < 3600) return `${Math.round(gone / 60)} min ago`;
  return `${Math.round(gone / 3600)} h ago`;
}

/** The router in the middle, your providers around it, and the one answering lit up. */
export function Live({ state, change }: PageProps) {
  const view = useLive();
  const running = view?.running ?? [];
  const finished = view?.finished ?? [];
  const shown = running[0] ?? finished[0];
  const names = [
    ...new Set([
      ...state.providers.filter((p) => p.groups.length > 0).map((p) => p.name),
      ...running.map((r) => r.provider).filter(Boolean),
    ]),
  ];

  return (
    <section aria-labelledby="live" className="mb-10">
      <h2 className="sr-only" id="live">
        Right now
      </h2>
      <Map finished={finished} names={names} running={running} state={state} />
      <List finished={finished} names={names} running={running} state={state} />
      {shown ? (
        <Detail change={change} request={shown} state={state} />
      ) : (
        <p className="mt-4 text-muted-foreground">
          Nothing yet. Requests show here as they happen.
        </p>
      )}
      {finished.length > 1 && <Recent requests={finished.slice(running.length ? 0 : 1, 7)} state={state} />}
    </section>
  );
}

type Spread = {
  names: string[];
  running: LiveRequest[];
  finished: LiveRequest[];
  state: State;
};

function place(index: number, count: number) {
  const angle = ((-40 + (index * 360) / Math.max(count, 1)) * Math.PI) / 180;
  return { x: 50 + 34 * Math.cos(angle), y: 50 + 36 * Math.sin(angle) };
}

function Map({ names, running, finished, state }: Spread) {
  const still = useReducedMotion();
  return (
    <div className="relative hidden h-80 rounded-xl bg-card lg:block">
      <svg
        aria-hidden="true"
        className="absolute inset-0 size-full"
        preserveAspectRatio="none"
        viewBox="0 0 100 100"
      >
        {names.map((name, index) => {
          const { x, y } = place(index, names.length);
          const here = running.find((r) => r.provider === name);
          return (
            <line
              key={name}
              stroke={here ? tone(here.tier).line : "var(--input)"}
              strokeWidth={here ? 3 : 1.5}
              vectorEffect="non-scaling-stroke"
              x1={50}
              x2={x}
              y1={50}
              y2={y}
            />
          );
        })}
      </svg>

      {!still &&
        running.map((request) => {
          const index = names.indexOf(request.provider);
          if (index < 0) return null;
          const { x, y } = place(index, names.length);
          // Out to the provider while it waits, back with the reply while it writes.
          const back = request.phase === "writing" || request.phase === "tool";
          const from = back ? { left: `${x}%`, top: `${y}%` } : { left: "50%", top: "50%" };
          const to = back ? { left: "50%", top: "50%" } : { left: `${x}%`, top: `${y}%` };
          return (
            <motion.span
              animate={to}
              aria-hidden="true"
              className="absolute size-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full"
              initial={from}
              key={`${request.id}-${back}`}
              style={{ background: tone(request.tier).line }}
              transition={{ duration: 1.1, ease: "easeInOut", repeat: Infinity }}
            />
          );
        })}

      <div className="absolute top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2 rounded-xl border-2 bg-background px-5 py-3 text-center">
        <p className="flex items-center justify-center gap-2 font-semibold">
          <Mark className="size-5" /> modelgear
        </p>
        <p className="text-muted-foreground text-sm">
          {running.length ? `${running.length} running` : "Waiting for a request"}
        </p>
      </div>

      {names.map((name, index) => {
        const { x, y } = place(index, names.length);
        const here = running.filter((r) => r.provider === name);
        const last = finished.find((r) => r.provider === name);
        return (
          <div
            className={cn(
              "absolute w-52 -translate-x-1/2 -translate-y-1/2 rounded-xl border-2 bg-background px-3.5 py-2.5 transition-colors",
              !here.length && "border-transparent",
            )}
            key={name}
            style={{
              left: `${x}%`,
              top: `${y}%`,
              borderColor: here.length ? tone(here[0].tier).line : undefined,
            }}
          >
            <p className="flex items-center gap-2 font-semibold">
              <Logo
                className="size-6 rounded-md [&_svg]:size-4"
                label={labelOf(state, name)}
                name={name}
              />
              <span className="truncate">{labelOf(state, name)}</span>
            </p>
            {here.length ? (
              here.map((request) => (
                <div className="text-sm" key={request.id}>
                  <p className="truncate" title={request.model}>
                    {request.model}
                  </p>
                  <p className="text-muted-foreground tabular-nums">
                    <Phase request={request} />
                    {doing(request)}, {seconds(request.seconds)}
                    {request.output > 0 && `, ~${tokens(request.output)} tokens`}
                  </p>
                </div>
              ))
            ) : last ? (
              <div className="text-muted-foreground text-sm">
                <p className="truncate" title={last.model}>
                  {last.model}
                </p>
                <p>Last used {ago(last.at)}</p>
              </div>
            ) : (
              <p className="text-muted-foreground text-sm">Not used yet</p>
            )}
          </div>
        );
      })}
    </div>
  );
}

/** The same, for narrow screens: one row per provider. */
function List({ names, running, finished, state }: Spread) {
  return (
    <ul className="divide-y rounded-xl bg-card px-4 lg:hidden">
      {names.map((name) => {
        const here = running.filter((r) => r.provider === name);
        const last = finished.find((r) => r.provider === name);
        return (
          <li
            className="border-l-4 py-2.5 pl-3"
            key={name}
            style={{ borderLeftColor: here.length ? tone(here[0].tier).line : "transparent" }}
          >
            <p className="flex items-center gap-2 font-semibold">
              <Logo
                className="size-6 rounded-md [&_svg]:size-4"
                label={labelOf(state, name)}
                name={name}
              />
              {labelOf(state, name)}
            </p>
            {here.map((request) => (
              <p className="text-sm [overflow-wrap:anywhere]" key={request.id}>
                {request.model}{" "}
                <span className="text-muted-foreground tabular-nums">
                  {doing(request)}, {seconds(request.seconds)}
                </span>
              </p>
            ))}
            {!here.length && (
              <p className="text-muted-foreground text-sm [overflow-wrap:anywhere]">
                {last ? `${last.model}, ${ago(last.at)}` : "Not used yet"}
              </p>
            )}
          </li>
        );
      })}
    </ul>
  );
}

function Detail({ request, state, change }: { request: LiveRequest } & PageProps) {
  const { working, fault, run } = useAction();
  const done = request.status !== null;
  const cached = request.cacheRead + request.cacheWrite;
  const writing = (request.seconds ?? 0) - (request.first ?? 0);
  const facts: [string, string][] = [
    ["Time", seconds(request.seconds)],
    ["First words", request.first === null ? "not yet" : seconds(request.first)],
    [
      "Tokens in",
      done
        ? `${tokens(request.input + cached)}${request.cacheRead ? ` (${share(request.cacheRead, request.input + cached)} from cache)` : ""}`
        : "",
    ],
    [
      "Tokens out",
      `${request.estimated ? "~" : ""}${tokens(request.output)}${request.thinking ? ` (${tokens(request.thinking)} thinking)` : ""}`,
    ],
    ["Speed", done && request.output && writing > 0.2 ? `${Math.round(request.output / writing)} tokens/s` : ""],
    ["Cost", request.cost === null ? "" : request.cost === 0 ? "Free" : `$${request.cost.toFixed(4)}`],
  ];

  return (
    <div className="mt-4 rounded-xl bg-card px-5 py-4" aria-live="polite">
      <p className="flex flex-wrap items-baseline gap-x-2">
        <span className="text-muted-foreground">{done ? "Last request" : "Now"}</span>
        <GroupName name={request.tier} />
        <span className="[overflow-wrap:anywhere]">{request.model || request.requested}</span>
        <span className="text-muted-foreground text-sm">
          {request.provider && labelOf(state, request.provider)}
        </span>
        <span
          className={cn("ml-auto text-sm", request.phase === "failed" && "text-destructive")}
        >
          <Phase request={request} />
          {doing(request)}
          {done && `, ${ago(request.at)}`}
        </span>
      </p>
      <dl className="mt-3 grid grid-cols-2 gap-x-6 gap-y-2 sm:grid-cols-3 xl:grid-cols-6">
        {facts.map(([name, value]) => (
          <div key={name}>
            <dt className="text-muted-foreground text-sm">{name}</dt>
            <dd className="tabular-nums">{value || "–"}</dd>
          </div>
        ))}
      </dl>
      <p className="mt-3 text-sm first-letter:uppercase">{request.reason}</p>
      {request.tried.map((tried) => (
        <p className="text-muted-foreground text-sm" key={tried.model}>
          Tried {tried.model} first: {tried.status ? `error ${tried.status}` : "could not be reached"}
        </p>
      ))}

      {state.logs.text && (request.prompt || request.reply) && (
        <div className="mt-4 grid gap-4 md:grid-cols-2">
          <Said label="Asked" text={request.prompt} />
          <Said label={done ? "Reply" : "Reply so far"} text={request.reply} />
        </div>
      )}
      <div className="mt-4 flex items-center gap-1 text-sm">
        <label className="flex items-center gap-2">
          <input
            checked={state.logs.text}
            className="size-4 accent-(--primary)"
            disabled={working}
            onChange={(event) =>
              run(() => change("logs", "PUT", { text: event.target.checked }))
            }
            type="checkbox"
          />
          Show the messages
        </label>
        <Info about="showing messages">
          Shows what was asked and answered, here and in the terminal. Kept in memory only, for the
          last 30 requests, and never saved.
        </Info>
      </div>
      <Fault>{fault}</Fault>
    </div>
  );
}

function Said({ label, text }: { label: string; text: string }) {
  return (
    <div className="min-w-0">
      <p className="text-muted-foreground text-sm">{label}</p>
      <p className="mt-1 max-h-48 overflow-y-auto whitespace-pre-wrap rounded-md bg-muted px-3 py-2 text-sm [overflow-wrap:anywhere]">
        {text || "–"}
      </p>
    </div>
  );
}

function Recent({ requests, state }: { requests: LiveRequest[]; state: State }) {
  return (
    <div className="mt-4">
      <h3 className="font-medium">Before that</h3>
      <ol className="mt-2 divide-y rounded-xl bg-card px-5 text-sm">
        {requests.map((request) => (
          <li className="flex flex-wrap items-baseline gap-x-2 py-2" key={request.id}>
            <GroupName name={request.tier} />
            <span className="min-w-0 truncate" title={request.model}>
              {request.model}
            </span>
            <span className="text-muted-foreground">{labelOf(state, request.provider)}</span>
            <span
              className={cn(
                "ml-auto text-muted-foreground tabular-nums",
                request.phase === "failed" && "text-destructive",
              )}
            >
              {request.phase === "failed"
                ? `error ${request.status}`
                : `${seconds(request.seconds)}, first words ${seconds(request.first)}, ${tokens(request.output)} out`}
              , {ago(request.at)}
            </span>
          </li>
        ))}
      </ol>
    </div>
  );
}
