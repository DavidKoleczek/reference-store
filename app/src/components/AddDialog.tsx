import { useEffect, useState } from "react";

import { ProcessorForm } from "@/components/ProcessorForm";
import { TagsEditor } from "@/components/TagsEditor";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter } from "@/components/ui/dialog";
import { CropMarks } from "@/components/ui/empty-state";
import { Input, Label, Textarea } from "@/components/ui/field";
import { Icon } from "@/components/ui/icon";
import { Notice } from "@/components/ui/notice";
import { ProgressBar } from "@/components/ui/progress-bar";
import { Segmented } from "@/components/ui/segmented";
import { Select } from "@/components/ui/select";
import { Tooltip } from "@/components/ui/tooltip";
import type { Processor, ProcessorRun, Store } from "@/lib/api";
import { describe } from "@/lib/errors";
import { toggleTag } from "@/lib/filters";
import { formatSize } from "@/lib/format";
import { cleanName, isLink, suggestName } from "@/lib/names";
import {
  makeDefault,
  pickedProcessor,
  processorItems,
  refreshProcessors,
  saveDefaults,
  useProcessors,
  useRunForm,
} from "@/lib/processors";
import { startingStore, storeItems } from "@/lib/stores";
import { TEXT } from "@/lib/text";
import { dropped, type Outgoing } from "@/lib/uploads";
import { cn } from "@/lib/utils";

/** What the Add dialog was given, for the app to add. */
export type Adding = {
  name: string;
  url: string;
  title: string;
  description: string;
  tags: string[];
  store: string;
  files: Outgoing[];
};

type Tab = "processor" | "hand";

/**
 * Adds references by running a processor on what it is given, such as a box of links. The run goes on by itself, so
 * the dialog closes once it has started.
 */
function WithProcessor({
  processors,
  processor,
  stores,
  local,
  onPick,
  onStarted,
  onSay,
  onClose,
}: {
  processors: Processor[];
  /** The one it is on, or null when none can be run. */
  processor: Processor | null;
  stores: Store[];
  local: boolean;
  onPick: (processor: string) => void;
  onStarted: (run: ProcessorRun) => void;
  onSay: (text: string) => void;
  onClose: () => void;
}) {
  const form = useRunForm(processor, (run) => {
    onStarted(run);
    onClose();
  });
  const [optionsOpen, setOptionsOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  if (processor === null) {
    return (
      <>
        <div className="flex flex-col gap-3 overflow-y-auto px-5 py-4">
          <p>{TEXT.processors.noneCanRun}</p>
          {processors.map((each) => (
            <Notice key={each.name} title={each.name}>
              {each.error}
            </Notice>
          ))}
        </div>
        <DialogFooter>
          <span className="flex-1" />
          <Button onClick={onClose}>{TEXT.common.close}</Button>
        </DialogFooter>
      </>
    );
  }
  const options = processor.parameters.filter(
    (parameter) => !parameter.required,
  );
  const keep = (
    defaults: Record<string, string | boolean | null>,
    said: string,
  ) => {
    setSaving(true);
    setProblem(null);
    saveDefaults(processor.name, defaults)
      .then(
        () => {
          form.forget(options.map((parameter) => parameter.name));
          onSay(said);
        },
        (cause: unknown) => setProblem(describe(cause)),
      )
      .finally(() => setSaving(false));
  };
  const save = () =>
    keep(
      Object.fromEntries(
        options.map((parameter) => {
          const value = form.values[parameter.name];
          return [
            parameter.name,
            value === parameter.own_default || value === "" ? null : value,
          ];
        }),
      ),
      TEXT.processors.savedDefaults(processor.name),
    );
  const reset = () =>
    keep(
      Object.fromEntries(options.map((parameter) => [parameter.name, null])),
      TEXT.processors.resetDone(processor.name),
    );
  const changed = options.some(
    (parameter) => form.values[parameter.name] !== parameter.default,
  );
  const saved = options.some(
    (parameter) => parameter.default !== parameter.own_default,
  );
  return (
    <>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          form.run();
        }}
        className="flex flex-col gap-4 overflow-y-auto px-5 py-4"
      >
        {processors.length > 1 && (
          <div className="flex items-center gap-2">
            <Select
              label={TEXT.processors.processor}
              value={processor.name}
              onChange={onPick}
              items={processorItems(processors)}
            />
            {local && !processor.default && (
              <Button
                variant="secondary"
                onClick={() => {
                  setProblem(null);
                  makeDefault(processor.name).then(
                    () => onSay(TEXT.processors.madeDefault(processor.name)),
                    (cause: unknown) => setProblem(describe(cause)),
                  );
                }}
              >
                {TEXT.processors.makeDefault}
              </Button>
            )}
          </div>
        )}
        {processor.description && (
          <p className="text-ink-muted">{processor.description}</p>
        )}
        <ProcessorForm
          processor={processor}
          values={form.values}
          stores={stores}
          optionsOpen={optionsOpen}
          onOptionsOpen={setOptionsOpen}
          onChange={form.change}
          onRun={form.run}
          optionsFooter={
            local && (
              <>
                <span className="flex-1" />
                <Button
                  size="sm"
                  disabled={saving || !(changed || saved)}
                  onClick={reset}
                >
                  {TEXT.processors.reset}
                </Button>
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={saving || !changed}
                  onClick={save}
                >
                  {TEXT.processors.saveDefaults}
                </Button>
              </>
            )
          }
        />
        {(form.error ?? problem) && <Notice>{form.error ?? problem}</Notice>}
      </form>
      <DialogFooter>
        <span className="flex-1" />
        <Button onClick={onClose}>{TEXT.common.cancel}</Button>
        <Tooltip content={TEXT.processors.run} keys={TEXT.processors.runKeys}>
          <Button variant="primary" disabled={!form.ready} onClick={form.run}>
            {TEXT.processors.run}
          </Button>
        </Tooltip>
      </DialogFooter>
    </>
  );
}

