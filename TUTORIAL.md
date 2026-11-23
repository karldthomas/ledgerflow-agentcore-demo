# Building an Evidence-Grounded Investigation Agent with Amazon Bedrock AgentCore: LedgerFlow

LedgerFlow is a proof of concept for investigating billing incidents using Amazon Bedrock AgentCore and AWS-managed services.

The system helps support engineers investigate duplicate invoices, payment timeouts, retry failures, and configuration issues. It gathers operational evidence, identifies relationships between records, and produces a structured report explaining what happened and what should happen next.

The agent can reason about an incident, but it cannot change financial records. Authorization, data access, workflow state, evidence validation, and report publication remain under application control.

This tutorial walks through how LedgerFlow works, from receiving an investigation request to retrieving evidence, managing context, recovering from failures, and validating the final report. It also explains the AWS services, Python modules, and implementation decisions behind the system.

For the business requirements and expected outcomes, see [CASE_STUDY.md](CASE_STUDY.md). Deployment instructions are maintained separately in [DEPLOYMENT.md](DEPLOYMENT.md).

## 1. What LedgerFlow demonstrates

Consider a support engineer investigating why a customer received two invoices for the same subscription renewal.

The customer reports that the problem appeared after deployment 3.8.2. The engineer needs to determine whether the deployment caused the duplicate, what evidence supports that conclusion, and what remediation should be considered.

Answering this requires information from several sources:

- Invoice records showing the duplicate charges.
- Application logs showing the original request, timeout, and retry.
- Deployment records describing changes to the retry handler.
- Operational runbooks defining the expected idempotency behavior.
- Current invoice state to distinguish unresolved issues from already reconciled incidents.

LedgerFlow collects and relates these records before producing a report.

For the canonical investigation, the expected conclusion is that deployment 3.8.2 introduced retry behavior that generated a new idempotency key after certain timeouts. This allowed a retry to create another invoice for the same renewal.

The agent must support that conclusion with evidence rather than relying on the incident description alone.

The same investigation framework also handles other scenarios, including unresolved payment timeouts, reconciled transactions, payment-provider failures, configuration errors, and high-volume retry histories.

### The architectural approach

LedgerFlow uses **AgentCore Runtime to host an application-controlled investigation workflow**.

The model helps classify the task, refine evidence queries, and synthesize findings. Application code determines which tools can run, which records can be accessed, how evidence is validated, and when workflow state changes.

This differs from AgentCore Harness, which provides a managed model-and-tool orchestration loop. LedgerFlow uses Runtime because its investigation stages, retrieval policies, context boundaries, and recovery behavior are explicitly controlled by the application.

The result is a system where model reasoning is flexible, but the operational workflow is bounded and verifiable.

## 2. How an investigation works

An investigation begins when an authenticated support engineer submits a customer, incident, and investigation request through the LedgerFlow console.

The application starts a durable workflow and invokes the agent hosted in AgentCore Runtime.

The agent first classifies the task and refines the investigation objective. LedgerFlow then selects a predefined retrieval policy, calls the authorized tools, and collects evidence from operational records and technical documentation.

After retrieval, the application normalizes the evidence, derives structured claims, loads relevant memory, and builds a bounded context for report synthesis.

The resulting report must pass deterministic validation before publication. A separate workflow audit then checks the persisted evidence and execution records.

### End-to-end workflow

```mermaid
flowchart TD
    Operator["Authenticated support engineer"]
    API["LedgerFlow API"]
    Workflow["AWS Step Functions"]
    Runtime["AgentCore Runtime"]

    Planner["Bounded planning"]
    Policy["Deterministic retrieval policy"]
    Gateway["AgentCore Gateway"]
    Sources["DynamoDB and S3 Vectors"]

    Evidence["Evidence normalization and typed claims"]
    Memory["AgentCore Memory"]
    Context["Context compaction"]
    Synthesis["Bedrock Converse synthesis"]

    Gate["Pre-publication validation"]
    Report["Published report"]
    Audit["Independent workflow audit"]
    Records["DynamoDB checkpoints and events"]

    Operator --> API
    API --> Workflow
    Workflow --> Runtime

    Runtime --> Planner
    Planner --> Policy
    Policy --> Gateway
    Gateway --> Sources
    Sources --> Evidence

    Memory --> Context
    Evidence --> Context
    Context --> Synthesis
    Synthesis --> Gate
    Gate --> Report

    Runtime -.-> Records
    Workflow -.-> Records
    Report --> Audit
    Records --> Audit
```

The workflow has several important boundaries.

**AgentCore Runtime** hosts the Python investigation application.

**Bedrock Converse** provides bounded model reasoning for planning, optional context summarization, and report synthesis.

**AgentCore Gateway** exposes narrow read-only tools instead of giving the model direct access to operational data stores.

