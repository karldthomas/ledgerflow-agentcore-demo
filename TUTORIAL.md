# A guided tour of the LedgerFlow agent

This tutorial walks through one question:

> Why did a customer receive duplicate invoices after a deployment?

LedgerFlow answers that question by combining an application-directed
workflow, read-only tools, exact operational records, hybrid document search,
and a report validator. The language model is responsible for interpreting the
question and explaining the evidence. The application decides what the agent
can access, what counts as evidence, and when a workflow stage is complete.

## First, follow the request

The deployed request path looks like this:

```text
Web console
    -> API Lambda
    -> Step Functions workflow
    -> AgentCore Runtime
    -> read-only Gateway tools
    -> DynamoDB and S3 Vectors
    -> evidence-grounded report
```

The main pieces are visible in the repository:

| Area                   | Start here                                                                            |
| ---------------------- | ------------------------------------------------------------------------------------- |
| Agent runtime          | `ledgerflow/runtime_entry.py`, `ledgerflow/cloud_agent.py`                            |
| Planning and reasoning | `ledgerflow/planner.py`, `ledgerflow/reasoning.py`                                    |
| Retrieval and tools    | `ledgerflow/gateway.py`, `ledgerflow/retrieval_policies.py`, `lambda/tool_handler.py` |
| Evidence and reports   | `ledgerflow/evidence_reasoning.py`, `ledgerflow/audit.py`                             |
| Context management     | `ledgerflow/context_compaction.py`                                                    |
| Web request path       | `lambda/web_app.py`, `frontend/app.js`                                                |
| Durable workflow       | `cloudformation/stacks/05-workflow.yaml`                                              |

The first useful question when reading an agent codebase is: where can the
model make a choice, and where does ordinary application code make the choice
for it? In LedgerFlow, the model can help plan a search and describe a result.
It does not choose a tenant, bypass a tool policy, write financial records, or
declare a workflow successful.

## 1. Let the application own the workflow

An agent can be organized in two ways:

```text
Model-directed:      model -> tool -> model -> tool -> answer
Application-directed: stage -> model work -> validation -> next stage
```

LedgerFlow uses the second pattern. The workflow template defines durable
stages. Runtime code performs model-assisted work inside those stages. This
gives the system a fixed place to checkpoint, validate, retry, and audit each
operation.

Open the workflow template and look for the stage transitions in
`cloudformation/stacks/05-workflow.yaml`. Then follow the corresponding
runtime functions in `ledgerflow/cloud_agent.py` and `ledgerflow/reasoning.py`.
The model influences the content of the investigation, but it does not own the
workflow transition itself.

This is a useful tradeoff for investigations. The route through the evidence
can change from one incident to another, while the surrounding requirements
remain stable:

- the request must stay within the user's tenant;
- only approved read operations may run;
- evidence must be recorded before synthesis;
- the report must pass validation before publication; and
- a retry must resume from durable state.

## 2. Give the agent narrow tools

The tools are the agent's interface to business data. Compare these two
interfaces:

```text
Broad:  run arbitrary database queries
Narrow: retrieve invoices for an authorized customer
```

The narrow version is easier to review and test. Its inputs, permissions, and
result shape are explicit.

In this repository, `lambda/tool_handler.py` implements read-only operations
such as invoice, incident, deployment, log, and evidence retrieval. The tools
are exposed through AgentCore Gateway and configured in
`cloudformation/stacks/03-tools.yaml`.

There are two important checks. Gateway and policy restrict which capability is
available. The tool handler validates the tenant and identifiers again before
reading data. The second check is intentional. A backend handler should not
trust a user-supplied tenant or resource identifier merely because an upstream
component was expected to check it.

The same rule applies to prompts. A prompt can tell the model to use a tool
carefully. It cannot grant or remove AWS permissions. IAM, Gateway policy, and
backend validation are the enforceable controls.

## 3. Retrieve records and documents differently

The investigation needs two kinds of information.

### Exact records

Questions such as these need an authoritative lookup:

- Which invoices belong to the customer?
- Which payment attempt failed?
- Which deployment was active?
- Which workflow stages completed?

LedgerFlow stores operational records in DynamoDB. The Lambda tools apply the
tenant-scoped filters and return structured results.

### Technical guidance

Questions such as these need document retrieval:

- What does the retry runbook require?
- How should an idempotency key behave?
- Which deployment change could explain this error?

LedgerFlow stores searchable evidence in S3 Vectors. Vector similarity helps
with related wording. BM25 text search helps with exact identifiers, error
codes, and version strings. The retrieval path combines both.

This distinction matters in the final report. A runbook can describe expected
behavior. It cannot prove that a particular customer experienced that behavior.
The invoice and log records provide that incident-specific evidence.

## 4. Represent what the evidence actually says

The report should distinguish an observation from an explanation. For example:

| Type         | Statement                                                |
| ------------ | -------------------------------------------------------- |
| Fact         | Two invoices exist for the same renewal period.          |
| Relationship | A timeout was followed by a retry using a different key. |
| Hypothesis   | The changed retry key caused duplicate invoice creation. |

The implementation represents typed claims under `ledgerflow.evidence.v2`.
Look at `ledgerflow/evidence_reasoning.py` and the related model definitions to
see how claims and citations are carried through the workflow.

