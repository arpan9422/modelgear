import { CheckIcon, CircleAlertIcon, CircleCheckIcon, ClockIcon, CopyIcon, PlugIcon } from "lucide-react";
import { motion } from "motion/react";
import { Switch } from "radix-ui";
import { useEffect, useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import {
  call,
  type Group,
  type GroupModel,
  modelName,
  type PageProps,
  type State,
  type Total,
  tone,
  type Tried,
} from "./api";
import { Live } from "./live";
import { Logo } from "./logos";
import { Fault, GroupName, Heading, Info, Part, TryIt, useAction } from "./parts";
import { FreeQuota } from "./quota";

export function Overview({ state, change }: PageProps) {
  const [tried, setTried] = useState<Tried | null>(null);
  const [totals, setTotals] = useState<Total[]>([]);
  const { fault, run } = useAction();

  useEffect(() => {
    const load = () => call<Total[]>("totals").then(setTotals, () => {});
    void load();
    const timer = setInterval(load, 10_000);
    return () => clearInterval(timer);
  }, []);

  const unready = state.providers.filter((provider) => !provider.ready);
  // Light first, heavy last: requests fall through to heavy when nothing else fits.
  const groups = [
    ...state.groups.filter((group) => group.name !== "heavy"),
    ...state.groups.filter((group) => group.name === "heavy"),
  ];

  return (
    <>
      <Heading name="Overview">
        Each new task is judged on this computer, then sent to the group of
        models that suits it.
      </Heading>

      {unready.length > 0 && (
        <p className="mb-6 flex flex-wrap items-center gap-x-2 rounded-lg bg-card px-4 py-3">
          <CircleAlertIcon aria-hidden="true" className="size-4 text-destructive" />
          No key yet for {unready.map((provider) => provider.label).join(", ")}.
          <a className="underline underline-offset-4" href="#providers">
            Add a key
          </a>
        </p>
      )}

      <Live change={change} state={state} />

      <FreeQuota state={state} />

      <TryIt onResult={setTried} />

      <section aria-label="Routes" className="mt-5 divide-y rounded-xl bg-card">
        {groups.map((group) => (
          <Line
            group={group}
            key={group.name}
            state={state}
            totals={totals}
            tried={tried?.tier === group.name ? tried : null}
          />
        ))}
      </section>

      <div className="mt-3 flex flex-wrap items-center gap-x-8 gap-y-2">
        <Setting
          about="routing"
          checked={state.routing}
          info={JUDGES[state.classifier]}
          name="Route automatically"
          onChange={(enabled) => run(() => change("routing", "PUT", { enabled }))}
        >
          {!state.routing && "Everything goes to heavy."}
        </Setting>
        {state.providers.some((provider) => provider.name === "anthropic") && (
          <Setting
            about="keeping Claude's cache"
            checked={state.keepWarm > 0}
            info="Claude forgets a chat after five minutes, and storing it again costs 25 times more than reading it. While you pause, modelgear repeats the last request without asking for an answer, for up to 30 minutes. In a very long chat (250,000 tokens) each time costs about 5 cents."
            name="Keep Claude's cache through pauses"
            onChange={(on) => run(() => change("routing", "PUT", { keep_warm: on ? 30 : 0 }))}
          />
        )}
        <Fault>{fault}</Fault>
      </div>

      <Connect state={state} />
    </>
  );
}

function Setting({
  about,
  checked,
  children,
  info,
  name,
  onChange,
}: {
  about: string;
  checked: boolean;
  children?: React.ReactNode;
  info: string;
  name: string;
  onChange: (on: boolean) => void;
}) {
  const id = useId();
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
      <Switch.Root
        checked={checked}
        className="h-6 w-10 rounded-full bg-input p-0.5 data-[state=checked]:bg-primary"
        id={id}
        onCheckedChange={onChange}
      >
        <Switch.Thumb className="block size-5 rounded-full bg-card transition-transform data-[state=checked]:translate-x-4" />
      </Switch.Root>
      <span className="flex items-center gap-1">
        <label htmlFor={id}>{name}</label>
        <Info about={about}>{info}</Info>
      </span>
      {children && <span className="text-muted-foreground text-sm">{children}</span>}
    </div>
  );
}

