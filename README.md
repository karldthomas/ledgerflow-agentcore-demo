# LedgerFlow Incident Response Agent

LedgerFlow is an AWS-deployed AI agent for investigating financial incidents.
It combines model reasoning with tenant-scoped retrieval, durable workflows,
and evidence-grounded reports.

The project is designed as a tutorial. A useful way to understand it is to
follow one question from request to report:

> Why did a customer receive duplicate invoices after a deployment?

The agent retrieves invoices, logs, deployment history, and technical
documentation; relates those records; and produces a cited report. The model
plans and synthesizes. Application code enforces authorization, tenant
boundaries, evidence validation, workflow state, and read-only tool access.

## The architecture in one view

```mermaid
flowchart TB
    User["Support engineer"] --> Console["Cognito web console"]
    Console --> Workflow["Step Functions"]
    Workflow --> Runtime["AgentCore Runtime"]
    Runtime --> Prompts["Bedrock Prompt Management"]
    Runtime <--> Memory["AgentCore Memory"]
    Runtime --> Gateway["AgentCore Gateway"]
    Gateway --> Tools["Read-only Lambda tools"]
    Tools --> Records["DynamoDB records"]
    Tools --> Vectors["S3 Vectors hybrid search"]
    Runtime --> Checkpoints["DynamoDB checkpoints"]
    Runtime --> Reports["S3 reports"]
    Runtime -.-> Observability["CloudWatch / AgentCore observability"]
```

The system uses eight independent CloudFormation stacks deployed through AWS
SAM. Stack dependencies and lifecycle actions are declared in
[`cloudformation/deployment.yaml`](cloudformation/deployment.yaml). Outputs
from completed stacks are saved in a deployment context and resolved into
parameters for later stacks.

## What to learn from the implementation

The repository demonstrates several design decisions for production-oriented
agents:

- **Bounded autonomy:** the model can investigate and explain, while tools and
  permissions remain controlled by application code and Gateway policy.
- **Hybrid retrieval:** structured records and semantic documentation are
  searched together using vector and BM25 retrieval.
- **Evidence grounding:** findings carry typed claims and source references so
  reports can be checked against the authorized evidence packet.
- **Durable execution:** Step Functions, DynamoDB checkpoints, leases, and
  operation records allow interrupted investigations to resume.
- **Prompt versioning:** planning, synthesis, and context-compaction prompts
  are managed as immutable runtime versions.
- **Read-only operations:** the deployed tool interface does not expose invoice,
  payment, or other financial mutations.

For the full conceptual walkthrough, see [`TUTORIAL.md`](TUTORIAL.md).

## Prerequisites

- Python 3.12 or later.
- `boto3`, AWS CLI, and AWS SAM CLI.
- Docker with Buildx and support for the configured image platform.
- AWS credentials with permission to deploy the required resources.
- Access to the AWS services and models used by the deployment, including
  Bedrock, AgentCore, and S3 Vectors.

The deployment uses the standard AWS credential chain and does not select an
AWS profile for you. Check the target account and Region first:

```bash
aws sts get-caller-identity
aws configure get region
```

## Deploy the tutorial environment

Install the deployment dependency if needed:

```bash
python3 -m pip install --user boto3
```

Validate the repository and resolve a deployment plan without changing AWS
resources:

```bash
python3 cloudformation/validate.py
python3 cloudformation/deploy.py --environment dev --plan
```

Deploy the environment:

```bash
BOOTSTRAP_ADMIN_EMAIL=admin@example.com \
  ./deploy-all.sh --environment dev --region us-east-1
```

The orchestrator runs tests and infrastructure validation, checks AWS
identity, builds and pushes the runtime image, loads synthetic data, deploys
the stacks through SAM, and prints the console URL. The bootstrap email is
used for the initial administrator invite and is optional afterward.

For update, recovery, teardown, and environment-specific procedures, see
[`DEPLOYMENT.md`](DEPLOYMENT.md). For the deployment design and manifest model,
see [`CODE_DEPLOYMENT.md`](CODE_DEPLOYMENT.md).

## Follow one investigation

After deployment, open the printed console URL and sign in through Cognito.
Self-service account creation is disabled.

In **Investigation**, enter a customer ID and tenant, optionally add an
incident ID, select a task type, and describe the question. Select **Run
investigation**.

![Investigation workspace](images/investigation-workspace.png)

The workflow records each stage. Select a stage to inspect its tool calls and
returned evidence, then review the completed report for its summary, timeline,
recommendations, unresolved questions, and citations.

![Invoice tool evidence trace](images/invoice-tool-evidence-trace.png)

![Evidence-grounded report](images/evidence-grounded-report.png)

Administrators can review the prompts used by planning, synthesis, and context
compaction in **Prompt library**. Editing a draft does not change runtime
behavior. Create an immutable version and assign it to a runtime stage before
using the change. Keep `{{input}}` in a runtime prompt's user template.

![Planning prompt](images/prompt-library-planning-stage.png)

## Test recovery

Development and test environments include administrator-only failure injection.
Use **Dev tools** to arm a one-shot failure after a selected checkpoint for a
workflow ID. Run an investigation with that ID. The first attempt fails after
persisting the checkpoint; the retry resumes from it without repeating
completed stages.

![Developer failure injection controls](images/dev-tools-failure-injection.png)

This exercise demonstrates why workflow state, operation IDs, and idempotent
report publication belong outside the model conversation.

## Verify changes

Run the full test suite and repository checks:

```bash
python3 -m pytest
python3 cloudformation/validate.py
bash -n deploy-all.sh
node --check frontend/app.js
```

## Repository map

| Path | What to study |
| --- | --- |
| `ledgerflow/` | Runtime agent, planning, retrieval, evidence, and report synthesis |
| `lambda/` | Gateway tools and web application handlers |
| `frontend/` | Investigation and administration console |
| `cloudformation/` | Templates, manifest, deployment orchestration, and fixture loading |
| `tests/` | Runtime, retrieval, recovery, web, and infrastructure contract tests |
| `TUTORIAL.md` | Detailed concepts and implementation walkthrough |
| `DEPLOYMENT.md` | Operator procedures for deployment and recovery |

## AI Assistance

This case study and its implementation were created with substantial assistance from AI. AI generated much of the code and helped develop the accompanying materials, while I directed the architecture, made the design decisions, and reviewed the results. This project is intended as a tutorial.

## License

MIT