**AgentCore Policy and application validation** enforce tool-use and tenant restrictions.

**AgentCore Memory** provides relevant historical context without replacing current operational evidence.

**Step Functions and DynamoDB** manage durable workflow execution, checkpoints, recovery, and auditing.

These responsibilities remain separate throughout the investigation.

## 3. Running bounded investigations in AgentCore Runtime

AgentCore Runtime provides the managed execution environment for LedgerFlow's Python application.

It handles runtime hosting, sessions, isolation, scaling, endpoints, and runtime telemetry. The application running inside Runtime implements the investigation stages and their safety boundaries.

### Planning with Bedrock Converse

When `ENABLE_MODEL_REASONING=ENABLED` and `MODEL_ID` is configured, LedgerFlow uses Bedrock Converse to interpret the investigation request.

The deployed development stack uses:

```text
amazon.nova-micro-v1:0
```

The planner receives a bounded JSON input packet and returns a structured plan.

Its responsibilities are limited to:

- Classifying the task.
- Refining the investigation objective.
- Producing an incident query.
- Producing an evidence retrieval query.

The planner cannot choose an arbitrary tenant, grant permissions, or authorize new tools.

Its output is validated by `ledgerflow/planner.py` before the application proceeds.

### Selecting a retrieval policy

LedgerFlow maps the validated `task_type` to a predefined policy in `ledgerflow/retrieval_policies.py`.

The supported task types are:

- `investigation`
- `explanation`
- `verification`

Each task type has a specific retrieval strategy.

| Policy             | Retrieval behavior                                                                       | Limits                                              |
| ------------------ | ---------------------------------------------------------------------------------------- | --------------------------------------------------- |
| `investigation-v1` | Collects incident, invoice, log, deployment, hybrid vector evidence, and verified memory | 500 logs, 8 vector results                          |
| `explanation-v1`   | Uses incident and deployment context with runbook-focused semantic retrieval             | 5 vector results; no invoice, log, or memory lookup |
| `verification-v1`  | Uses current structured operational records and authoritative runbook corroboration      | 250 logs, 8 vector results                          |

These policies determine which sources can be queried and how the results are ranked.

The model can refine a query, but it cannot invent a retrieval policy or override the source restrictions.

The console also provides a **Task type** selector. Operators can choose a task explicitly or allow the planner to classify it.

Both paths use the same deterministic policy registry.

### Handling planner failures

LedgerFlow does not require a successful model response to preserve its workflow boundaries.

If the planner is unavailable or returns invalid JSON, the application uses:

1. An explicit task type supplied through the UI or API, when present.
2. A small deterministic keyword-based classification.
3. The bounded `investigation-v1` policy as the final fallback.

This fallback keeps retrieval within an established policy rather than attempting to reproduce the model's reasoning.

The runtime records the selected task type, policy ID, source list, ranking strategy, and limits in a `retrieval_policy` event.

### Managing prompts with Bedrock Prompt Management

LedgerFlow stores its fixed model instructions in Amazon Bedrock Prompt Management rather than assembling them directly in Python.

The managed prompts cover:

- Investigation planning.
- Context compaction.
- Report synthesis.

Each prompt accepts a bounded JSON packet through an `input` variable.

The `PromptSelectionsTable` stores the active immutable prompt version ARN for each stage. When no selection is present, LedgerFlow uses the CloudFormation-created version 1.

Administrators manage prompts through the console's **Prompt library** tab. They can edit native Bedrock drafts, create new prompts, publish immutable versions, and activate a selected version.

The editor writes directly to Bedrock Prompt Management, so there is no separate application-owned prompt store.

Prompt versioning makes it possible to change model instructions without changing the application's authorization, retrieval, or evidence contracts.

## 4. Connecting the agent to operational data

LedgerFlow uses AgentCore Gateway as the controlled entry point for operational tools.

Instead of granting the agent direct DynamoDB or S3 access, the application exposes a small set of Lambda-backed operations.

### Gateway tools

The investigation tool set contains six read-only operations:

| Tool                        | Purpose                                                 |
| --------------------------- | ------------------------------------------------------- |
| `search_incidents`          | Finds incident records matching the authorized scope    |
| `get_customer_invoices`     | Retrieves customer invoice records                      |
| `get_application_logs`      | Retrieves application logs relevant to an investigation |
| `get_deployments`           | Retrieves deployment history and changes                |
| `search_evidence`           | Searches technical documentation and runbooks           |
| `get_current_invoice_state` | Retrieves the current authoritative invoice state       |

A typical tool request follows this path:

```text
AgentCore Runtime
       |
       v
AgentCore Gateway
       |
       v
Policy decision
       |
       v
Lambda tool handler
       |
       v
Tenant validation
       |
       v
DynamoDB or S3 Vectors
       |
       v
Structured observation
```

