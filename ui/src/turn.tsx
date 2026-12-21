import { getToolName, isToolUIPart } from "ai";
import { Message, MessageContent, MessageResponse } from "@/components/ai-elements/message";
import {
  Reasoning,
  ReasoningContent,
  ReasoningTrigger,
} from "@/components/ai-elements/reasoning";
import { Shimmer } from "@/components/ai-elements/shimmer";
import { Tool, ToolContent, ToolHeader } from "@/components/ai-elements/tool";
import { cn } from "@/lib/utils";
import { type ChatMessage, type Route, type Tier, title, tone } from "./api";

const routeOf = (message?: ChatMessage): Route | undefined =>
  message?.parts.findLast((part) => part.type === "data-route")?.data;

export function Turn({
  message,
  previous,
  live,
}: {
  message: ChatMessage;
  previous?: ChatMessage;
  live: boolean;
}) {
  if (message.role === "user") {
    const before = routeOf(previous)?.tier;
    return (
      <div className="flex gap-4">
        {before ? <Track from={before} to={before} /> : <div className="track" />}
        <Message className="min-w-0 py-4" from="user">
          <MessageContent className="text-base">
            {message.parts.map((part, i) =>
              part.type === "text" ? (
                <p className="whitespace-pre-wrap break-words" key={i}>
                  {part.text}
                </p>
              ) : null,
            )}
          </MessageContent>
        </Message>
      </div>
    );
  }

  const routes = message.parts.filter((part) => part.type === "data-route").map((p) => p.data);
  const route = routes.at(-1);
  // Later steps only say "same task", so the first one holds the real reason.
  const reason = routes[0]?.tier === route?.tier ? routes[0]?.reason : route?.reason;
  const from = routeOf(previous)?.tier ?? route?.tier;
  const started = message.parts.some(
    (part) => isToolUIPart(part) || ((part.type === "text" || part.type === "reasoning") && part.text),
  );

  return (
    <div className="flex gap-4">
      {route && from ? <Track from={from} mark to={route.tier} /> : <div className="track" />}
      <Message className="min-w-0 max-w-full pt-1 pb-4" from="assistant">
        {route && <RouteLine reason={reason ?? ""} route={route} routes={routes} />}
        <MessageContent className="w-full text-base leading-relaxed">
          {message.parts.map((part, i) => {
            if (part.type === "text") {
              return <MessageResponse key={i}>{part.text}</MessageResponse>;
            }
            if (part.type === "reasoning" && part.text) {
              return (
                <Reasoning
                  className="mb-0"
                  defaultOpen={false}
                  isStreaming={live && part.state === "streaming"}
                  key={i}
                >
                  <ReasoningTrigger
                    getThinkingMessage={(thinking) =>
                      thinking ? <Shimmer>Thinking…</Shimmer> : "Show thinking"
                    }
                  />
                  <ReasoningContent>{part.text}</ReasoningContent>
                </Reasoning>
              );
            }
            if (isToolUIPart(part)) return <ToolCard key={part.toolCallId} live={live} part={part} />;
            return null;
          })}
          {!started && live && <Shimmer>Writing…</Shimmer>}
          {!started && !live && <p className="text-muted-foreground">No answer arrived.</p>}
        </MessageContent>
      </Message>
    </div>
  );
}

const lane = (tier: Tier) => (tier === "light" ? 9 : 27);

/** One stretch of the line down the side: left lane light, right lane heavy and your own groups. */
function Track({ from, to, mark = false }: { from: Tier; to: Tier; mark?: boolean }) {
  const start = lane(from);
  const end = lane(to);
  return (
    <div aria-hidden="true" className="track">
      <svg>
        <title>{`${from} to ${to}`}</title>
        {start !== end && (
          <path
            d={`M${start} 0 C${start} 14 ${end} 4 ${end} 18`}
            fill="none"
            stroke="var(--input)"
            strokeWidth="3"
          />
        )}
        <line
          stroke={mark ? tone(to).line : "var(--input)"}
          strokeWidth="3"
          x1={end}
          x2={end}
          y1={start === end ? 0 : 18}
          y2="100%"
        />
        {mark && <circle cx={end} cy="18" fill={tone(to).line} r="6.5" />}
      </svg>
    </div>
  );
}

