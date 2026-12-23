import { useChat } from "@ai-sdk/react";
import {
  CalculatorIcon,
  DatabaseIcon,
  FileTextIcon,
  MessageCircleQuestionMarkIcon,
  MessageSquarePlusIcon,
} from "lucide-react";
import { DefaultChatTransport } from "ai";
import { Fragment, useEffect, useRef, useState } from "react";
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
import { type ChatMessage, type Mode, problem, type State } from "./api";
import { GearSwitch } from "./gear-switch";
import { GroupName } from "./parts";
import { Turn } from "./turn";

const SAVED = "modelgear-chat";
const TRY = [
  { text: "What is a Python decorator?", why: "Should go light", icon: MessageCircleQuestionMarkIcon },
  { text: "Design a database for a small library", why: "Should go heavy", icon: DatabaseIcon },
  { text: "What is 1499 × 12 plus 18% tax?", why: "Uses the calculator", icon: CalculatorIcon },
  { text: "Write a packing list for Goa to goa.md", why: "Creates a file", icon: FileTextIcon },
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

/** A chat that goes through the router like any agent would, and shows which model answered. */
export function Playground({ state }: { state: State }) {
  const [saved, setSaved] = useState(load);
  return (
    <ChatView
      key={saved.id}
      onNew={() => setSaved({ id: crypto.randomUUID(), messages: [] })}
      saved={saved}
      state={state}
    />
  );
}

function ChatView({
  saved,
  state,
  onNew,
}: {
  saved: Saved;
  state: State;
  onNew: () => void;
}) {
  const [mode, setMode] = useState<Mode>("auto");
  const modeRef = useRef(mode);
  modeRef.current = mode;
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
            throw new Error("modelgear is not running. Start it again with: modelgear ui");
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
      <main className="flex h-full min-w-0 flex-col">
        <header className="flex items-center gap-1 px-4 pt-4 pb-2 sm:px-8">
          <h1 className="mr-auto font-semibold text-xl tracking-tight">Playground</h1>
          <Button disabled={!messages.length} onClick={onNew} size="sm" variant="ghost">
            <MessageSquarePlusIcon /> New chat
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
                  <Button asChild size="sm" variant="secondary">
                    <a href="#providers">Open providers</a>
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
  );
}

const NOTES: Record<Mode, string> = {
  auto: "The router picks the model for each message again.",
  light: "Every message now goes to the light model.",
  heavy: "Every message now goes to the heavy model.",
};

function Welcome({ state, say }: { state: State; say: (text: string) => void }) {
  const first = (name: string) => {
    const model = state.groups.find((group) => group.name === name)?.models[0]?.model ?? "";
    return model === "*" ? "Claude Opus 5.5" : model;
  };
  return (
    <section className="pt-[12vh]">
      <h2 className="max-w-lg text-balance font-semibold text-4xl leading-[1.08] tracking-tight">
        Small questions go light. Hard ones go heavy.
      </h2>
      <p className="mt-4 max-w-md text-muted-foreground">
        This uses your real providers.
      </p>
      <dl className="mt-3 grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1">
        {["light", "heavy"].map((name) => (
          <Fragment key={name}>
            <dt>
              <GroupName name={name} />
            </dt>
            <dd className="[overflow-wrap:anywhere]">{first(name)}</dd>
          </Fragment>
        ))}
      </dl>
      <ul className="mt-8 max-w-lg divide-y">
        {TRY.map(({ text, why, icon: Icon }) => (
          <li key={text}>
            <button
              className="flex w-full items-center gap-3 py-3 text-left hover:bg-muted sm:-mx-3 sm:rounded-md sm:px-3"
              onClick={() => say(text)}
              type="button"
            >
              <Icon aria-hidden="true" className="size-5 shrink-0 text-muted-foreground" />
              <span>
                <span className="block font-medium">{text}</span>
                <span className="block text-muted-foreground text-sm">{why}</span>
              </span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
