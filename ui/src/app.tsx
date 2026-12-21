import { useChat } from "@ai-sdk/react";
import { DefaultChatTransport } from "ai";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  Conversation,
  ConversationContent,
  ConversationScrollButton,
} from "@/components/ai-elements/conversation";
import {
  PromptInput,
  PromptInputBody,
  PromptInputFooter,
  type PromptInputMessage,
  PromptInputSubmit,
  PromptInputTextarea,
} from "@/components/ai-elements/prompt-input";
import { Button } from "@/components/ui/button";
import { type ChatMessage, call, type Mode, problem, SignedOut, type State } from "./api";
import { GearSwitch } from "./gear-switch";
import { History } from "./history";
import { Setup } from "./setup";
import { Turn } from "./turn";

const SAVED = "modelgear-chat";
const TRY = [
  { text: "What is a Python decorator?", why: "Small, so it should go light" },
  { text: "Design a database for a small library", why: "Needs planning, so it should go heavy" },
  { text: "What is 1499 × 12 plus 18% tax?", why: "Uses the calculator" },
  { text: "Write a packing list for Goa to goa.md", why: "Creates a file" },
];

type Saved = { id: string; messages: ChatMessage[] };

function load(): Saved {
  try {
    const saved = JSON.parse(sessionStorage.getItem(SAVED) ?? "");
    if (typeof saved.id === "string" && Array.isArray(saved.messages)) return saved;
  } catch {
    // nothing saved yet
  }
  return { id: crypto.randomUUID(), messages: [] };
}

