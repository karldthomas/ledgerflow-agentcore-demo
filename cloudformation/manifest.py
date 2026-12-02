#!/usr/bin/env python3
"""Load and validate LedgerFlow's deployment manifest.

``cloudformation/deployment.yaml`` is the deployment control plane: a small,
declarative description of the independent CloudFormation stacks and the
non-CloudFormation actions that must happen around them.  It owns:

* stack identifiers, template locations, and dependency edges;
* the naming convention used for every environment;
* the lifecycle steps that run before or after stack boundaries; and
* the canonical order used by validation, planning, deployment, and recovery.

The implementation treats the stack list as a directed acyclic graph rather
than as a hard-coded sequence.  ``depends_on`` expresses the real reason one
stack needs another, while a stable topological sort turns that graph into an
executable order.  This permits independent branches to remain independent,
preserves the manifest's order when several stacks are ready, and lets a
single-stack retry reconstruct the outputs of all transitive predecessors.

The stacks intentionally remain separate CloudFormation/SAM deployments.
Their ordinary outputs are written to a deployment context and resolved into
later stack parameters, avoiding nested stacks and CloudFormation
Export/Import coupling.  The manifest therefore describes orchestration and
identity; the individual YAML templates still own AWS resources and the JSON
files still own parameter values.

Each stack's JSON configuration path is derived from its template path, so a
manifest entry cannot accidentally pair one stack's template with another
stack's configuration.  Loading the manifest validates paths, identifiers,
dependencies, lifecycle references, cycles, and lifecycle placement before
any AWS call is made.

PyYAML is used when it is available, but it is not a deployment-host
requirement.  The checked-in manifest uses a deliberately narrow YAML shape,
so a small standard-library fallback parser supports environments that only
install the documented deployment dependencies.
"""

from __future__ import annotations

import ast
import heapq
import re
from dataclasses import dataclass
from pathlib import Path
from string import Formatter
from typing import Any, Iterable


DEFAULT_MANIFEST_PATH = Path(__file__).with_name("deployment.yaml")
_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]*$")
_ALLOWED_NAME_FIELDS = {"name", "environment", "id"}


@dataclass(frozen=True)
class StackDefinition:
    """One independent CloudFormation/SAM stack in the deployment graph.

    ``depends_on`` records prerequisite stack IDs, not an arbitrary execution
    order.  The graph is later sorted by ``DeploymentManifest.stack_ids``.
    """

    stack_id: str
    template_path: Path
    config_path: Path
    depends_on: tuple[str, ...]


@dataclass(frozen=True)
class LifecycleStep:
    """A named, allow-listed action positioned around stack deployment.

    ``before`` and ``after`` attach an action to stack boundaries.  The
    orchestrator maps the validated ``handler`` name to an implementation and
    refuses unsupported handlers, keeping the manifest declarative rather than
    allowing it to execute arbitrary code.
    """

    step_id: str
    handler: str
    after: tuple[str, ...]
    before: tuple[str, ...]


