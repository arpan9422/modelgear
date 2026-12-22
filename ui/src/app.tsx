import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { call, type PageProps, SignedOut, type State } from "./api";
import { Memory } from "./memory";
import { Models } from "./models";
import { Overview } from "./overview";
import { Playground } from "./playground";
import { Providers } from "./providers";
import { Requests } from "./requests";
import { Tasks } from "./tasks";

const PAGES = {
  overview: "Overview",
  providers: "Providers",
  models: "Models",
  tasks: "Tasks",
  memory: "Memory",
  requests: "Requests",
  playground: "Playground",
};
type Page = keyof typeof PAGES;

const pageNow = (): Page => {
  const name = location.hash.slice(1);
  return name in PAGES ? (name as Page) : "overview";
};

export function App() {
  const [state, setState] = useState<State | null>(null);
  const [trouble, setTrouble] = useState<string | null>(null);
  const [signedOut, setSignedOut] = useState(false);
  const [page, setPage] = useState(pageNow);
  // Kept once opened, so a reply goes on while you look at another page.
  const [chatOpened, setChatOpened] = useState(page === "playground");

  const refresh = useCallback(async () => {
    try {
      setState(await call<State>("state"));
      setTrouble(null);
      setSignedOut(false);
    } catch (error) {
      if (error instanceof SignedOut) setSignedOut(true);
      else setTrouble((error as Error).message);
    }
  }, []);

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
    document.title = `${PAGES[page]} - modelgear`;
  }, [page]);

  const change = useCallback(
    async (path: string, method: string, body?: unknown) => {
      const next = await call<State>(path, method, body);
      setState(next);
      return next;
    },
    [],
  );

  if (signedOut) {
    return (
      <Notice title="Open this page from modelgear">
        Run this in the modelgear folder. It opens the page signed in to your
        copy.
        <code className="mt-4 block rounded-md bg-muted px-3 py-2 text-foreground">
          uv run modelgear ui
        </code>
      </Notice>
    );
  }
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
      <nav
        aria-label="Pages"
        className="grid shrink-0 grid-cols-3 gap-1 border-b px-3 py-2 text-center sm:flex sm:items-center md:w-52 md:flex-col md:items-stretch md:border-r md:text-left md:border-b-0 md:px-3 md:py-5"
      >
        <p className="mr-3 hidden font-semibold text-lg tracking-tight sm:block md:mr-0 md:mb-4 md:px-3">
          modelgear
        </p>
        {Object.entries(PAGES).map(([name, label]) => (
          <a
            aria-current={page === name ? "page" : undefined}
            className={cn(
              "rounded-md px-3 py-1.5",
              page === name
                ? "bg-primary font-medium text-primary-foreground"
                : "text-muted-foreground hover:bg-muted hover:text-foreground",
            )}
            href={`#${name}`}
            key={name}
          >
            {label}
          </a>
        ))}
      </nav>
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
            <Playground state={state} />
          </div>
        )}
        {page !== "playground" && (
          <main className="min-h-0 flex-1 overflow-y-auto" key={page}>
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
  children: React.ReactNode;
}) {
  return (
    <main className="mx-auto flex h-full max-w-md flex-col justify-center p-6">
      <h1 className="font-semibold text-2xl tracking-tight">{title}</h1>
      <div className="mt-2 text-muted-foreground">{children}</div>
    </main>
  );
}
