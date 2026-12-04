import type { ReactNode } from "react";

import { Input, Label, Textarea } from "@/components/ui/field";
import { Icon } from "@/components/ui/icon";
import { Notice } from "@/components/ui/notice";
import { Select } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import type {
  Processor,
  ProcessorParameter,
  ProcessorValue,
  Store,
} from "@/lib/api";
import {
  counts,
  mainBox,
  optionsLine,
  optionsOf,
  type Values,
} from "@/lib/processors";
import { storeItems } from "@/lib/stores";
import { TEXT } from "@/lib/text";
import { cn } from "@/lib/utils";

// A phone's browser zooms the page in on a field whose text is under 16px, and doesn't zoom back out.
const LARGE_TEXT = "text-[16px] leading-6";

/** One parameter as a field of the form: a text box, a field, a select, or a switch. */
function Field({
  parameter,
  value,
  stores,
  large,
  main = false,
  fill = false,
  onChange,
  onRun,
  className,
}: {
  parameter: ProcessorParameter;
  value: ProcessorValue;
  stores: Store[];
  large: boolean;
  /** The box the form is for, which is tall and has the focus. */
  main?: boolean;
  /** Takes the height the form has left. */
  fill?: boolean;
  onChange: (value: ProcessorValue) => void;
  onRun: () => void;
  className?: string;
}) {
  const id = `processor-${parameter.name}`;
  const help = parameter.help && (
    <p className="mt-1.5 text-caption text-ink-muted">{parameter.help}</p>
  );
  if (parameter.type === "boolean") {
    return (
      <div className={className}>
        <Switch
          checked={value === true}
          onChange={onChange}
          className={cn(large && "min-h-9")}
        >
          {parameter.label}
        </Switch>
        {help}
      </div>
    );
  }
  const text = typeof value === "string" ? value : "";
  if (parameter.type === "choice" || parameter.type === "store") {
    const about =
      parameter.type === "store"
        ? new Map(storeItems(stores).map((item) => [item.value, item.aside]))
        : null;
    return (
      <div className={className}>
        <Label>{parameter.label}</Label>
        {parameter.choices.length > 0 ? (
          <Select
            label={parameter.label}
            value={text}
            onChange={onChange}
            items={parameter.choices.map((choice) => ({
              value: choice.value,
              label: choice.label,
              aside: about?.get(choice.value),
            }))}
            className={cn(large && "h-10", large && LARGE_TEXT)}
          />
        ) : (
          <Notice>{TEXT.stores.noneToAddTo}</Notice>
        )}
        {help}
      </div>
    );
  }
  if (parameter.type === "string") {
    return (
      <div className={className}>
        <Label htmlFor={id}>{parameter.label}</Label>
        <Input
          id={id}
          value={text}
          onChange={(event) => onChange(event.target.value)}
          className={cn(large && "h-10", large && LARGE_TEXT)}
        />
        {help}
      </div>
    );
  }
  return (
    <div className={cn(fill && "flex min-h-40 flex-1 flex-col", className)}>
      <Label htmlFor={id}>{parameter.label}</Label>
      <Textarea
        id={id}
        autoFocus={main}
        value={text}
        onChange={(event) => onChange(event.target.value)}
        onFocus={(event) => {
          // After what is there, such as a link that was pasted onto the app, so the next goes on its own line.
          const end = event.target.value.length;
          event.target.setSelectionRange(end, end);
        }}
        onKeyDown={(event) => {
          if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
            event.preventDefault();
            onRun();
          }
        }}
        className={cn(
          main && !fill && "h-40",
          fill && "min-h-0 flex-1 resize-none",
          large && LARGE_TEXT,
        )}
      />
      {help}
    </div>
  );
}

/**
 * A processor's parameters as a form: the ones that are required, then Options, folded away, with the rest at their
 * defaults. A parameter that doesn't count with the others as they are isn't shown.
 */
export function ProcessorForm({
  processor,
  values,
  stores,
  large = false,
  optionsOpen,
  onOptionsOpen,
  onChange,
  onRun,
  optionsFooter,
}: {
  processor: Processor;
  values: Values;
  /** For what a store is, beside its name. */
  stores: Store[];
  /** On a phone: larger fields, and its first required text box takes the height there is. */
  large?: boolean;
  optionsOpen: boolean;
  onOptionsOpen: (open: boolean) => void;
  onChange: (parameter: string, value: ProcessorValue) => void;
  /** Ctrl+Enter in a text box. */
  onRun: () => void;
  /** What sits under the options once they are open, such as saving them as the defaults. */
  optionsFooter?: ReactNode;
}) {
  const main = mainBox(processor);
  const required = processor.parameters.filter(
    (parameter) => parameter.required && counts(parameter, values),
  );
  const options = optionsOf(processor, values);
  const field = (parameter: ProcessorParameter, className?: string) => (
    <Field
      key={parameter.name}
      parameter={parameter}
      value={values[parameter.name]}
      stores={stores}
      large={large}
      main={parameter === main}
      fill={large && parameter === main}
      onChange={(value) => onChange(parameter.name, value)}
      onRun={onRun}
      className={className}
    />
  );
  return (
    <>
      {required.map((parameter) => field(parameter))}
      {options.length > 0 && (
        <section className="shrink-0 rounded-md border border-line">
          <button
            type="button"
            aria-expanded={optionsOpen}
            onClick={() => onOptionsOpen(!optionsOpen)}
            className={cn(
              "flex w-full cursor-default items-center gap-2 rounded-md pr-3 pl-2 text-left outline-none focus-visible:focus-ring",
              large ? "h-11" : "h-8",
            )}
          >
            <Icon
              name="chevron"
              className={cn(
                "text-ink-muted transition-transform",
                !optionsOpen && "-rotate-90",
              )}
            />
            <span className="shrink-0 text-label">
              {TEXT.processors.options}
            </span>
            <span className="min-w-0 flex-1 truncate text-right mono-annotation text-ink-muted">
              {optionsLine(processor, values)}
            </span>
          </button>
          {optionsOpen && (
            <div className="grid gap-x-3 gap-y-3.5 border-t border-line p-3 sm:grid-cols-2">
              {options.map((parameter) =>
                field(
                  parameter,
                  parameter.type === "text" || parameter.type === "boolean"
                    ? "sm:col-span-2"
                    : undefined,
                ),
              )}
              {optionsFooter && (
                <div className="flex flex-wrap items-center gap-2 sm:col-span-2">
                  {optionsFooter}
                </div>
              )}
            </div>
          )}
        </section>
      )}
    </>
  );
}