@dataclass(frozen=True)
class DeploymentManifest:
    """Validated deployment metadata and graph operations.

    This object is the shared model consumed by validation, planning, the SAM
    adapter, and the full deployment orchestrator.  Keeping those operations
    here prevents each command from developing a subtly different stack order
    or environment-specific naming rule.
    """

    path: Path
    version: int
    name: str
    stack_name_pattern: str
    stacks: tuple[StackDefinition, ...]
    steps: tuple[LifecycleStep, ...]

    @property
    def stack_ids(self) -> tuple[str, ...]:
        """Return a stable topological order, preserving manifest tie order.

        Kahn's algorithm repeatedly selects stacks whose prerequisites have
        already been emitted.  The heap uses each stack's original manifest
        position as a tie-breaker, making deployments deterministic while
        still respecting the dependency graph.  A cycle cannot produce a full
        order and is reported instead of silently deploying a partial system.
        """

        positions = {stack.stack_id: index for index, stack in enumerate(self.stacks)}
        dependencies = {stack.stack_id: set(stack.depends_on) for stack in self.stacks}
        ready = [(positions[stack_id], stack_id) for stack_id, deps in dependencies.items() if not deps]
        heapq.heapify(ready)
        order: list[str] = []
        dependents: dict[str, list[str]] = {stack.stack_id: [] for stack in self.stacks}
        for stack in self.stacks:
            for dependency in stack.depends_on:
                dependents[dependency].append(stack.stack_id)

        while ready:
            _, stack_id = heapq.heappop(ready)
            order.append(stack_id)
            for dependent in dependents[stack_id]:
                dependencies[dependent].remove(stack_id)
                if not dependencies[dependent]:
                    heapq.heappush(ready, (positions[dependent], dependent))

        # ``load_manifest`` validates this already.  Keep the guard here so a
        # manually constructed DeploymentManifest cannot silently return a
        # partial order.
        if len(order) != len(self.stacks):
            raise ValueError("deployment manifest contains a dependency cycle")
        return tuple(order)

    def definition(self, stack_id: str) -> StackDefinition:
        """Look up one stack and provide a useful error for unknown IDs."""

        for stack in self.stacks:
            if stack.stack_id == stack_id:
                return stack
        choices = ", ".join(self.stack_ids)
        raise ValueError(f"unknown stack {stack_id}; choose from {choices}")

    def stack_name(self, environment: str, stack_id: str) -> str:
        """Build the stable CloudFormation stack name for an environment."""

        self.definition(stack_id)
        try:
            return self.stack_name_pattern.format(name=self.name, environment=environment, id=stack_id)
        except (KeyError, IndexError, ValueError) as exc:
            raise ValueError(f"invalid stack_name_pattern in {self.path}: {self.stack_name_pattern!r}") from exc

    def predecessors(self, stack_id: str) -> tuple[str, ...]:
        """Return all transitive predecessors in deployment order.

        This is used when a deployment resumes at a later stack: the planner
        can hydrate the context from every earlier stack that may provide an
        output, not only the stack named immediately in ``depends_on``.
        """

        self.definition(stack_id)
        needed: set[str] = set()

        def visit(current: str) -> None:
            for dependency in self.definition(current).depends_on:
                if dependency not in needed:
                    needed.add(dependency)
                    visit(dependency)

        visit(stack_id)
        return tuple(candidate for candidate in self.stack_ids if candidate in needed)

    def select_stack_ids(self, selected: str | None = None, start: str | None = None) -> tuple[str, ...]:
        """Select a full deployment, one stack, or a downstream slice.

        ``--stack`` is for a targeted update.  ``--from`` selects the named
        stack plus every stack that depends on it, which is useful after
        repairing an earlier stack.  Results remain in canonical topological
        order so partial deployments obey the same graph rules as full ones.
        """

        if selected and start:
            raise ValueError("--stack and --from cannot be used together")
        if selected:
            self.definition(selected)
            return (selected,)
        if not start:
            return self.stack_ids
        self.definition(start)
        selected_ids = {start}
        changed = True
        while changed:
            changed = False
            for stack in self.stacks:
                if stack.stack_id not in selected_ids and any(dependency in selected_ids for dependency in stack.depends_on):
                    selected_ids.add(stack.stack_id)
                    changed = True
        return tuple(stack_id for stack_id in self.stack_ids if stack_id in selected_ids)

    def steps_before(self, stack_id: str) -> tuple[LifecycleStep, ...]:
        """Return lifecycle actions that run immediately before a stack."""

        self.definition(stack_id)
        return tuple(
            step
            for step in self.steps
            if stack_id in step.before and not step.after
        )

    def steps_after(self, stack_id: str, deployed: Iterable[str] = ()) -> tuple[LifecycleStep, ...]:
        """Return eligible actions that run after a stack is deployed.

        An ``after`` step may name multiple stacks.  It is released only when
        all of those stacks have been deployed, preventing actions such as
        fixture ingestion from running against an incomplete dependency set.
        """

        self.definition(stack_id)
        deployed_ids = set(deployed)
        return tuple(
            step
            for step in self.steps
            if stack_id in step.after and set(step.after).issubset(deployed_ids | {stack_id})
        )


def _scalar(value: str) -> Any:
    value = value.strip()
    if not value:
        return None
    if value == "[]":
        return []
    if value.startswith("[") and value.endswith("]"):
        inner = value[1:-1].strip()
        if not inner:
            return []
        return [_scalar(part) for part in inner.split(",") if part.strip()]
    if value in {"null", "Null", "NULL", "~"}:
        return None
    if value in {"true", "True", "TRUE"}:
        return True
    if value in {"false", "False", "FALSE"}:
        return False
    try:
        return ast.literal_eval(value)
    except (ValueError, SyntaxError):
        return value


