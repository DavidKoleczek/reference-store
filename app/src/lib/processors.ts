import {
  useEffect,
  useEffectEvent,
  useState,
  useSyncExternalStore,
} from "react";

import {
  listProcessorRuns,
  listProcessors,
  readProcessorRunLog,
  runProcessor,
  setDefaultProcessor,
  setProcessorDefaults,
  stopProcessorRun,
  type Processor,
  type ProcessorParameter,
  type ProcessorRun,
  type ProcessorValue,
} from "@/lib/api";
import { describe } from "@/lib/errors";
import { clipped } from "@/lib/format";
import { TEXT } from "@/lib/text";

/** What a processor's form holds, by parameter. */
export type Values = Record<string, ProcessorValue>;

/** What the runs did since they were last read: changed the entries, or one of them ended. */
export type RunEvent =
  { kind: "changed" } | { kind: "ended"; run: ProcessorRun };

type State = {
  processors: Processor[];
  /** The newest runs, newest first. */
  runs: ProcessorRun[];
  /** What was typed for a processor and not run yet, by its name, kept while the page stays open. */
  drafts: Record<string, Values>;
  /** The run the app last saw going, which it goes on telling of once it ends, until that is dismissed. */
  followed: string | null;
};

const RUNS_EVERY_MS = 2000;
// After a read that got no answer, such as while the server starts again.
const RUNS_RETRY_MS = 10000;
const LOG_EVERY_MS = 1500;
const RUNS_SHOWN = 20;
// The end of a log that is followed for a long time, which is as much as anyone scrolls back through.
const LOG_KEPT = 400_000;

let state: State = { processors: [], runs: [], drafts: {}, followed: null };
const listeners = new Set<() => void>();
const watchers = new Set<(event: RunEvent) => void>();
let timer: ReturnType<typeof setTimeout> | null = null;
let reading: Promise<void> | null = null;
// Goes up when this page starts or stops a run, so a list asked for before that doesn't put the run back as it was.
let changes = 0;

function show(change: Partial<State>) {
  state = { ...state, ...change };
  for (const listener of listeners) {
    listener();
  }
}

const going = (run: ProcessorRun) => run.status === "running";

const entriesOf = (run: ProcessorRun | undefined) =>
  run ? run.entries.map((entry) => `${entry.store}/${entry.name}`).join() : "";

/** Takes the runs as they are now, and tells whoever watches what that changed. */
function showRuns(runs: ProcessorRun[]) {
  const before = new Map(state.runs.map((run) => [run.id, run]));
  show({ runs, followed: runs.find(going)?.id ?? state.followed });
  const ended = runs.filter(
    (run) => !going(run) && before.get(run.id)?.status === "running",
  );
  const changed =
    ended.length > 0 ||
    runs.some((run) => entriesOf(run) !== entriesOf(before.get(run.id)));
  if (changed) {
    for (const watcher of watchers) {
      watcher({ kind: "changed" });
    }
  }
  for (const run of ended) {
    for (const watcher of watchers) {
      watcher({ kind: "ended", run });
    }
  }
}

/** Asks for the runs again in a moment, while one is going and the page is in view. */
function watch(after = RUNS_EVERY_MS) {
  if (timer !== null || document.hidden || !state.runs.some(going)) {
    return;
  }
  timer = setTimeout(() => {
    timer = null;
    void refreshRuns();
  }, after);
}

/** Reads the runs again. What can't be read leaves them as they were. */
export function refreshRuns(): Promise<void> {
  reading ??= (async () => {
    const asked = changes;
    let after = RUNS_EVERY_MS;
    try {
      const runs = await listProcessorRuns(RUNS_SHOWN);
      if (asked === changes) {
        showRuns(runs);
      }
    } catch {
      after = RUNS_RETRY_MS;
    }
    reading = null;
    watch(after);
  })();
  return reading;
}

/** Reads the processors again, as one is added by putting its folder there. */
export async function refreshProcessors() {
  try {
    show({ processors: await listProcessors() });
  } catch {
    // Kept as they were.
  }
}

/** Reads the processors and the runs, before the app is first drawn. Without any, the app has nothing about them. */
export async function loadProcessors() {
  try {
    const [processors, runs] = await Promise.all([
      listProcessors(),
      listProcessorRuns(RUNS_SHOWN),
    ]);
    state = {
      ...state,
      processors,
      runs,
      followed: runs.find(going)?.id ?? null,
    };
  } catch {
    // Kept as none.
  }
  // A run goes on while the page is away, and one can be started from a terminal or another device.
  const back = () => {
    if (!document.hidden) {
      void refreshProcessors();
      void refreshRuns();
    }
  };
  document.addEventListener("visibilitychange", back);
  window.addEventListener("focus", back);
  watch();
}