/**
 * Adds a reference from a link, files, or both. Its name is suggested from the link or the files and can be changed.
 * Nothing is fetched: what the link is stays to be filled in.
 */
function ByHand({
  link,
  files: given,
  stores,
  known,
  onAdd,
  onBusy,
  onClose,
}: {
  link: string;
  files: Outgoing[];
  stores: Store[];
  known: { tag: string; count: number }[];
  onAdd: (
    adding: Adding,
    onProgress: (sent: number, total: number) => void,
  ) => Promise<void>;
  /** Says whether it is being added, which is when the dialog can't be closed. */
  onBusy: (busy: boolean) => void;
  onClose: () => void;
}) {
  const [url, setUrl] = useState(link);
  const [name, setName] = useState<string | null>(null);
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [tags, setTags] = useState<string[]>([]);
  const [store, setStore] = useState(startingStore(stores) ?? "");
  const [files, setFiles] = useState<Outgoing[]>(given);
  const [progress, setProgress] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const suggested = isLink(url)
    ? suggestName(url)
    : files.length > 0
      ? cleanName(files[0].path.split("/")[0].replace(/\.[^.]+$/, ""))
      : "";
  const shownName = name ?? suggested;
  const ready =
    shownName.trim() !== "" &&
    store !== "" &&
    (url.trim() === "" || isLink(url)) &&
    progress === null;
  const add = () => {
    if (!ready) {
      return;
    }
    setProgress(0);
    onBusy(true);
    setError(null);
    onAdd(
      {
        name: shownName.trim(),
        url: url.trim(),
        title: title.trim(),
        description: description.trim(),
        tags,
        store,
        files,
      },
      (sent, total) => setProgress(total > 0 ? sent / total : 1),
    ).then(
      () => {
        onBusy(false);
        onClose();
      },
      (cause: unknown) => {
        setProgress(null);
        onBusy(false);
        setError(describe(cause));
      },
    );
  };
  const size = files.reduce((sum, each) => sum + each.file.size, 0);
  return (
    <>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          add();
        }}
        className="flex flex-col gap-4 overflow-y-auto px-5 py-4"
      >
        <div>
          <Label htmlFor="add-link">{TEXT.fields.link.label}</Label>
          <Input
            id="add-link"
            autoFocus={!link}
            value={url}
            placeholder={TEXT.fields.link.placeholder}
            aria-invalid={url.trim() !== "" && !isLink(url)}
            onChange={(event) => setUrl(event.target.value)}
          />
        </div>
        <div>
          <Label htmlFor="add-name">{TEXT.fields.name.label}</Label>
          <Input
            id="add-name"
            autoFocus={Boolean(link)}
            value={shownName}
            placeholder={TEXT.fields.name.placeholder}
            onChange={(event) => setName(event.target.value)}
          />
          <p className="mt-1.5 text-caption text-ink-muted">
            {TEXT.fields.name.help}
          </p>
        </div>
        <div>
          <Label htmlFor="add-title">{TEXT.fields.title.label}</Label>
          <Input
            id="add-title"
            value={title}
            placeholder={TEXT.fields.title.help}
            onChange={(event) => setTitle(event.target.value)}
          />
        </div>
        <div>
          <Label htmlFor="add-description">
            {TEXT.fields.description.label}
          </Label>
          <Textarea
            id="add-description"
            value={description}
            placeholder={TEXT.fields.description.help}
            onChange={(event) => setDescription(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
                add();
              }
            }}
          />
        </div>
        <div>
          <Label>{TEXT.fields.tags.label}</Label>
          <TagsEditor
            tags={tags}
            known={known}
            active={[]}
            locked={null}
            onAdd={(tag) => setTags([...tags, tag])}
            onRemove={(tag) => setTags(toggleTag(tags, tag))}
          />
        </div>
        <div>
          <Label>{TEXT.fields.store.label}</Label>
          <Select
            label={TEXT.fields.store.label}
            value={store}
            onChange={setStore}
            items={storeItems(stores)}
          />
        </div>
        <div
          onDragOver={(event) => event.preventDefault()}
          onDrop={(event) => {
            event.preventDefault();
            void dropped(event.dataTransfer).then((more) =>
              setFiles((was) => [...was, ...more]),
            );
          }}
          className="relative flex items-center justify-center gap-2 bg-canvas px-4 py-5 text-ink-muted"
        >
          <CropMarks />
          <Icon name="import" />
          {files.length > 0 ? (
            <>
              <span>
                {TEXT.count.filesAndSize(files.length, formatSize(size))}
              </span>
              <Button size="sm" onClick={() => setFiles([])}>
                {TEXT.common.clear}
              </Button>
            </>
          ) : (
            TEXT.dialogs.add.drop
          )}
        </div>
        {progress !== null && files.length > 0 && <ProgressBar />}
        {error && <Notice>{error}</Notice>}
        <button type="submit" hidden />
      </form>
      <DialogFooter>
        <span className="flex-1" />
        <Button onClick={onClose} disabled={progress !== null}>
          {TEXT.common.cancel}
        </Button>
        <Button variant="primary" disabled={!ready} onClick={add}>
          {TEXT.common.add}
        </Button>
      </DialogFooter>
    </>
  );
}

