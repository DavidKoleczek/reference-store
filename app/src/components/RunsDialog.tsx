import { useEffect, useLayoutEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter } from "@/components/ui/dialog";
import { EmptyState } from "@/components/ui/empty-state";
import { Icon } from "@/components/ui/icon";
import { LoadingMark } from "@/components/ui/loading-mark";
import { Notice } from "@/components/ui/notice";
import { Tooltip } from "@/components/ui/tooltip";
import type { EntryRef, Processor, ProcessorRun } from "@/lib/api";
import { describe } from "@/lib/errors";
import { formatAgo, formatDuration, formatTime } from "@/lib/format";
import { useNarrow } from "@/lib/narrow";
import {
  choiceLabel,
  refreshRuns,
  stopRun,
  tally,
  useProcessors,
  useRunLog,
} from "@/lib/processors";
import { TEXT } from "@/lib/text";
import { cn } from "@/lib/utils";

// How near its end a log is scrolled to still be following along.
const FOLLOW_WITHIN = 24;

const HEADING = "mb-1.5 text-label text-ink-muted";

/** A run as a row of the runs: its processor, when it started, and how it is going or went. */
function RunRow({
  run,
  selected,
  large,
  onPick,
}: {
  run: ProcessorRun;
  selected: boolean;
  large: boolean;
  onPick: () => void;
}) {
  const { added } = tally(run);
  return (
    <button
      type="button"
      aria-current={selected}
      onClick={onPick}
      className={cn(
        "flex w-full cursor-default flex-col gap-0.5 rounded-sm px-2 text-left outline-none focus-visible:focus-ring",
        large ? "py-2.5" : "py-1.5",
        selected ? "bg-accent-soft" : "hover:bg-hover",
      )}
    >
      <span className="flex items-center gap-1.5">
        <span className="min-w-0 flex-1 truncate text-label">
          {run.processor}
        </span>
        {run.status === "running" && <LoadingMark />}
        {run.status === "failed" && (
          <Icon name="warning" className="text-danger" />
        )}
      </span>
      <span className="truncate mono-annotation text-ink-muted">
        {[
          formatAgo(run.started),
          TEXT.runs.status[run.status],
          added > 0 && `${added} ${TEXT.runs.added}`,
        ]
          .filter(Boolean)
          .join("  ")}
      </span>
    </button>
  );
}

/** The end of a run's log, which follows along while the run prints, unless it was scrolled back. */
function RunLog({ run }: { run: ProcessorRun }) {
  const log = useRunLog(run);
  const box = useRef<HTMLPreElement>(null);
  const following = useRef(true);
  useLayoutEffect(() => {
    if (box.current && following.current) {
      box.current.scrollTop = box.current.scrollHeight;
    }
  }, [log]);
  if (log === null) {
    return null;
  }
  if (log === "") {
    return <p className="text-ink-muted">{TEXT.runs.noLog}</p>;
  }
  return (
    <pre
      ref={box}
      tabIndex={0}
      onScroll={(event) => {
        const { scrollHeight, scrollTop, clientHeight } = event.currentTarget;
        following.current =
          scrollHeight - scrollTop - clientHeight < FOLLOW_WITHIN;
      }}
      className="max-h-80 overflow-auto rounded-md border border-line bg-field p-2 mono-value wrap-anywhere whitespace-pre-wrap"
    >
      {log}
    </pre>
  );
}

