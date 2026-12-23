import {
  BoxesIcon,
  KeyRoundIcon,
  LogOutIcon,
  type LucideIcon,
  MessageSquareIcon,
  NotebookTextIcon,
  PlugIcon,
  RouteIcon,
  ScrollTextIcon,
  TagsIcon,
} from "lucide-react";
import { lazy, type ReactNode, Suspense, useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { call, type PageProps, type Session, SignedOut, type State, session } from "./api";
import { ChangePassword, Door } from "./door";
import { Memory } from "./memory";
import { Models } from "./models";
import { Overview } from "./overview";
import { IconButton, Mark, Popup } from "./parts";
import { Providers } from "./providers";
import { Requests } from "./requests";
import { Tasks } from "./tasks";

// Most of the page's weight: it draws code, tables and diagrams.
const Playground = lazy(async () => ({ default: (await import("./playground")).Playground }));

const PAGES: Record<string, { label: string; icon: LucideIcon }> = {
  overview: { label: "Overview", icon: RouteIcon },
  providers: { label: "Providers", icon: PlugIcon },
  models: { label: "Models", icon: BoxesIcon },
  tasks: { label: "Tasks", icon: TagsIcon },
  memory: { label: "Memory", icon: NotebookTextIcon },
  requests: { label: "Requests", icon: ScrollTextIcon },
  playground: { label: "Playground", icon: MessageSquareIcon },
};

const pageNow = () => {
  const name = location.hash.slice(1);
  return Object.hasOwn(PAGES, name) ? name : "overview";
};

/** Shows the sign-in page until this browser may see the rest. */
export function App() {
  const [now, setNow] = useState<Session | null>(null);
  const [trouble, setTrouble] = useState<string | null>(null);
  const look = useCallback(async () => {
    try {
      setNow(await session());
      setTrouble(null);
    } catch (error) {
      setTrouble((error as Error).message);
    }
  }, []);
  useEffect(() => void look(), [look]);

  if (!now) {
    return trouble ? (
      <Notice title="Can't reach modelgear">
        {trouble}
        <Button className="mt-4" onClick={look}>
          Try again
        </Button>
      </Notice>
    ) : null;
  }
  if (!now.signedIn || !now.password) return <Door now={now} onChange={setNow} />;
  return <Inside onLeave={look} />;
}

function Inside({ onLeave }: { onLeave: () => Promise<void> }) {
  const [state, setState] = useState<State | null>(null);
  const [trouble, setTrouble] = useState<string | null>(null);
  const [changing, setChanging] = useState(false);
  const [page, setPage] = useState(pageNow);
  // Kept once opened, so a reply goes on while you look at another page.
  const [chatOpened, setChatOpened] = useState(page === "playground");

  const refresh = useCallback(async () => {
    try {
      setState(await call<State>("state"));
      setTrouble(null);
    } catch (error) {
      if (error instanceof SignedOut) void onLeave();
      else setTrouble((error as Error).message);
    }
  }, [onLeave]);

  useEffect(() => {
    void refresh();
    const timer = setInterval(() => !document.hidden && void refresh(), 10_000);
    const turn = () => {
      setPage(pageNow());
      if (pageNow() === "playground") setChatOpened(true);
      void refresh();
    };
    window.addEventListener("hashchange", turn);
    return () => {
      clearInterval(timer);
      window.removeEventListener("hashchange", turn);
    };
  }, [refresh]);

  useEffect(() => {
    document.title = `${PAGES[page].label} - modelgear`;
  }, [page]);

  const change = useCallback(
    async (path: string, method: string, body?: unknown) => {
      const next = await call<State>(path, method, body);
      setState(next);
      return next;
    },
    [],
  );

  const leave = async () => {
    try {
      await session("session", "DELETE", {});
      sessionStorage.clear(); // the Playground's last chat
      await onLeave();
    } catch (error) {
      setTrouble((error as Error).message);
    }
  };

  if (!state) {
    return trouble ? (
      <Notice title="Can't reach modelgear">
        {trouble}
        <Button className="mt-4" onClick={refresh}>
          Try again
        </Button>
      </Notice>
    ) : null;
  }

  const props: PageProps = { state, change };
  return (
    <div className="flex h-full flex-col md:flex-row">
      <div className="flex shrink-0 flex-col border-b md:w-52 md:border-r md:border-b-0">
        <div className="order-1 flex items-center gap-2 px-4 pt-3 md:px-6 md:pt-5 md:pb-4">
          <Mark />
          <p className="mr-auto font-semibold text-lg tracking-tight">modelgear</p>
          <span className="flex md:hidden">
            <IconButton icon={KeyRoundIcon} label="Change password" onClick={() => setChanging(true)} />
            <IconButton icon={LogOutIcon} label="Log out" onClick={leave} />
          </span>
        </div>
        <nav
          aria-label="Pages"
          className="order-2 grid grid-cols-4 gap-1 px-2 py-2 sm:grid-cols-7 md:flex md:flex-1 md:flex-col md:px-3 md:py-0"
        >
          {Object.entries(PAGES).map(([name, { label, icon: Icon }]) => (
            <a
              aria-current={page === name ? "page" : undefined}
              className={cn(
                "flex flex-col items-center gap-0.5 rounded-md px-1 py-1.5 text-xs md:flex-row md:gap-2.5 md:px-3 md:text-base",
                page === name
                  ? "bg-primary font-medium text-primary-foreground"
                  : "text-muted-foreground hover:bg-muted hover:text-foreground",
              )}
              href={`#${name}`}
              key={name}
            >
              <Icon aria-hidden="true" className="size-[1.125rem] shrink-0" />
              {label}
            </a>
          ))}
        </nav>
        <div className="order-3 hidden flex-col px-3 py-4 md:flex">
          <Button
            className="justify-start gap-2.5 px-3! font-normal text-base text-muted-foreground"
            onClick={() => setChanging(true)}
            variant="ghost"
          >
            <KeyRoundIcon /> Password
          </Button>
          <Button
            className="justify-start gap-2.5 px-3! font-normal text-base text-muted-foreground"
            onClick={leave}
            variant="ghost"
          >
            <LogOutIcon /> Log out
          </Button>
        </div>
      </div>
      <Popup onClose={() => setChanging(false)} open={changing}>
        <ChangePassword onDone={() => setChanging(false)} />
      </Popup>
      <div className="flex min-h-0 min-w-0 flex-1 flex-col">
        {trouble && (
          <p
            className="bg-card px-6 py-2 text-destructive text-sm"
            role="alert"
          >
            {trouble}
          </p>
        )}
        {chatOpened && (
          <div
            className={cn("min-h-0 flex-1", page !== "playground" && "hidden")}
          >
            <Suspense>
              <Playground state={state} />
            </Suspense>
          </div>
        )}
        {page !== "playground" && (
          <main className="relative min-h-0 flex-1 overflow-y-auto" key={page}>
            <div className="mx-auto max-w-5xl px-4 py-6 sm:px-8 sm:py-8">
              {page === "overview" && <Overview {...props} />}
              {page === "providers" && <Providers {...props} />}
              {page === "models" && <Models {...props} />}
              {page === "tasks" && <Tasks {...props} />}
              {page === "memory" && <Memory />}
              {page === "requests" && <Requests {...props} />}
            </div>
          </main>
        )}
      </div>
    </div>
  );
}

function Notice({
  title,
  children,
}: {
  title: string;
  children: ReactNode;
}) {
  return (
    <main className="mx-auto flex h-full max-w-md flex-col justify-center p-6">
      <h1 className="font-semibold text-2xl tracking-tight">{title}</h1>
      <div className="mt-2 text-muted-foreground">{children}</div>
    </main>
  );
}
