# Designing Reliable AI Agents with Amazon Bedrock AgentCore: Lessons from LedgerFlow

AI agents can do more than generate responses. They can investigate problems, retrieve information, use tools, maintain context, and propose actions based on evidence.

As agents become more capable, however, a fundamental architectural question emerges: how much responsibility should be delegated to the model, and how much should remain under deterministic application control?

This question becomes particularly important in business systems where an incorrect conclusion, unauthorized data access, or unintended action can have financial consequences.

LedgerFlow is a proof of concept that explores these challenges using Amazon Bedrock AgentCore. It investigates billing incidents by combining language-model reasoning with structured operational data, semantic retrieval, controlled tools, persistent memory, and durable workflows.

The purpose of this tutorial is to explain the architectural concepts behind reliable agents and show how LedgerFlow demonstrates them.

## 1. From language models to agent systems

A language model receives input and generates output. On its own, it does not necessarily have access to current business data, the ability to call external systems, or a reliable way to preserve workflow state.

An agent system extends the model with capabilities such as:

- **Reasoning:** Interpreting a goal and determining what information is needed.
- **Tool use:** Interacting with external systems to retrieve information or perform operations.
- **Retrieval:** Finding relevant information outside the model's training data.
- **Memory:** Retaining useful context across interactions.
- **Orchestration:** Coordinating the steps required to complete a task.
- **Evaluation:** Checking whether the agent's behavior and outputs satisfy expectations.

These capabilities turn a model into part of a larger software system.

The distinction matters because a model's ability to generate plausible text is different from a system's ability to produce reliable operational results.

### The LedgerFlow example

Suppose a support engineer asks:

> Why did a customer receive duplicate invoices after a deployment?

A language model might explain common causes of duplicate invoices, such as retry failures or incorrect idempotency handling.

That explanation could be technically reasonable without establishing what actually happened.

An agent needs to investigate the specific incident.

It may need to retrieve the invoices, examine payment-processing logs, identify the relevant deployment, and compare the observed behavior with an operational runbook.

The answer should emerge from those records.

LedgerFlow demonstrates this distinction by treating the model as a reasoning component within an evidence-driven investigation system.

## 2. Agent orchestration: who controls the workflow?

One of the first architectural decisions in an agent system is how the model interacts with tools and how the overall task progresses.

There are two broad approaches.

### Model-directed orchestration

In a model-directed system, the model decides which tool to call, interprets the result, and determines what to do next.

The process may look like this:

```text
User objective
      |
      v
Model reasoning
      |
      v
Select tool
      |
      v
Execute tool
      |
      v
Observe result
      |
      +----> Continue reasoning
      |
      v
Final response
```

This approach is flexible.

The agent can adapt its investigation based on new observations without every possible sequence being predefined.

However, it also requires controls around tool permissions, execution limits, stopping conditions, and the validity of actions.

Amazon Bedrock AgentCore Harness supports managed agent-loop execution for this style of orchestration.

### Application-directed orchestration

In an application-directed system, software defines the workflow stages while the model performs reasoning within selected stages.

For example:

```text
Interpret request
      |
      v
Select permitted evidence sources
      |
      v
Retrieve evidence
      |
      v
Analyze relationships
      |
      v
Generate explanation
      |
      v
Validate result
```

The model can influence the content of the investigation without controlling every transition.

This approach is useful when the process has strict requirements around data access, auditing, recovery, or output validation.

### How LedgerFlow demonstrates the concept

LedgerFlow uses AgentCore Runtime to host an application-directed investigation.

The model can classify an investigation, refine search queries, and explain evidence.

The application determines which retrieval strategies are available, which tools can run, and what must be validated before a report is accepted.

The important lesson is that **agent autonomy is an architectural choice, not an inherent property of using a language model**.

Different applications require different levels of autonomy.

## 3. Bounded autonomy and the principle of least authority

An autonomous agent can make decisions, but those decisions should not automatically carry operational authority.

This leads to the principle of **bounded autonomy**: give the model freedom to reason within a defined scope, while keeping sensitive permissions and consequential actions outside its control.

The related security principle is least privilege, which grants a component only the permissions required to perform its task.

For AI agents, it is useful to distinguish three forms of authority:

| Authority           | Meaning                                                      |
| ------------------- | ------------------------------------------------------------ |
| Reasoning authority | The ability to interpret information and propose conclusions |
| Tool authority      | The ability to access specific external capabilities         |
| Action authority    | The ability to change business or operational state          |

An agent may need reasoning authority and limited tool authority without requiring action authority.

### Why prompts are not security controls