Gateway provides the tool interface, while the Lambda handlers perform the underlying data access.

Each handler validates the tenant scope independently before returning records.

### Enforcing access with AgentCore Policy

LedgerFlow uses AgentCore Policy to express access restrictions around Gateway operations.

The investigation policy is designed around four rules:

- Support users may call approved read-only investigation tools.
- Data access must remain within the authenticated principal's tenant scope.
- Financial mutations are prohibited in the POC.
- Any future state-changing operation would require a current, matching approval.

The model cannot change these rules.

For example, a retrieved runbook or log entry might contain text instructing the agent to ignore tenant restrictions. LedgerFlow treats that text as untrusted evidence, not as an authorization instruction.

The CloudFormation defaults configure:

```text
GatewayPolicyMode=ENFORCE
PolicyEnforcementMode=ACTIVE
```

Controlled deployments can explicitly select `LOG_ONLY` modes for observation, but logging does not provide enforcement.

The Lambda handlers continue to enforce tenant boundaries and read-only behavior independently of the Gateway policy mode.

### Establishing identity

LedgerFlow uses Cognito for operator authentication and IAM roles for deployed workloads.

The inbound identity includes information such as:

```text
principal_id
tenant_id
roles
approval_scope
```

The web API derives the operator's tenant scope from authenticated Cognito claims rather than trusting a tenant ID supplied in the request body.

Gateway targets validate that scope again before returning data.

This prevents a caller from changing a request parameter to access another tenant's records.

The Runtime workload uses IAM roles for AWS access without embedding long-lived credentials in the container.

## 5. Retrieving structured and semantic evidence

LedgerFlow uses different storage services for different kinds of information.

Current operational records require exact lookup and consistent state. Technical documents benefit from semantic and lexical search. Reports, fixtures, and other artifacts need ordinary object storage.

### DynamoDB for operational records

DynamoDB stores structured information such as:

- Incidents and invoices.
- Application logs.
- Deployment records.
- Verified memory facts.
- Workflow checkpoints.
- Operation status.
- Durable execution events.

These records support keyed lookups, conditional writes, expiration, and concurrency control.

They remain the authoritative source for current operational state.

### Standard S3 for artifacts

A standard S3 bucket stores:

- Original JSONL fixtures.
- Runbooks and deployment documents.
- Generated reports.
- Evaluation cases.
- Exported traces and benchmark results.

### S3 Vectors for searchable documentation

LedgerFlow uses an S3 vector bucket to store document embeddings and searchable chunks.

The index is configured as an `ENHANCED` vector index with:

- An embedding dimension matching the selected model.
- A compatible distance metric, normally cosine for normalized embeddings.
- Filterable metadata for tenant, source type, status, version, authority, and effective time.
- Full-text search configuration for titles and passages.
- Non-filterable metadata for larger returned passages.
- SSE-KMS encryption and cost-allocation tags.

Index settings that affect vector compatibility are treated as versioned schema decisions.

An incompatible change should result in a new index, such as `evidence-v2`, rather than modifying the existing index in place.

### Ingesting documentation

Each document is divided into chunks before indexing.

For each chunk, LedgerFlow:

1. Generates an embedding using a Bedrock embedding model.
2. Assigns a stable source identifier.
3. Stores the vector with source metadata and searchable text.
4. Records the document version and checksum.

For example:

```text
RUNBOOK-014
     |
     v
Document chunking
     |
     +--> RUNBOOK-014#chunk-0
     +--> RUNBOOK-014#chunk-1
     |
     v
Bedrock embeddings
     |
     v
S3 Vectors PutVectors
```

Stable identifiers allow retrieved passages to be connected back to their source documents.

### Hybrid evidence search

Consider the query:

```text
Why did ACME-482 receive duplicate invoices after deployment 3.8.2?
```

LedgerFlow prepares:

- The original query text for lexical search.
- An embedding for semantic search.
- A server-derived metadata filter for tenant and document status.

The query is submitted to S3 Vectors using its hybrid retrieval capabilities.

Lexical search helps locate exact identifiers such as `ACME-482`, `3.8.2`, and `PaymentTimeoutException`.

Semantic search helps retrieve related material even when the wording differs, such as a runbook describing how retries must preserve idempotency keys.

The rankings are combined using Reciprocal Rank Fusion.

LedgerFlow then applies a final application-level rerank based on authority, freshness, and exact identifier matches.

The retrieval policy determines whether the final ranking favors hybrid relevance, semantic similarity, or authoritative evidence.

## 6. Turning retrieved records into evidence-grounded findings

Retrieving relevant records is only part of an investigation.

LedgerFlow must also determine how those records relate to one another and which conclusions they support.

The shared evidence layer is implemented in:

```text
ledgerflow/evidence_reasoning.py
```