The validator checks that citations point to records in the authorized
evidence packet. That check prevents a report from citing a record that was
never retrieved, belongs to another tenant, or was invented by the model. It
does not prove that every hypothesis is correct. It proves that the report's
references are traceable, leaving the quality of the reasoning as a separate
evaluation question.

## 5. Keep memory, context, and state separate

These three terms are easy to blur together:

| Store            | What it is for                                       | What it must not replace                |
| ---------------- | ---------------------------------------------------- | --------------------------------------- |
| Working context  | Information shown to the model for the current stage | Current business records                |
| AgentCore Memory | Useful history across interactions                   | Current business records or checkpoints |
| Durable state    | Verified workflow progress and operation IDs         | Model conversation history              |

`ledgerflow/context_compaction.py` controls how evidence is reduced to fit the
working context. It preserves identifiers, constraints, required citations,
and typed claims. An optional Bedrock pass can summarize patterns in the
retained material, but it cannot add new evidence.

`ledgerflow/db.py` and the workflow resources store checkpoints, leases, and
operation records. These records answer questions such as “Did this stage
complete?” and “Has this report already been published?” A message in model
history cannot answer those questions reliably.

AgentCore Memory is useful for relevant historical context. It is not the
source of truth for current invoice state or workflow completion.

## 6. Make retries ordinary

An investigation can fail after a tool call, during a model request, or just
after a report is written. The system needs a recovery point outside the model.

The durable path is:

```text
start stage
    -> perform work
    -> validate result
    -> write checkpoint and operation ID
    -> advance workflow
```

Step Functions owns the state-machine execution. DynamoDB stores checkpoints,
leases, and operation records. Conditional writes prevent two workers from
advancing the same workflow at once. Idempotent operation IDs prevent a retry
from publishing a duplicate report after an uncertain failure.

The development console includes failure injection after a selected
checkpoint. Use it to verify the behavior rather than treating recovery as an
assumption: arm a failure for a workflow ID, run the investigation, and check
that the retry skips the completed stages.

## 7. Observe the work, not private reasoning

The final report is only one output. During an investigation, operators also
need to see:

- which workflow stage is active;
- which tools ran;
- which evidence identifiers were returned;
- which policy and validation checks ran;
- whether context compaction occurred; and
- whether the run resumed after a failure.

LedgerFlow records workflow and application events and sends service telemetry
to CloudWatch and AgentCore observability. The console shows a bounded
timeline and evidence trace. This provides useful operational detail without
claiming to expose private chain-of-thought.

When adding a new stage or tool, ask what an operator would need to diagnose a
bad result. Add structured events for that information instead of relying on a
large free-form log message.

## 8. Evaluate the result and the path

A good-looking report is not enough. Check at least these properties:

| Property      | Example check                                                       |
| ------------- | ------------------------------------------------------------------- |
| Authorization | Every record belongs to the authorized tenant.                      |
| Grounding     | Every citation references retrieved evidence.                       |
| Tool policy   | A read-only investigation performs no financial write.              |
| Workflow      | Required stages complete in the expected order.                     |
| Recovery      | A retry resumes from the last valid checkpoint.                     |
| Publication   | Repeating a completed operation does not create a duplicate report. |
| Explanation   | The conclusion accounts for the observed records.                   |

The first six are suitable for deterministic tests. The last requires semantic
judgment and may use a model-based evaluator. LedgerFlow runs deterministic
validation before publication, audits the persisted execution record afterward,
and includes an optional AgentCore online-evaluation configuration.

## 9. Follow the code in this order

For a practical code-reading session:

1. Read `lambda/web_app.py` to see how the console request enters the backend.
2. Read `cloudformation/stacks/05-workflow.yaml` to see the durable workflow.
3. Read `ledgerflow/cloud_agent.py` to see how Runtime executes investigation
   stages.
4. Read `ledgerflow/planner.py` and `ledgerflow/reasoning.py` to see where the
   model participates.
5. Read `lambda/tool_handler.py` and `ledgerflow/retrieval_policies.py` to see
   the tool boundary and tenant checks.
6. Read `ledgerflow/evidence_reasoning.py` to see typed claims and citations.
7. Read `ledgerflow/context_compaction.py` to see how context is bounded.
8. Read `ledgerflow/audit.py` and the tests to see post-run validation.

Run the checks while you read:

```bash
python3 -m pytest
python3 cloudformation/validate.py
node --check frontend/app.js
```

To run the deployed walkthrough, follow [`DEPLOYMENT.md`](DEPLOYMENT.md) and
then use the Investigation tab in the console. The short project overview is
in [`README.md`](README.md); the deployment manifest and orchestration model
are explained in [`CODE_DEPLOYMENT.md`](CODE_DEPLOYMENT.md).

## Further reading

- [Amazon Bedrock AgentCore overview](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/what-is-bedrock-agentcore.html)
- [AgentCore Runtime](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/agents-tools-runtime.html)
- [AgentCore Gateway](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway-building.html)
- [AgentCore Policy](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy.html)
- [AgentCore Memory](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/memory.html)
- [AgentCore Observability](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/observability-configure.html)
- [AgentCore Evaluations](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/create-evaluator.html)
- [Amazon S3 Vectors](https://docs.aws.amazon.com/AmazonS3/latest/userguide/s3-vectors.html)
- [S3 Vectors hybrid search](https://docs.aws.amazon.com/AmazonS3/latest/userguide/s3-vectors-hybrid-search.html)