const JUDGES = {
  trained: "Tasks are judged by the trained classifier.",
  loading: "Simple word rules judge tasks until the classifier has loaded.",
  words: "Tasks are judged by simple word rules.",
};

/** One route, drawn left to right: what comes in, the group, the models that answer. */
function Line({
  group,
  state,
  totals,
  tried,
}: {
  group: Group;
  state: State;
  totals: Total[];
  tried: Tried | null;
}) {
  const colour = tone(group.name);
  const tasks = state.tasks.filter((task) => task.group === group.name);
  const pooled = new Set(state.free.flatMap((pool) => pool.models)); // shown under Free quota
  const own = !["light", "heavy"].includes(group.name);
  return (
    <div
      className={cn(
        "grid gap-x-4 gap-y-3 px-5 py-5 transition-colors first:rounded-t-xl last:rounded-b-xl lg:grid-cols-[13rem_minmax(9rem,1fr)_minmax(0,2fr)] lg:items-center",
        tried && colour.wash,
        !state.routing && group.name !== "heavy" && "opacity-50",
      )}
    >
      <ul>
        {group.name === "light" && <li>Small, clear tasks</li>}
        {group.name === "heavy" && <li>Hard or unclear tasks</li>}
        {tasks.map((task) => (
          <li key={task.name}>
            Your{" "}
            <a className="underline underline-offset-4" href="#tasks">
              {task.name}
            </a>{" "}
            tasks
          </li>
        ))}
        {own && tasks.length === 0 && (
          <li className="text-muted-foreground">
            Nothing yet.{" "}
            <a className="underline underline-offset-4" href="#tasks">
              Add tasks
            </a>
          </li>
        )}
      </ul>

      <div className="relative flex h-8 items-center">
        <span
          aria-hidden="true"
          className="absolute inset-x-0 h-[3px] rounded-full bg-input"
        />
        {tried && (
          <motion.span
            animate={{ scaleX: 1 }}
            aria-hidden="true"
            className="absolute inset-x-0 h-[3px] origin-left rounded-full"
            initial={{ scaleX: 0 }}
            key={tried.reason}
            style={{ background: colour.line }}
            transition={{ duration: 0.5, ease: "easeOut" }}
          />
        )}
        <a
          className={cn(
            "relative mx-auto max-w-full truncate rounded-full px-3.5 py-1 font-semibold",
            colour.wash,
            colour.text,
          )}
          href="#models"
        >
          <GroupName name={group.name} />
        </a>
      </div>

      <ol className="min-w-0 space-y-1">
        {group.models.map((model, index) => (
          <li className="flex items-start gap-3 py-0.5" key={model.id}>
            {group.use === "order" && group.models.length > 1 && (
              <span className="w-3 shrink-0 pt-1 text-muted-foreground tabular-nums">
                {index + 1}
              </span>
            )}
            <Logo
              className="size-8"
              label={labelOf(state, model.provider)}
              name={model.provider}
            />
            <span className="min-w-0">
              <span className="break-words [overflow-wrap:anywhere]">
                {modelName(model.model)}
              </span>{" "}
              <span className="text-muted-foreground text-sm">
                {labelOf(state, model.provider)}
              </span>
              <Condition model={pooled.has(model.id) ? { ...model, allowance: null } : model} />
              <span className="block text-muted-foreground text-sm tabular-nums">
                {count(totals, group.name, model)}
              </span>
            </span>
          </li>
        ))}
      </ol>
    </div>
  );
}

export const labelOf = (state: State, name: string) =>
  state.providers.find((provider) => provider.name === name)?.label ?? name;

function count(totals: Total[], group: string, model: GroupModel) {
  const rows = totals.filter(
    (row) =>
      row.tier === group &&
      row.provider === model.provider &&
      (model.model === "*" || row.sent === model.model),
  );
  const sum = rows.reduce((total, row) => total + row.requests, 0);
  const input = rows.reduce((total, row) => total + (row.input ?? 0), 0);
  const cached = rows.reduce((total, row) => total + (row.cached ?? 0), 0);
  if (!sum) return "";
  return `${sum.toLocaleString()} in 24 h${cached ? `, ${Math.round((100 * cached) / input)}% from cache` : ""}`;
}