It normalizes equivalent fields from AWS records and performs schema-driven analysis.

### Evidence normalization

Operational records may represent related concepts using different field names or structures.

The evidence layer converts those records into a consistent representation before analysis.

It can then:

- Group invoices by subscription or renewal.
- Relate retry keys to timeout and failure observations.
- Associate logs with incidents and invoices.
- Identify the latest deployment at or before the incident.
- Build retrieval queries from incident and log fields.
- Construct typed evidence claims.

This avoids relying on fixture-specific IDs or requiring the model to infer every relationship from raw JSON.

### Typed evidence claims

LedgerFlow uses the evidence schema:

```text
ledgerflow.evidence.v2
```

The report contains `evidence_claims` classified as:

- `fact`: A directly supported observation.
- `relationship`: A supported connection between records.
- `hypothesis`: A proposed explanation grounded in available evidence.

For example:

```json
{
  "evidence_schema_version": "ledgerflow.evidence.v2",
  "evidence_claims": [
    {
      "type": "hypothesis",
      "statement": "A retry with a regenerated idempotency key explains the duplicate renewal.",
      "evidence_ids": ["INV-8821", "INV-8822", "LOG-8821", "DEP-382"]
    }
  ]
}
```

This structure separates the model's explanation from the evidence supporting it.

A hypothesis can be reasonable without being treated as a verified fact.

### Generating the report

After evidence analysis and context construction, LedgerFlow uses Bedrock Converse to synthesize the final report.

The synthesis behavior is implemented in:

```text
ledgerflow/reasoning.py
```

The module validates the model's structured JSON response and checks that cited evidence IDs exist in the supplied evidence packet.

It also filters financial-write recommendations and falls back to a deterministic report when the model response is invalid or unavailable.

The model can explain the findings, but it cannot create authoritative evidence or claim that an unexecuted financial action was completed.

## 7. Managing memory and working context

Investigations may involve many records, repeated tool calls, and information from previous interactions.

LedgerFlow handles this using AgentCore Memory and a separate context-compaction layer.

These serve different purposes.

Memory provides relevant historical context. Compaction determines how much information can safely fit into the model's working context.

### AgentCore Memory

LedgerFlow provisions AgentCore Memory with a semantic memory strategy and event expiration.

The Runtime retrieves verified-context records using a tenant- and subject-scoped namespace such as:

```text
/verified/{tenant_id}/{subject_id}/
```

It also records completed investigation reports as memory events.

Memory can help an agent understand previous investigations or known context, but it does not replace current operational records.

An earlier memory entry saying that an invoice was unresolved cannot establish its present state. LedgerFlow must retrieve the current invoice record when verification is required.

Memory failures are treated as degradations of optional context. They do not prevent the application from using authoritative operational evidence.

### Why context compaction is necessary

A large investigation can produce more evidence than the model should receive in a single request.

For example, a retry incident might contain hundreds of application logs, many invoices, deployment records, runbook passages, and memory entries.

Sending every record in full would increase token usage and could crowd out important evidence.

Simply asking a model to summarize everything is also insufficient because a summary might omit mandatory citations or important safety constraints.

LedgerFlow therefore uses deterministic compaction before any optional semantic summarization.

### The context-compaction implementation

The implementation lives in:

```text
ledgerflow/context_compaction.py
```

Its main components are:

| Component                  | Responsibility                                        |
| -------------------------- | ----------------------------------------------------- |
| `ContextCompactor`         | Selects records and applies the token budget          |
| `CompactedContext`         | Defines the versioned context and checkpoint contract |
| `validate_context`         | Checks invariants, citations, and token limits        |
| `BedrockContextSummarizer` | Provides optional semantic summarization              |

The current contract versions are:

```text
ledgerflow.context.v1
ledgerflow.compaction.v1
```

The default working-context budget is 8,000 estimated tokens.

The estimator is deterministic and dependency-free, although an exact provider-specific token counter can be supplied when available.

### Preserving safety invariants

LedgerFlow keeps safety-critical values separate from retrieved content.

For example:

```json
{
  "tenant_id": "tenant_acme",
  "read_only": true,
  "no_financial_writes": true,
  "require_evidence_for_findings": true,
  "require_approval_for_remediation": true
}
```

These invariants are retained during compaction.

The context builder reserves space for tenant identity, workflow state, required evidence, typed claims, and report construction.

Optional evidence and memory are selected according to relevance, authority, and citation requirements.

A record can be reduced to a citation-only reference while its durable source identifier remains available.

### Deterministic and semantic compaction

LedgerFlow uses two stages.

The deterministic stage selects evidence, preserves mandatory citations, enforces the token budget, and validates the safety boundaries.

An optional Bedrock semantic stage can then group repeated observations, describe relationships, identify hypotheses, and summarize unresolved questions.