A system prompt can instruct an agent not to perform unauthorized actions.

That instruction is useful for shaping behavior, but it is not equivalent to an enforceable permission boundary.

Models can misunderstand instructions, encounter conflicting context, or process malicious instructions embedded in retrieved material.

Therefore, authorization should be enforced by systems outside the model.

### How LedgerFlow demonstrates the concept

LedgerFlow's agent can retrieve invoice records, logs, deployment history, and technical documentation.

It cannot modify invoices, issue refunds, or change payment state.

Amazon Bedrock AgentCore Gateway exposes a narrow tool interface, while AgentCore Policy and backend validation enforce access restrictions.

The model may recommend reconciling an invoice, but the recommendation does not authorize the operation.

This creates a clear separation between **deciding what should happen** and **having permission to make it happen**.

## 4. Tools as controlled capabilities

Tool use is one of the defining features of an agent.

A tool connects model reasoning to an external capability, such as searching records, querying an API, or executing a business operation.

However, the design of the tool interface strongly influences the safety and reliability of the agent.

### Broad versus narrow tools

Consider two possible interfaces.

A broad tool might allow the agent to execute arbitrary database queries.

A narrow tool might allow it to retrieve invoices belonging to an authorized customer.

Both provide access to data, but their risk profiles are very different.

Narrow tools make it easier to enforce input validation, authorization, resource limits, and predictable output structures.

They also make the agent's available capabilities easier to understand.

### AgentCore Gateway

AgentCore Gateway provides a managed interface for exposing external capabilities as agent tools.

The gateway acts as an integration boundary between the agent and the systems it needs to access.

This allows tool discovery and invocation to be separated from the implementation of the underlying services.

### How LedgerFlow demonstrates the concept

LedgerFlow exposes read-only tools for specific investigation operations, such as retrieving invoices, examining application logs, and searching documentation.

The agent requests information through those tools rather than accessing the underlying databases directly.

Each tool applies its own input and tenant validation.

This illustrates a general principle:

**An agent should interact with business systems through explicit capabilities, not unrestricted infrastructure access.**

## 5. Identity, authorization, and trust boundaries

Agents often operate on behalf of users.

That creates two distinct identity questions:

1. Who is requesting the task?
2. What is the agent allowed to access while performing it?

These questions should not be answered by the model.

### Authentication versus authorization

Authentication establishes identity.

Authorization determines which resources and operations that identity may access.

For example, a support engineer may be authenticated successfully but authorized to investigate only customers within a particular tenant.

The agent should inherit that restriction.

A user-provided customer identifier must not be sufficient to expand access.

### Defense in depth

A robust architecture applies authorization at more than one boundary.

An API can validate the user's tenant scope before starting an investigation.

A tool gateway can enforce tool-access policy.

The backend handling the request can independently validate the tenant and resource identifiers.

These checks reduce dependence on any single control.

### How LedgerFlow demonstrates the concept

LedgerFlow uses Cognito to authenticate operators and derive their tenant context.

Its tool-access boundary uses AgentCore Gateway and Policy, with additional validation inside the tool handlers.

The Runtime workload uses IAM roles for AWS access.

The model does not choose the authenticated tenant or grant itself additional permissions.

The broader lesson is that **identity and authorization belong to the execution environment, not to the model's reasoning process**.

## 6. Retrieval-augmented generation: grounding models in external knowledge

Language models have limitations when answering questions about current or private information.

Their training data may be outdated, incomplete, or unrelated to the specific incident.

Retrieval-augmented generation, or RAG, addresses this by supplying relevant external information as part of the model's working context.

A basic RAG workflow looks like this:

```text
Question
   |
   v
Retrieve relevant information
   |
   v
Add information to model context
   |
   v
Generate grounded response
```

The quality of the response depends heavily on what was retrieved.

### Structured retrieval versus semantic retrieval

Not all information should be retrieved in the same way.

Structured retrieval is appropriate when the system needs exact records.

For example, determining whether an invoice has been paid requires querying the authoritative invoice state.

Semantic retrieval is appropriate when the system needs conceptually relevant information.

For example, a runbook describing safe payment retries may be relevant even if it does not mention the customer's invoice number.

### Hybrid search

Hybrid retrieval combines lexical matching and semantic similarity.

Lexical search is effective for exact identifiers, error codes, deployment versions, and technical terms.

Semantic search is effective for related concepts expressed using different language.

Combining them helps an agent retrieve both precise operational references and broader technical guidance.

### How LedgerFlow demonstrates the concept

LedgerFlow uses DynamoDB for exact operational records and Amazon S3 Vectors for searchable technical documentation.

