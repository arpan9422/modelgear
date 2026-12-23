import {
  ArrowDownToLineIcon,
  ArrowUpFromLineIcon,
  CircleAlertIcon,
  ClockIcon,
  type LucideIcon,
  ZapIcon,
} from "lucide-react";
import { type ReactNode, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { call, type PageProps, type RequestRow, type Total } from "./api";
import { Logo } from "./logos";
import { labelOf } from "./overview";
import { Fault, GroupName, Heading, Part, useAction } from "./parts";

/** Everything the router handled, from the Playground, Claude Code or any other agent. */
export function Requests({ state, change }: PageProps) {
  const [rows, setRows] = useState<RequestRow[] | null>(null);
  const [fixed, setFixed] = useState<Record<number, string>>({});
  const fixing = useAction();
  const [totals, setTotals] = useState<Total[]>([]);
  const [trouble, setTrouble] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    const load = async () => {
      try {
        const [found, sums] = await Promise.all([
          call<RequestRow[]>("requests"),
          call<Total[]>("totals"),
        ]);
        if (!live) return;
        setRows(found);
        setTotals(sums);
        setTrouble(null);
      } catch (error) {
        if (live) setTrouble((error as Error).message);
      }
    };
    void load();
    const timer = setInterval(load, 4000);
    return () => {
      live = false;
      clearInterval(timer);
    };
  }, []);

  return (
    <>
      <Heading name="Requests">
        Which model answered, and why. What you and the models wrote is never
        saved.
      </Heading>
      <Fault>{trouble}</Fault>
      {rows?.length === 0 && (
        <p>
          Nothing yet.{" "}
          <a className="underline underline-offset-4" href="#playground">
            Send a message in the Playground
          </a>{" "}
          or connect a tool on the Overview page.
        </p>
      )}

      {totals.length > 0 && (
        <section className="mb-10">
          <Part name="Last 24 hours" />
          <div className="mt-3 overflow-x-auto rounded-xl bg-card px-5 py-2">
            <table className="w-full text-left">
              <thead className="text-muted-foreground text-sm">
                <tr className="border-b">
                  <th className="py-2 pr-4 font-normal">Model</th>
                  <th className="py-2 pr-4 font-normal">Group</th>
                  <Number head>Requests</Number>
                  <Number head>Failed</Number>
                  <Number head>Tokens in</Number>
                  <Number head>From cache</Number>
                  <Number head>Tokens out</Number>
                  <Number head>Average time</Number>
                </tr>
              </thead>
              <tbody className="divide-y">
                {totals.map((row) => (
                  <tr key={`${row.tier}/${row.provider}/${row.sent}`}>
                    <td className="min-w-52 py-2 pr-4">
                      <span className="[overflow-wrap:anywhere]">
                        {row.sent}
                      </span>{" "}
                      <span className="text-muted-foreground text-sm">
                        {row.provider && labelOf(state, row.provider)}
                      </span>
                    </td>
                    <td className="py-2 pr-4">
                      <GroupName name={row.tier} />
                    </td>
                    <Number>{row.requests.toLocaleString()}</Number>
                    <Number>
                      {row.failed ? row.failed.toLocaleString() : "0"}
                    </Number>
                    <Number>{(row.input ?? 0).toLocaleString()}</Number>
                    <Number>{share(row.cached, row.input)}</Number>
                    <Number>{(row.output ?? 0).toLocaleString()}</Number>
                    <Number>
                      {row.seconds === null
                        ? ""
                        : `${row.seconds.toFixed(1)} s`}
                    </Number>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {!!rows?.length && (
        <section>
          <Part name="Latest" />
          <ol className="mt-3 divide-y rounded-xl bg-card px-5">
            {rows.map((row) => (
              <li className="py-3" key={row.id}>
                <div className="flex items-center gap-2">
                  <GroupName name={row.tier} />
                  {row.provider && (
                    <Logo
                      className="size-6 rounded-md [&_svg]:size-4"
                      label={labelOf(state, row.provider)}
                      name={row.provider}
                    />
                  )}
                  <span className="min-w-0 truncate" title={row.sent}>
                    {row.sent}
                  </span>
                  <time className="ml-auto shrink-0 text-muted-foreground text-sm tabular-nums">
                    {when(row.at)}
                  </time>
                </div>
                <p className="text-sm first-letter:uppercase">{row.reason}</p>
                {row.status === 200 ? (
                  <ul className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1 text-muted-foreground text-sm tabular-nums">
                    <Fact icon={ArrowUpFromLineIcon} what="Tokens in">
                      {(row.input + row.cache_write + row.cache_read).toLocaleString()}
                      {row.cache_read
                        ? ` (${share(row.cache_read, row.input + row.cache_write + row.cache_read)} from cache)`
                        : ""}
                    </Fact>
                    <Fact icon={ArrowDownToLineIcon} what="Tokens out">
                      {row.output.toLocaleString()}
                      {row.thinking ? ` (${row.thinking.toLocaleString()} thinking)` : ""}
                    </Fact>
                    <Fact icon={ClockIcon} what="Total time">
                      {row.seconds.toFixed(1)} s
                    </Fact>
                    {row.first !== null && (
                      <Fact icon={ZapIcon} what="Time to the first words">
                        {row.first.toFixed(1)} s
                      </Fact>
                    )}
                    {!row.complete && <li>Cut short</li>}
                  </ul>
                ) : (
                  <p className="mt-1 flex items-center gap-1.5 text-destructive text-sm">
                    <CircleAlertIcon aria-hidden="true" className="size-4" /> Error {row.status} from
                    the provider
                  </p>
                )}
                {fixed[row.id] ? (
                  <p className="mt-1 text-sm">
                    Noted. Tasks like this one will go to{" "}
                    <GroupName name={fixed[row.id]} />.
                  </p>
                ) : (
                  row.correctTo && (
                    <Button
                      className="mt-1 -ml-2"
                      disabled={fixing.working}
                      onClick={async () => {
                        const tier = row.correctTo as string;
                        const done = await fixing.run(() =>
                          change(`corrections/${row.id}`, "PUT", { tier }),
                        );
                        if (done)
                          setFixed((was) => ({ ...was, [row.id]: tier }));
                      }}
                      size="sm"
                      variant="ghost"
                    >
                      Should have gone {row.correctTo}
                    </Button>
                  )
                )}
              </li>
            ))}
          </ol>
          <Fault>{fixing.fault}</Fault>
        </section>
      )}
    </>
  );
}

function Fact({
  icon: Icon,
  what,
  children,
}: {
  icon: LucideIcon;
  what: string;
  children: ReactNode;
}) {
  return (
    <li className="flex items-center gap-1.5" title={what}>
      <Icon aria-hidden="true" className="size-3.5" />
      <span className="sr-only">{what}:</span>
      <span>{children}</span>
    </li>
  );
}

export function share(part: number | null, whole: number | null) {
  return whole ? `${Math.round((100 * (part ?? 0)) / whole)}%` : "";
}

function when(at: number) {
  const date = new Date(at * 1000);
  const time = date.toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
  });
  if (date.toDateString() === new Date().toDateString()) return time;
  return `${date.toLocaleDateString([], { day: "numeric", month: "short" })}, ${time}`;
}

function Number({
  children,
  head = false,
}: {
  children: ReactNode;
  head?: boolean;
}) {
  const Cell = head ? "th" : "td";
  return (
    <Cell className="whitespace-nowrap py-2 pl-4 text-right font-normal tabular-nums">
      {children}
    </Cell>
  );
}
