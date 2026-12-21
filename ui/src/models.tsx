import { ArrowDownIcon, ArrowUpIcon, XIcon } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  Command,
  CommandEmpty,
  CommandInput,
  CommandItem,
  CommandList,
} from "@/components/ui/command";
import { DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { call, type Group, type GroupModel, modelName, type PageProps, slug, title } from "./api";
import { Condition, labelOf } from "./overview";
import { Choose, Fault, GroupName, Heading, Popup, useAction } from "./parts";
import { Field } from "./providers";

const ABOUT: Record<string, string> = {
  heavy: "Your strongest models. They also step in when every model of another group fails.",
  light: "Cheap or fast models for small, clear tasks.",
};

export function Models({ state, change }: PageProps) {
  // The group to add a model to, or "" to make a new group.
  const [adding, setAdding] = useState<string | null>(null);
  const target = state.groups.find((group) => group.name === adding);
  return (
    <>
      <Heading name="Models">
        A group is a set of models that can stand in for each other, from any of your providers. If
        one is down or over its limit, the next one answers.
      </Heading>
      <div className="space-y-5">
        {state.groups.map((group) => (
          <GroupCard
            change={change}
            group={group}
            key={group.name}
            onAdd={() => setAdding(group.name)}
            state={state}
          />
        ))}
      </div>
      <Button className="mt-5" onClick={() => setAdding("")} variant="secondary">
        New group
      </Button>

      <Popup onClose={() => setAdding(null)} open={adding !== null}>
        {adding !== null && (
          <AddModel change={change} done={() => setAdding(null)} group={target} state={state} />
        )}
      </Popup>
    </>
  );
}

function GroupCard({
  group,
  state,
  change,
  onAdd,
}: PageProps & { group: Group; onAdd: () => void }) {
  const { working, fault, run } = useAction();
  const ids = group.models.map((model) => model.id);
  const save = (models: string[], use = group.use) =>
    run(() => change(`groups/${group.name}`, "PUT", { models, use }));
  const move = (from: number, to: number) => {
    const next = [...ids];
    next.splice(to, 0, ...next.splice(from, 1));
    void save(next);
  };
  const own = !(group.name in ABOUT);

  return (
    <section aria-label={title(group.name)} className="rounded-xl bg-card px-5 py-4">
      <div className="flex flex-wrap items-start gap-x-4 gap-y-3">
        <div className="mr-auto max-w-md">
          <h2 className="text-lg">
            <GroupName name={group.name} />
          </h2>
          <p className="text-muted-foreground text-sm">
            {ABOUT[group.name] ?? "Your own group. Choose what goes to it on the Tasks page."}
          </p>
        </div>
        {group.models.length > 1 && (
          <Choose
            className="w-52"
            label={`How to use the ${group.name} models`}
            onChange={(use) => save(ids, use as Group["use"])}
            options={[
              { value: "order", label: "First one, then backups" },
              { value: "turns", label: "New chats take turns" },
            ]}
            value={group.use}
          />
        )}
      </div>

      <ol className="mt-3 divide-y">
        {group.models.map((model, index) => (
          <ModelRow
            index={index}
            key={model.id}
            last={index === group.models.length - 1}
            model={model}
            move={move}
            numbered={group.use === "order" && group.models.length > 1}
            only={group.models.length === 1}
            provider={labelOf(state, model.provider)}
            remove={() => save(ids.filter((id) => id !== model.id))}
            working={working}
          />
        ))}
      </ol>
      <Fault>{fault}</Fault>
      <div className="mt-3 flex gap-1">
        <Button onClick={onAdd} size="sm" variant="secondary">
          Add a model
        </Button>
        {own && (
          <Button
            disabled={working}
            onClick={() => run(() => change(`groups/${group.name}`, "DELETE"))}
            size="sm"
            variant="ghost"
          >
            Delete group
          </Button>
        )}
      </div>
    </section>
  );
}

function ModelRow({
  model,
  provider,
  index,
  last,
  only,
  numbered,
  working,
  move,
  remove,
}: {
  model: GroupModel;
  provider: string;
  index: number;
  last: boolean;
  only: boolean;
  numbered: boolean;
  working: boolean;
  move: (from: number, to: number) => void;
  remove: () => void;
}) {
  const [testing, setTesting] = useState(false);
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);
  const name = modelName(model.model);

  const test = async () => {
    setTesting(true);
    setResult(null);
    try {
      const reply = await call<{ ok: boolean; seconds?: number; message?: string }>(
        "test",
        "POST",
        { target: model.id },
      );
      setResult({
        ok: reply.ok,
        text: reply.ok ? `Answered in ${reply.seconds} seconds.` : (reply.message ?? "Failed."),
      });
    } catch (error) {
      setResult({ ok: false, text: (error as Error).message });
    }
    setTesting(false);
  };

  return (
    <li className="flex flex-wrap items-center gap-x-3 gap-y-2 py-2.5">
      {numbered && (
        <span className="w-4 self-start pt-1 text-muted-foreground tabular-nums">{index + 1}</span>
      )}
      <div className="mr-auto min-w-0 flex-1 basis-52">
        <p className="py-1 [overflow-wrap:anywhere]">
          {name} <span className="text-muted-foreground text-sm">{provider}</span>
        </p>
        <Condition model={model} />
        <div aria-live="polite" className="text-sm">
          {result && <p className={result.ok ? "" : "text-destructive"}>{result.text}</p>}
        </div>
      </div>
      <div className="flex items-center">
        {model.model !== "*" && model.ready && (
          <Button
            aria-label={`Test ${name}`}
            disabled={testing}
            onClick={test}
            size="sm"
            title="Sends one short message to this model"
            variant="ghost"
          >
            {testing ? "Testing…" : "Test"}
          </Button>
        )}
        {numbered && (
          <>
            <Button
              aria-label={`Move ${name} up`}
              disabled={working || index === 0}
              onClick={() => move(index, index - 1)}
              size="icon-sm"
              variant="ghost"
            >
              <ArrowUpIcon />
            </Button>
            <Button
              aria-label={`Move ${name} down`}
              disabled={working || last}
              onClick={() => move(index, index + 1)}
              size="icon-sm"
              variant="ghost"
            >
              <ArrowDownIcon />
            </Button>
          </>
        )}
        {!only && (
          <Button
            aria-label={`Remove ${name}`}
            disabled={working}
            onClick={remove}
            size="icon-sm"
            variant="ghost"
          >
            <XIcon />
          </Button>
        )}
      </div>
    </li>
  );
}