/**
 * Adds references. With a processor it opens on that, to run it on what it is given, and adding one by hand is the
 * tab beside it. Without any it is the form filled in by hand.
 */
export function AddDialog({
  byHand,
  processor: asked,
  link,
  files,
  stores,
  known,
  local,
  onAdd,
  onStarted,
  onSay,
  onClose,
}: {
  /** Opens on the form filled in by hand, for what only it takes, such as files. */
  byHand: boolean;
  /** The processor it opens on, in place of the default. */
  processor: string | null;
  /** The link the form filled in by hand starts with. */
  link: string;
  /** The files the form filled in by hand starts with, such as ones dropped onto the app. */
  files: Outgoing[];
  stores: Store[];
  /** The tags in use, to pick from. */
  known: { tag: string; count: number }[];
  /** Whether the page is on the machine the app runs on, which is where the defaults are set. */
  local: boolean;
  /** Adds it, telling how much of its files went up. */
  onAdd: (
    adding: Adding,
    onProgress: (sent: number, total: number) => void,
  ) => Promise<void>;
  /** A processor's run has started. */
  onStarted: (run: ProcessorRun) => void;
  onSay: (text: string) => void;
  onClose: () => void;
}) {
  const { processors } = useProcessors();
  const [picked, setPicked] = useState(asked);
  const processor = pickedProcessor(processors, picked);
  const [tab, setTab] = useState<Tab>(
    byHand || processor === null ? "hand" : "processor",
  );
  const [busy, setBusy] = useState(false);
  // A processor is added by putting its folder there, which the app only learns by looking again.
  useEffect(() => {
    void refreshProcessors();
  }, []);
  const shown: Tab = processors.length > 0 ? tab : "hand";
  return (
    <Dialog open onOpenChange={(open) => !open && !busy && onClose()}>
      <DialogContent title={TEXT.common.addReference} className="sm:max-w-120">
        {processors.length > 0 && (
          <div className="shrink-0 border-b border-line px-5 py-2.5">
            <Segmented
              label={TEXT.common.addReference}
              value={shown}
              onChange={setTab}
              options={[
                {
                  value: "processor",
                  label: processor?.name ?? TEXT.processors.title,
                },
                { value: "hand", label: TEXT.processors.byHand },
              ]}
            />
          </div>
        )}
        {shown === "processor" && (
          <WithProcessor
            processors={processors}
            processor={processor}
            stores={stores}
            local={local}
            onPick={setPicked}
            onStarted={onStarted}
            onSay={onSay}
            onClose={onClose}
          />
        )}
        {/* Kept while the other tab shows, so what was filled in is there on coming back to it. */}
        <div
          className={cn(
            "flex min-h-0 flex-1 flex-col",
            shown !== "hand" && "hidden",
          )}
        >
          <ByHand
            link={link}
            files={files}
            stores={stores}
            known={known}
            onAdd={onAdd}
            onBusy={setBusy}
            onClose={onClose}
          />
        </div>
      </DialogContent>
    </Dialog>
  );
}
