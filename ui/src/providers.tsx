import {
  ActivityIcon,
  BuildingIcon,
  CircleAlertIcon,
  CircleCheckIcon,
  CloudIcon,
  ExternalLinkIcon,
  GiftIcon,
  HardDriveIcon,
  KeyRoundIcon,
  LinkIcon,
  type LucideIcon,
  SearchIcon,
  ServerIcon,
  Trash2Icon,
  WaypointsIcon,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import {
  call,
  type Kind,
  type KnownProvider,
  type ModelList,
  type PageProps,
  type Provider,
  slug,
  type State,
} from "./api";
import { Helpers } from "./helpers";
import { Logo } from "./logos";
import { Choose, Fault, Field, GroupName, Heading, IconButton, Info, Part, Popup, useAction } from "./parts";

type Form =
  | { kind: "known"; provider: KnownProvider }
  | { kind: "own" }
  | { kind: "key"; provider: Provider };

export function Providers({ state, change }: PageProps) {
  const [form, setForm] = useState<Form | null>(null);
  // Checked at once, so a mistyped key shows before the first real request.
  const [fresh, setFresh] = useState<string | null>(null);
  return (
    <>
      <Heading name="Providers">
        The services that run the models. modelgear uses your own API keys and keeps them in this
        computer's keychain, never in a file.
      </Heading>

      <ul className="divide-y rounded-xl bg-card px-5">
        {state.providers.map((provider) => (
          <Row
            change={change}
            checked={() => setFresh(null)}
            fresh={fresh === provider.name}
            key={provider.name}
            onKey={() => setForm({ kind: "key", provider })}
            provider={provider}
          />
        ))}
      </ul>

      <Helpers change={change} state={state} />
      <Catalog choose={setForm} state={state} />

      <Popup onClose={() => setForm(null)} open={form !== null}>
        {form && (
          <ProviderForm
            change={change}
            done={(name) => {
              setForm(null);
              setFresh(name);
            }}
            form={form}
          />
        )}
      </Popup>
    </>
  );
}

const KIND_ICONS: Record<Kind, LucideIcon> = {
  maker: BuildingIcon,
  gateway: WaypointsIcon,
  host: ServerIcon,
  cloud: CloudIcon,
  local: HardDriveIcon,
};

const KIND_HINTS: Record<Kind, string> = {
  maker: "The companies that make the models.",
  gateway:
    "They pass your request on to the company that runs the model, so both see it. One key and one bill for all of them.",
  host: "They run models that anyone may run, often faster or cheaper than the maker.",
  cloud: "Billed to an account you may already have. Some need an ID from that account as well.",
  local: "Programs that run models here. Free and private. Start the program first.",
};

type Filter = "all" | "free" | Kind;

function Catalog({ state, choose }: { state: State; choose: (form: Form) => void }) {
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState<Filter>("all");
  const kinds = Object.entries(state.kinds) as [Kind, string][];
  const shown = useMemo(() => {
    const words = search.toLowerCase().split(/\s+/).filter(Boolean);
    return state.catalog.filter(
      (item) =>
        (filter === "all" || (filter === "free" ? item.free : item.kind === filter)) &&
        words.every((word) => `${item.label} ${item.name} ${item.note}`.toLowerCase().includes(word)),
    );
  }, [state.catalog, search, filter]);
  const filters: [Filter, string, LucideIcon | null][] = [
    ["all", "All", null],
    ["free", "Free models", GiftIcon],
    ...kinds.map(([kind, label]): [Filter, string, LucideIcon] => [kind, label, KIND_ICONS[kind]]),
  ];

  return (
    <section aria-labelledby="connect" className="mt-10">
      <Part id="connect" name="Connect another">
        Whichever you choose receives your prompts and the code in them, so check its terms first.
        "Free models" have limits that change often.
      </Part>
      <div className="mt-3 flex flex-wrap gap-2">
        <div className="relative min-w-0 flex-1 basis-60">
          <SearchIcon
            aria-hidden="true"
            className="-translate-y-1/2 pointer-events-none absolute top-1/2 left-3 size-4 text-muted-foreground"
          />
          <Input
            aria-label="Search providers"
            autoComplete="off"
            className="h-10 bg-card pl-9"
            onChange={(event) => setSearch(event.target.value)}
            placeholder={`Search ${state.catalog.length} providers`}
            type="search"
            value={search}
          />
        </div>
        <Button className="h-10" onClick={() => choose({ kind: "own" })} variant="secondary">
          <LinkIcon /> Add by address
        </Button>
      </div>
      <fieldset className="mt-3 flex flex-wrap gap-1.5">
        <legend className="sr-only">Show</legend>
        {filters.map(([value, label, Icon]) => (
          <button
            aria-pressed={filter === value}
            className={cn(
              "flex h-8 items-center gap-1.5 rounded-full px-3 text-sm [&_svg]:size-3.5",
              filter === value
                ? "bg-primary font-medium text-primary-foreground"
                : "bg-card text-muted-foreground hover:text-foreground",
            )}
            key={value}
            onClick={() => setFilter(value)}
            type="button"
          >
            {Icon && <Icon aria-hidden="true" />}
            {label}
          </button>
        ))}
      </fieldset>

      {kinds.map(([kind, label]) => {
        const items = shown.filter((item) => item.kind === kind);
        const Icon = KIND_ICONS[kind];
        return (
          items.length > 0 && (
            <div className="mt-6" key={kind}>
              <h3 className="flex items-center gap-2 font-medium text-muted-foreground">
                <Icon aria-hidden="true" className="size-4" /> {label}
                <Info about={label.toLowerCase()} className="-ml-1">
                  {KIND_HINTS[kind]}
                </Info>
              </h3>
              <ul className="mt-1 grid gap-x-6 sm:grid-cols-2 lg:grid-cols-3">
                {items.map((provider) => (
                  <li key={provider.name}>
                    <button
                      className="-mx-2 flex w-[calc(100%+1rem)] items-center gap-3 rounded-lg p-2 text-left hover:bg-card"
                      onClick={() => choose({ kind: "known", provider })}
                      type="button"
                    >
                      <Logo className="bg-card" label={provider.label} name={provider.name} />
                      <span className="min-w-0 flex-1">
                        <span className="flex items-center gap-1.5 font-medium">
                          {provider.label}
                          {provider.free && (
                            <GiftIcon
                              aria-label="Has free models"
                              className="size-3.5 text-muted-foreground"
                              role="img"
                            />
                          )}
                        </span>
                        <span className="block truncate text-muted-foreground text-sm">
                          {provider.note}
                        </span>
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )
        );
      })}
      <div aria-live="polite">
        {shown.length === 0 && (
          <p className="mt-6 text-muted-foreground">
            None by that name. Any service that speaks the OpenAI or Anthropic format works with "Add
            by address".
          </p>
        )}
      </div>
    </section>
  );
}

function Row({
  provider,
  change,
  onKey,
  fresh,
  checked,
}: {
  provider: Provider;
  change: PageProps["change"];
  onKey: () => void;
  fresh: boolean;
  checked: () => void;
}) {
  const { working, fault, setFault, run } = useAction();
  const [found, setFound] = useState<string | null>(null);
  const [removing, setRemoving] = useState(false);

  // biome-ignore lint/correctness/useExhaustiveDependencies: run only wraps state setters
  const check = useCallback(() => {
    setFound(null);
    void run(async () => {
      const list = await call<ModelList>(`providers/${provider.name}/models`);
      const count = `${list.models.length.toLocaleString()} models`;
      setFound(
        !provider.needsKey
          ? `Running, with ${count}.`
          : list.keyWorks
            ? `The key works. ${list.hint || `${count} to choose from.`}`
            : `${list.hint || `${count} to choose from.`} It doesn't say whether the key is right. Test a model on the Models page to be sure.`,
      );
    });
  }, [provider.name, provider.needsKey]);

  useEffect(() => {
    if (!fresh) return;
    checked();
    if (provider.ready) check();
  }, [fresh, checked, check, provider.ready]);

  const key = !provider.needsKey
    ? "It runs here and needs no key."
    : provider.keySource === "system keychain"
      ? "Its key is in this computer's keychain."
      : provider.keySource
        ? `Its key comes from ${provider.keySource}.`
        : "It has no key yet.";

  return (
    <li className="flex flex-wrap items-center gap-x-3 gap-y-2 py-3.5">
      <Logo label={provider.label} name={provider.name} />
      <div className="mr-auto min-w-0 flex-1 basis-52">
        <h2 className="flex items-center gap-1 font-medium">
          {provider.label}
          <Info about={provider.label}>
            <p>{key}</p>
            <p className="[overflow-wrap:anywhere]">{provider.address}</p>
          </Info>
        </h2>
        <p className="flex flex-wrap items-center gap-x-3 text-sm">
          {!provider.ready && (
            <span className="flex items-center gap-1 text-destructive">
              <CircleAlertIcon aria-hidden="true" className="size-3.5" /> Needs a key
            </span>
          )}
          {provider.groups.length ? (
            provider.groups.map((group) => <GroupName key={group} name={group} />)
          ) : (
            <a className="text-muted-foreground underline underline-offset-4" href="#models">
              Add its models to a group
            </a>
          )}
        </p>
        <div aria-live="polite" className="text-sm">
          {found && (
            <p className="mt-1 flex gap-1.5">
              <CircleCheckIcon aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
              {found}
            </p>
          )}
          <Fault>{fault}</Fault>
        </div>
      </div>
      {removing ? (
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-sm">
            Remove {provider.label}
            {provider.needsKey && " and its saved key"}?
          </span>
          <Button
            disabled={working}
            onClick={async () => {
              const done = await run(() => change(`providers/${provider.name}`, "DELETE"));
              if (!done) setRemoving(false);
            }}
            size="sm"
            variant="destructive"
          >
            Remove
          </Button>
          <Button onClick={() => setRemoving(false)} size="sm" variant="ghost">
            Keep
          </Button>
        </div>
      ) : (
        <div className="flex items-center gap-1">
          {provider.ready && (
            <Button
              aria-label={`Check ${provider.label}`}
              disabled={working}
              onClick={check}
              size="sm"
              variant="secondary"
            >
              <ActivityIcon /> {working ? "Checking…" : "Check"}
            </Button>
          )}
          {provider.needsKey &&
            (provider.keySource ? (
              <IconButton
                hint="Replace key"
                icon={KeyRoundIcon}
                label={`Replace the ${provider.label} key`}
                onClick={onKey}
              />
            ) : (
              <Button onClick={onKey} size="sm">
                <KeyRoundIcon /> Add key
              </Button>
            ))}
          <IconButton
            hint="Remove"
            icon={Trash2Icon}
            label={`Remove ${provider.label}`}
            onClick={() => {
              setFault(null);
              setFound(null);
              setRemoving(true);
            }}
          />
        </div>
      )}
    </li>
  );
}

const USUAL = "usual";

function ProviderForm({
  form,
  change,
  done,
}: {
  form: Form;
  change: PageProps["change"];
  done: (name: string) => void;
}) {
  const known = form.kind === "known" ? form.provider : null;
  const [name, setName] = useState("");
  const [address, setAddress] = useState("");
  const [format, setFormat] = useState("openai");
  const [key, setKey] = useState("");
  const [place, setPlace] = useState(USUAL);
  const [blanks, setBlanks] = useState<Record<string, string>>(() =>
    Object.fromEntries((known?.blanks ?? []).map((blank) => [blank.name, blank.default])),
  );
  const { working, fault, run } = useAction();
  const own = form.kind === "own";
  const label = own ? "a provider" : form.provider.label;
  const needsKey = own || form.provider.needsKey;
  const keyPage = own
    ? null
    : (known?.places.find((other) => other.label === place)?.keyPage ?? form.provider.keyPage);

  const save = async () => {
    const saves = own ? slug(name) : form.provider.name;
    const saved = await run(() => {
      if (form.kind === "key") return change(`providers/${saves}/key`, "PUT", { key });
      if (form.kind === "known") {
        return change("providers", "POST", {
          name: saves,
          key: key || null,
          blanks: place === USUAL ? blanks : {},
          place: place === USUAL ? null : place,
        });
      }
      if (!saves) throw new Error("Give it a name with English letters or numbers.");
      return change("providers", "POST", { name: saves, base_url: address, format, key: key || null });
    });
    if (saved) done(saves);
  };

  return (
    <>
      <DialogHeader className="text-left">
        <DialogTitle className="flex items-center gap-3 text-xl tracking-tight">
          {!own && <Logo label={label} name={form.provider.name} />}
          {form.kind === "key" ? `Key for ${label}` : `Connect ${label}`}
        </DialogTitle>
        <DialogDescription>
          {needsKey
            ? "The key goes into this computer's keychain."
            : `Start ${label} on this computer first.`}
        </DialogDescription>
      </DialogHeader>
      <form
        className="grid gap-4"
        onSubmit={(event) => {
          event.preventDefault();
          void save();
        }}
      >
        {own && (
          <>
            <Field id="name" label="Name">
              <Input id="name" onChange={(e) => setName(e.target.value)} required value={name} />
            </Field>
            <Field
              about={
                format === "openai"
                  ? "The part before /chat/completions, with the version."
                  : "Leave out /v1. modelgear adds it."
              }
              id="address"
              label="Address"
            >
              <Input
                id="address"
                onChange={(e) => setAddress(e.target.value)}
                placeholder={
                  format === "openai" ? "https://api.example.com/v1" : "https://api.example.com"
                }
                required
                type="url"
                value={address}
              />
            </Field>
            <Field about="Its documentation says which one it speaks. Most speak OpenAI's." id="format" label="Format">
              <Choose
                id="format"
                onChange={setFormat}
                options={[
                  { value: "openai", label: "OpenAI" },
                  { value: "anthropic", label: "Anthropic" },
                ]}
                value={format}
              />
            </Field>
          </>
        )}
        {!!known?.places.length && (
          <Field
            about="Each region has its own accounts and keys. Choose the one where you signed up."
            id="place"
            label="Region"
          >
            <Choose
              id="place"
              onChange={setPlace}
              options={[
                { value: USUAL, label: "International" },
                ...known.places.map((other) => ({ value: other.label, label: other.label })),
              ]}
              value={place}
            />
          </Field>
        )}
        {place === USUAL &&
          known?.blanks.map((blank) => (
            <Field hint={blank.hint} id={blank.name} key={blank.name} label={blank.label}>
              <Input
                autoComplete="off"
                id={blank.name}
                onChange={(e) => setBlanks({ ...blanks, [blank.name]: e.target.value })}
                required
                spellCheck={false}
                value={blanks[blank.name]}
              />
            </Field>
          ))}
        {needsKey && (
          <Field
            hint={
              own ? (
                "Leave this empty if it needs no key."
              ) : keyPage ? (
                <a
                  className="inline-flex items-center gap-1 text-foreground underline underline-offset-4"
                  href={keyPage}
                  rel="noreferrer"
                  target="_blank"
                >
                  Get a key from {label} <ExternalLinkIcon aria-hidden="true" className="size-3.5" />
                </a>
              ) : null
            }
            id="key"
            label="API key"
          >
            <Input
              autoComplete="off"
              id="key"
              onChange={(e) => setKey(e.target.value)}
              required={!own}
              type="password"
              value={key}
            />
          </Field>
        )}
        <Fault>{fault}</Fault>
        <Button className="justify-self-start" disabled={working} type="submit">
          {form.kind === "key" ? "Save key" : "Connect"}
        </Button>
      </form>
    </>
  );
}
