import { XIcon } from "lucide-react";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { call, type RequestRow } from "./api";

/** Everything the router handled, from this page, Claude Code or any other agent. */
export function History({ busy, onClose }: { busy: boolean; onClose: () => void }) {
  const [rows, setRows] = useState<RequestRow[] | null>(null);
  const [trouble, setTrouble] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    const load = () =>
      call<RequestRow[]>("requests").then(
        (found) => {
          if (!live) return;
          setRows(found);
          setTrouble(null);
        },
        (error: Error) => live && setTrouble(error.message || "Sign in again to see this."),
      );
    void load();
    const timer = setInterval(load, busy ? 1500 : 5000);
    return () => {
      live = false;
      clearInterval(timer);
    };
  }, [busy]);

  const light = rows?.filter((row) => row.tier === "light").length ?? 0;
  return (
    <aside
      aria-label="Requests"
      className="fixed inset-0 z-20 flex flex-col bg-card md:static md:w-96 md:border-l"
    >
      <header className="flex items-start gap-2 px-5 pt-3 pb-4">
        <div className="mr-auto">
          <h2 className="font-semibold text-lg tracking-tight">Requests</h2>
          {!!rows?.length && (
            <p className="text-muted-foreground text-sm">
              {light} of the last {rows.length} went light
            </p>
          )}
        </div>
        <Button aria-label="Close requests" onClick={onClose} size="icon-sm" variant="ghost">
          <XIcon />
        </Button>
      </header>
      {trouble && (
        <p className="px-5 text-destructive text-sm" role="alert">
          {trouble}
        </p>
      )}
      {rows?.length === 0 && (
        <p className="px-5 text-muted-foreground">
          Nothing yet. Requests from this chat and from Claude Code will show up here.
        </p>
      )}
      <ol className="min-h-0 flex-1 divide-y overflow-y-auto px-5 pb-5">
        {rows?.map((row) => (
          <li className="py-3 text-sm" key={row.id}>
            <div className="flex items-baseline gap-2">
              <span className={cn("font-semibold", row.tier === "light" ? "text-light" : "text-heavy")}>
                {row.tier === "light" ? "Light" : "Heavy"}
              </span>
              <span className="min-w-0 truncate" title={row.sent}>
                {row.sent}
              </span>
              <time className="ml-auto shrink-0 text-muted-foreground">
                {new Date(row.at * 1000).toLocaleTimeString([], {
                  hour: "2-digit",
                  minute: "2-digit",
                })}
              </time>
            </div>
            <p className="mt-0.5 first-letter:uppercase">{row.reason}</p>
            <p className="mt-0.5 text-muted-foreground">
              {row.status === 200 ? (
                <>
                  {(row.input + row.cache_write + row.cache_read).toLocaleString()} tokens in,{" "}
                  {row.output.toLocaleString()} out, {row.seconds.toFixed(1)}s
                  {row.complete ? "" : ", cut short"}
                </>
              ) : (
                <span className="text-destructive">Error {row.status} from the provider</span>
              )}
            </p>
          </li>
        ))}
      </ol>
    </aside>
  );
}
