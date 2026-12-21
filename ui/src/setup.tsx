import { useState } from "react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { call, type State, saveKey } from "./api";

const JUDGES = {
  trained: "The trained classifier",
  loading: "Simple word rules, until the classifier has loaded",
  words: "Simple word rules",
};

export function Setup({
  state,
  open,
  onOpenChange,
  onChange,
}: {
  state: State;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onChange: () => Promise<void>;
}) {
  const [key, setKey] = useState("");
  const [working, setWorking] = useState(false);
  const [message, setMessage] = useState<{ text: string; fault?: boolean } | null>(null);
  const [replacing, setReplacing] = useState(false);
  const saved = state.keySource === "system keychain";

  const run = async (work: () => Promise<void>, done: string) => {
    setWorking(true);
    setMessage(null);
    try {
      await work();
      await onChange();
      setKey("");
      setReplacing(false);
      setMessage({ text: done });
    } catch (error) {
      setMessage({ text: (error as Error).message || "Sign in again first.", fault: true });
    } finally {
      setWorking(false);
    }
  };

  const facts: [string, string][] = [
    ["Light model", state.light],
    ["Heavy model", state.heavy],
    ["Routing", state.routing ? "On" : "Off in the config file"],
    ["Tasks judged by", JUDGES[state.classifier]],
    ["Claude Code", state.claudeCode ? "Connected" : "Not connected"],
    ["Files from chats", state.folder],
    ["Config file", state.config],
  ];

  return (
    <Dialog
      onOpenChange={(next) => {
        onOpenChange(next);
        setMessage(null);
        setKey("");
        setReplacing(false);
      }}
      open={open}
    >
      <DialogContent className="max-h-[90dvh] overflow-y-auto bg-card sm:max-w-lg">
        <DialogHeader className="text-left">
          <DialogTitle className="text-xl tracking-tight">Setup</DialogTitle>
          <DialogDescription>
            modelgear sends your messages to {state.provider}, using your own key.
          </DialogDescription>
        </DialogHeader>

        {state.keySource && !replacing ? (
          <div className="flex flex-wrap items-center gap-2">
            <p className="mr-auto">
              {saved ? "Your key is saved in the system keychain." : `Key from ${state.keySource}.`}
            </p>
            <Button onClick={() => setReplacing(true)} size="sm" variant="secondary">
              Replace key
            </Button>
            {saved && (
              <Button
                disabled={working}
                onClick={() => run(() => call("key", { method: "DELETE" }), "Key removed.")}
                size="sm"
                variant="ghost"
              >
                Remove key
              </Button>
            )}
          </div>
        ) : (
          <form
            className="grid gap-2"
            onSubmit={(event) => {
              event.preventDefault();
              void run(() => saveKey(key), "Key saved. You can start chatting.");
            }}
          >
            <label className="font-medium" htmlFor="key">
              API key for {state.provider}
            </label>
            <div className="flex gap-2">
              <Input
                autoComplete="off"
                id="key"
                onChange={(event) => setKey(event.target.value)}
                required
                type="password"
                value={key}
              />
              <Button disabled={working || !key.trim()} type="submit">
                Save key
              </Button>
            </div>
            <p className="text-muted-foreground text-sm">
              Stored in this computer's keychain, never in a file or in the chat.
              {state.keyPage && (
                <>
                  {" "}
                  <a
                    className="text-foreground underline underline-offset-4"
                    href={state.keyPage}
                    rel="noreferrer"
                    target="_blank"
                  >
                    Get a key
                  </a>
                </>
              )}
            </p>
          </form>
        )}
        {message && (
          <p className={message.fault ? "text-destructive" : ""} role="status">
            {message.text}
          </p>
        )}

        <dl className="grid grid-cols-[auto_1fr] gap-x-5 gap-y-2 border-t pt-4 text-sm">
          {facts.map(([name, value]) => (
            <div className="contents" key={name}>
              <dt className="text-muted-foreground">{name}</dt>
              <dd className="break-all">{value}</dd>
            </div>
          ))}
        </dl>
        <p className="text-muted-foreground text-sm">
          To change models or provider, edit the config file and restart modelgear.
        </p>
      </DialogContent>
    </Dialog>
  );
}