/** Starts a run and returns it as it began. What was typed for it is let go, now that it is on its way. */
export async function startRun(
  name: string,
  parameters: Values,
): Promise<ProcessorRun> {
  const run = await runProcessor(name, parameters);
  changes += 1;
  const drafts = Object.fromEntries(
    Object.entries(state.drafts).filter(([processor]) => processor !== name),
  );
  show({
    runs: [run, ...state.runs.filter((each) => each.id !== run.id)],
    drafts,
    followed: run.id,
  });
  watch();
  return run;
}

export async function stopRun(id: string) {
  const run = await stopProcessorRun(id);
  changes += 1;
  showRuns(state.runs.map((each) => (each.id === id ? run : each)));
}

/** Makes a processor the one Add opens on. Only a page on the machine itself may. */
export async function makeDefault(name: string) {
  await setDefaultProcessor(name);
  await refreshProcessors();
}

/** Saves defaults for a processor's parameters, null for one to put back. Only a page on the machine itself may. */
export async function saveDefaults(
  name: string,
  defaults: Record<string, ProcessorValue | null>,
) {
  await setProcessorDefaults(name, defaults);
  await refreshProcessors();
}

/** Keeps what was typed for a processor, in place of what was kept for it. */
export function setDraft(processor: string, values: Values) {
  show({ drafts: { ...state.drafts, [processor]: values } });
}

