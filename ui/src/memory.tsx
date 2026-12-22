import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { call } from "./api";
import { Fault, Heading, useAction } from "./parts";

type Note = {
  id: string;
  project: string;
  at: number;
  updated: number;
  text: string;
  author: string;
};

/** Notes that agents saved about each project, which every agent working there can read. */
export function Memory() {
  const [notes, setNotes] = useState<Note[] | null>(null);
  const [editing, setEditing] = useState<{ id: string; text: string } | null>(
    null,
  );
  const { working, fault, run } = useAction();

  const load = useCallback(async () => {
    setNotes(await call<Note[]>("memory"));
  }, []);

  useEffect(() => {
    void run(load);
  }, [load]);

  const projects = new Map<string, Note[]>();
  for (const note of notes ?? []) {
    projects.set(note.project, [...(projects.get(note.project) ?? []), note]);
  }

  return (
    <>
      <Heading name="Memory">
        Notes about your projects that agents saved for later: decisions,
        conventions, where things are, commands that work. Claude Code,
        Antigravity, Codex, Copilot and any agent connected to modelgear's tool
        server can read them. They stay on this computer.
      </Heading>

      {notes?.length === 0 && (
        <p className="max-w-2xl text-muted-foreground">
          No notes yet. In Claude Code, ask it to remember something about the
          project, or it will save notes itself when it learns something worth
          keeping. Run <code>modelgear attach claude-code</code> first if you
          have not.
        </p>
      )}

      {[...projects].map(([project, list]) => (
        <section className="mt-6" key={project}>
          <h2 className="break-all font-semibold text-lg tracking-tight">
            {project}
          </h2>
          <ul className="mt-2 divide-y rounded-xl bg-card">
            {list.map((note) => (
              <li className="px-5 py-3" key={note.id}>
                {editing?.id === note.id ? (
                  <form
                    className="flex flex-col gap-2"
                    onSubmit={async (event) => {
                      event.preventDefault();
                      const body = { text: editing.text };
                      if (
                        await run(() =>
                          call(`memory/${note.id}`, "PUT", body).then(load),
                        )
                      )
                        setEditing(null);
                    }}
                  >
                    <label className="sr-only" htmlFor={`note-${note.id}`}>
                      Note
                    </label>
                    <textarea
                      className="min-h-20 w-full rounded-md border bg-background p-2 text-sm"
                      id={`note-${note.id}`}
                      maxLength={1000}
                      onChange={(event) =>
                        setEditing({ id: note.id, text: event.target.value })
                      }
                      value={editing.text}
                    />
                    <div className="flex gap-2">
                      <Button disabled={working} size="sm" type="submit">
                        Save note
                      </Button>
                      <Button
                        onClick={() => setEditing(null)}
                        size="sm"
                        type="button"
                        variant="ghost"
                      >
                        Cancel
                      </Button>
                    </div>
                  </form>
                ) : (
                  <div className="flex flex-wrap items-start gap-x-4 gap-y-2">
                    <div className="min-w-0 flex-1 basis-72">
                      <p className="whitespace-pre-wrap break-words">
                        {note.text}
                      </p>
                      <p className="mt-1 text-muted-foreground text-sm">
                        Saved by {note.author},{" "}
                        {new Date(note.updated * 1000).toLocaleDateString(
                          undefined,
                          {
                            day: "numeric",
                            month: "short",
                          },
                        )}
                      </p>
                    </div>
                    <div className="flex gap-1">
                      <Button
                        aria-label="Edit this note"
                        onClick={() =>
                          setEditing({ id: note.id, text: note.text })
                        }
                        size="sm"
                        variant="secondary"
                      >
                        Edit
                      </Button>
                      <Button
                        aria-label="Delete this note"
                        disabled={working}
                        onClick={() =>
                          run(() =>
                            call(`memory/${note.id}`, "DELETE").then(load),
                          )
                        }
                        size="sm"
                        variant="ghost"
                      >
                        Delete
                      </Button>
                    </div>
                  </div>
                )}
              </li>
            ))}
          </ul>
        </section>
      ))}
      <Fault>{fault}</Fault>
    </>
  );
}
