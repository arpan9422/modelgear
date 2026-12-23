import {
  ArrowDownIcon,
  ArrowUpIcon,
  ImageIcon,
  ImageOffIcon,
  PlayIcon,
  PlugIcon,
  PlusIcon,
  Trash2Icon,
  XIcon,
} from "lucide-react";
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
import {
  call,
  type Group,
  type GroupModel,
  type ModelList,
  modelName,
  type PageProps,
  slug,
  title,
} from "./api";
import { Logo } from "./logos";
import { Condition, labelOf } from "./overview";
import {
  Choose,
  Fault,
  Field,
  GroupName,
  Heading,
  IconButton,
  Info,
  Part,
  Popup,
  useAction,
} from "./parts";

const ABOUT: Record<string, string> = {
  heavy:
    "Your strongest models, for hard or unclear tasks. They also step in when every model of another group fails.",
  light: "Cheap or fast models for small, clear tasks.",
};

type Listed = ModelList["models"][number];

export function Models({ state, change }: PageProps) {
  // The group to add a model to, "" to make a new group, or IMAGES to choose the describer.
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
        <PlusIcon /> New group
      </Button>

      <Images change={change} choose={() => setAdding(IMAGES)} state={state} />

      <Popup onClose={() => setAdding(null)} open={adding !== null}>
        {adding !== null && (
          <AddModel
            change={change}
            describer={adding === IMAGES}
            done={() => setAdding(null)}
            group={target}
            state={state}
          />
        )}
      </Popup>
    </>
  );
}

const IMAGES = "\u0000images";