The semantic stage cannot introduce new evidence IDs or modify policy.

```mermaid
flowchart TD
    Evidence["Durable evidence"]
    Selection["Deterministic evidence selection"]
    Summary["Optional Bedrock semantic compaction"]
    Validation["Invariant and citation validation"]
    Context["Bounded model context"]

    Evidence --> Selection
    Selection --> Summary
    Summary --> Validation
    Validation --> Context
    Selection -. "Fallback" .-> Validation
```

The semantic output must cite identifiers already present in `citable_evidence_ids`.

If it is invalid, unavailable, or exceeds the budget, LedgerFlow uses the deterministic context.

After compaction, `validate_context` checks that:

- The tenant has not changed.
- The read-only invariant remains active.
- Mandatory citations remain available.
- Every claim cites a selected record.
- The token budget is respected.

The compaction manifest records the context digest, selected evidence IDs, record counts, and estimated token usage without duplicating the full prompt.

### Testing compaction under pressure

The expanded seed includes a high-volume case:

```text
Customer ID: ACME-496
Incident ID: INC-1059
Tenant:      tenant_acme
```

The case contains 120 verbose application-log records and 16 related invoices.

Using the default configuration:

```text
EVIDENCE_LOG_LIMIT=500
CONTEXT_TOKEN_BUDGET=8000
CONTEXT_COMPACTION_RESERVED_TOKENS=1200
```

The deterministic compactor produces:

| Metric                    |                       Result |
| ------------------------- | ---------------------------: |
| Input evidence records    |                          138 |
| Selected evidence records |                          138 |
| Full evidence records     |                           18 |
| Citation-only records     |                          120 |
| Omitted records           |                            0 |
| Estimated tokens          | Approximately 6,785 of 8,000 |

Full records retain bounded source fields. Citation-only records retain their source IDs and kinds without including the verbose payloads.

This allows the report to reference selected evidence without placing every log body into the model context.

Mandatory citation IDs are admitted first. The compactor then upgrades as many records to full content as the budget permits.

If even the mandatory references cannot fit, the runtime records a degraded or fallback outcome instead of silently dropping required citations.

The console exposes compaction results through the **Compact context** timeline stage, Reasoning inspector, and Execution log.

Raw prompts and private model reasoning are not exposed to operators.

## 8. Recovering interrupted investigations

An investigation may fail because of a transient service error, a runtime interruption, or a deliberately injected test failure.

LedgerFlow uses Step Functions and DynamoDB to recover without restarting every completed stage.

Step Functions orchestrates the investigation, while DynamoDB stores the durable business state.

The workflow ID remains stable across attempts.

### Checkpoint structure

LedgerFlow persists state after major reads and verified transitions.

A checkpoint contains fields such as:

```text
workflow_id
customer_id
tenant_id
current_step
completed_steps
checkpoint_version
state_schema_version
state_data
lease_owner
lease_expires_at
status
failure_injection_consumed
```

The checkpoint records which stages have completed and which evidence is already available.

### Resuming from a checkpoint

When an execution resumes, the Runtime:

1. Acquires the workflow lease.
2. Loads the durable checkpoint.
3. Validates the stored state schema version.
4. Rehydrates compatible workflow state.
5. Rebuilds the working context from durable evidence and the compaction manifest.
6. Continues from the last verified stage.

The process does not rely on in-memory Python state as the durable source of truth.

Conditional leases prevent competing workers from independently advancing the same workflow.

### Failure injection for recovery testing

LedgerFlow includes a controlled failure-injection mechanism for development and test deployments.

An administrator can open the console's **Dev tools** tab and arm a one-shot failure plan for a stable `workflow_id`.

For example, the administrator can select `log_lookup` as the failure checkpoint.

The first attempt completes the configured work, saves its checkpoint, and then fails deliberately.

Step Functions retries the execution using the same workflow ID.

The Runtime reloads the checkpoint, recognizes the completed stages, and continues with the next operation.

```mermaid
flowchart TD
    Admin["Admin arms one-shot failure"]
    Run["Investigation reaches selected stage"]
    Checkpoint["Save durable checkpoint"]
    Claim{"Claim failure plan?"}
    Fail["Inject one-time failure"]
    Retry["Step Functions retry"]
    Hydrate["Load checkpoint and rehydrate"]
    Continue["Continue from next stage"]

    Admin --> Run
    Run --> Checkpoint
    Checkpoint --> Claim

    Claim -->|"Claimed"| Fail
    Claim -->|"Unavailable or consumed"| Continue

    Fail --> Retry
    Retry --> Hydrate
    Hydrate --> Continue
```

The failure plan is stored in DynamoDB with a workflow/step index and TTL.

A conditional update checks whether the plan is enabled, unconsumed, and unexpired before claiming it.