For a duplicate-invoice investigation, structured retrieval provides the invoices and application logs.

Hybrid retrieval helps locate the runbook explaining how idempotency keys should behave during retries.

The model receives both the observed behavior and the expected behavior.

This makes it possible to produce an explanation grounded in the specific incident rather than a generic description of billing failures.

## 7. Evidence grounding and epistemic discipline

Retrieval alone does not guarantee a reliable answer.

An agent may retrieve correct records but draw an unsupported conclusion from them.

A stronger design distinguishes what is observed, what relationships are supported, and what remains a hypothesis.

This is a form of **epistemic discipline**: representing not only what the system concludes, but also the evidentiary status of that conclusion.

### Facts, relationships, and hypotheses

Consider a duplicate-invoice investigation.

A fact might be that two invoices share the same subscription renewal.

A relationship might be that a retry occurred after a payment timeout and used a different idempotency key.

A hypothesis might be that a deployment regression caused the retry behavior responsible for the duplicate.

These statements are related, but they are not equivalent.

Treating all three as confirmed facts would overstate the available evidence.

### Provenance and citations

Evidence provenance describes where information came from.

A grounded claim should reference identifiable source records.

Those references make it possible to inspect the supporting evidence and detect unsupported or fabricated citations.

### How LedgerFlow demonstrates the concept

LedgerFlow represents evidence claims using a structured schema with `fact`, `relationship`, and `hypothesis` types.

Each claim includes source identifiers.

The application checks that the cited records were actually retrieved and belong to the authorized evidence set.

The model can propose an explanation, but it cannot manufacture authoritative evidence.

This principle is particularly important in financial, medical, security, and operational settings where plausible language should not be mistaken for verified truth.

## 8. Memory: what an agent should remember

Memory allows an agent to retain useful information beyond a single interaction.

Without memory, every investigation may need to reconstruct context that was already established.

However, persistent memory creates its own risks.

Historical information can become stale, incorrect, or irrelevant. It may also belong to a different user, tenant, or task.

### Different forms of state

Agent systems often need to distinguish three concepts:

| Concept             | Purpose                                           |
| ------------------- | ------------------------------------------------- |
| Working context     | Information currently available to the model      |
| Long-term memory    | Relevant information retained across interactions |
| Authoritative state | Current records maintained by the business system |

These should not be interchangeable.

A memory entry saying that an invoice was unresolved yesterday does not prove that it remains unresolved today.

Likewise, a model's working context should not determine whether a workflow step was durably completed.

### AgentCore Memory

AgentCore Memory provides managed capabilities for retaining and retrieving context across interactions.

Memory can help an agent recognize recurring patterns, recall prior investigations, and preserve relevant background information.

### How LedgerFlow demonstrates the concept

LedgerFlow stores and retrieves memory within tenant- and subject-scoped namespaces.

Completed investigations can contribute useful historical context.

Current invoice records and workflow checkpoints remain authoritative in their respective data stores.

If memory is unavailable, the agent can continue investigating using current operational evidence.

This illustrates the principle that **memory should enrich reasoning without replacing the source of truth**.

## 9. Context engineering: managing the model's limited attention

A model can process only a bounded amount of input at once.

Even when a model supports a large context window, supplying every available record may be expensive, slow, and counterproductive.

Context engineering is the process of selecting, structuring, and preserving the information that the model needs for a particular task.

It is broader than prompt writing.

It includes deciding which evidence to retrieve, how to represent it, what to omit, and which constraints must remain visible.

### The problem with naive summarization

Suppose an investigation produces hundreds of log records.

A model-generated summary may reduce the text substantially.

But it may also omit an important citation, lose an unresolved question, or accidentally turn a hypothesis into a fact.

For safety-critical workflows, compression should preserve explicit invariants.

### Deterministic and semantic compaction

A useful approach combines two stages.

**Deterministic compaction** selects information according to explicit rules, preserving mandatory evidence, source identifiers, and safety constraints.

**Semantic compaction** uses a model to summarize patterns, relationships, and repeated observations.

The semantic output is then validated against the deterministic boundary.

```text
Collected evidence
       |
       v
Deterministic selection
       |
       v
Optional semantic summarization
       |
       v
Invariant validation
       |
       v
Bounded working context
```

### How LedgerFlow demonstrates the concept

LedgerFlow's context compactor preserves tenant identity, read-only constraints, workflow state, required citations, and typed claims.

Verbose evidence can be reduced to citation-only references while retaining its source identity.

In a high-volume retry scenario, LedgerFlow processes 138 evidence records under an 8,000-token working-context budget.

