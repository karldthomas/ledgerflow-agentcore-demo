#!/usr/bin/env python3
"""Validate the parameter contract between a stack template and its config.

Each independent CloudFormation stack in this repository has two companion
files: a YAML/SAM template that declares ``Parameters`` and a JSON file whose
``Configuration`` entries provide values for those parameters.  This module
checks that the two files agree before deployment begins:

* a configured parameter must be declared by the template; and
* every template parameter without a template-level ``Default`` must have a
  corresponding configuration entry.

The repository-wide command ``cloudformation/validate.py`` calls
``validate`` for every stack before any AWS resources are touched.  The
per-stack planner in ``cloudformation/deploy.py`` calls it again so a manual
or resumed deployment receives the same guardrail immediately before
configuration values are resolved and passed to
``cloudformation/sam_deploy.py``.  A failure therefore stops locally instead
of producing a later, less clear CloudFormation parameter error.

The parser deliberately performs only the small amount of YAML inspection
needed here.  It recognizes the repository's stable CloudFormation layout
without requiring PyYAML or making this helper responsible for full template
schema validation; broader template checks are handled by ``cfn-lint`` and
CloudFormation/SAM itself.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path


PARAMETER_HEADER = re.compile(r"^Parameters:\s*$")
TOP_LEVEL = re.compile(r"^[A-Za-z][A-Za-z0-9]*:\s*$")
PARAMETER_NAME = re.compile(r"^  ([A-Za-z][A-Za-z0-9]*):\s*$")


def parameter_names(template: str) -> set[str]:
    """Return parameter names declared under the template's ``Parameters``.

    The function scans only the top-level ``Parameters`` block and treats
    two-space-indented keys as parameter declarations.  Scanning stops at the
    next top-level section, such as ``Resources`` or ``Outputs``, so nested
    properties elsewhere in the template are not mistaken for parameters.
    """

    names: set[str] = set()
    in_parameters = False
    for line in template.splitlines():
        if PARAMETER_HEADER.match(line):
            in_parameters = True
            continue
        if in_parameters and TOP_LEVEL.match(line):
            break
        if in_parameters:
            match = PARAMETER_NAME.match(line)
            if match:
                names.add(match.group(1))
    return names


def required_parameter_names(template: str) -> set[str]:
    """Return declared parameters that do not define a template ``Default``.

    These are the parameters that must be supplied by the matching JSON
    configuration.  Entries marked ``CreateParameter: false`` are metadata
    only and therefore do not satisfy a required template parameter.
    """

    names: set[str] = set()
    in_parameters = False
    current: str | None = None
    has_default = False
    for line in template.splitlines():
        if PARAMETER_HEADER.match(line):
            in_parameters = True
            continue
        if in_parameters and TOP_LEVEL.match(line):
            break
        if not in_parameters:
            continue
        match = PARAMETER_NAME.match(line)
        if match:
            if current and not has_default:
                names.add(current)
            current = match.group(1)
            has_default = False
        elif current and line.startswith("    Default:"):
            has_default = True
    if current and not has_default:
        names.add(current)
    return names


def validate(template_path: str | Path, config_path: str | Path) -> list[str]:
    """Return contract errors for one YAML template/JSON config pair.

    Configuration entries with ``CreateParameter: false`` are excluded from
    the comparison because they can carry deployment metadata without being
    sent to CloudFormation.  Errors are returned rather than printed so both
    the repository validator and the deployment planner can format them in
    their own context.
    """

    template = Path(template_path).read_text(encoding="utf-8")
    config = json.loads(Path(config_path).read_text(encoding="utf-8"))
    declared = parameter_names(template)
    # Only entries that become CloudFormation parameters participate in the
    # contract.  Metadata-only configuration entries are intentionally kept
    # out of this set.
    configured = {str(entry["Key"]) for entry in config.get("Configuration", []) if entry.get("CreateParameter", True) is not False}
    # Report both directions: unknown config keys and required template
    # parameters missing from the config.  Sorting keeps CLI output stable.
    errors = [f"configuration parameter {name} is not declared in the template" for name in sorted(configured - declared)]
    errors.extend(
        f"required template parameter {name} is missing from configuration"
        for name in sorted(required_parameter_names(template) - configured)
    )
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("template")
    parser.add_argument("config")
    args = parser.parse_args(argv)
    errors = validate(args.template, args.config)
    if errors:
        for error in errors:
            print(error)
        return 1
    print("valid")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