/** One run: how it is going, what it was given, the entries it added or changed, and the end of its log. */
function RunDetails({
  run,
  processor,
  large,
  onOpenEntry,
  onRunAgain,
}: {
  run: ProcessorRun;
  /** Its processor as it is now, for what its parameters are called. Null when it is gone. */
  processor: Processor | null;
  /** On a phone, where what is touched is larger. */
  large: boolean;
  onOpenEntry: (entry: EntryRef) => void;
  onRunAgain: (run: ProcessorRun) => void;
}) {
  const [stopping, setStopping] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const running = run.status === "running";
  const given = Object.entries(run.parameters);
  const stop = () => {
    setStopping(true);
    setProblem(null);
    stopRun(run.id)
      .catch((cause: unknown) => setProblem(describe(cause)))
      .finally(() => setStopping(false));
  };
  return (
    <>
      <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-5 py-4">
        <div>
          <h3 className="flex items-center gap-2 text-title">
            {run.processor}
            {running && <LoadingMark size={12} />}
          </h3>
          <p className="mono-annotation text-ink-muted">
            {TEXT.runs.time(run.status, formatDuration(run.started, run.ended))}
            {"  "}
            {formatTime(run.started)}
          </p>
        </div>
        {run.status === "failed" && <Notice>{run.error}</Notice>}
        {run.status === "stopped" && (
          <Notice tone="neutral">{TEXT.runs.wasStopped}</Notice>
        )}
        {problem && <Notice>{problem}</Notice>}
        {given.length > 0 && (
          <section>
            <h4 className={HEADING}>{TEXT.runs.given}</h4>
            <dl className="flex flex-col gap-1.5">
              {given.map(([name, value]) => {
                const parameter = processor?.parameters.find(
                  (each) => each.name === name,
                );
                const shown =
                  typeof value === "boolean"
                    ? value
                      ? TEXT.runs.yes
                      : TEXT.runs.no
                    : choiceLabel(parameter, value);
                return (
                  <div key={name} className="flex gap-3">
                    <dt className="w-32 shrink-0 text-ink-muted">
                      {parameter?.label ?? name}
                    </dt>
                    <dd className="max-h-24 min-w-0 flex-1 overflow-y-auto mono-value wrap-anywhere whitespace-pre-wrap">
                      {shown.trim() || TEXT.common.none}
                    </dd>
                  </div>
                );
              })}
            </dl>
          </section>
        )}
        <section>
          <h4 className={HEADING}>{TEXT.runs.entries}</h4>
          {run.entries.length === 0 ? (
            <p className="text-ink-muted">{TEXT.runs.noEntries}</p>
          ) : (
            <ul className="-mx-2 flex flex-col">
              {run.entries.map((entry) => (
                <li key={`${entry.store}/${entry.name}`}>
                  <button
                    type="button"
                    onClick={() =>
                      onOpenEntry({ store: entry.store, name: entry.name })
                    }
                    className={cn(
                      "flex w-full cursor-default items-center gap-2 rounded-sm px-2 py-1 text-left outline-none hover:bg-hover focus-visible:focus-ring",
                      large ? "min-h-10" : "min-h-7",
                    )}
                  >
                    <span className="min-w-0 flex-1 truncate">
                      {entry.name}
                    </span>
                    <span className="shrink-0 mono-annotation text-ink-muted">
                      {entry.store}
                      {"  "}
                      {entry.added ? TEXT.runs.added : TEXT.runs.changed}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>
        <section>
          <h4 className={HEADING}>{TEXT.runs.log}</h4>
          <RunLog run={run} />
        </section>
      </div>
      <DialogFooter>
        <span className="flex-1" />
        {running && (
          <Button
            variant="secondary"
            size={large ? "lg" : "md"}
            disabled={stopping}
            onClick={stop}
          >
            <Icon name="stop" />
            {stopping ? TEXT.runs.stopping : TEXT.runs.stop}
          </Button>
        )}
        <Tooltip content={TEXT.runs.runAgainTip}>
          <Button
            variant="secondary"
            size={large ? "lg" : "md"}
            onClick={() => onRunAgain(run)}
          >
            {TEXT.runs.runAgain}
          </Button>
        </Tooltip>
      </DialogFooter>
    </>
  );
}

/**
 * The runs of processors, newest first, and one of them looked at. Wide, the runs are beside the one that is shown.
 * On a phone they are a list, and one opens over it.
 */
export function RunsDialog({
  run: asked,
  onRun,
  onOpenEntry,
  onRunAgain,
  onClose,
}: {
  /** The run that is shown, by its id. Null for the newest, and on a phone for the list. */
  run: string | null;
  onRun: (run: string | null) => void;
  onOpenEntry: (entry: EntryRef) => void;
  /** Opens Add with what a run was given. */
  onRunAgain: (run: ProcessorRun) => void;
  onClose: () => void;
}) {
  const { processors, runs } = useProcessors();
  const narrow = useNarrow();
  // A run can be started from a terminal or another device, which the app only learns by looking again.
  useEffect(() => {
    void refreshRuns();
  }, []);
  const shown =
    runs.find((run) => run.id === asked) ?? (narrow ? null : (runs[0] ?? null));
  const list = (
    <ul className="flex flex-col gap-0.5 p-1">
      {runs.map((run) => (
        <li key={run.id}>
          <RunRow
            run={run}
            selected={!narrow && run.id === shown?.id}
            large={narrow}
            onPick={() => onRun(run.id)}
          />
        </li>
      ))}
    </ul>
  );
  const details = shown && (
    <RunDetails
      // A run's own state, such as being stopped, isn't the next run's.
      key={shown.id}
      run={shown}
      large={narrow}
      processor={
        processors.find((each) => each.name === shown.processor) ?? null
      }
      onOpenEntry={onOpenEntry}
      onRunAgain={onRunAgain}
    />
  );
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent title={TEXT.runs.title} className="sm:h-150 sm:max-w-200">
        {runs.length === 0 ? (
          <div className="grid min-h-0 flex-1 place-items-center p-4">
            <EmptyState
              tile={<Icon name="terminal" size={24} />}
              tileClassName="bg-pastel-mint"
              title={TEXT.runs.none}
              className="w-full max-w-sm"
            />
          </div>
        ) : narrow ? (
          shown ? (
            <>
              <div className="shrink-0 border-b border-line px-2 py-1.5">
                <Button size="lg" onClick={() => onRun(null)}>
                  <Icon name="chevron" className="rotate-90" />
                  {TEXT.runs.all}
                </Button>
              </div>
              {details}
            </>
          ) : (
            <div className="min-h-0 flex-1 overflow-y-auto">{list}</div>
          )
        ) : (
          <div className="flex min-h-0 flex-1">
            <div className="w-60 shrink-0 overflow-y-auto border-r border-line">
              {list}
            </div>
            <div className="flex min-w-0 flex-1 flex-col">{details}</div>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