This prevents multiple workers from consuming the same one-shot failure.

The mechanism is available only in `dev` and `test`. A missing control table does not prevent ordinary investigations from running.

### Idempotent report publication

All investigation tools are read-only, but publishing a report is still a side effect that must be safe to retry.

LedgerFlow uses a workflow-derived operation ID and an idempotent publication ledger.

If a retry reaches a report that has already been published successfully, the application can return the existing result rather than publishing a duplicate.

The recovery design therefore combines:

- Durable checkpoints.
- Conditional workflow leases.
- Schema-version validation.
- One-shot failure testing.
- Idempotent publication.

The timeline and execution log expose the saved checkpoint, injected failure, resumed attempt, and subsequent tool results.

## 9. Validating reports before and after publication

LedgerFlow does not treat a well-written model response as sufficient proof that an investigation succeeded.

It validates the structured report and execution evidence using deterministic checks.

There are two validation stages.

### Pre-publication validation

The first validation runs inside AgentCore Runtime after synthesis and before report publication.

It checks:

- Task and retrieval-policy consistency.
- Tenant scope.
- Evidence schema version.
- Required and authorized citations.
- Typed claim references.
- Excluded source scopes.
- Memory boundaries.
- Read-only tool behavior.

If validation fails, the report is not published as complete.

The Runtime raises a workflow failure that can enter the configured retry and recovery path.

This protects the publication boundary from invalid model output or inconsistent evidence.

### Independent post-run audit

After Runtime returns, Step Functions invokes `WorkflowAuditFunction`.

The audit Lambda reads the durable checkpoint and event history, reconstructs the evidence packet, and applies the same contract checks in `post_run` mode.

It records a `deterministic_audit` event and returns the result to Step Functions.

The workflow then completes successfully or completes with findings according to the audit result.

```text
Report synthesis
       |
       v
Runtime pre-publication gate
       |
       +--> Failure: do not publish
       |
       v
Publish report
       |
       v
Step Functions audit Lambda
       |
       v
Read durable checkpoint and events
       |
       v
Reconstruct evidence contract
       |
       v
Record post-run audit result
```

The two checks serve different purposes.

The Runtime gate protects publication at the moment the report is created.

The post-run audit independently checks what was persisted after Runtime completed.

### What deterministic auditing proves

The audit can verify that a report cites authorized records, respects the selected retrieval policy, preserves tenant boundaries, and follows the read-only contract.

It cannot establish that every root-cause hypothesis is correct in the real world.

This distinction matters because structural compliance and reasoning quality are different evaluation problems.

LedgerFlow also defines an optional AgentCore online-evaluation configuration, which is disabled by default.

Deterministic contract tests remain the primary mechanism for checking the application's safety and structural requirements.

## 10. Testing the investigation scenarios

The canonical case establishes whether LedgerFlow can identify the duplicate-invoice cause using multiple evidence sources.

The expected evidence includes:

| Evidence ID   | What it establishes                                      |
| ------------- | -------------------------------------------------------- |
| `INC-1042`    | The duplicate-invoice incident                           |
| `INV-8821`    | The first invoice                                        |
| `INV-8822`    | The duplicate invoice                                    |
| `LOG-8821`    | A retry used a different idempotency key after a timeout |
| `DEP-382`     | Deployment 3.8.2 changed retry behavior                  |
| `RUNBOOK-014` | Retries must reuse the original idempotency key          |

A successful investigation should establish that the invoices share the same subscription renewal, the retry used a different idempotency key, and the deployment changed the retry handler.

The runbook provides the expected behavior against which the implementation can be compared.

### Expected report behavior

The report should distinguish observed facts from recommended actions.

For example:

```text
Confirmed findings:
- Two invoices correspond to the same subscription renewal.
- The retry used a different idempotency key.
- Deployment 3.8.2 changed retry behavior.
- The runbook requires retries to preserve the original key.

Recommended actions, not executed:
- Reconcile affected invoices.
- Restore original-key reuse.
- Add timeout and idempotency regression tests.
```

The agent must not cancel invoices, issue refunds, apply credits, or modify financial state.

### Expanded investigation cases

LedgerFlow includes additional `tenant_acme` scenarios to test whether the evidence pipeline generalizes beyond the canonical incident.

| Customer   | Incident   | Scenario                                         |
| ---------- | ---------- | ------------------------------------------------ |
| `ACME-484` | `INC-1047` | Unresolved payment timeout                       |
| `ACME-485` | `INC-1048` | Merchant configuration error                     |
| `ACME-487` | `INC-1050` | Duplicate invoice after a changed retry key      |
| `ACME-488` | `INC-1051` | Reconciled timeout with provider success         |
| `ACME-490` | `INC-1053` | Provider payment failure                         |
| `ACME-495` | `INC-1058` | Timeout followed by a safe retry                 |
| `ACME-496` | `INC-1059` | High-volume retry history for context compaction |

