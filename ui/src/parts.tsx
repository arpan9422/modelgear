import { FeatherIcon, InfoIcon, LayersIcon, type LucideIcon, PinIcon, WeightIcon } from "lucide-react";
import { type ComponentProps, type ReactNode, useRef, useState } from "react";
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
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { call, type Group, title, tone, type Tried } from "./api";

/** An explanation that stays out of the way: shown on hover, on focus and on tap. */
export function Info({
  about,
  children,
  className,
}: {
  about: string;
  children: ReactNode;
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  return (
    <Tooltip onOpenChange={setOpen} open={open}>
      <TooltipTrigger
        aria-label={`About ${about}`}
        className={cn(
          "inline-grid size-6 shrink-0 place-items-center rounded-full align-middle text-muted-foreground hover:text-foreground data-[state=delayed-open]:text-foreground",
          className,
        )}
        onClick={(event) => {
          // The library closes its tooltip on a press. On a touch screen a press has to open it.
          event.preventDefault();
          setOpen(true);
        }}
        onPointerDown={(event) => event.preventDefault()}
        type="button"
      >
        <InfoIcon aria-hidden="true" className="size-4" />
      </TooltipTrigger>
      <TooltipContent
        className="max-w-[min(20rem,calc(100vw-2rem))] space-y-2 px-3.5 py-2.5 text-left text-pretty font-normal text-sm leading-snug tracking-normal [&_code]:whitespace-nowrap"
        collisionPadding={12}
        sideOffset={4}
      >
        {children}
      </TooltipContent>
    </Tooltip>
  );
}

/** A button that is only an icon. Its name shows on hover and focus. */
export function IconButton({
  label,
  icon: Icon,
  hint = label,
  ...props
}: { label: string; icon: LucideIcon; hint?: string } & Omit<
  ComponentProps<typeof Button>,
  "children"
>) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button aria-label={label} size="icon-sm" type="button" variant="ghost" {...props}>
          <Icon />
        </Button>
      </TooltipTrigger>
      <TooltipContent className="text-sm" sideOffset={4}>
        {hint}
      </TooltipContent>
    </Tooltip>
  );
}

/** modelgear's own mark: a request changing lanes. */
export function Mark({ className }: { className?: string }) {
  return (
    <svg aria-hidden="true" className={cn("size-6", className)} fill="none" viewBox="0 0 32 32">
      <path
        d="M9 4v7c0 6 14 4 14 10v7"
        stroke="var(--heavy)"
        strokeLinecap="round"
        strokeWidth="5"
      />
      <circle cx="23" cy="5" fill="var(--light)" r="3.5" />
    </svg>
  );
}

export function Heading({ name, children }: { name: string; children?: ReactNode }) {
  return (
    <header className="mb-6 flex items-center gap-2">
      <h1 className="font-semibold text-3xl tracking-tight">{name}</h1>
      {children && <Info about={name.toLowerCase()}>{children}</Info>}
    </header>
  );
}

/** A heading inside a page, with its explanation behind the i. */
export function Part({
  name,
  id,
  children,
  className,
}: {
  name: string;
  id?: string;
  children?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("flex items-center gap-1.5", className)}>
      <h2 className="font-semibold text-xl tracking-tight" id={id}>
        {name}
      </h2>
      {children && <Info about={name.toLowerCase()}>{children}</Info>}
    </div>
  );
}

const GROUP_ICONS: Record<string, LucideIcon> = {
  light: FeatherIcon,
  heavy: WeightIcon,
  pinned: PinIcon,
};

export function GroupName({ name, className }: { name: string; className?: string }) {
  const Icon = GROUP_ICONS[name] ?? LayersIcon;
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 whitespace-nowrap font-semibold",
        tone(name).text,
        className,
      )}
    >
      <Icon aria-hidden="true" className="size-[1em] shrink-0" />
      {title(name)}
    </span>
  );
}

export function Field({
  id,
  label,
  hint,
  about,
  children,
}: {
  id: string;
  label: string;
  /** Something they need while typing. */
  hint?: ReactNode;
  /** Something they may want to know. */
  about?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="grid gap-1.5">
      <div className="flex items-center gap-1">
        <label className="font-medium" htmlFor={id}>
          {label}
        </label>
        {about && <Info about={label.toLowerCase()}>{about}</Info>}
      </div>
      {children}
      {hint && <div className="text-muted-foreground text-sm">{hint}</div>}
    </div>
  );
}

export function Fault({ children }: { children: ReactNode }) {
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
  children: ReactNode;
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
        onOpenAutoFocus={(event) => {
          from.current = document.activeElement;
          // Start in the first field. An i button before it would open its hint over the title.
          event.preventDefault();
          const popup = event.target as HTMLElement;
          const field = popup.querySelector<HTMLElement>(
            "input:not([disabled]), textarea, [role=combobox]",
          );
          (field ?? popup).focus();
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
  options: { value: string; label: string; icon?: ReactNode }[];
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
            {option.icon}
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
  after?: (tried: Tried, text: string, again: () => void) => ReactNode;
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
      <div className="flex items-center gap-1.5">
        <label className="font-medium" htmlFor="try">
          Where would this message go?
        </label>
        <Info about="this check">
          Shows the group modelgear would choose, and why. Nothing is sent to any model, so it
          costs nothing.
        </Info>
      </div>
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
            <span className="text-muted-foreground">: {result.reason}</span>
          </p>
        ) : (
          <Fault>{fault}</Fault>
        )}
      </div>
      {result && after?.(result, text.trim(), check)}
    </form>
  );
}
