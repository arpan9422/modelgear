import type { Helper, HelperRun, PageProps } from "./api";
import { Choose, Fault, useAction } from "./parts";

const LIMITS = [10, 20, 40, 60, 120];

/** Other companies' agents that Claude Code can hand a whole task to, on the person's own plan. */
export function Helpers({ state, change }: PageProps) {
  return (
    <section aria-labelledby="helpers" className="mt-10">
      <h2 className="font-semibold text-xl tracking-tight" id="helpers">
        Helpers
      </h2>
      <p className="mt-2 max-w-2xl text-muted-foreground">
        Claude Code can hand a whole task to another company's agent, which does
        it on your own plan with that company and sends back the answer.
        modelgear only starts that agent's official program. It never sees the
        agent's sign-in, and never uses it as a model.
      </p>
      <ul className="mt-4 divide-y rounded-xl bg-card px-5">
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
    body: Partial<Pick<Helper, "edits" | "commands" | "minutes">>,
  ) => void run(() => change(`helpers/${helper.name}`, "PUT", body));
  const command = `/${helper.name}`;

  return (
    <li className="py-4">
      <div className="flex flex-wrap items-baseline gap-x-2">
        <h3 className="font-medium">{helper.label}</h3>
        <span className="text-muted-foreground text-sm">
          by {helper.company}
        </span>
      </div>
      <p className="mt-1 max-w-2xl text-sm">
        {!helper.installed ? (
          <>
            <span className="text-destructive">
              Not installed on this computer.
            </span>{" "}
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
            Ready in Claude Code. Type <code>{command}</code> and a task, or ask
            Claude to hand a task to {helper.label}.
          </>
        ) : (
          <>
            Installed. Run <code>modelgear attach claude-code</code> to add{" "}
            <code>{command}</code> to Claude Code.
          </>
        )}
      </p>
      <p className="mt-1 max-w-2xl text-muted-foreground text-sm">
        It uses your {helper.label} plan, and the files it reads are sent to{" "}
        {helper.company}.{" "}
        <a
          className="underline underline-offset-2"
          href={helper.rules}
          rel="noreferrer"
          target="_blank"
        >
          {helper.label}'s terms
        </a>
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
            Can change files in the project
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
              Can run commands
            </label>
          )}
          <div className="flex items-center gap-2 text-sm">
            <label htmlFor={`${helper.name}-minutes`}>Stop it after</label>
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
        </div>
      )}
      {helper.installed && (
        <p className="mt-2 text-muted-foreground text-sm">{helper.allowed}</p>
      )}
      <div aria-live="polite" className="mt-1 text-sm">
        {helper.last && (
          <Last count={helper.runs} label={helper.label} last={helper.last} />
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
  failed: "failed",
  timeout: "ran out of time",
  cancelled: "was stopped",
};

function Last({
  last,
  count,
  label,
}: {
  last: HelperRun;
  count: number;
  label: string;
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
    <p className="text-muted-foreground">
      {count.toLocaleString()} task{count === 1 ? "" : "s"} in the last 30 days.
      The last one, on {time}, {OUTCOME[last.status] ?? last.status}
      {took}
      {tokens}. {label} did it on your own plan.
    </p>
  );
}