/** Stops telling of the run that was followed, once how it ended has been read. */
export function dismissFollowed() {
  show({ followed: null });
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/** The processors, their runs, and what was typed for them, rerendering when any changes. */
export function useProcessors(): State {
  return useSyncExternalStore(subscribe, () => state);
}

/** Calls `listener` when a run changed the entries, and when one that was going ended. */
export function useRunEvents(listener: (event: RunEvent) => void) {
  const onEvent = useEffectEvent(listener);
  useEffect(() => {
    const watcher = (event: RunEvent) => onEvent(event);
    watchers.add(watcher);
    return () => {
      watchers.delete(watcher);
    };
  }, []);
}

/** The processors as the items of a select, each with what it does, or why it can't be run. */
export function processorItems(processors: Processor[]) {
  return processors.map((each) => ({
    value: each.name,
    label: each.name,
    aside: each.default
      ? TEXT.processors.isDefault
      : each.store !== null
        ? TEXT.processors.ofStore(each.store)
        : undefined,
    description: each.error ?? (each.description || undefined),
    disabled: each.error ?? undefined,
  }));
}

/** The processor Add is on: the one picked, else the default, among those that can be run. */
export function pickedProcessor(
  processors: Processor[],
  picked: string | null,
): Processor | null {
  const usable = processors.filter((each) => each.error === null);
  return (
    usable.find((each) => each.name === picked) ??
    usable.find((each) => each.default) ??
    usable[0] ??
    null
  );
}

/** Whether a parameter counts with the others as they are, which its `when` says. */
export function counts(parameter: ProcessorParameter, values: Values): boolean {
  return Object.entries(parameter.when ?? {}).every(([name, expected]) => {
    const value = values[name];
    return Array.isArray(expected)
      ? typeof value === "string" && expected.includes(value)
      : value === expected;
  });
}

function fits(
  parameter: ProcessorParameter,
  value: ProcessorValue | undefined,
): value is ProcessorValue {
  if (parameter.type === "boolean") {
    return typeof value === "boolean";
  }
  if (typeof value !== "string") {
    return false;
  }
  return parameter.type === "choice" || parameter.type === "store"
    ? parameter.choices.some((choice) => choice.value === value)
    : true;
}

/** What a processor's form holds: what was typed where it still fits the parameter, and its default elsewhere. */
export function valuesOf(processor: Processor, draft?: Values): Values {
  return Object.fromEntries(
    processor.parameters.map((parameter) => {
      const typed = draft?.[parameter.name];
      return [
        parameter.name,
        fits(parameter, typed)
          ? typed
          : (parameter.default ?? (parameter.type === "boolean" ? false : "")),
      ];
    }),
  );
}

/** What a run is given: the parameters that count. One that doesn't is refused when it is given. */
export function givenTo(processor: Processor, values: Values): Values {
  return Object.fromEntries(
    processor.parameters
      .filter(
        (parameter) =>
          counts(parameter, values) &&
          !(parameter.type === "store" && values[parameter.name] === ""),
      )
      .map((parameter) => [parameter.name, values[parameter.name]]),
  );
}

/** Whether everything that is required has something in it. */
export function canRun(processor: Processor, values: Values): boolean {
  return processor.parameters.every(
    (parameter) =>
      !parameter.required ||
      !counts(parameter, values) ||
      String(values[parameter.name]).trim() !== "",
  );
}

/** The parameters that count and aren't required, which the form folds away as its options. */
export function optionsOf(
  processor: Processor,
  values: Values,
): ProcessorParameter[] {
  return processor.parameters.filter(
    (parameter) => !parameter.required && counts(parameter, values),
  );
}

/** The first text box that has to be filled in, which is where links go. */
export function mainBox(processor: Processor): ProcessorParameter | null {
  return (
    processor.parameters.find(
      (parameter) =>
        parameter.required && parameter.type === "text" && !parameter.when,
    ) ?? null
  );
}

/** The label of the choice a parameter holds, or what it holds when that isn't one of its choices. */
export function choiceLabel(
  parameter: ProcessorParameter | undefined,
  value: string,
): string {
  return (
    parameter?.choices.find((choice) => choice.value === value)?.label ?? value
  );
}

/** What the options hold, on one line, so what will run is in view while they are folded away. */
export function optionsLine(processor: Processor, values: Values): string {
  return optionsOf(processor, values)
    .flatMap((parameter) => {
      const value = values[parameter.name];
      if (typeof value === "boolean") {
        return value ? [parameter.label] : [];
      }
      if (parameter.type === "text") {
        return value.trim() ? [parameter.label] : [];
      }
      return value ? [choiceLabel(parameter, value)] : [];
    })
    .join(", ");
}

/** Puts a link in a processor's first required text box, on a line of its own after what is there. */
export function draftWithLink(
  processor: Processor,
  draft: Values | undefined,
  link: string,
): Values | null {
  const box = mainBox(processor);
  if (box === null) {
    return null;
  }
  const typed = draft?.[box.name];
  const was = typeof typed === "string" ? typed.trimEnd() : "";
  const lines = was.split("\n").map((line) => line.trim());
  return {
    ...draft,
    [box.name]: lines.includes(link)
      ? `${was}\n`
      : `${was ? `${was}\n` : ""}${link}\n`,
  };
}

/** How a run is going or how it went, on one line, with why it failed cut short. */
export function lineOf(run: ProcessorRun): string {
  const { added, changed } = tally(run);
  return TEXT.runs.line(
    run.processor,
    run.status,
    added,
    changed,
    run.error && clipped(run.error, 120),
  );
}

/** How many entries a run added, and how many that were there before it changed. */
export function tally(run: ProcessorRun): { added: number; changed: number } {
  const added = run.entries.filter((entry) => entry.added).length;
  return { added, changed: run.entries.length - added };
}

/**
 * A processor's form: what it holds, and running it with that. What is typed is kept as the processor's draft, so
 * closing the form loses nothing, and a run that couldn't start leaves it there to fix.
 */
export function useRunForm(
  processor: Processor | null,
  onStarted: (run: ProcessorRun) => void,
) {
  const { drafts } = useProcessors();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<{ name: string; why: string } | null>(
    null,
  );
  const name = processor?.name ?? null;
  const draft = name === null ? undefined : drafts[name];
  const values = processor ? valuesOf(processor, draft) : {};
  const ready = processor !== null && !busy && canRun(processor, values);
  return {
    values,
    ready,
    busy,
    error: failed !== null && failed.name === name ? failed.why : null,
    change: (parameter: string, value: ProcessorValue) => {
      if (name !== null) {
        setDraft(name, { ...draft, [parameter]: value });
      }
    },
    /** Puts back what was typed for some parameters to their defaults. */
    forget: (parameters: string[]) => {
      if (name !== null && draft) {
        setDraft(
          name,
          Object.fromEntries(
            Object.entries(draft).filter(
              ([each]) => !parameters.includes(each),
            ),
          ),
        );
      }
    },
    run: () => {
      if (processor === null || !ready) {
        return;
      }
      setBusy(true);
      setFailed(null);
      startRun(processor.name, givenTo(processor, values)).then(
        (run) => {
          setBusy(false);
          onStarted(run);
        },
        (cause: unknown) => {
          setBusy(false);
          setFailed({ name: processor.name, why: describe(cause) });
        },
      );
    },
  };
}

/** The end of a run's log, which grows while the run is going. Null until it is first read. */
export function useRunLog(run: ProcessorRun): string | null {
  const [log, setLog] = useState<{ id: string; text: string } | null>(null);
  const id = run.id;
  const running = going(run);
  useEffect(() => {
    let current = true;
    let after: number | null = null;
    let next: ReturnType<typeof setTimeout> | null = null;
    const read = async () => {
      try {
        const from = after;
        const page = await readProcessorRunLog(id, from);
        if (!current) {
          return;
        }
        after = page.after;
        setLog((was) => ({
          id,
          text: (from !== null && was?.id === id
            ? was.text + page.text
            : page.text
          ).slice(-LOG_KEPT),
        }));
      } catch {
        // Kept as it was, and read again in a moment while the run goes on.
      }
      if (current && running) {
        next = setTimeout(() => void read(), LOG_EVERY_MS);
      }
    };
    void read();
    return () => {
      current = false;
      if (next !== null) {
        clearTimeout(next);
      }
    };
    // Read once more from its end when the run ends, for what it printed last.
  }, [id, running]);
  return log?.id === id ? log.text : null;
}