export function App() {
  const [state, setState] = useState<State | null>(null);
  const [trouble, setTrouble] = useState<string | null>(null);
  const [signedOut, setSignedOut] = useState(false);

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
  useEffect(() => void refresh(), [refresh]);

  if (signedOut) {
    return (
      <Notice title="Open this page from modelgear">
        Run this in the modelgear folder. It opens the page signed in to your copy.
        <code className="mt-4 block rounded-md bg-muted px-3 py-2 text-foreground">
          uv run modelgear chat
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
  return <Room state={state} refresh={refresh} />;
}

function Notice({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <main className="mx-auto flex h-full max-w-md flex-col justify-center p-6">
      <h1 className="font-semibold text-2xl tracking-tight">{title}</h1>
      <div className="mt-2 text-muted-foreground">{children}</div>
    </main>
  );
}

function Room({ state, refresh }: { state: State; refresh: () => Promise<void> }) {
  const [saved, setSaved] = useState(load);
  return (
    <ChatView
      key={saved.id}
      onNew={() => setSaved({ id: crypto.randomUUID(), messages: [] })}
      refresh={refresh}
      saved={saved}
      state={state}
    />
  );
}

function ChatView({
  saved,
  state,
  refresh,
  onNew,
}: {
  saved: Saved;
  state: State;
  refresh: () => Promise<void>;
  onNew: () => void;
}) {
  const [mode, setMode] = useState<Mode>("auto");
  const modeRef = useRef(mode);
  modeRef.current = mode;
  const [setupOpen, setSetupOpen] = useState(!state.keySource);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [note, setNote] = useState<string | null>(null);

  const [transport] = useState(
    () =>
      new DefaultChatTransport<ChatMessage>({
        api: "/ui/api/chat",
        prepareSendMessagesRequest: ({ id, messages }) => ({
          body: { id, messages, mode: modeRef.current },
        }),
        fetch: async (input, init) => {
          let response: Response;
          try {
            response = await fetch(input, init);
          } catch (error) {
            if ((error as Error).name === "AbortError") throw error;
            throw new Error("modelgear is not running. Start it again with: modelgear chat");
          }
          if (!response.ok) throw new Error(await problem(response));
          return response;
        },
      }),
  );
  const { messages, sendMessage, setMessages, status, stop, error, clearError } =
    useChat<ChatMessage>({ id: saved.id, messages: saved.messages, transport });
  const busy = status === "submitted" || status === "streaming";

  useEffect(() => {
    if (busy) return;
    try {
      sessionStorage.setItem(SAVED, JSON.stringify({ id: saved.id, messages }));
    } catch {
      // too long to keep; the chat itself still works
    }
  }, [busy, messages, saved.id]);

  const say = (typed: string) => {
    // The same commands work in Claude Code.
    const command = /^\/(heavy|light|auto)\b\s*/.exec(typed.trim());
    let text = typed.trim();
    setNote(null);
    if (command) {
      const next = command[1] as Mode;
      setMode(next);
      modeRef.current = next;
      text = text.slice(command[0].length);
      if (!text) return setNote(NOTES[next]);
    }
    if (!text) return;
    if (!state.keySource) return setSetupOpen(true);
    clearError();
    void sendMessage({ text });
  };

  const retry = () => {
    const last = messages.findLastIndex((message) => message.role === "user");
    const text = messages[last]?.parts.find((part) => part.type === "text")?.text;
    if (!text) return clearError();
    setMessages(messages.slice(0, last));
    clearError();
    void sendMessage({ text });
  };

  return (
    <div className="flex h-full">
      <main className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center gap-1 px-4 py-3 sm:px-6">
          <h1 className="mr-auto font-semibold text-lg tracking-tight">modelgear</h1>
          <Button disabled={!messages.length} onClick={onNew} size="sm" variant="ghost">
            New chat
          </Button>
          <Button
            aria-expanded={historyOpen}
            onClick={() => setHistoryOpen(!historyOpen)}
            size="sm"
            variant="ghost"
          >
            Requests
          </Button>
          <Button
            onClick={() => {
              setSetupOpen(true);
              void refresh();
            }}
            size="sm"
            variant="ghost"
          >
            Setup
          </Button>
        </header>

        <Conversation initial="instant">
          <ConversationContent className="mx-auto w-full max-w-3xl gap-0 px-4 pt-2 pb-8 sm:px-6">
            {messages.length === 0 ? (
              <Welcome say={say} state={state} />
            ) : (
              messages.map((message, index) => (
                <Turn
                  key={message.id}
                  live={busy && index === messages.length - 1}
                  message={message}
                  previous={messages.slice(0, index).findLast((m) => m.role === "assistant")}
                />
              ))
            )}
            {status === "submitted" && (
              <p className="py-3 pl-13 text-muted-foreground" role="status">
                Choosing a model…
              </p>
            )}
            {error && !busy && (
              <div className="ml-13 rounded-lg bg-card p-4" role="alert">
                <p className="text-destructive">{error.message}</p>
                <div className="mt-3 flex gap-2">
                  <Button onClick={retry} size="sm">
                    Try again
                  </Button>
                  <Button onClick={() => setSetupOpen(true)} size="sm" variant="secondary">
                    Open setup
                  </Button>
                </div>
              </div>
            )}
          </ConversationContent>
          <ConversationScrollButton aria-label="Scroll to the latest message" />
        </Conversation>

        <div className="mx-auto w-full max-w-3xl px-4 pb-4 sm:px-6">
          {note && (
            <p className="mb-2 text-muted-foreground text-sm" role="status">
              {note}
            </p>
          )}
          <PromptInput
            className="rounded-xl bg-card [&_[data-slot=input-group]]:rounded-xl [&_[data-slot=input-group]]:bg-card!"
            onSubmit={({ text }: PromptInputMessage) => say(text)}
          >
            <PromptInputBody>
              <PromptInputTextarea
                aria-label="Message"
                autoFocus
                className="min-h-14 text-base"
                placeholder="Ask something"
              />
            </PromptInputBody>
            <PromptInputFooter>
              <GearSwitch
                mode={mode}
                onChange={(next) => {
                  setMode(next);
                  setNote(null);
                }}
              />
              <PromptInputSubmit onStop={stop} status={error ? "ready" : status} />
            </PromptInputFooter>
          </PromptInput>
        </div>
      </main>

      {historyOpen && <History busy={busy} onClose={() => setHistoryOpen(false)} />}
      <Setup onChange={refresh} onOpenChange={setSetupOpen} open={setupOpen} state={state} />
    </div>
  );
}

const NOTES: Record<Mode, string> = {
  auto: "The router picks the model for each message again.",
  light: "Every message now goes to the light model.",
  heavy: "Every message now goes to the heavy model.",
};

function Welcome({ state, say }: { state: State; say: (text: string) => void }) {
  return (
    <section className="pt-[12vh]">
      <h2 className="max-w-lg text-balance font-semibold text-4xl leading-[1.08] tracking-tight">
        Small questions go light. Hard ones go heavy.
      </h2>
      <p className="mt-4 max-w-md text-muted-foreground">
        Ask anything and see which model answered, and why. Light is{" "}
        <span className="text-light">{state.light}</span>, heavy is{" "}
        <span className="text-heavy">{state.heavy}</span>.
      </p>
      <ul className="mt-8 max-w-lg divide-y">
        {TRY.map(({ text, why }) => (
          <li key={text}>
            <button
              className="flex w-full flex-col py-3 text-left hover:bg-muted sm:-mx-3 sm:rounded-md sm:px-3"
              onClick={() => say(text)}
              type="button"
            >
              <span className="font-medium">{text}</span>
              <span className="text-muted-foreground text-sm">{why}</span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