function AddModel({
  group,
  state,
  change,
  done,
}: PageProps & { group: Group | undefined; done: () => void }) {
  const ready = state.providers.filter((provider) => provider.ready);
  const [provider, setProvider] = useState(ready[0]?.name ?? "");
  const [name, setName] = useState("");
  const [search, setSearch] = useState("");
  const [free, setFree] = useState(false);
  const [list, setList] = useState<{ id: string; free: boolean }[] | null>(null);
  const [trouble, setTrouble] = useState<string | null>(null);
  const { working, fault, run } = useAction();

  useEffect(() => {
    if (!provider) return;
    let live = true;
    setList(null);
    setTrouble(null);
    call<{ models: { id: string; free: boolean }[] }>(`providers/${provider}/models`).then(
      ({ models }) => live && setList(models),
      (error: Error) => {
        if (!live) return;
        setList([]);
        setTrouble(error.message);
      },
    );
    return () => {
      live = false;
    };
  }, [provider]);

  const shown = useMemo(() => {
    const words = search.toLowerCase().split(/\s+/).filter(Boolean);
    return (list ?? [])
      .filter((model) => !free || model.free)
      .filter((model) => words.every((word) => model.id.toLowerCase().includes(word)))
      .slice(0, 100);
  }, [list, search, free]);
  const typed = search.trim();
  const exact = list?.some((model) => model.id === typed);
  const follows = state.providers.find((p) => p.name === provider)?.format === "anthropic";

  const add = async (model: string) => {
    const added = await run(() => {
      const title = group ? group.name : slug(name);
      if (!title) throw new Error("Give the group a name with English letters or numbers.");
      if (!group && state.groups.some((other) => other.name === title)) {
        throw new Error(`There is already a group called ${title}.`);
      }
      const models = [...(group?.models.map((m) => m.id) ?? []), `${provider}/${model}`];
      return change(`groups/${title}`, "PUT", { models, use: group?.use ?? "order" });
    });
    if (added) done();
  };

  return (
    <>
      <DialogHeader className="text-left">
        <DialogTitle className="text-xl tracking-tight">
          {group ? `Add a model to ${title(group.name)}` : "New group"}
        </DialogTitle>
        <DialogDescription>
          {ready.length
            ? group
              ? "It joins the end of the list."
              : "Name it, then pick its first model. You can add more afterwards."
            : "Connect a provider first."}
        </DialogDescription>
      </DialogHeader>
      {ready.length > 0 && (
        <div className="grid min-w-0 gap-4">
          {!group && (
            <Field id="group" label="Name">
              <Input
                id="group"
                onChange={(event) => setName(event.target.value)}
                placeholder="Coding"
                value={name}
              />
            </Field>
          )}
          <Field id="provider" label="Provider">
            <Choose
              className="w-full"
              id="provider"
              onChange={setProvider}
              options={ready.map((p) => ({ value: p.name, label: p.label }))}
              value={provider}
            />
          </Field>
          <Command
            className="h-auto rounded-md border bg-card"
            label="Models"
            shouldFilter={false}
          >
            <CommandInput
              onValueChange={setSearch}
              placeholder="Search, or type a model's name"
              value={search}
            />
            <CommandList className="h-56 max-h-56">
              {list === null ? (
                <p className="p-3 text-muted-foreground text-sm">Loading the provider's list…</p>
              ) : (
                <CommandEmpty className="p-3 text-left text-muted-foreground text-sm">
                  No model matches.
                </CommandEmpty>
              )}
              {group?.name === "heavy" && follows && !typed && (
                <CommandItem disabled={working} onSelect={() => add("*")} value="*">
                  Whatever your agent asks for
                </CommandItem>
              )}
              {shown.map((model) => (
                <CommandItem
                  disabled={working}
                  key={model.id}
                  onSelect={() => add(model.id)}
                  value={model.id}
                >
                  <span className="[overflow-wrap:anywhere]">{model.id}</span>
                  {model.free && <span className="ml-auto text-muted-foreground">Free</span>}
                </CommandItem>
              ))}
              {typed && !/\s/.test(typed) && !exact && list !== null && (
                <CommandItem disabled={working} onSelect={() => add(typed)} value={`use ${typed}`}>
                  Use “{typed}” as typed
                </CommandItem>
              )}
            </CommandList>
          </Command>
          {list?.some((model) => model.free) && (
            <label className="flex items-center gap-2 text-sm">
              <input
                checked={free}
                className="size-4 accent-(--primary)"
                onChange={(event) => setFree(event.target.checked)}
                type="checkbox"
              />
              Show only free models
            </label>
          )}
          <Fault>{fault ?? trouble}</Fault>
        </div>
      )}
      {!ready.length && (
        <Button asChild className="justify-self-start">
          <a href="#providers">Open providers</a>
        </Button>
      )}
    </>
  );
}