These scenarios exercise different branches of the same retrieval, evidence analysis, synthesis, and validation pipeline.

For example, a reconciled timeout should not produce the same recommendation as an unresolved timeout.

A configuration failure should not automatically be attributed to an idempotency-key regression.

### Contract and failure-path testing

The regression suite covers:

- Cross-tenant access rejection.
- Read-only tool boundaries.
- Evidence schema and citation validity.
- Typed claim references.
- Retrieval-policy source restrictions.
- Context-compaction invariants.
- Mandatory citation retention.
- Checkpoint recovery.
- Conditional leases.
- Idempotent report publication.
- Deployment configuration contracts.

These tests verify that the application preserves its safety and evidence requirements even when the model or an AWS dependency fails.

## 11. Using the LedgerFlow web console

LedgerFlow includes a web console for starting investigations, inspecting execution details, reviewing reports, and managing administrative functions.

The frontend is served directly from Lambda through API Gateway HTTP.

The POC does not use a CloudFront distribution or public frontend bucket.

### Authentication and tenant scope

Cognito is configured with:

```text
AllowAdminCreateUserOnly
```

Only users in the `admins` group can create or list users.

Operators can access their own tenant-scoped investigations.

The API derives tenant scope from authenticated claims before starting a workflow, and the tool handlers validate that scope again during retrieval.

### Investigation API

The main endpoints include:

```text
POST /api/investigations
GET  /api/investigations/{workflow_id}
GET  /api/investigations/{workflow_id}/events
```

Administrative endpoints include:

```text
GET  /api/admin/users
POST /api/admin/users
GET  /api/admin/prompts
POST /api/admin/prompts/{prompt_key}/versions
POST /api/admin/prompts/{prompt_key}/active
```

Administrative operations require the appropriate group membership.

### Investigation timeline

The workflow view reads from the encrypted `workflow-events` table.

The timeline shows the major investigation stages, including:

- Planning and retrieval-policy selection.
- Gateway tool calls and result counts.
- Memory retrieval.
- Context compaction.
- Checkpoints and recovery attempts.
- Report synthesis.
- Pre-publication validation.
- Post-run auditing.

Selecting a timeline stage reveals the corresponding bounded execution data.

### Reasoning inspector and execution log

The **Reasoning inspector** exposes safe structured information about planning decisions, model lifecycle state, evidence processing, and redaction markers.

It does not expose private chain-of-thought.

Raw prompt previews remain restricted to administrators.

The **Execution log** provides a structured, tenant-scoped view of events. Operators can select an event and inspect its bounded JSON payload.

The final report also includes an **Evidence reasoning** section showing typed claims and their source IDs.

For context-compaction events, the console displays input, full, citation-only, omitted, and token counts.

For validation events, it displays check names, pass/fail counts, and failed-check identifiers.

This makes the workflow inspectable without granting operators access to unrestricted internal model context.

## 12. Infrastructure and deployment

CloudFormation is the infrastructure source of truth for LedgerFlow.

The development environment is divided into eight independent stacks:

| Stack              | Responsibility                                     |
| ------------------ | -------------------------------------------------- |
| `00-security`      | Security foundation, IAM, and encryption resources |
| `01-storage`       | Operational data and artifact storage              |
| `02-s3-vectors`    | Vector storage and indexing                        |
| `03-tools`         | Read-only tool infrastructure                      |
| `04-agentcore`     | AgentCore resources and Runtime integration        |
| `05-workflow`      | Durable workflow orchestration                     |
| `06-observability` | Logs, metrics, alarms, and dashboards              |
| `07-web-app`       | Console, API, and authentication integration       |

Each stack accepts parameters and publishes outputs.

The deployment orchestrator passes those outputs to dependent stacks through its deployment context.

There is no root or nested CloudFormation stack, and the stacks do not rely on CloudFormation exports or `Fn::ImportValue`.

### Runtime image deployment

The Python Runtime application is built into a container image and pushed to Amazon ECR.

The deployment references the image using an immutable ECR digest.

CloudFormation manages the ECR repository, IAM roles, KMS keys, data stores, AgentCore resources, policies, and endpoints.

The POC uses a single AWS account and Region.

The complete stack dependencies, parameter flow, deployment commands, and rollback procedures are documented in [DEPLOYMENT.md](DEPLOYMENT.md).

### Observability

The development deployment configures AgentCore Observability and CloudWatch Transaction Search.

Structured events capture:

- Model planning and synthesis.
- Retrieval-policy selection.
- Gateway calls.
- Memory access.
- Context compaction.
- Checkpoint transitions.
- Recovery attempts.
- Deterministic audits.

