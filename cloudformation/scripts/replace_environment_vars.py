#!/usr/bin/env python3
"""Resolve ``${NAME}`` values used by the stack deployment configuration.

Each CloudFormation stack has a JSON configuration file whose entries contain
the parameter name (``Key``) and a value.  Values may refer to other settings
with placeholders such as ``${EnvironmentName}`` or
``${CF_OUT_ArtifactBucketName}``.  This module expands those placeholders
before the deployment plan is handed to AWS SAM; it does not create AWS
resources or deploy a stack itself.

The normal call chain is::

    deploy-all.sh
      -> cloudformation/orchestrate.py
        -> cloudformation/sam_deploy.py
          -> cloudformation/deploy.py
            -> this module

``deploy.py`` loads the local deployment context, which contains outputs from
previously deployed stacks under names such as ``CF_OUT_<OutputKey>``.  It
also supplies the current environment and any explicit ``--set KEY=VALUE``
overrides.  The resolved values become SAM parameter overrides, while
``sam_deploy.py`` performs the build, upload, and CloudFormation change-set
deployment.

For each placeholder, the precedence is:

1. Explicit deployment overrides and values already resolved in the context.
2. Process environment variables.
3. The configuration entry's ``Default`` value.

An unresolved placeholder normally raises ``UnresolvedVariable`` so a bad
deployment cannot proceed silently.  Planning commands may opt into
``allow_unresolved`` to display an incomplete plan for inspection; unresolved
placeholders are then retained literally for the caller to report.
"""

from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
from typing import Any, Mapping


PLACEHOLDER = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


class UnresolvedVariable(ValueError):
    """Raised when a required configuration placeholder has no value."""

    pass


def load_configuration(path: str | Path) -> dict[str, Any]:
    """Load and minimally validate a stack's JSON configuration document."""

    with Path(path).open(encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict) or not isinstance(payload.get("Configuration"), list):
        raise ValueError(f"{path} must contain a Configuration array")
    return payload


def _resolve_string(
    value: str,
    *,
    values: Mapping[str, Any],
    default: Any = None,
    has_default: bool = False,
    allow_unresolved: bool = False,
) -> str:
    """Expand placeholders in one configuration value.

    A value can contain multiple placeholders, and each one is resolved
    independently.  Non-placeholder text is preserved, so values such as
    ``ledgerflow-${EnvironmentName}-artifacts`` remain readable and stable.
    """

    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key in values and values[key] is not None:
            return str(values[key])
        if key in os.environ:
            return os.environ[key]
        if has_default:
            return str(default)
        if allow_unresolved:
            return match.group(0)
        raise UnresolvedVariable(f"configuration value {key!r} is unresolved")

    return PLACEHOLDER.sub(replace, value)


def resolve_configuration(
    configuration: dict[str, Any],
    *,
    context: Mapping[str, Any] | None = None,
    overrides: Mapping[str, Any] | None = None,
    allow_unresolved: bool = False,
) -> dict[str, Any]:
    """Return a resolved configuration while retaining creation flags.

    Entries are processed in file order.  After an entry is resolved, its
    value is added to the merged lookup map, allowing a later entry in the
    same configuration file to refer to it by name.  The original entry
    metadata, including ``CreateParameter``, is retained for the later
    parameter-conversion step.
    """

    # Context supplies outputs from earlier stacks; explicit overrides are
    # layered on top so a deliberate command-line value wins.
    merged: dict[str, Any] = {}
    merged.update(context or {})
    merged.update(overrides or {})
    resolved_entries: list[dict[str, Any]] = []
    for raw in configuration["Configuration"]:
        if not isinstance(raw, dict) or "Key" not in raw or "Value" not in raw:
            raise ValueError("each Configuration entry requires Key and Value")
        entry = dict(raw)
        entry["Value"] = _resolve_string(
            str(raw["Value"]),
            values=merged,
            default=raw.get("Default"),
            has_default="Default" in raw,
            allow_unresolved=allow_unresolved,
        )
        resolved_entries.append(entry)
        # Make this entry available to later entries in the same file.  This
        # also lets configuration values build on one another predictably.
        merged[str(raw["Key"])] = entry["Value"]
    return {**configuration, "Configuration": resolved_entries}


def configuration_values(resolved: dict[str, Any]) -> dict[str, str]:
    return {str(entry["Key"]): str(entry["Value"]) for entry in resolved["Configuration"]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config")
    parser.add_argument("--allow-unresolved", action="store_true")
    args = parser.parse_args(argv)
    resolved = resolve_configuration(load_configuration(args.config), allow_unresolved=args.allow_unresolved)
    print(json.dumps(resolved, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