function Images({ state, change, choose }: PageProps & { choose: () => void }) {
  const { working, fault, run } = useAction();
  const chosen = state.images.describeWith;
  const blind = state.groups.filter((group) => !group.models.some((model) => model.images));
  const [provider, ...rest] = (chosen ?? "").split("/");
  return (
    <section aria-labelledby="images" className="mt-10 rounded-xl bg-card px-5 py-4">
      <Part id="images" name="Images">
        <p>
          A screenshot goes to a model in the chosen group that can see. Such models are marked{" "}
          <ImageIcon aria-label="with an image icon" className="inline size-4" />.
        </p>
        <p>
          For models that cannot see, a small one can describe each image in words. Your
          screenshots then also go to its provider. Descriptions are kept in memory only.
        </p>
      </Part>
      {chosen && (
        <div className="mt-2 flex items-center gap-3">
          <Logo className="size-8" label={labelOf(state, provider)} name={provider} />
          <p className="min-w-0 [overflow-wrap:anywhere]">
            {modelName(rest.join("/"))}{" "}
            <span className="text-muted-foreground text-sm">
              describes images, at {labelOf(state, provider)}
            </span>
            {!state.images.ready && (
              <span className="block text-destructive text-sm">Needs a key</span>
            )}
          </p>
        </div>
      )}
      {blind.length > 0 && (
        <ul className="mt-2 space-y-1 text-muted-foreground text-sm">
          {blind.map((group) => (
            <li className="flex flex-wrap items-center gap-x-1.5" key={group.name}>
              <ImageOffIcon aria-hidden="true" className="size-4" />
              <GroupName name={group.name} />
              {chosen
                ? "gets descriptions"
                : group.name === "heavy"
                  ? "cannot see, so screenshots may be refused"
                  : "cannot see, so its screenshots go to Heavy"}
            </li>
          ))}
        </ul>
      )}
      <Fault>{fault}</Fault>
      <div className="mt-3 flex gap-1">
        <Button onClick={choose} size="sm" variant="secondary">
          <ImageIcon /> {chosen ? "Change" : "Describe images for them"}
        </Button>
        {chosen && (
          <Button
            disabled={working}
            onClick={() => run(() => change("images", "PUT", { describe_with: null }))}
            size="sm"
            variant="ghost"
          >
            Stop describing
          </Button>
        )}
      </div>
    </section>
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
      <div className="flex flex-wrap items-center gap-x-4 gap-y-3">
        <h2 className="mr-auto flex items-center gap-1 text-lg">
          <GroupName name={group.name} />
          <Info about={`the ${group.name} group`}>
            {ABOUT[group.name] ?? "Your own group. Choose what goes to it on the Tasks page."}
          </Info>
        </h2>
        {group.models.length > 1 && (
          <Choose
            className="w-52"
            label={`How to use the ${group.name} models`}
            onChange={(use) => save(ids, use as Group["use"])}
            options={[
              { value: "order", label: "First, then backups" },
              { value: "turns", label: "Chats take turns" },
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
          <PlusIcon /> Add a model
        </Button>
        {own && (
          <Button
            disabled={working}
            onClick={() => run(() => change(`groups/${group.name}`, "DELETE"))}
            size="sm"
            variant="ghost"
          >
            <Trash2Icon /> Delete group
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
      {numbered && <span className="w-3 text-muted-foreground tabular-nums">{index + 1}</span>}
      <Logo className="size-8" label={provider} name={model.provider} />
      <div className="mr-auto min-w-0 flex-1 basis-52">
        <p className="py-1 [overflow-wrap:anywhere]">
          {name} <span className="text-muted-foreground text-sm">{provider}</span>
          {model.images && (
            <ImageIcon
              aria-label="Can see images"
              className="ml-2 inline size-4 text-muted-foreground"
              role="img"
            />
          )}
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
            <PlayIcon /> {testing ? "Testing…" : "Test"}
          </Button>
        )}
        {numbered && (
          <>
            <IconButton
              disabled={working || index === 0}
              hint="Move up"
              icon={ArrowUpIcon}
              label={`Move ${name} up`}
              onClick={() => move(index, index - 1)}
            />
            <IconButton
              disabled={working || last}
              hint="Move down"
              icon={ArrowDownIcon}
              label={`Move ${name} down`}
              onClick={() => move(index, index + 1)}
            />
          </>
        )}
        {!only && (
          <IconButton
            disabled={working}
            hint="Remove from this group"
            icon={XIcon}
            label={`Remove ${name}`}
            onClick={remove}
          />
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
  describer = false,
}: PageProps & { group: Group | undefined; done: () => void; describer?: boolean }) {
  const ready = state.providers.filter((provider) => provider.ready);
  const [provider, setProvider] = useState(ready[0]?.name ?? "");
  const [name, setName] = useState("");
  const [search, setSearch] = useState("");
  const [free, setFree] = useState(false);
  const [seeing, setSeeing] = useState(describer);
  const [list, setList] = useState<Listed[] | null>(null);
  const [trouble, setTrouble] = useState<string | null>(null);
  const [hint, setHint] = useState("");
  const { working, fault, run } = useAction();

  useEffect(() => {
    if (!provider) return;
    let live = true;
    setList(null);
    setTrouble(null);
    setHint("");
    call<ModelList>(`providers/${provider}/models`).then(
      (found) => {
        if (!live) return;
        setList(found.models);
        setHint(found.hint);
      },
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
      .filter((model) => !seeing || model.images)
      .filter((model) => words.every((word) => model.id.toLowerCase().includes(word)))
      .slice(0, 100);
  }, [list, search, free, seeing]);
  const typed = search.trim();
  const exact = list?.some((model) => model.id === typed);
  const follows = state.providers.find((p) => p.name === provider)?.format === "anthropic";

  const add = async (model: string) => {
    const added = await run(() => {
      if (describer) return change("images", "PUT", { describe_with: `${provider}/${model}` });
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
          {describer
            ? "A model to describe images"
            : group
              ? `Add a model to ${title(group.name)}`
              : "New group"}
        </DialogTitle>
        <DialogDescription>
          {ready.length
            ? describer
              ? "Small, fast models that can see work well. Free ones are fine."
              : group
              ? "It joins the end of the list."
              : "Name it, then pick its first model. You can add more afterwards."
            : "Connect a provider first."}
        </DialogDescription>
      </DialogHeader>
      {ready.length > 0 && (
        <div className="grid min-w-0 gap-4">
          {!group && !describer && (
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
              options={ready.map((p) => ({
                value: p.name,
                label: p.label,
                icon: <Logo className="size-6 [&_svg]:size-4" label={p.label} name={p.name} />,
              }))}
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
                  {hint || (trouble ? "Type the model's full name." : "No model matches.")}
                </CommandEmpty>
              )}
              {group?.name === "heavy" && follows && !typed && !describer && (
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
                  {model.images && (
                    <ImageIcon
                      aria-label="Can see images"
                      className="ml-auto size-4 text-muted-foreground"
                      role="img"
                    />
                  )}
                  {model.free && (
                    <span className={model.images ? "text-muted-foreground" : "ml-auto text-muted-foreground"}>
                      Free
                    </span>
                  )}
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
          {list?.some((model) => model.images) && (
            <label className="flex items-center gap-2 text-sm">
              <input
                checked={seeing}
                className="size-4 accent-(--primary)"
                onChange={(event) => setSeeing(event.target.checked)}
                type="checkbox"
              />
              Show only models that can see images
            </label>
          )}
          <Fault>{fault ?? trouble}</Fault>
        </div>
      )}
      {!ready.length && (
        <Button asChild className="justify-self-start">
          <a href="#providers">
            <PlugIcon /> Open providers
          </a>
        </Button>
      )}
    </>
  );
}
