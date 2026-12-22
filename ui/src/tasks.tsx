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
  GroupName,
  groupOptions,
  Heading,
  Popup,
  TryIt,
  useAction,
} from "./parts";
import { Field } from "./providers";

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
        examples, and messages that mean something similar will follow them.
        Everything else goes to light or heavy as usual.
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
                <h2 className="font-medium">
                  {title(task.name)}{" "}
                  <span className="font-normal text-muted-foreground">
                    goes to
                  </span>{" "}
                  <GroupName name={task.group} />
                </h2>
                <p className="mt-1 text-muted-foreground text-sm">
                  Like “{task.examples.slice(0, 3).join("”, “")}”
                  {task.examples.length > 3 &&
                    ` and ${task.examples.length - 3} more`}
                </p>
              </div>
              <div className="flex gap-1">
                <Button
                  aria-label={`Edit ${task.name}`}
                  onClick={() => setEditing({ task, isNew: false })}
                  size="sm"
                  variant="secondary"
                >
                  Edit
                </Button>
                <Button
                  aria-label={`Delete ${task.name}`}
                  onClick={() =>
                    run(() => change(`tasks/${task.name}`, "DELETE"))
                  }
                  size="sm"
                  variant="ghost"
                >
                  Delete
                </Button>
              </div>
            </li>
          ))}
        </ul>
      )}
      <Fault>{fault}</Fault>

      {state.corrections.length > 0 && (
        <section className="mt-8">
          <h2 className="font-semibold text-xl tracking-tight">
            Your corrections
          </h2>
          <p className="mt-1 max-w-2xl text-muted-foreground">
            Tasks you moved with /heavy, /light or the Requests page. New tasks
            that mean nearly the same follow them. Only the classifier's numbers
            for each task are kept, never its text.
          </p>
          <ul className="mt-3 divide-y rounded-xl bg-card">
            {state.corrections.map((fix) => (
              <li
                className="flex flex-wrap items-center gap-x-3 gap-y-1 px-5 py-3"
                key={fix.id}
              >
                <span className="mr-auto">
                  {new Date(fix.at * 1000).toLocaleDateString(undefined, {
                    day: "numeric",
                    month: "short",
                  })}
                  {fix.category && `, judged “${fix.category}”`}: moved from{" "}
                  <GroupName name={fix.was} /> to <GroupName name={fix.tier} />
                </span>
                <Button
                  aria-label="Forget this correction"
                  onClick={() =>
                    run(() => change(`corrections/${fix.id}`, "DELETE"))
                  }
                  size="sm"
                  variant="ghost"
                >
                  Forget
                </Button>
              </li>
            ))}
          </ul>
        </section>
      )}

      <section className="mt-8">
        <h2 className="font-semibold text-xl tracking-tight">Add tasks</h2>
        <div className="mt-3 flex flex-wrap gap-2">
          {ideas.map((idea) => (
            <Button
              key={idea.name}
              onClick={() =>
                setEditing({ task: { ...idea, group: "light" }, isNew: true })
              }
              variant="secondary"
            >
              {title(idea.name)}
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
            Something else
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
          Messages you would really send make the best examples. Four to ten is
          a good number.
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
          hint="One on each line. Matching works in English. For other writing systems, such as Hindi letters, any message in the same letters matches."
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
          hint="Need different models for this? Make a new group on the Models page first."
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
