"""A processor's parameters: what `processor.json` says of them, and checking what a run is given and what defaults
are saved."""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict

from reference_store.core import stores
from reference_store.models import (
    ParameterType,
    Processor,
    ProcessorChoice,
    ProcessorParameter,
    ReferenceStoreError,
    Store,
)

NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")
TRUE = ("true", "yes", "1")
FALSE = ("false", "no", "0")
# The parameter a processor that asks for a store is given, which no parameter of its own can be named.
STORE = "store"

SpecType = Literal["text", "string", "choice", "boolean"]
Value = str | bool
When = dict[str, str | bool | list[str]]


class ChoiceSpec(BaseModel):
    """A choice that has a label, as `processor.json` has it."""

    model_config = ConfigDict(extra="forbid")

    value: str
    label: str = ""


class ParameterSpec(BaseModel):
    """A parameter, as `processor.json` has it."""

    model_config = ConfigDict(extra="forbid")

    name: str
    type: SpecType
    label: str = ""
    help: str = ""
    required: bool = False
    default: Value | None = None
    choices: list[str | ChoiceSpec] = []
    when: When | None = None

    def values(self) -> list[str]:
        """Returns the values of its choices."""
        return [choice if isinstance(choice, str) else choice.value for choice in self.choices]


def problems(specs: list[ParameterSpec]) -> list[str]:
    """Returns what is wrong with a processor's parameters beyond what their shape says."""
    found: list[str] = []
    by_name: dict[str, ParameterSpec] = {}
    for spec in specs:
        if NAME.fullmatch(spec.name) is None:
            found.append(
                f"{spec.name!r} can't be the name of a parameter, which starts with a letter and has only letters, "
                "digits, _ and -."
            )
        elif spec.name == STORE:
            found.append(f'{STORE} is the store a processor saves to. Ask for it with "{STORE}": true instead.')
        elif spec.name in by_name:
            found.append(f"There are two parameters named {spec.name}.")
        by_name.setdefault(spec.name, spec)
    for spec in specs:
        found.extend(_problems_of(spec, by_name))
    return found


def described(specs: list[ParameterSpec], saved: dict[str, Value]) -> list[ProcessorParameter]:
    """Returns the parameters as callers see them, with the defaults saved on this machine where they still fit.

    A parameter that isn't required and has no default of its own is empty text, false, or its first choice.
    """
    parameters: list[ProcessorParameter] = []
    for spec in specs:
        values = spec.values()
        own = spec.default if spec.default is not None else _implied(spec)
        kept = saved.get(spec.name)
        fits = kept is not None and not spec.required and _fits(spec.type, values, kept)
        parameters.append(
            ProcessorParameter(
                name=spec.name,
                type=spec.type,
                label=spec.label or spec.name,
                help=spec.help,
                required=spec.required,
                choices=[
                    ProcessorChoice(value=choice, label=choice)
                    if isinstance(choice, str)
                    else ProcessorChoice(value=choice.value, label=choice.label or choice.value)
                    for choice in spec.choices
                ],
                default=kept if fits else own,
                own_default=own,
                when=spec.when,
            )
        )
    return parameters


def store_parameter(
    own_store: Store | None, usual: Store | None, listed: list[Store], saved: dict[str, Value]
) -> ProcessorParameter:
    """Returns the store a processor that asks for one is given: one of the stores that can be changed, in the order
    the tool searches them.

    Without one saved on this machine, it is the processor's own store, or else the one an entry goes to when no
    store is named.
    """
    names = [store.name for store in listed if store.available and not store.read_only]
    own = next((store.name for store in (own_store, usual) if store is not None and store.name in names), None)
    kept = saved.get(STORE)
    return ProcessorParameter(
        name=STORE,
        type="store",
        label="Store",
        help="Where what it saves goes.",
        required=False,
        choices=[ProcessorChoice(value=name, label=name) for name in names],
        default=kept if isinstance(kept, str) and kept in names else own,
        own_default=own,
        when=None,
    )


def checked(processor: Processor, given: dict[str, Value]) -> dict[str, Value]:
    """Returns what a run is given: each parameter that counts, as given or at its default.

    Raises:
        ReferenceStoreError: A parameter isn't one the processor has, or doesn't count with the others as they are, a
            value doesn't fit its parameter, one that is required isn't given, or a store can't be changed.
    """
    by_name = {parameter.name: parameter for parameter in processor.parameters}
    for name in given:
        if name not in by_name:
            known = ", ".join(by_name) or "none"
            raise ReferenceStoreError(f"{processor.name} has no parameter {name}. Its parameters are: {known}.")
    values: dict[str, Value] = {}
    for parameter in processor.parameters:
        if parameter.name in given:
            values[parameter.name] = _value(parameter, given[parameter.name])
        elif parameter.default is not None:
            values[parameter.name] = parameter.default
    result: dict[str, Value] = {}
    for parameter in processor.parameters:
        if parameter.when and not _holds(parameter.when, values):
            if parameter.name in given:
                raise ReferenceStoreError(
                    f"{parameter.name} counts only when {_condition(parameter.when)}, and "
                    f"{_now(parameter.when, values)}, so it can't be given."
                )
            continue
        value = values.get(parameter.name)
        if parameter.required and (value is None or (isinstance(value, str) and not value.strip())):
            raise ReferenceStoreError(f"{processor.name} needs {parameter.name}, which is required.")
        if parameter.type == "store":
            value = _store(value if isinstance(value, str) else None)
        if value is not None:
            result[parameter.name] = value
    return result


