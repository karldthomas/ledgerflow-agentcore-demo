# Code Deployment

This guide describes a deployment design for applications whose infrastructure
is defined by multiple CloudFormation or AWS SAM stacks. It focuses on the
control flow and responsibilities of each layer so the pattern can be applied
across repositories.

## Deployment model

The deployment system has four layers:

1. A manifest describes the stacks, their dependencies, naming pattern, and
   lifecycle actions.
2. An orchestrator validates the manifest and runs the deployment workflow.
3. A stack planner resolves configuration and prior stack outputs into
   parameters.
4. A stack adapter builds and deploys one CloudFormation or SAM stack.

The stacks remain independently deployable. Outputs from completed stacks are
recorded in a deployment context and made available to later stacks as input
values.

```text
Manifest
   |
   v
Orchestrator --> preflight checks and lifecycle actions
   |
   v
Stack planner --> resolved parameters and deployment context
   |
   v
Stack adapter --> build, package, upload, and deploy one stack
   |
   v
CloudFormation outputs --> deployment context for the next stack
```

## Manifest

The manifest is a small YAML document. It is the source of truth for
deployment order and lifecycle placement.

```yaml
version: 1
name: application
stack_name_pattern: "{name}-{environment}-{id}"

stacks:
  - id: foundation
    template: stacks/foundation.yaml
    depends_on: []
  - id: application
    template: stacks/application.yaml
    depends_on: [foundation]

steps:
  - id: preflight-check
    handler: <allow-listed-handler>
    before: [foundation]
```

Each stack entry has a unique identifier, a relative template path, and an
optional list of prerequisite stack identifiers. The matching parameter
configuration is derived from the template path, so `stacks/application.yaml`
has `stacks/application.json`.

### Lifecycle actions

A lifecycle action is work that belongs to the deployment process but is not
the creation or update of a CloudFormation stack. The orchestrator runs it at
a declared point in the workflow. Typical actions include running tests,
checking credentials, validating templates, building a container image, or
loading initial data.

The manifest represents an action with four fields:

- `id` gives the action a unique name for logging and retry tracking.
- `handler` selects the implementation from the orchestrator's allow-list.
- `before` names the stack or stacks that must come after the action.
- `after` names the stack or stacks that must finish before the action.

For example:

```yaml
steps:
  - id: run-checks
    handler: <test-handler>
    before: [foundation]

  - id: initialize-data
    handler: <data-loader-handler>
    after: [storage]
    before: [application]
```

The first action runs before the `foundation` stack. The second runs after
`storage` succeeds and before `application` starts. If `after` lists several
stacks, every listed stack must be complete before the action is eligible. If
both `after` and `before` are present, the manifest must place the action
between those two groups in deployment order.

Lifecycle actions are useful for work that has ordering requirements. For
example, a data loader should run only after the storage resources it writes
to exist, and a container image should be available before a stack that
references that image is deployed. The action itself is still ordinary code;
the manifest controls when it runs, while the orchestrator controls which
handlers are permitted to run. An action is executed once per orchestration
run, and implementations should be safe to retry after a partial deployment.

The manifest loader validates identifiers, paths, dependencies, cycles,
lifecycle references, and lifecycle placement before deployment starts. It
uses a stable topological sort, so dependency rules control execution while
the manifest order resolves ties between independent stacks.

## Configuration and deployment context

Each stack has a template and a matching configuration document. Configuration
values can contain placeholders such as:

```text
${ENVIRONMENT_NAME}
${CF_OUT_ARTIFACT_BUCKET}
```

The planner resolves values using this precedence:

1. Explicit deployment overrides.
2. Values in the deployment context, including outputs from earlier stacks.
3. Process environment variables.
4. A configuration entry's default value.

An unresolved value fails the normal deployment path. Planning tools may allow
unresolved placeholders for inspection, but they must not be passed to a real
deployment.

After a stack succeeds, its CloudFormation outputs are added to the context.
The context can be stored locally as JSON and refreshed from CloudFormation
when a deployment resumes at a later stack.

## Deployment phases

An orchestrated deployment typically follows these phases:

1. Load and validate the manifest.
2. Check required local tools and credentials.
3. Run tests and infrastructure contract validation.
4. Build and publish any container or other prerequisite artifact.
5. Deploy stacks in dependency order.
6. Run lifecycle actions at their declared boundaries.
7. Persist stack outputs and report the final application endpoint.

For a stack containing Lambda functions, the stack adapter stages only the
source required by that stack, runs the SAM build, and invokes SAM deploy.
SAM installs dependencies, packages the function source, uploads artifacts to
the configured staging location, and submits the CloudFormation change set.

## Targeted deployments

A single-stack deployment uses the same manifest, configuration resolver, and
validation rules as a full deployment. The adapter should:

- confirm that the target stack is known;
- hydrate required outputs from its transitive predecessors;
- resolve all parameters before calling SAM;
- deploy with the required artifact bucket or staging configuration; and
- save the resulting outputs back to the deployment context.

This keeps a targeted update consistent with the full workflow and makes
failed deployments resumable without introducing nested-stack coupling.

## Safety and recovery

Keep the following boundaries explicit:

- Validate templates and configuration before making AWS changes.
- Treat the manifest as declarative data and allow only known lifecycle
  handlers.
- Keep credentials in the normal AWS credential chain or a temporary,
  isolated configuration created for the operation.
- Make lifecycle actions safe to retry where possible.
- Preserve deployment context and successful stack outputs after a failure.
- Avoid deleting retained data resources as part of routine rollback.

If a stack fails, correct the cause and rerun that stack or resume from the
appropriate manifest boundary. Earlier successful stacks should remain intact,
and their outputs should be reused rather than recreated unnecessarily.

## Design principles

This deployment pattern is based on a few practical principles:

- Keep infrastructure units independent enough to deploy and recover
  separately.
- Keep dependency information in one manifest instead of duplicating order in
  shell scripts and application code.
- Resolve cross-stack values explicitly through a context rather than hidden
  imports.
- Use the cloud provider's native build and deployment tools for packaging,
  upload, change-set creation, and progress reporting.
- Fail early on structural errors, missing parameters, invalid dependencies,
  and unsupported lifecycle actions.