function RouteLine({
  route,
  routes,
  reason,
}: {
  route: Route;
  routes: Route[];
  reason: string;
}) {
  const sum = (key: "input" | "cached" | "output") =>
    routes.reduce((total, r) => total + (r[key] ?? 0), 0);
  const done = route.output !== undefined;
  return (
    <details className="group/route w-full text-sm">
      <summary className="flex list-none flex-wrap items-baseline gap-x-2 rounded-sm py-1 [&::-webkit-details-marker]:hidden">
        <span className={cn("font-semibold", tone(route.tier).text)}>{title(route.tier)}</span>
        <span className="break-all">{route.model}</span>
        <span className="text-muted-foreground underline decoration-dotted underline-offset-4 group-open/route:no-underline">
          Why?
        </span>
      </summary>
      <dl className="mt-1 mb-2 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 rounded-md bg-muted p-3">
        <dt className="text-muted-foreground">Reason</dt>
        <dd className="first-letter:uppercase">{reason}</dd>
        <dt className="text-muted-foreground">Provider</dt>
        <dd>{route.provider}</dd>
        <dt className="text-muted-foreground">Model calls</dt>
        <dd>{routes.length}</dd>
        {done && (
          <>
            <dt className="text-muted-foreground">Tokens</dt>
            <dd>
              {sum("input").toLocaleString()} read ({sum("cached").toLocaleString()} from cache),{" "}
              {sum("output").toLocaleString()} written
            </dd>
          </>
        )}
      </dl>
    </details>
  );
}

const TOOL_NAMES: Record<string, string> = {
  calculate: "Calculate",
  current_time: "Check the time",
  list_files: "List files",
  read_file: "Read file",
  write_file: "Write file",
};

type ToolPart = Extract<ChatMessage["parts"][number], { toolCallId: string }>;

function ToolCard({ part, live }: { part: ToolPart; live: boolean }) {
  const name = getToolName(part);
  const input = (part.input ?? {}) as Record<string, unknown>;
  const subject = input.expression ?? input.name;
  const title = `${TOOL_NAMES[name] ?? name}${subject ? `: ${String(subject)}` : ""}`;
  const failed = part.state === "output-error";
  const finished = failed || part.state === "output-available";
  // A stopped reply leaves its last tool unfinished for good.
  const status = failed ? "Failed" : finished ? "Done" : live ? "Working" : "Stopped";
  const result = failed ? part.errorText : finished ? String(part.output) : null;
  return (
    <Tool className="mb-0 bg-card">
      <ToolHeader
        className="gap-3 px-3 py-2.5 text-left [&_span]:break-all"
        state={part.state}
        status={status}
        title={title}
        {...(part.type === "dynamic-tool"
          ? { type: part.type, toolName: name }
          : { type: part.type as `tool-${string}` })}
      />
      <ToolContent className="space-y-3 border-t p-3 text-sm">
        {typeof input.content === "string" && <Text label="Content" text={input.content} />}
        {result !== null && <Text fault={failed} label={failed ? "Problem" : "Result"} text={result} />}
        {result === null && <p className="text-muted-foreground">No result yet.</p>}
      </ToolContent>
    </Tool>
  );
}

function Text({ label, text, fault }: { label: string; text: string; fault?: boolean }) {
  return (
    <div>
      <h4 className="text-muted-foreground">{label}</h4>
      <pre
        className={cn(
          "mt-1 max-h-72 overflow-auto whitespace-pre-wrap break-words font-sans",
          fault && "text-destructive",
        )}
      >
        {text}
      </pre>
    </div>
  );
}