It retains 18 records in full and 120 as citation-only references, without omitting any selected evidence identifiers.

An optional Bedrock summarization pass can describe patterns in the retained records, but it cannot introduce new evidence or alter safety constraints.

This demonstrates that context compaction is a controlled information-management problem, not simply a request to make text shorter.

## 10. Durable agents: separating reasoning from workflow state

Agent workflows may run for multiple steps, call several external services, and encounter transient failures.

A reliable system must be able to resume without losing completed work or repeating side effects incorrectly.

This is the problem of durable execution.

### Why conversation history is not enough

A model's conversation history may describe what has happened, but it should not be the authoritative record of workflow completion.

For example, a message saying that invoice records were retrieved does not establish whether those records were persisted or whether the corresponding stage completed successfully.

Durable workflow state should be maintained outside the model.

### Checkpointing and recovery

A checkpoint records the verified progress of a workflow.

When an execution is interrupted, the application can load the last checkpoint and resume from the appropriate stage.

This requires careful handling of concurrency, schema compatibility, and repeated operations.

### Idempotency

An operation is idempotent when repeating it does not produce additional unintended effects.

This is particularly important when retries occur after uncertain failures.

An agent may finish generating a report just before the connection fails. If the workflow retries, it should not publish a second report unnecessarily.

### How LedgerFlow demonstrates the concept

LedgerFlow uses AWS Step Functions to orchestrate investigations and DynamoDB to store durable checkpoints.

Conditional leases prevent competing workers from independently advancing the same workflow.

Report publication uses an idempotent operation identifier.

The POC also includes a controlled failure-injection exercise that interrupts an investigation after a checkpoint and verifies that the retry resumes from persisted state.

The broader principle is that **agent reasoning may be probabilistic, but workflow recovery and side-effect handling should follow explicit software contracts**.

## 11. Observability: understanding what the agent actually did

Traditional software observability focuses on logs, metrics, and traces.

Agent systems need those capabilities, but they also introduce new questions.

Which tools did the agent call?

What evidence did it retrieve?

Which retrieval strategy was used?

Did the model produce valid structured output?

Was context compacted?

Did a workflow resume after failure?

A final response cannot answer all of these questions.

### Agent observability

Agent observability combines infrastructure telemetry with application-level events describing reasoning stages, tool use, evidence processing, and workflow transitions.

The objective is to make execution inspectable and diagnosable.

This does not require exposing private chain-of-thought.

Structured records of tool calls, policy selections, citations, model lifecycle events, and validation results are more useful for operational auditing than unrestricted internal reasoning text.

### How LedgerFlow demonstrates the concept

LedgerFlow combines AgentCore and CloudWatch telemetry with structured investigation events.

Its console presents an execution timeline, a safe Reasoning inspector, and an event log.

Operators can see which tools ran, how many records were returned, whether context compaction occurred, and whether the report passed validation.

The system exposes evidence identifiers and bounded execution metadata without revealing raw prompts or private model reasoning.

This illustrates an important distinction: **observability should explain the system's actions and evidence, not claim to expose every internal step of model cognition**.

## 12. Evaluation: measuring more than answer quality

Evaluating an agent is more complicated than evaluating a single model response.

A report might be well written but based on unauthorized evidence.

An investigation might reach the correct conclusion while violating a tool-use restriction.

A workflow might produce a valid report but fail to recover safely after interruption.

Reliable evaluation must therefore consider both the result and the process.

### Different dimensions of evaluation

| Dimension               | Question                                         |
| ----------------------- | ------------------------------------------------ |
| Answer quality          | Is the conclusion accurate and useful?           |
| Evidence grounding      | Are claims supported by valid source records?    |
| Policy compliance       | Did the agent remain within its permissions?     |
| Workflow correctness    | Were the required stages completed correctly?    |
| Recovery behavior       | Can the system resume safely after interruption? |
| Operational performance | What were the latency, cost, and resource usage? |

No single metric captures all of these dimensions.

### Deterministic evaluation

Some properties can be checked without another language model.

For example:

- Every citation must reference a retrieved record.
- Records must belong to the authorized tenant.
- A verification task must respect its source restrictions.
- A read-only investigation must not perform financial writes.
- Report publication must satisfy the required schema.

These are contract checks.

### Model-based evaluation

Other properties require semantic judgment.

For example, an evaluator may need to assess whether the explanation adequately accounts for the observed failure or whether the proposed remediation addresses the likely cause.

Amazon Bedrock AgentCore Evaluations provides capabilities for assessing agent sessions and quality signals.

### How LedgerFlow demonstrates the concept

