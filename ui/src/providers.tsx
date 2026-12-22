import { useState } from "react";
import { Button } from "@/components/ui/button";
import { DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { call, type KnownProvider, type PageProps, type Provider, slug, title } from "./api";
import { Helpers } from "./helpers";
import { Choose, Fault, Heading, Popup, useAction } from "./parts";

type Form =
  | { kind: "known"; provider: KnownProvider }
  | { kind: "own" }
  | { kind: "key"; provider: Provider };

export function Providers({ state, change }: PageProps) {
  const [form, setForm] = useState<Form | null>(null);
  return (
    <>
      <Heading name="Providers">
        The services that run the models, and helpers such as Antigravity that take whole tasks.
        modelgear uses your own API keys and keeps them in this computer's keychain.
      </Heading>

      <ul className="divide-y rounded-xl bg-card px-5">
        {state.providers.map((provider) => (
          <Row
            change={change}
            key={provider.name}
            onKey={() => setForm({ kind: "key", provider })}
            provider={provider}
          />
        ))}
      </ul>

      <Helpers change={change} state={state} />

      <h2 className="mt-10 font-semibold text-xl tracking-tight">Connect another</h2>
      <ul className="mt-3 grid gap-x-8 sm:grid-cols-2 lg:grid-cols-3">
        {state.catalog.map((provider) => (
          <li className="border-b" key={provider.name}>
            <button
              className="-mx-3 flex w-[calc(100%+1.5rem)] flex-col rounded-md px-3 py-3 text-left hover:bg-muted"
              onClick={() => setForm({ kind: "known", provider })}
              type="button"
            >
              <span className="font-medium">{provider.label}</span>
              <span className="text-muted-foreground text-sm">{provider.note}</span>
            </button>
          </li>
        ))}
        <li className="border-b">
          <button
            className="-mx-3 flex w-[calc(100%+1.5rem)] flex-col rounded-md px-3 py-3 text-left hover:bg-muted"
            onClick={() => setForm({ kind: "own" })}
            type="button"
          >
            <span className="font-medium">Something else</span>
            <span className="text-muted-foreground text-sm">Any service, by its address</span>
          </button>
        </li>
      </ul>

      <Popup onClose={() => setForm(null)} open={form !== null}>
        {form && <ProviderForm change={change} done={() => setForm(null)} form={form} />}
      </Popup>
    </>
  );
}

function Row({
  provider,
  change,
  onKey,
}: {
  provider: Provider;
  change: PageProps["change"];
  onKey: () => void;
}) {
  const { working, fault, setFault, run } = useAction();
  const [found, setFound] = useState<string | null>(null);
  const [removing, setRemoving] = useState(false);

  const check = () => {
    setFound(null);
    void run(async () => {
      const { models } = await call<{ models: unknown[] }>(`providers/${provider.name}/models`);
      setFound(`Works. ${models.length.toLocaleString()} models to choose from.`);
    });
  };

  const key = !provider.needsKey
    ? "No key needed"
    : provider.keySource === "system keychain"
      ? "Key saved in the keychain"
      : provider.keySource
        ? `Key from ${provider.keySource}`
        : "No key yet";

  return (
    <li className="flex flex-wrap items-center gap-x-4 gap-y-3 py-4">
      <div className="mr-auto min-w-0">
        <h2 className="font-medium">{provider.label}</h2>
        <p className="text-muted-foreground text-sm [overflow-wrap:anywhere]">{provider.address}</p>
        <p className="mt-1 text-sm">
          <span className={provider.ready ? "" : "text-destructive"}>{key}.</span>{" "}
          <span className="text-muted-foreground">
            {provider.groups.length
              ? `Used by ${provider.groups.map(title).join(" and ")}.`
              : "Not used by any group yet."}
          </span>
        </p>
        <div aria-live="polite" className="text-sm">
          {found && <p>{found}</p>}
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
        <div className="flex gap-1">
          {provider.ready && (
            <Button disabled={working} onClick={check} size="sm" variant="secondary">
              {working ? "Checking…" : "Check"}
            </Button>
          )}
          {provider.needsKey && (
            <Button onClick={onKey} size="sm" variant={provider.ready ? "ghost" : "default"}>
              {provider.keySource ? "Replace key" : "Add key"}
            </Button>
          )}
          <Button
            onClick={() => {
              setFault(null);
              setFound(null);
              setRemoving(true);
            }}
            size="sm"
            variant="ghost"
          >
            Remove
          </Button>
        </div>
      )}
    </li>
  );
}

function ProviderForm({
  form,
  change,
  done,
}: {
  form: Form;
  change: PageProps["change"];
  done: () => void;
}) {
  const [name, setName] = useState("");
  const [address, setAddress] = useState("");
  const [format, setFormat] = useState("openai");
  const [key, setKey] = useState("");
  const { working, fault, run } = useAction();
  const own = form.kind === "own";
  const label = own ? "a provider" : form.provider.label;
  const needsKey = own || form.provider.needsKey;
  const keyPage = own ? null : form.provider.keyPage;

  const save = async () => {
    const saved = await run(() => {
      if (form.kind === "key") return change(`providers/${form.provider.name}/key`, "PUT", { key });
      if (form.kind === "known") {
        return change("providers", "POST", { name: form.provider.name, key: key || null });
      }
      if (!slug(name)) throw new Error("Give it a name with English letters or numbers.");
      return change("providers", "POST", {
        name: slug(name),
        base_url: address,
        format,
        key: key || null,
      });
    });
    if (saved) done();
  };

  return (
    <>
      <DialogHeader className="text-left">
        <DialogTitle className="text-xl tracking-tight">
          {form.kind === "key" ? `Key for ${label}` : `Connect ${label}`}
        </DialogTitle>
        <DialogDescription>
          {needsKey
            ? "Your key goes into this computer's keychain, never into a file."
            : `Start ${label} on this computer first. It needs no key.`}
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
            <Field hint="For example https://api.example.com/v1" id="address" label="Address">
              <Input
                id="address"
                onChange={(e) => setAddress(e.target.value)}
                required
                type="url"
                value={address}
              />
            </Field>
            <Field
              hint={
                format === "openai"
                  ? "Most services use this one. Include the version, such as /v1."
                  : "Leave out /v1. modelgear adds it."
              }
              id="format"
              label="Format"
            >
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
        {needsKey && (
          <Field
            hint={
              own ? (
                "Leave this empty if it runs on this computer without a key."
              ) : keyPage ? (
                <a
                  className="text-foreground underline underline-offset-4"
                  href={keyPage}
                  rel="noreferrer"
                  target="_blank"
                >
                  Get a key from {label}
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

export function Field({
  id,
  label,
  hint,
  children,
}: {
  id: string;
  label: string;
  hint?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <div className="grid gap-1.5">
      <label className="font-medium" htmlFor={id}>
        {label}
      </label>
      {children}
      {hint && <p className="text-muted-foreground text-sm">{hint}</p>}
    </div>
  );
}
