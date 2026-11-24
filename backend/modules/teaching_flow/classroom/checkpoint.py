"""JSON checkpoints for classroom state and the actual, mutable teaching script.

Only engine dataclasses and enums from an explicit allowlist can be decoded.
Network clients, callbacks, asyncio tasks and locks are never persisted.
"""
from __future__ import annotations

import dataclasses
import importlib
from enum import Enum

_MODULES = (
    "state", "models", "course", "script_gen", "deck.schema", "deck.ops",
    "director.route", "director.pool", "agent.variants",
)
_REGISTRY = None


def _registry():
    global _REGISTRY
    if _REGISTRY is None:
        _REGISTRY = {}
        for name in _MODULES:
            module = importlib.import_module("backend.modules.teaching_flow.classroom." + name)
            for value in vars(module).values():
                if isinstance(value, type) and (dataclasses.is_dataclass(value) or issubclass(value, Enum)):
                    _REGISTRY[value.__module__ + "." + value.__qualname__] = value
    return _REGISTRY


def encode(value):
    if isinstance(value, Enum):
        return {"$enum": type(value).__module__ + "." + type(value).__qualname__, "value": value.value}
    if dataclasses.is_dataclass(value):
        return {"$type": type(value).__module__ + "." + type(value).__qualname__,
                "fields": {f.name: encode(getattr(value, f.name)) for f in dataclasses.fields(value) if f.init}}
    if isinstance(value, tuple):
        return {"$tuple": [encode(item) for item in value]}
    if isinstance(value, set):
        return {"$set": [encode(item) for item in value]}
    if isinstance(value, list):
        return [encode(item) for item in value]
    if isinstance(value, dict):
        return {str(key): encode(item) for key, item in value.items()}
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise TypeError(f"Unsupported checkpoint value: {type(value).__name__}")


def decode(value):
    if isinstance(value, list):
        return [decode(item) for item in value]
    if not isinstance(value, dict):
        return value
    if "$type" in value or "$enum" in value:
        name = value.get("$type") or value.get("$enum")
        cls = _registry().get(name)
        if cls is None:
            raise ValueError(f"Unsupported checkpoint type: {name}")
        if "$enum" in value:
            return cls(value["value"])
        return cls(**{key: decode(item) for key, item in value["fields"].items()})
    if "$tuple" in value:
        return tuple(decode(item) for item in value["$tuple"])
    if "$set" in value:
        return {decode(item) for item in value["$set"]}
    return {key: decode(item) for key, item in value.items()}


MACHINE_FIELDS = (
    "_variant_switched", "_variant_for", "_variant_replaying", "_route_pending",
    "_route_replay", "_route_runs", "_rephrase_rounds", "_answer_buf", "_rephrase_buf",
    "_cur_unit_sents", "_yield_phrase", "_resume_phrase", "agent_speech_queue",
    "_first_ack_pending", "_probe_opened", "_probe_spoken", "_pos_epoch", "_ack_emits",
)


def machine_snapshot(machine):
    if machine is None:
        return {}
    values = {name: encode(getattr(machine, name)) for name in MACHINE_FIELDS if hasattr(machine, name)}
    values["active_run"] = {name: getattr(machine.active_run, name)
                            for name in ("gen", "done", "prepared", "waiting", "cycle")}
    return values


def restore_machine(machine, snapshot):
    for name in MACHINE_FIELDS:
        if name in snapshot:
            setattr(machine, name, decode(snapshot[name]))
    active = snapshot.get("active_run", {})
    for name in ("gen", "done", "prepared", "waiting", "cycle"):
        if name in active:
            setattr(machine.active_run, name, active[name])
    # An interrupted model call cannot be resumed as an asyncio task. Restart its
    # generation against the restored question/transcript, retaining ready queues.
    if not machine.active_run.done:
        machine.active_run.prepared = False
        machine.active_run.waiting = False
