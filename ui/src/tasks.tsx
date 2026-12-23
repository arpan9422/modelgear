import {
  ArrowRightIcon,
  CalculatorIcon,
  DatabaseIcon,
  LanguagesIcon,
  LayoutTemplateIcon,
  type LucideIcon,
  MailIcon,
  PencilIcon,
  PlusIcon,
  Trash2Icon,
  Undo2Icon,
} from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import {
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";
import {
  type PageProps,
  slug,
  type Task,
  title,
  tone,
  type Tried,
} from "./api";
import {
  Choose,
  Fault,
  Field,
  GroupName,
  groupOptions,
  Heading,
  IconButton,
  Part,
  Popup,
  TryIt,
  useAction,
} from "./parts";

const IDEA_ICONS: Record<string, LucideIcon> = {
  maths: CalculatorIcon,
  email: MailIcon,
  databases: DatabaseIcon,
  "web-pages": LayoutTemplateIcon,
  hindi: LanguagesIcon,
};

/** Starting points. People should replace the examples with messages of their own. */
const IDEAS: { name: string; examples: string[] }[] = [
  {
    name: "maths",
    examples: [
      "Solve this equation for x",
      "What is the integral of sin x",
      "What is 18% of 2400",
      "Prove that the square root of 2 is irrational",
    ],
  },
  {
    name: "email",
    examples: [
      "Write an email to my manager",
      "Reply politely to this client",
      "Draft a follow-up email",
      "Make this message sound more formal",
    ],
  },
  {
    name: "databases",
    examples: [
      "Write a SQL query to find duplicates",
      "Why is this Postgres query slow",
      "Add an index to the orders table",
      "Join customers with their orders",
    ],
  },
  {
    name: "web-pages",
    examples: [
      "Centre this div",
      "The button is cut off on mobile",
      "Add a dark mode to the page",
      "Make the navbar sticky with Tailwind",
    ],
  },
  { name: "hindi", examples: ["मुझे यह समझाओ", "इसका मतलब क्या है?"] },
];

export function Tasks({ state, change }: PageProps) {
  const [editing, setEditing] = useState<{ task: Task; isNew: boolean } | null>(
    null,
  );
  const [tried, setTried] = useState<Tried | null>(null);
  const { fault, run } = useAction();
  const ideas = IDEAS.filter(
    (idea) => !state.tasks.some((task) => task.name === idea.name),
  );
  const matched =
    tried &&
    state.tasks.find((task) => tried.reason.includes(`'${task.name}'`));

  return (
    <>
      <Heading name="Tasks">
        Send messages about one subject to models you choose. Give a few
        examples, and messages that mean something similar follow them. The rest
        goes to light or heavy as usual.
      </Heading>

      <TryIt
        after={(_, text, again) =>
          !matched &&
          state.tasks.length > 0 && (
            <div className="mt-1 flex flex-wrap items-center gap-2 text-sm">
              <span>Wrong place? Use it as an example of</span>
              {state.tasks.map((task) => (
                <Button
                  key={task.name}
                  onClick={async () => {
                    const { group, examples } = task;
                    const body = { group, examples: [...examples, text] };
                    if (
                      await run(() => change(`tasks/${task.name}`, "PUT", body))
                    )
                      again();
                  }}
                  size="sm"
                  type="button"
                  variant="secondary"
                >
                  {title(task.name)}
                </Button>
              ))}
            </div>
          )
        }
        onResult={setTried}
      />

      {state.tasks.length > 0 && (
        <ul className="mt-5 divide-y rounded-xl bg-card">
          {state.tasks.map((task) => (
            <li
              className={cn(
                "flex flex-wrap items-start gap-x-4 gap-y-3 px-5 py-4 transition-colors first:rounded-t-xl last:rounded-b-xl",
                matched === task && tone(task.group).wash,
              )}
              key={task.name}
            >
              <div className="mr-auto min-w-0 flex-1 basis-64">
                <h2 className="flex flex-wrap items-center gap-2 font-medium">
                  {title(task.name)}
                  <ArrowRightIcon
                    aria-label="goes to"
                    className="size-4 text-muted-foreground"
                    role="img"
                  />
                  <GroupName name={task.group} />
                </h2>
                <p className="mt-1 text-muted-foreground text-sm">
                  Like “{task.examples.slice(0, 3).join("”, “")}”
                  {task.examples.length > 3 &&
                    ` and ${task.examples.length - 3} more`}
                </p>
              </div>
              <div className="flex gap-1">
                <IconButton
                  hint="Edit"
                  icon={PencilIcon}
                  label={`Edit ${task.name}`}
                  onClick={() => setEditing({ task, isNew: false })}
                />
                <IconButton
                  hint="Delete"
                  icon={Trash2Icon}
                  label={`Delete ${task.name}`}
                  onClick={() =>
                    run(() => change(`tasks/${task.name}`, "DELETE"))
                  }
                />
              </div>
            </li>
          ))}
        </ul>
      )}
      <Fault>{fault}</Fault>

      {state.corrections.length > 0 && (
        <section className="mt-8">
          <Part name="Your corrections">
            Tasks you moved with /heavy, /light or the Requests page. New tasks
            that mean nearly the same follow them. Only the classifier's numbers
            for each task are kept, never its text.
          </Part>
          <ul className="mt-3 divide-y rounded-xl bg-card">
            {state.corrections.map((fix) => (
              <li
                className="flex flex-wrap items-center gap-x-3 gap-y-1 px-5 py-3"
                key={fix.id}
              >
                <span className="mr-auto flex flex-wrap items-center gap-x-2">
                  <GroupName name={fix.was} />
                  <ArrowRightIcon
                    aria-label="moved to"
                    className="size-4 text-muted-foreground"
                    role="img"
                  />
                  <GroupName name={fix.tier} />
                  <span className="text-muted-foreground text-sm">
                    {fix.category && `${title(fix.category)}, `}
                    {new Date(fix.at * 1000).toLocaleDateString(undefined, {
                      day: "numeric",
                      month: "short",
                    })}
                  </span>
                </span>
                <IconButton
                  icon={Undo2Icon}
                  label="Forget this correction"
                  onClick={() =>
                    run(() => change(`corrections/${fix.id}`, "DELETE"))
                  }
                />
              </li>
            ))}
          </ul>
        </section>
      )}

      <section className="mt-8">
        <Part name="Add tasks" />
        <div className="mt-3 flex flex-wrap gap-2">
          {ideas.map((idea) => (
            <Button
              key={idea.name}
              onClick={() =>
                setEditing({ task: { ...idea, group: "light" }, isNew: true })
              }
              variant="secondary"
            >
              <IdeaIcon name={idea.name} /> {title(idea.name)}
            </Button>
          ))}
          <Button
            onClick={() =>
              setEditing({
                task: { name: "", examples: [], group: "light" },
                isNew: true,
              })
            }
          >
            <PlusIcon /> Something else
          </Button>
        </div>
        {state.classifier !== "trained" && (
          <p className="mt-3 max-w-xl text-muted-foreground text-sm">
            {state.classifier === "loading"
              ? "The language model is still loading. Until then, only the writing system is matched, such as Hindi letters."
              : "The language model is not available, so only the writing system is matched, such as Hindi letters."}
          </p>
        )}
      </section>

      <Popup onClose={() => setEditing(null)} open={editing !== null}>
        {editing && (
          <TaskForm
            change={change}
            done={() => setEditing(null)}
            state={state}
            {...editing}
          />
        )}
      </Popup>
    </>
  );
}

function IdeaIcon({ name }: { name: string }) {
  const Icon = IDEA_ICONS[name] ?? PlusIcon;
  return <Icon aria-hidden="true" />;
}

function TaskForm({
  task,
  isNew,
  state,
  change,
  done,
}: PageProps & { task: Task; isNew: boolean; done: () => void }) {
  const [name, setName] = useState(task.name && title(task.name));
  const [examples, setExamples] = useState(task.examples.join("\n"));
  const [group, setGroup] = useState(task.group);
  const { working, fault, run } = useAction();

  const save = async () => {
    const saved = await run(() => {
      const id = isNew ? slug(name) : task.name;
      if (!id)
        throw new Error("Give it a name with English letters or numbers.");
      if (isNew && state.tasks.some((other) => other.name === id)) {
        throw new Error(`You already have tasks called ${id}.`);
      }
      return change(`tasks/${id}`, "PUT", {
        group,
        examples: examples.split("\n"),
      });
    });
    if (saved) done();
  };

  return (
    <>
      <DialogHeader className="text-left">
        <DialogTitle className="text-xl tracking-tight">
          {isNew ? "Add tasks" : `Edit ${title(task.name)}`}
        </DialogTitle>
        <DialogDescription>
          Use messages you would really send. Four to ten is a good number.
        </DialogDescription>
      </DialogHeader>
      <form
        className="grid gap-4"
        onSubmit={(event) => {
          event.preventDefault();
          void save();
        }}
      >
        {isNew && (
          <Field id="task" label="Name">
            <Input
              id="task"
              onChange={(e) => setName(e.target.value)}
              required
              value={name}
            />
          </Field>
        )}
        <Field
          about="Matching works in English. For other writing systems, such as Hindi letters, any message in the same letters matches."
          hint="One on each line."
          id="examples"
          label="Examples"
        >
          <Textarea
            className="max-h-60"
            id="examples"
            onChange={(e) => setExamples(e.target.value)}
            required
            rows={6}
            value={examples}
          />
        </Field>
        <Field
          about="Need different models for this? Make a new group on the Models page first."
          id="to"
          label="Send them to"
        >
          <Choose
            className="w-full"
            id="to"
            onChange={setGroup}
            options={groupOptions(state.groups)}
            value={group}
          />
        </Field>
        <Fault>{fault}</Fault>
        <Button className="justify-self-start" disabled={working} type="submit">
          Save
        </Button>
      </form>
    </>
  );
}