const WHY: Record<number, string> = {
  0: "cannot be reached",
  401: "refused the key",
  402: "is out of credit",
  403: "refused access",
  404: "does not exist there",
  429: "is busy or over its limit",
};

export function Condition({ model }: { model: GroupModel }) {
  if (!model.ready)
    return (
      <span className="flex items-center gap-1 text-destructive text-sm">
        <CircleAlertIcon aria-hidden="true" className="size-3.5" /> Needs a key
      </span>
    );
  if (!model.resting)
    return model.allowance ? (
      <span className="block text-muted-foreground text-sm">
        {model.allowance}
      </span>
    ) : null;
  const { status, seconds, why } = model.resting;
  return (
    <span className="block text-destructive text-sm">
      <ClockIcon aria-hidden="true" className="mr-1 inline size-3.5 align-[-2px]" />
      {why
        ? `Passed over: ${why}`
        : WHY[status]
          ? `This model ${WHY[status]}`
          : `Answered with error ${status}`}
      . Next try in{" "}
      {seconds > 90 ? `${Math.round(seconds / 60)} min` : `${seconds} s`}.
    </span>
  );
}

function Connect({ state }: { state: State }) {
  return (
    <section className="mt-12">
      <Part name="Connect your tools" />
      <ul className="mt-3 divide-y rounded-xl bg-card px-5">
        <li className="grid gap-x-6 gap-y-2 py-4 md:grid-cols-[minmax(0,1fr)_minmax(0,1.2fr)] md:items-center">
          <div className="flex items-center gap-3">
            <Logo label="Claude Code" name="anthropic" />
            <h3 className="flex items-center gap-1 font-medium">
              Claude Code
              <Info about="connecting Claude Code">
                {state.claudeCode
                  ? "Its requests are routed like the ones above. To stop, run: modelgear detach claude-code"
                  : "Run this in the modelgear folder. It shows what will change and asks first."}
              </Info>
            </h3>
          </div>
          {state.claudeCode ? (
            <p className="flex items-center gap-1.5">
              <CircleCheckIcon aria-hidden="true" className="size-4" /> Connected
            </p>
          ) : (
            <Copy text="uv run modelgear attach claude-code" />
          )}
        </li>
        <li className="grid gap-x-6 gap-y-2 py-4 md:grid-cols-[minmax(0,1fr)_minmax(0,1.2fr)] md:items-center">
          <div className="flex items-center gap-3">
            <span
              aria-hidden="true"
              className="grid size-9 shrink-0 place-items-center rounded-lg bg-muted"
            >
              <PlugIcon className="size-5" />
            </span>
            <h3 className="flex items-center gap-1 font-medium">
              Any other tool
              <Info about="connecting other tools">
                It has to speak the Anthropic format. Give it this address, and
                the local key as its API key. That key works only on this
                computer.
              </Info>
            </h3>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <div className="min-w-0 flex-1 basis-52">
              <Copy text={location.origin} />
            </div>
            <Copy
              hidden
              label="Copy local key"
              text={async () =>
                (await call<{ token: string }>("token", "POST", {})).token
              }
            />
          </div>
        </li>
      </ul>
    </section>
  );
}

function Copy({
  text,
  label = "Copy",
  hidden = false,
}: {
  text: string | (() => Promise<string>);
  label?: string;
  hidden?: boolean;
}) {
  const [copied, setCopied] = useState(false);
  const { fault, run } = useAction();
  const copy = () =>
    run(async () => {
      await navigator.clipboard.writeText(
        typeof text === "string" ? text : await text(),
      );
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    });
  const Icon = copied ? CheckIcon : CopyIcon;
  if (hidden) {
    return (
      <div>
        <Button onClick={copy} size="sm" variant="secondary">
          <Icon /> {copied ? "Copied" : label}
        </Button>
        <Fault>{fault}</Fault>
      </div>
    );
  }
  return (
    <div className="flex items-center gap-2 rounded-md bg-muted py-1 pr-1 pl-3">
      <code className="min-w-0 flex-1 overflow-x-auto whitespace-nowrap py-1 text-sm">
        {text as string}
      </code>
      <Button
        aria-label={copied ? "Copied" : `Copy ${text}`}
        onClick={copy}
        size="icon-sm"
        variant="ghost"
      >
        <Icon />
      </Button>
      <Fault>{fault}</Fault>
    </div>
  );
}