def to_save(processor: Processor, defaults: dict[str, Value | None]) -> dict[str, Value | None]:
    """Returns defaults to save for a processor, checked, with None for one to put back to the processor's own.

    Raises:
        ReferenceStoreError: A parameter isn't one the processor has, is required, or a value doesn't fit it.
    """
    by_name = {parameter.name: parameter for parameter in processor.parameters}
    checked_defaults: dict[str, Value | None] = {}
    for name, value in defaults.items():
        parameter = by_name.get(name)
        if parameter is None:
            known = ", ".join(by_name) or "none"
            raise ReferenceStoreError(f"{processor.name} has no parameter {name}. Its parameters are: {known}.")
        if parameter.required:
            raise ReferenceStoreError(f"{name} is required, so it is given every time and has no default to save.")
        if value is not None:
            value = _value(parameter, value)
            if parameter.type == "store":
                value = _store(value if isinstance(value, str) else None)
        checked_defaults[name] = value
    return checked_defaults


def _problems_of(spec: ParameterSpec, by_name: dict[str, ParameterSpec]) -> list[str]:
    found: list[str] = []
    values = spec.values()
    if spec.type == "choice":
        if not values:
            found.append(f"{spec.name} is a choice with nothing to choose.")
        elif len(set(values)) < len(values):
            found.append(f"{spec.name} has the same choice twice.")
    elif spec.choices:
        found.append(f"{spec.name} has choices, and only a choice has them.")
    if spec.required and spec.type == "boolean":
        found.append(f"{spec.name} is true or false, so it always has a value and can't be required.")
    elif spec.required and spec.default is not None:
        found.append(f"{spec.name} is required, so it is given every time and can't have a default.")
    if spec.default is not None and not _fits(spec.type, values, spec.default):
        found.append(f"The default of {spec.name}, {_shown(spec.default)}, isn't {_what(spec.type, values)}.")
    for other, expected in (spec.when or {}).items():
        target = by_name.get(other)
        if target is None or target is spec:
            found.append(f"{spec.name} counts only when {other} has a value, and there is no other parameter {other}.")
        elif target.when:
            found.append(
                f"{spec.name} counts only when {other} has a value, and {other} counts only when something else "
                "does, which is one step too many."
            )
        else:
            for each in expected if isinstance(expected, list) else [expected]:
                if not _fits(target.type, target.values(), each):
                    found.append(
                        f"{spec.name} counts only when {other} is {_shown(each)}, and {other} can only be "
                        f"{_what(target.type, target.values())}."
                    )
    return found


def _implied(spec: ParameterSpec) -> Value | None:
    if spec.required:
        return None
    match spec.type:
        case "boolean":
            return False
        case "choice":
            return spec.values()[0]
        case _:
            return ""


def _fits(kind: ParameterType, values: list[str], value: Value) -> bool:
    if kind == "boolean":
        return isinstance(value, bool)
    if not isinstance(value, str):
        return False
    if kind == "choice":
        return value in values
    return kind != "string" or not _has_break(value)


def _value(parameter: ProcessorParameter, value: Value) -> Value:
    """Returns a value given for a parameter, as the parameter takes it, refusing one that doesn't fit."""
    if parameter.type == "boolean":
        if isinstance(value, bool):
            return value
        if value.strip().casefold() in TRUE:
            return True
        if value.strip().casefold() in FALSE:
            return False
        raise ReferenceStoreError(f"{parameter.name} is true or false, not {_shown(value)}.")
    values = [choice.value for choice in parameter.choices]
    if isinstance(value, bool):
        raise ReferenceStoreError(f"{parameter.name} is {_what(parameter.type, values)}, not {_shown(value)}.")
    if parameter.type == "choice" and value not in values:
        raise ReferenceStoreError(f"{parameter.name} is {_what(parameter.type, values)}, not {_shown(value)}.")
    if parameter.type == "string" and _has_break(value):
        raise ReferenceStoreError(f"{parameter.name} is one line, so it can't have a line break in it.")
    return value


def _store(name: str | None) -> str:
    """Returns the name of the store named, refusing one that can't be changed."""
    if not name:
        raise ReferenceStoreError("There is no store for it to change. Name one, or register one first.")
    store = stores.find_store(name)
    stores.check_can_change(store)
    return store.name


def _holds(when: When, values: dict[str, Value]) -> bool:
    return all(_matches(expected, values.get(name)) for name, expected in when.items())


def _matches(expected: str | bool | list[str], value: Value | None) -> bool:
    if isinstance(expected, list):
        return isinstance(value, str) and value in expected
    return type(expected) is type(value) and expected == value


def _condition(when: When) -> str:
    return " and ".join(
        f"{name} is {' or '.join(map(_plain, expected if isinstance(expected, list) else [expected]))}"
        for name, expected in when.items()
    )


def _now(when: When, values: dict[str, Value]) -> str:
    unmet = [name for name, expected in when.items() if not _matches(expected, values.get(name))]
    return " and ".join(
        f"{name} is {_plain(value)}" if (value := values.get(name)) is not None else f"{name} has no value"
        for name in unmet
    )


def _plain(value: Value) -> str:
    return str(value).lower() if isinstance(value, bool) else value


def _what(kind: ParameterType, values: list[str]) -> str:
    match kind:
        case "boolean":
            return "true or false"
        case "choice":
            return " or ".join(values) if len(values) < 3 else f"{', '.join(values[:-1])}, or {values[-1]}"
        case "store":
            return "the name of a store"
        case "string":
            return "one line of text"
        case _:
            return "text"


def _shown(value: Value) -> str:
    return str(value).lower() if isinstance(value, bool) else repr(value)


def _has_break(text: str) -> bool:
    return "\n" in text or "\r" in text