def _parse_minimal_yaml(text: str) -> dict[str, Any]:
    """Parse the constrained manifest shape without a third-party package.

    This is intentionally not a general YAML parser.  Restricting the
    fallback to the manifest's known top-level mappings and list-of-mapping
    sections makes the dependency-light path predictable and avoids silently
    accepting YAML features the deployment validator does not understand.
    """

    result: dict[str, Any] = {}
    section: str | None = None
    current: dict[str, Any] | None = None
    for line_number, raw_line in enumerate(text.splitlines(), start=1):
        if not raw_line.strip() or raw_line.lstrip().startswith("#"):
            continue
        indent = len(raw_line) - len(raw_line.lstrip(" "))
        line = raw_line.strip()
        if indent == 0:
            if ":" not in line:
                raise ValueError(f"invalid manifest line {line_number}: {raw_line!r}")
            key, value = line.split(":", 1)
            if value.strip():
                result[key.strip()] = _scalar(value)
                section = None
                current = None
            else:
                section = key.strip()
                result[section] = []
                current = None
            continue
        if indent == 2 and line.startswith("- ") and section in {"stacks", "steps"}:
            current = {}
            result[section].append(current)
            key, value = line[2:].split(":", 1)
            current[key.strip()] = _scalar(value)
            continue
        if indent == 4 and current is not None and ":" in line:
            key, value = line.split(":", 1)
            current[key.strip()] = _scalar(value)
            continue
        raise ValueError(f"unsupported manifest structure on line {line_number}: {raw_line!r}")
    return result


def _read_document(path: Path) -> dict[str, Any]:
    """Read the manifest with PyYAML or the constrained fallback parser."""

    text = path.read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore[import-not-found]
    except ImportError:
        payload = _parse_minimal_yaml(text)
    else:
        payload = yaml.safe_load(text)
    if not isinstance(payload, dict):
        raise ValueError(f"deployment manifest must contain a mapping: {path}")
    return payload


def _as_string(value: Any, *, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"manifest field {field} must be a non-empty string")
    return value.strip()


