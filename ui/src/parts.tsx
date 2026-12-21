import { useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { cn } from "@/lib/utils";
import { call, type Group, title, tone, type Tried } from "./api";

export function Heading({ name, children }: { name: string; children?: React.ReactNode }) {
  return (
    <header className="mb-7">
      <h1 className="font-semibold text-3xl tracking-tight">{name}</h1>
      {children && <p className="mt-2 max-w-xl text-muted-foreground">{children}</p>}
    </header>
  );
}

export function GroupName({ name, className }: { name: string; className?: string }) {
  return <span className={cn("font-semibold", tone(name).text, className)}>{title(name)}</span>;
}

export function Fault({ children }: { children: React.ReactNode }) {
  return children ? (
    <p className="text-destructive text-sm" role="alert">
      {children}
    </p>
  ) : null;
}

/** A dialog that puts the keyboard back where it was when it closes. */
export function Popup({
  open,
  onClose,
  children,
}: {
  open: boolean;
  onClose: () => void;
  children: React.ReactNode;
}) {
  const from = useRef<Element | null>(null);
  return (
    <Dialog onOpenChange={(next) => !next && onClose()} open={open}>
      <DialogContent
        className="max-h-[calc(100dvh-2rem)] overflow-y-auto bg-card sm:max-w-lg"
        onCloseAutoFocus={(event) => {
          event.preventDefault();
          if (from.current instanceof HTMLElement) from.current.focus();
        }}
        onOpenAutoFocus={() => {
          from.current = document.activeElement;
        }}
      >
        {children}
      </DialogContent>
    </Dialog>
  );
}

/** Runs one action at a time, and keeps what went wrong. */
export function useAction() {
  const [working, setWorking] = useState(false);
  const [fault, setFault] = useState<string | null>(null);
  const run = async (work: () => Promise<unknown>): Promise<boolean> => {
    setWorking(true);
    setFault(null);
    try {
      await work();
      return true;
    } catch (error) {
      setFault((error as Error).message);
      return false;
    } finally {
      setWorking(false);
    }
  };
  return { working, fault, setFault, run };
}

export function Choose({
  label,
  value,
  options,
  onChange,
  className,
  id,
}: {
  label?: string;
  value: string;
  options: { value: string; label: string }[];
  onChange: (value: string) => void;
  className?: string;
  id?: string;
}) {
  return (
    <Select onValueChange={onChange} value={value}>
      <SelectTrigger aria-label={label} className={cn("bg-card", className)} id={id}>
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        {options.map((option) => (
          <SelectItem key={option.value} value={option.value}>
            {option.label}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

export const groupOptions = (groups: Group[]) =>
  groups.map((group) => ({ value: group.name, label: title(group.name) }));

/** Shows where a message would go, without sending it to any model. */
export function TryIt({
  onResult,
  after,
}: {
  onResult: (tried: Tried | null) => void;
  /** What to offer under a result. `again` checks the same message once more. */
  after?: (tried: Tried, text: string, again: () => void) => React.ReactNode;
}) {
  const [text, setText] = useState("");
  const [result, setResult] = useState<Tried | null>(null);
  const { working, fault, run } = useAction();
  const show = (tried: Tried | null) => {
    setResult(tried);
    onResult(tried);
  };
  const check = () => void run(async () => show(await call<Tried>("try", "POST", { text })));
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        check();
      }}
    >
      <label className="font-medium" htmlFor="try">
        Where would this message go?
      </label>
      <div className="mt-2 flex max-w-2xl gap-2">
        <Input
          autoComplete="off"
          className="h-10 bg-card"
          id="try"
          onChange={(event) => {
            setText(event.target.value);
            if (result) show(null);
          }}
          placeholder="Type a message you might send"
          value={text}
        />
        <Button className="h-10" disabled={working || !text.trim()} type="submit">
          Check
        </Button>
      </div>
      <div aria-live="polite" className="mt-2 min-h-6 text-sm">
        {result ? (
          <p>
            <GroupName name={result.tier} />
            <span className="text-muted-foreground">, {result.reason}</span>
          </p>
        ) : (
          <Fault>{fault}</Fault>
        )}
        {!result && !fault && (
          <p className="text-muted-foreground">Nothing is sent, so this costs nothing.</p>
        )}
      </div>
      {result && after?.(result, text.trim(), check)}
    </form>
  );
}
