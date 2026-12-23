import {
  BrainIcon,
  CircleAlertIcon,
  CircleCheckIcon,
  ExternalLinkIcon,
  FilePenIcon,
  HistoryIcon,
  TerminalIcon,
  TimerIcon,
} from "lucide-react";
import type { Helper, HelperRun, PageProps } from "./api";
import { Logo } from "./logos";
import { Choose, Fault, Info, Part, useAction } from "./parts";

const LIMITS = [10, 20, 40, 60, 120];

/** Other companies' agents that Claude Code can hand a whole task to, on the person's own plan. */
export function Helpers({ state, change }: PageProps) {
  return (
    <section aria-labelledby="helpers" className="mt-10">
      <Part id="helpers" name="Helpers">
        <p>
          Claude Code can hand a whole task to another company's agent, which
          does it on your own plan with that company.
        </p>
        <p>
          modelgear only starts its official program. It never sees the sign-in,
          and never uses it as a model.
        </p>
      </Part>
      <ul className="mt-3 divide-y rounded-xl bg-card px-5">
        {state.helpers.map((helper) => (
          <Row change={change} helper={helper} key={helper.name} />
        ))}
      </ul>
    </section>
  );
}

function Row({
  helper,
  change,
}: {
  helper: Helper;
  change: PageProps["change"];
}) {
  const { working, fault, run } = useAction();
  const save = (
    body: Partial<Pick<Helper, "edits" | "commands" | "minutes" | "effort">>,
  ) => void run(() => change(`helpers/${helper.name}`, "PUT", body));
  const command = `/${helper.name}`;

  return (
    <li className="py-4">
      <div className="flex items-center gap-3">
        <Logo label={helper.label} name={helper.name} />
        <div className="mr-auto min-w-0">
          <h3 className="flex items-center gap-1 font-medium">
            {helper.label}
            <Info about={helper.label}>
              <p>
                It uses your {helper.label} plan, and the files it reads are sent
                to {helper.company}.
              </p>
              {helper.installed && <p>{helper.allowed}</p>}
            </Info>
          </h3>
          <p className="flex items-center gap-1 text-sm">
            {helper.installed && helper.connected ? (
              <CircleCheckIcon aria-hidden="true" className="size-3.5" />
            ) : (
              <CircleAlertIcon aria-hidden="true" className="size-3.5" />
            )}
            {!helper.installed
              ? "Not installed"
              : helper.connected
                ? "Ready"
                : "Not in Claude Code yet"}
          </p>
        </div>
        <a
          className="inline-flex items-center gap-1 text-muted-foreground text-sm underline underline-offset-4 hover:text-foreground"
          href={helper.rules}
          rel="noreferrer"
          target="_blank"
        >
          Terms <ExternalLinkIcon aria-hidden="true" className="size-3.5" />
        </a>
      </div>
      <p className="mt-2 max-w-2xl text-sm">
        {!helper.installed ? (
          <>
            <a
              className="underline underline-offset-2"
              href={helper.install}
              rel="noreferrer"
              target="_blank"
            >
              Install {helper.label}'s command-line tool
            </a>
            , <Coded text={helper.signIn} /> to sign in, then run{" "}
            <code>modelgear attach claude-code</code>.
          </>
        ) : helper.connected ? (
          <>
            In Claude Code, type <code>{command}</code> and a task.
          </>
        ) : (
          <>
            Run <code>modelgear attach claude-code</code> to add{" "}
            <code>{command}</code>.
          </>
        )}
      </p>
      {helper.installed && (
        <div className="mt-3 flex flex-wrap items-center gap-x-6 gap-y-3">
          <label className="flex items-center gap-2 text-sm">
            <input
              checked={helper.edits}
              className="size-4 accent-(--primary)"
              disabled={working}
              onChange={(event) => save({ edits: event.target.checked })}
              type="checkbox"
            />
            <FilePenIcon aria-hidden="true" className="size-4" /> Can edit files
          </label>
          {!helper.sandboxed && (
            <label className="flex items-center gap-2 text-sm has-disabled:text-muted-foreground">
              <input
                checked={helper.edits && helper.commands}
                className="size-4 accent-(--primary)"
                disabled={working || !helper.edits}
                onChange={(event) => save({ commands: event.target.checked })}
                type="checkbox"
              />
              <TerminalIcon aria-hidden="true" className="size-4" /> Can run
              commands
            </label>
          )}
          <div className="flex items-center gap-2 text-sm">
            <label
              className="flex items-center gap-1.5"
              htmlFor={`${helper.name}-minutes`}
            >
              <TimerIcon aria-hidden="true" className="size-4" /> Stop after
            </label>
            <Choose
              className="h-8 w-32"
              id={`${helper.name}-minutes`}
              onChange={(value) => save({ minutes: Number(value) })}
              options={[...new Set([...LIMITS, helper.minutes])]
                .sort((a, b) => a - b)
                .map((minutes) => ({
                  value: String(minutes),
                  label: `${minutes} minutes`,
                }))}
              value={String(helper.minutes)}
            />
          </div>
          {helper.effort && (
            <div className="flex items-center gap-2 text-sm">
              <label
                className="flex items-center gap-1.5"
                htmlFor={`${helper.name}-effort`}
              >
                <BrainIcon aria-hidden="true" className="size-4" /> Thinking
              </label>
              <Choose
                className="h-8 w-44"
                id={`${helper.name}-effort`}
                onChange={(value) =>
                  save({ effort: value as Helper["effort"] })
                }
                options={[
                  { value: "own", label: `As set in ${helper.label}` },
                  { value: "low", label: "Low" },
                  { value: "medium", label: "Medium" },
                  { value: "high", label: "High" },
                ]}
                value={helper.effort}
              />
            </div>
          )}
        </div>
      )}
      <div aria-live="polite" className="mt-1 text-sm">
        {helper.last && (
          <Last count={helper.runs} last={helper.last} />
        )}
        <Fault>{fault}</Fault>
      </div>
    </li>
  );
}

/** Text where `this` marks a command. */
function Coded({ text }: { text: string }) {
  return (
    <>
      {text.split("`").map((part, i) =>
        // biome-ignore lint/suspicious/noArrayIndexKey: the parts never move
        i % 2 ? <code key={i}>{part}</code> : <span key={i}>{part}</span>,
      )}
    </>
  );
}

const OUTCOME: Record<HelperRun["status"], string> = {
  done: "finished",
  unfinished: "stopped with work left",
  failed: "failed",
  timeout: "ran out of time",
  cancelled: "was stopped",
};

function Last({
  last,
  count,
}: {
  last: HelperRun;
  count: number;
}) {
  const date = new Date(last.at * 1000);
  const time = date.toLocaleString([], {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
  const took = last.seconds != null ? ` in ${Math.round(last.seconds)} s` : "";
  const tokens = last.tokens ? `, ${last.tokens.toLocaleString()} tokens` : "";
  return (
    <p className="mt-2 flex items-start gap-1.5 text-muted-foreground">
      <HistoryIcon aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
      <span>
        {count.toLocaleString()} task{count === 1 ? "" : "s"} in 30 days. The
        last, on {time}, {OUTCOME[last.status] ?? last.status}
        {took}
        {tokens}.
      </span>
    </p>
  );
}