def _as_string_list(value: Any, *, field: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
        raise ValueError(f"manifest field {field} must be a list of non-empty strings")
    return tuple(item.strip() for item in value)


def _relative_path(root: Path, value: Any, *, field: str) -> Path:
    """Resolve a manifest path while preventing directory traversal."""

    relative = Path(_as_string(value, field=field))
    if relative.is_absolute():
        raise ValueError(f"manifest field {field} must be relative to {root}")
    resolved = (root / relative).resolve()
    try:
        resolved.relative_to(root.resolve())
    except ValueError as exc:
        raise ValueError(f"manifest field {field} escapes the manifest directory: {relative}") from exc
    return resolved


def _validate_name_pattern(pattern: str, path: Path) -> None:
    """Allow only the fields needed for deterministic stack naming."""

    try:
        fields = list(Formatter().parse(pattern))
    except ValueError as exc:
        raise ValueError(f"invalid stack_name_pattern in {path}: {pattern!r}") from exc
    for _, field_name, format_spec, conversion in fields:
        if field_name not in _ALLOWED_NAME_FIELDS or format_spec or conversion:
            raise ValueError(
                f"stack_name_pattern may only use {{{', '.join(sorted(_ALLOWED_NAME_FIELDS))}}}: {pattern!r}"
            )


def _topological_order(stacks: tuple[StackDefinition, ...]) -> tuple[str, ...]:
    manifest = DeploymentManifest(
        path=Path("<memory>"),
        version=1,
        name="manifest",
        stack_name_pattern="{id}",
        stacks=stacks,
        steps=(),
    )
    return manifest.stack_ids


def _load_stacks(payload: dict[str, Any], root: Path) -> tuple[StackDefinition, ...]:
    """Parse stack entries and validate the deployment dependency graph."""

    raw_stacks = payload.get("stacks")
    if not isinstance(raw_stacks, list) or not raw_stacks:
        raise ValueError("manifest field stacks must be a non-empty list")

    stacks: list[StackDefinition] = []
    seen_stack_ids: set[str] = set()
    for index, raw_stack in enumerate(raw_stacks):
        if not isinstance(raw_stack, dict):
            raise ValueError(f"manifest stacks[{index}] must be a mapping")
        stack_id = _as_string(raw_stack.get("id"), field=f"stacks[{index}].id")
        if not _IDENTIFIER.fullmatch(stack_id):
            raise ValueError(f"invalid stack id {stack_id!r}")
        if stack_id in seen_stack_ids:
            raise ValueError(f"duplicate stack id {stack_id}")
        seen_stack_ids.add(stack_id)

        template_path = _relative_path(root, raw_stack.get("template"), field=f"stacks[{index}].template")
        if not template_path.exists():
            raise ValueError(f"missing stack template for {stack_id}: {template_path}")
        # The JSON file is derived from the template filename so the manifest
        # cannot accidentally pair unrelated template and config files.
        config_path = template_path.with_suffix(".json")
        if not config_path.exists():
            raise ValueError(f"missing derived stack configuration for {stack_id}: {config_path}")

        depends_on = _as_string_list(raw_stack.get("depends_on", []), field=f"stacks[{index}].depends_on")
        if stack_id in depends_on:
            raise ValueError(f"stack {stack_id} cannot depend on itself")
        stacks.append(StackDefinition(stack_id, template_path, config_path, depends_on))

    stack_ids = {stack.stack_id for stack in stacks}
    for stack in stacks:
        unknown = set(stack.depends_on) - stack_ids
        if unknown:
            raise ValueError(f"stack {stack.stack_id} depends on unknown stack(s): {', '.join(sorted(unknown))}")

    stack_tuple = tuple(stacks)
    # Force the graph check now so malformed cycles fail while loading rather
    # than later when a deployment command asks for the execution order.
    _topological_order(stack_tuple)
    return stack_tuple


def _load_steps(payload: dict[str, Any], stack_ids: set[str]) -> tuple[LifecycleStep, ...]:
    """Parse lifecycle steps and validate every stack reference."""

    raw_steps = payload.get("steps", [])
    if not isinstance(raw_steps, list):
        raise ValueError("manifest field steps must be a list")

    steps: list[LifecycleStep] = []
    seen_step_ids: set[str] = set()
    for index, raw_step in enumerate(raw_steps):
        if not isinstance(raw_step, dict):
            raise ValueError(f"manifest steps[{index}] must be a mapping")
        step_id = _as_string(raw_step.get("id"), field=f"steps[{index}].id")
        handler = _as_string(raw_step.get("handler"), field=f"steps[{index}].handler")
        if step_id in seen_step_ids:
            raise ValueError(f"duplicate lifecycle step id {step_id}")
        seen_step_ids.add(step_id)
        after = _as_string_list(raw_step.get("after", []), field=f"steps[{index}].after")
        before = _as_string_list(raw_step.get("before", []), field=f"steps[{index}].before")
        unknown_refs = (set(after) | set(before)) - stack_ids
        if unknown_refs:
            raise ValueError(
                f"lifecycle step {step_id} references unknown stack(s): {', '.join(sorted(unknown_refs))}"
            )
        if not after and not before:
            raise ValueError(f"lifecycle step {step_id} must specify after and/or before")
        steps.append(LifecycleStep(step_id, handler, after, before))
    return tuple(steps)


def _validate_step_boundaries(manifest: DeploymentManifest) -> None:
    """Reject lifecycle steps whose before/after sides overlap in order."""

    positions = {stack_id: index for index, stack_id in enumerate(manifest.stack_ids)}
    for step in manifest.steps:
        if step.after and step.before:
            latest_after = max(positions[stack_id] for stack_id in step.after)
            earliest_before = min(positions[stack_id] for stack_id in step.before)
            if latest_after >= earliest_before:
                raise ValueError(f"lifecycle step {step.step_id} is placed across an invalid stack boundary")


def load_manifest(path: Path | str = DEFAULT_MANIFEST_PATH) -> DeploymentManifest:
    """Read, validate, and return the deployment manifest model.

    Validation is deliberately front-loaded: duplicate IDs, missing paired
    files, unknown dependencies, cycles, invalid lifecycle references, and
    impossible before/after boundaries are rejected while loading.  Consumers
    can therefore use the returned object for deployment decisions without
    repeating structural checks at every call site.
    """

    manifest_path = Path(path).expanduser().resolve()
    payload = _read_document(manifest_path)
    version = payload.get("version")
    if version != 1:
        raise ValueError(f"unsupported deployment manifest version {version!r}; expected 1")
    name = _as_string(payload.get("name"), field="name")
    stack_name_pattern = _as_string(payload.get("stack_name_pattern"), field="stack_name_pattern")
    _validate_name_pattern(stack_name_pattern, manifest_path)

    root = manifest_path.parent
    stack_tuple = _load_stacks(payload, root)
    steps = _load_steps(payload, {stack.stack_id for stack in stack_tuple})

    manifest = DeploymentManifest(
        path=manifest_path,
        version=int(version),
        name=name,
        stack_name_pattern=stack_name_pattern,
        stacks=stack_tuple,
        steps=steps,
    )
    _validate_step_boundaries(manifest)
    return manifest


__all__ = [
    "DEFAULT_MANIFEST_PATH",
    "DeploymentManifest",
    "LifecycleStep",
    "StackDefinition",
    "load_manifest",
]
