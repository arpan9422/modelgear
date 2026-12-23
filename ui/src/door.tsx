import { KeyRoundIcon, LogInIcon, TerminalIcon } from "lucide-react";
import { type ReactNode, useState } from "react";
import { Button } from "@/components/ui/button";
import { DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { type Session, session } from "./api";
import { Fault, Field, Mark, useAction } from "./parts";

const SHORTEST = 8;

/** What a browser sees until it is signed in. */
export function Door({ now, onChange }: { now: Session; onChange: (next: Session) => void }) {
  if (now.signedIn) return <Choose onDone={onChange} />;
  if (now.password) return <SignIn onDone={onChange} />;
  return (
    <Frame icon={<TerminalIcon />} title="Open this from modelgear first">
      <p className="text-muted-foreground">
        Run this in the modelgear folder. It opens the page so you can choose a password.
      </p>
      <code className="mt-4 block rounded-md bg-muted px-3 py-2">uv run modelgear ui</code>
    </Frame>
  );
}

function Frame({ icon, title, children }: { icon: ReactNode; title: string; children: ReactNode }) {
  return (
    <main className="grid min-h-full place-items-center p-4">
      <div className="w-full max-w-sm rounded-xl bg-card p-6 sm:p-8">
        <p className="flex items-center gap-2 font-semibold">
          <Mark /> modelgear
        </p>
        <h1 className="mt-6 mb-4 flex items-center gap-2 font-semibold text-xl tracking-tight [&_svg]:size-5">
          {icon}
          {title}
        </h1>
        {children}
      </div>
    </main>
  );
}

function SignIn({ onDone }: { onDone: (next: Session) => void }) {
  const [password, setPassword] = useState("");
  const { working, fault, run } = useAction();
  return (
    <Frame icon={<LogInIcon />} title="Sign in">
      <form
        className="grid gap-4"
        onSubmit={(event) => {
          event.preventDefault();
          void run(async () => onDone(await session("session", "POST", { password })));
        }}
      >
        <Field
          about={
            <>
              Forgot it? Run <code>uv run modelgear password</code> in the modelgear folder to set a
              new one. Your keys and settings stay.
            </>
          }
          id="password"
          label="Password"
        >
          <Input
            autoComplete="current-password"
            autoFocus
            className="h-10"
            id="password"
            onChange={(event) => setPassword(event.target.value)}
            required
            type="password"
            value={password}
          />
        </Field>
        <Fault>{fault}</Fault>
        <Button className="h-10" disabled={working} type="submit">
          {working ? "Checking…" : "Sign in"}
        </Button>
      </form>
    </Frame>
  );
}

function Choose({ onDone }: { onDone: (next: Session) => void }) {
  return (
    <Frame icon={<KeyRoundIcon />} title="Choose a password">
      <PasswordForm onDone={onDone} />
    </Frame>
  );
}

/** The same form, from the menu, once there is a password. */
export function ChangePassword({ onDone }: { onDone: (next: Session) => void }) {
  return (
    <>
      <DialogHeader className="text-left">
        <DialogTitle className="text-xl tracking-tight">Change password</DialogTitle>
        <DialogDescription>Your other browsers are signed out.</DialogDescription>
      </DialogHeader>
      <PasswordForm onDone={onDone} replacing />
    </>
  );
}

function PasswordForm({
  onDone,
  replacing = false,
}: {
  onDone: (next: Session) => void;
  replacing?: boolean;
}) {
  const [current, setCurrent] = useState("");
  const [password, setPassword] = useState("");
  const [again, setAgain] = useState("");
  const { working, fault, run } = useAction();
  const save = () =>
    run(async () => {
      if (password.length < SHORTEST) throw new Error(`Use at least ${SHORTEST} characters.`);
      if (password !== again) throw new Error("The two passwords are not the same.");
      const body = replacing ? { password, current } : { password };
      onDone(await session("password", "PUT", body));
    });
  return (
    <form
      className="grid gap-4"
      onSubmit={(event) => {
        event.preventDefault();
        void save();
      }}
    >
      {replacing && (
        <Field id="current" label="Current password">
          <Input
            autoComplete="current-password"
            id="current"
            onChange={(event) => setCurrent(event.target.value)}
            required
            type="password"
            value={current}
          />
        </Field>
      )}
      <Field
        about="It protects this page and the keys behind it. Only a scrambled form is saved, on this computer. Claude Code and other agents keep working without it."
        hint={`At least ${SHORTEST} characters.`}
        id="new"
        label="New password"
      >
        <Input
          autoComplete="new-password"
          autoFocus={!replacing}
          id="new"
          onChange={(event) => setPassword(event.target.value)}
          required
          type="password"
          value={password}
        />
      </Field>
      <Field id="again" label="Type it again">
        <Input
          autoComplete="new-password"
          id="again"
          onChange={(event) => setAgain(event.target.value)}
          required
          type="password"
          value={again}
        />
      </Field>
      <Fault>{fault}</Fault>
      <Button className="h-10" disabled={working} type="submit">
        {working ? "Saving…" : "Save password"}
      </Button>
    </form>
  );
}