LedgerFlow uses two deterministic validation stages.

The first runs before report publication and checks whether the report satisfies its evidence and policy contracts.

The second runs independently after Runtime returns. It reconstructs the evidence packet from persisted workflow records and checks the result again.

The POC also defines an optional AgentCore online-evaluation configuration.

The key distinction is that deterministic checks can prove compliance with explicit contracts, while evaluating the correctness of a hypothesis requires additional judgment.

A valid citation proves that a source was referenced. It does not, by itself, prove that the conclusion drawn from that source is correct.

## 13. Putting the principles together

LedgerFlow's duplicate-invoice investigation brings these concepts into a single workflow.

A support engineer submits a question about an unexpected duplicate invoice.

The authenticated identity establishes the tenant boundary.

AgentCore Runtime hosts the investigation application.

The model interprets the request, while deterministic policy selects the permitted retrieval strategy.

AgentCore Gateway provides access to narrow read-only tools, and Policy and backend validation enforce the access restrictions.

DynamoDB supplies the operational records. S3 Vectors retrieves relevant technical guidance.

The evidence layer identifies facts and relationships, then constructs citable claims.

AgentCore Memory contributes relevant historical context.

Context compaction selects the information needed for synthesis while preserving mandatory citations and safety constraints.

The model produces a structured explanation.

Deterministic validation checks the report before publication, and an independent audit checks the persisted execution record afterward.

Step Functions and DynamoDB ensure that the workflow can recover from interruption without losing verified progress.

Each component addresses a different failure mode.

| Architectural concern | Mechanism                       | LedgerFlow demonstration                                            |
| --------------------- | ------------------------------- | ------------------------------------------------------------------- |
| Model autonomy        | Bounded reasoning               | The model plans and explains within predefined workflow stages      |
| Tool access           | Capability-based interfaces     | Gateway exposes narrow read-only operations                         |
| Authorization         | Policy and identity             | Tenant restrictions are enforced outside the model                  |
| Knowledge access      | Structured and hybrid retrieval | Operational records are combined with technical runbooks            |
| Grounding             | Evidence provenance             | Claims reference validated source IDs                               |
| Continuity            | Managed memory                  | Historical context remains separate from current state              |
| Context limits        | Controlled compaction           | Required evidence and invariants survive compression                |
| Reliability           | Durable execution               | Checkpoints and idempotency support safe retries                    |
| Transparency          | Structured observability        | Operators inspect tool calls, evidence, and workflow events         |
| Trustworthiness       | Layered evaluation              | Reports and persisted execution records are independently validated |

## Conclusion

Reliable AI agents require more than capable language models.

They need clear boundaries between reasoning and authority, controlled access to tools, trustworthy evidence, managed context, durable execution, and independent evaluation.

Amazon Bedrock AgentCore provides managed components that support these requirements, including Runtime, Gateway, Policy, Identity, Memory, Observability, and Evaluations.

LedgerFlow demonstrates how these capabilities can be combined with application-owned controls in a financial investigation workflow.

The broader architectural lesson is that an agent does not need unrestricted autonomy to be useful.

A model can interpret ambiguous requests, discover relevant information, and explain complex evidence while deterministic systems remain responsible for permissions, state, side effects, and verification.

This separation makes it possible to build agent systems that are adaptable in their reasoning and predictable in their operational behavior.

## Further reading

### Project documentation

- [CASE_STUDY.md](CASE_STUDY.md): Business requirements and expected investigation outcomes.
- [DEPLOYMENT.md](DEPLOYMENT.md): Deployment configuration and operational procedures.
- [README.md](README.md): Project overview and quick-start instructions.

### Amazon Bedrock AgentCore

- [Amazon Bedrock AgentCore overview](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/what-is-bedrock-agentcore.html)
- [AgentCore Runtime](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/agents-tools-runtime.html)
- [AgentCore Gateway](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway-building.html)
- [AgentCore Policy](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy.html)
- [AgentCore Identity](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/identity.html)
- [AgentCore Memory](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/memory.html)
- [AgentCore Observability](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/observability-configure.html)
- [AgentCore Evaluations](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/create-evaluator.html)

### Retrieval and infrastructure

- [Amazon S3 Vectors](https://docs.aws.amazon.com/AmazonS3/latest/userguide/s3-vectors.html)
- [S3 Vectors hybrid search](https://docs.aws.amazon.com/AmazonS3/latest/userguide/s3-vectors-hybrid-search.html)
- [S3 Vectors metadata filtering](https://docs.aws.amazon.com/AmazonS3/latest/userguide/s3-vectors-metadata-filtering.html)