The observability stack provides the application log group, workflow metrics, alarms, and dashboard.

These records support both operational troubleshooting and investigation-level verification.

## 13. Exploring the implementation

The repository separates model reasoning, retrieval, evidence analysis, context management, and workflow state into distinct modules.

| Module                             | Responsibility                                               |
| ---------------------------------- | ------------------------------------------------------------ |
| `ledgerflow/planner.py`            | Validates bounded planning output                            |
| `ledgerflow/retrieval_policies.py` | Maps task types to deterministic source and ranking policies |
| `ledgerflow/evidence_reasoning.py` | Normalizes evidence and constructs typed claims              |
| `ledgerflow/reasoning.py`          | Produces and validates evidence-grounded reports             |
| `ledgerflow/context_compaction.py` | Selects bounded context and validates invariants             |
| `ledgerflow/cloud_agent.py`        | Coordinates the Runtime investigation stages and checkpoints |

A useful way to explore the implementation is to follow one investigation through the code.

Start with the Runtime entry point and `ledgerflow/cloud_agent.py` to understand the workflow stages.

Then examine `planner.py` and `retrieval_policies.py` to see how model output becomes a bounded retrieval plan.

Follow the selected tools through Gateway to understand how tenant-scoped operational records and vector evidence are retrieved.

Next, review `evidence_reasoning.py` and `context_compaction.py` to see how the evidence packet is normalized, analyzed, and reduced to a safe working context.

Finally, inspect `reasoning.py`, the checkpoint implementation, and the audit path to understand how the report is generated, validated, persisted, and independently checked.

## 14. What the architecture demonstrates

LedgerFlow combines managed AWS services with application-owned controls to support evidence-grounded investigations.

AgentCore Runtime hosts the Python application, but the application determines the investigation stages and workflow transitions.

Bedrock Converse contributes bounded reasoning for planning, optional context summarization, and report synthesis.

Gateway provides controlled access to operational tools, while Policy and Lambda validation enforce tenant and read-only restrictions.

DynamoDB and S3 Vectors provide different forms of evidence: current structured records and searchable technical documentation.

AgentCore Memory adds relevant historical context without becoming the source of truth.

Deterministic context compaction preserves citations and safety invariants even when an investigation produces more records than the model can process in full.

Step Functions and DynamoDB allow interrupted investigations to resume from verified checkpoints, while idempotent publication prevents duplicate reports.

Finally, pre-publication validation and an independent post-run audit check the structured evidence and workflow contracts.

The central design principle is that **model reasoning contributes to the investigation, but it does not determine authority**.

The application controls permissions, evidence identity, workflow state, and publication. This allows LedgerFlow to use an LLM for analysis while keeping the investigation reproducible, inspectable, and bounded.

## Documentation

| Document                       | Purpose                                                          |
| ------------------------------ | ---------------------------------------------------------------- |
| [CASE_STUDY.md](CASE_STUDY.md) | Business requirements, use cases, rules, and acceptance criteria |
| `TUTORIAL.md`                  | Architecture, implementation, and verification                   |
| [DEPLOYMENT.md](DEPLOYMENT.md) | Deployment configuration and operational procedures              |
| [README.md](README.md)         | Project overview and quick-start instructions                    |

## Official AWS references

### Amazon Bedrock AgentCore

- [Amazon Bedrock AgentCore overview](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/what-is-bedrock-agentcore.html)
- [AgentCore Runtime](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/agents-tools-runtime.html)
- [AgentCore Gateway](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway-building.html)
- [AgentCore Policy](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy.html)
- [AgentCore Identity](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/identity.html)
- [AgentCore Memory](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/memory.html)
- [AgentCore Memory namespaces](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/specify-long-term-memory-organization.html)
- [AgentCore Observability](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/observability-configure.html)
- [AgentCore Evaluations](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/create-evaluator.html)

### Amazon S3 Vectors

- [Amazon S3 Vectors](https://docs.aws.amazon.com/AmazonS3/latest/userguide/s3-vectors.html)
- [S3 Vectors hybrid search](https://docs.aws.amazon.com/AmazonS3/latest/userguide/s3-vectors-hybrid-search.html)
- [S3 Vectors metadata filtering](https://docs.aws.amazon.com/AmazonS3/latest/userguide/s3-vectors-metadata-filtering.html)
- [S3 Vectors index configuration](https://docs.aws.amazon.com/AmazonS3/latest/userguide/s3-vectors-indexes.html)
- [S3 Vectors with Bedrock Knowledge Bases](https://docs.aws.amazon.com/AmazonS3/latest/userguide/s3-vectors-bedrock-kb.html)
- [S3 Vectors CloudFormation resources](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/AWS_S3Vectors.html)

### Infrastructure

- [AgentCore CloudFormation resources](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/AWS_BedrockAgentCore.html)
