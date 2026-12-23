import { ArrowRightIcon, CircleCheckIcon, ClockIcon, ImageIcon } from "lucide-react";
import { cn } from "@/lib/utils";
import { type FreePool, modelName, type State } from "./api";
import { Logo } from "./logos";
import { labelOf } from "./overview";
import { GroupName, Part } from "./parts";

/** What is left of each free allowance, and which of its models answers next. */
export function FreeQuota({ state }: { state: State }) {
  return (
    <section aria-labelledby="free-quota" className="my-10">
      <Part id="free-quota" name="Free quota">
        <p>
          What is left of the free allowances your models use. When one runs out, its models are
          skipped until it is full again.
        </p>
        <p>
          The numbers are estimates between replies. Some providers only say when nothing is left.
          If your account at a provider is a paid one, its limits show here too.
        </p>
      </Part>
      {state.free.length === 0 ? (
        <p className="mt-2 text-muted-foreground">
          No free models in your groups.{" "}
          <a className="text-foreground underline underline-offset-4" href="#providers">
            Find providers with free models
          </a>
        </p>
      ) : (
        <ul className="mt-3 divide-y rounded-xl bg-card px-5">
          {state.free.map((pool) => (
            <Pool key={pool.models[0]} pool={pool} state={state} />
          ))}
        </ul>
      )}
    </section>
  );
}

function Pool({ pool, state }: { pool: FreePool; state: State }) {
  const label = labelOf(state, pool.provider);
  const empty = pool.windows.some((window) => window.left === 0); // its bar says so
  return (
    <li className="grid gap-x-8 gap-y-3 py-4 md:grid-cols-2 md:items-center">
      <div className="flex min-w-0 items-start gap-3">
        <Logo label={label} name={pool.provider} />
        <div className="min-w-0">
          <h3 className="font-medium">{label}</h3>
          <ul className="space-y-1 text-sm">
            {pool.models.map((id) => (
              <Member id={id} key={id} pool={pool} state={state} />
            ))}
          </ul>
        </div>
      </div>
      <div className="space-y-3 text-sm">
        {pool.short && !empty && (
          <p className="text-destructive">
            <ClockIcon aria-hidden="true" className="mr-1 inline size-3.5 align-[-2px]" />
            Skipped: {pool.short.why}. Back {when(pool.short.seconds)}.
          </p>
        )}
        {pool.windows.map((window) => (
          <Bar key={window.what} label={label} window={window} />
        ))}
        {!pool.short && pool.windows.length === 0 && (
          <p className="text-muted-foreground">
            {pool.replied ? (
              <>
                <CircleCheckIcon
                  aria-hidden="true"
                  className="mr-1 inline size-3.5 align-[-2px]"
                />
                Available. {label} does not say how much is left.
              </>
            ) : (
              "Not used yet since modelgear started."
            )}
          </p>
        )}
      </div>
    </li>
  );
}

/** One model that draws on the allowance, and the groups where it is next in line. */
function Member({ id, pool, state }: { id: string; pool: FreePool; state: State }) {
  const next = state.groups.filter((group) => {
    const able = group.models.filter((model) => model.ready && !model.resting);
    return group.use === "turns"
      ? able.some((model) => model.id === id)
      : able[0]?.id === id;
  });
  const resting = state.groups
    .flatMap((group) => group.models)
    .find((model) => model.id === id)?.resting;
  return (
    <li>
      <span className="text-muted-foreground [overflow-wrap:anywhere]">
        {modelName(id.slice(pool.provider.length + 1))}
      </span>
      <span className="flex flex-wrap items-center gap-x-3">
        {next.map((group) => (
          <span className="inline-flex items-center gap-1" key={group.name}>
            <ArrowRightIcon aria-hidden="true" className="size-3.5" />
            {group.use === "turns" ? "Takes turns in" : "Next for"}
            <GroupName name={group.name} />
          </span>
        ))}
        {state.images.describeWith === id && (
          <span className="inline-flex items-center gap-1">
            <ImageIcon aria-hidden="true" className="size-3.5" /> Describes images
          </span>
        )}
        {resting && !pool.short && (
          <span className="text-destructive">
            Skipped after an error, back {when(resting.seconds)}
          </span>
        )}
      </span>
    </li>
  );
}

function Bar({ window: { what, left, limit, daily, seconds }, label }: {
  window: FreePool["windows"][number];
  label: string;
}) {
  const share = Math.min(Math.max(left / limit, 0), 1);
  return (
    <div>
      <p className="flex flex-wrap justify-between gap-x-3">
        <span>
          <span className={cn("font-medium", left === 0 && "text-destructive")}>
            {left.toLocaleString()}
          </span>{" "}
          of {limit.toLocaleString()} {what} left
          {daily ? " today" : what === "tokens" && " this minute"}
        </span>
        {seconds !== null && left < limit && (
          <span className={left === 0 ? "text-destructive" : "text-muted-foreground"}>
            {left === 0 ? "Skipped, back" : "Full"} {when(seconds)}
          </span>
        )}
      </p>
      <div
        aria-label={`${label}: ${what} left`}
        aria-valuemax={limit}
        aria-valuemin={0}
        aria-valuenow={Math.min(Math.max(left, 0), limit)}
        className="mt-1.5 h-2 overflow-hidden rounded-full bg-input/50"
        role="meter"
      >
        <div
          className="h-full rounded-full bg-primary transition-[width] duration-500 motion-reduce:transition-none"
          style={{ width: `${share * 100}%` }}
        />
      </div>
    </div>
  );
}

/** "in 12 min" for a short wait, a time of day for a long one. */
function when(seconds: number) {
  if (seconds < 90) return `in ${Math.max(seconds, 1)} s`;
  if (seconds < 5400) return `in ${Math.round(seconds / 60)} min`;
  const then = new Date(Date.now() + seconds * 1000);
  const time = then.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
  return `${then.toDateString() === new Date().toDateString() ? "at" : "tomorrow at"} ${time}`;
}
