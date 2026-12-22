# From Agents to Institutions

[![DOI](https://zenodo.org/badge/1227585368.svg)](https://doi.org/10.5281/zenodo.20033468)

**I started with agents. I ended up needing an institution.**

This repo is a public technical report and reference package about a simple idea:

> If AI is going to do real work, the interesting question is not only whether an agent can act. It is whether the work can be owned, authorized, reviewed, stopped, closed, replayed, and improved.

Current agent stacks are getting good at tools, memory, handoffs, traces, workflows, and multi-agent collaboration. Those are important. But after running a human-owned, AI-staffed operational desk, I kept seeing failures that did not look like model failures anymore.

They looked like organizational failures.

A task had no owner. A plausible answer had no verifier decision. A tool-using worker could see data but was not authorized to act. A message was stale but still triggered work. A workflow finished but the governing record stayed open. A lesson was written in chat but never changed the playbook.

So the core claim of this project is:

> **AI labor needs institutions, not just agents.**

Not institutions in the legal or bureaucratic sense. I mean the small, durable control surfaces that make work accountable: owners, roles, records, review gates, stop states, closure, replay, and doctrine updates.

---

## Start here

- **Read the report.** Open the [published PDF](technical_report/paper.pdf) for the study, its findings, and their limits.
- **Walk through an example.** The [examples](examples/README.md) include a synthetic incident review, a runnable robot arm simulator and reusable playbooks.
- **Try the reference implementation.** The [API quickstart](api/README.md) creates a test organization and connects it to an MCP client.

Prompt Functions provides employee identities, roles, configurable tools, messages, inboxes, and versioned playbooks. Employee messages can carry uploaded images and PDFs, and inbox attachment keys can be reused to forward those files within the same account. The walkthrough shows how an operator or an application can use those building blocks to keep work records, review decisions, closure, and replay.

In [Robot Arm Operations](examples/robot_arm_ops_team/README.md), I’m exploring whether an AI organization can improve the way it works much like a human team does. After each completed or blocked task, the manager asks the Learning Specialist to review what happened. The manager can turn a lesson into a revised playbook or role. On the next comparable task, the team checks whether the change helped.

Try [one free 5° move](examples/robot_arm_ops_team/README.md#start-in-simulation) without hardware or an account. Then [ask the hosted team for the same move](examples/robot_arm_ops_team/README.md#try-one-hosted-move). If you want the team to work differently, [tell the manager](examples/robot_arm_ops_team/README.md#ask-the-manager-to-change-how-the-team-works) in your own words. No Markdown editing is required. You can also [share a reproducible experiment](CONTRIBUTING.md).

## The 2-minute version

When I ran the desk, I needed answers to questions like these.

| Agent question | Work question |
| --- | --- |
| Can it act? | Who owns this now? |
| Can it use tools? | What is it authorized to do? |
| Can it hand off? | Did accountability actually transfer? |
| Can it remember? | Did the lesson become durable doctrine? |
| Can it finish? | Who accepted closure? |
| Can it produce output? | Was no-action the right output? |

On the desk, stopping or waiting was sometimes the right outcome.

- do not send;
- decline;
- wait for evidence;
- reroute;
- keep open;
- close with no downstream action;
- replay later after ground truth arrives.

I wanted the work record to show why the work stopped and who would follow up.

---

## The bug I kept hitting

I kept finding problems in how work was assigned, reviewed, and closed.

1. **Broad intent did not become owned work.**  
   A manager-level request sounded clear in chat, but no child record had a precise owner, next action, and closure condition.

2. **Tool access looked like authority.**  
   A worker could inspect data, but seeing data is not the same thing as being allowed to act on it.

3. **Review was not a state.**  
   A verifier could write comments and leave the decision ambiguous. A recorded outcome such as `accept`, `repair`, `reroute`, `decline`, `block`, or `approve` made the next step clearer.

4. **Completion was not closure.**  
   A worker can report completion before the responsible owner or manager accepts closure.

5. **Memory was not doctrine.**  
   A lesson in chat helped the current conversation. It did not reliably change what the next worker would do.

6. **Reflection was not learning.**  
   A postmortem is not learning unless it lands somewhere durable: a role contract, playbook, tool rule, workboard rule, message rule, staffing change, topology change, or an explicit `case-only` note.

This project is my attempt to name that missing layer and make it testable.

---

## What I mean by an AI institution

An **AI organization** is not just many agents.

It is a control system around agents.

```text
model
  -> agent
  -> workflow / team
  -> organization

unit of control:
generation -> tool action -> routed steps -> institutional labor
```

The institutional layer asks whether work is:

```text
owned
  -> authorized
  -> evidence-backed
  -> reviewed
  -> stoppable
  -> closed
  -> replayed
  -> improved
```

In the report, I call this **institutional control**.

The basic primitives are:

| Primitive | Plain-English meaning |
| --- | --- |
| `EmployeePrincipal` | a persistent AI worker identity with a role, inbox, tools, and history |
| `RoleContract` | what the worker owns, what it is forbidden to do, and when it must escalate |
| `WorkRecord` | the source of truth for a work item |
| `WorkMessage` | an auditable trigger or handoff, not just a chat message |
| `VerifierDecision` | stateful review: accept, repair, reroute, decline, block, or approve |
| `NoActionState` | a valid stop, no-send, decline, stand-down, already-done, or explicit zero |
| `ClosureDecision` | accepted final state, not self-declared completion |
| `ReplayRecord` | delayed outcome truth and what should be learned from it |
| `MutationRecord` | a governed change to roles, playbooks, tools, messages, topology, staffing, or workboard rules |

The model call is one worker cycle inside this larger structure.

---

## Why a prediction-market desk?

The field setting was a human-owned, AI-staffed prediction-market desk.

That sounds niche. It is deliberately stressful.

Prediction-market work forces the system to deal with:

- uncertain evidence;
- changing external state;
- role boundaries;
- risk review;
- execution authority;
- valid no-action;
- delayed settlement;
- post-outcome replay.

That makes it a good stress test for institutional control.

But this is **not** a trading-strategy repo. It is not financial advice. It does not claim trading performance. The point is not that AI systems should trade. The point is that high-skill AI work needs explicit ownership, authority, evidence, review, stopping, closure, replay, and learning.

The same pattern shows up in security operations, software release review, compliance workflows, research operations, support escalations, data analysis, and any team where an AI system can create work faster than humans can govern it.

---

## What changed after adding the institutional layer?

The counts below come from one sprint in the field study.

| Finding | Evidence in the report | Safe interpretation |
| --- | --- | --- |
| Manager closure became visible. | **20/20** final live dispositions in the selected sprint were manager-reviewed. **0/20** remained complete-but-open after final closeout. | The records distinguish a worker finishing from the manager accepting closure. |
| No-action became first-class. | **6/6** no-execution paths in the selected sprint documented their rationale and why replay was unnecessary. | The records made stopping reviewable. |
| Replay became separable from live work. | **14/14** executed paths in the selected sprint were closed after replay. | The records link delayed outcomes to the actions that preceded them. |
| Work activation was recorded. | **20/20** child records in the selected sprint recorded direct activation. | The workboard made activation visible for those records. |

In that sample, I could trace who accepted closure, why work stopped, and which outcomes were replayed.

---

## A tiny example

Imagine you ask an AI worker:

> “Review this customer-impact incident and send the update.”

When I review a handoff like this, I want the work record to answer a few questions.

```text
Who owns the incident record?
What evidence is attached?
Is this worker authorized to send externally?
Did a verifier accept, repair, reroute, decline, or block?
Is the message stale because the incident state changed?
Is no-send the correct action?
Who can close the work?
After the incident resolves, does replay change the playbook?
```

Those answers help the reviewer decide whether to send the update or keep the work open.

---

## Try the idea in your own workflow

You do not need my system to try the core idea.

Pick one recurring workflow where you already use AI. For example:

- code review;
- security triage;
- customer escalation;
- sales research;
- research synthesis;
- incident review;
- compliance checklist;
- data-analysis request.

Then create a minimal `WorkRecord` before asking the AI to act.

```yaml
work_record:
  id: WR-001
  owner: ai_research_assistant
  human_owner: you
  status: open
  exact_ask: "Analyze these customer complaints and propose next action."
  accepted_evidence:
    - support_ticket_export
    - product_release_notes
  forbidden_actions:
    - email_customer_directly
    - change_account_status
  verifier_required: true
  no_action_allowed: true
  next_action: "prepare evidence-backed recommendation"
  closure_rule: "human accepts, keeps open, or reroutes"
  replay_rule: "after outcome, classify lesson as playbook change or case-only"
```

At a handoff or decision, ask the worker to record these fields.

```yaml
institutional_state:
  owner: ...
  next_action: ...
  evidence_used: ...
  verifier_decision_needed: yes/no
  action_authorized: yes/no
  no_action_state: none/no-send/decline/blocked/stand-down/already-done/explicit-zero
  closure_state: open/closed/kept-open/rerouted
  replay_needed: yes/no
  doctrine_mutation_candidate: role/playbook/tool/message/workboard/topology/staffing/case-only/none
```

The template makes missing evidence, approvals, and next actions easier to spot.

---

## The five checks I now use before trusting AI work

### 1. Ownership

Can I point to the current owner of the work item?

If not, I do not have a work system. I have a transcript.

### 2. Authority

Can this worker do the thing it is proposing to do?

Tool access is not authority. Seeing a database, inbox, repo, ticket, or market does not mean the worker is allowed to mutate it.

### 3. Evidence

Can a verifier reconstruct the output from attached evidence?

If not, it is plausible prose.

### 4. Closure

Who accepted that this is done?

A workflow can finish while the work remains open. An agent can say “complete” while a manager would say “blocked,” “reroute,” or “keep open.”

### 5. Replay

After the real-world outcome arrives, what changes?

If the answer is “the AI remembers,” that is not enough. Memory is private continuity. Doctrine is shared institutional state.

---

## What is in this repo

| Path | What it is for |
| --- | --- |
| [`technical_report/paper.pdf`](technical_report/paper.pdf) | formatted technical report |
| [`technical_report/paper.md`](technical_report/paper.md) | manuscript source |
| [`technical_report/paper.tex`](technical_report/paper.tex) | generated LaTeX artifact |
| [`technical_report/references.bib`](technical_report/references.bib) | bibliography |
| [`examples/`](examples/README.md) | incident walkthrough, robot arm dashboard and reusable playbooks |
| [`api/`](api/README.md) | account, organization, and MCP setup for the hosted reference implementation |
| [`CITATION.cff`](CITATION.cff) | citation metadata |
| [Licenses](#license) | Terms for the writing, robot software and bundled assets |


---

## What this is not

This repo does **not** claim:

- financial performance;
- forecasting accuracy;
- a trading strategy;
- autonomous trading safety;
- deployment-wide causal improvement;
- model-independent superiority;
- that the public synthetic example proves the field-study results;
- that every institutional primitive is novel by itself.

The claim is narrower and, I think, more useful:

> Some failures we blame on agents are really failures of the institution around the agents.

---

## Why I think this matters for human work

I look for improvements that show up in the team's day-to-day work.

- fewer orphaned tasks;
- fewer stale handoffs;
- fewer unreviewed plausible answers;
- fewer actions without authority;
- more valid no-action;
- clearer human ownership;
- better post-outcome learning;
- less time spelunking through chat transcripts trying to figure out what happened.

The goal is not to make AI systems more autonomous for its own sake.

The goal is to make AI labor accountable enough that humans can safely delegate more low-leverage coordination work and spend more time on judgment, taste, strategy, and responsibility.

---

## FAQ

### Is this just “multi-agent systems”?

No. Multi-agent systems ask how agents coordinate. This project asks whether work has durable institutional state: owner, authority, evidence, verifier decision, no-action, closure, replay, and mutation.

A multi-agent team can still lose accountability in chat.

### Is this just project management?

Partly, and that is the point.

Human organizations already learned that work needs ownership, review, escalation, closure, and postmortems. AI agents do not make those needs disappear. They make them more urgent because they can produce convincing work very quickly.

### Is this just bureaucracy?

I try to keep the record short. Each required field should help someone decide, act, or verify what happened.

### Why use the word “employee”?

Only as an operational term. An AI employee here means a persistent institutional principal with a role, inbox, tools, authority limits, and history. It is not a legal, moral, or anthropomorphic claim.

### Can I use this without building a whole platform?

Yes. Start with a work-record template and use it to capture ownership, evidence, authority, no-action, closure, and replay at each handoff or decision.

You can do this in a spreadsheet, issue tracker, Markdown file, or ticket system.

### What would make this stronger research?

Public-safe row-level audit packets, independent coding, stronger pre/post denominators, recurrence checks after doctrine changes, and synthetic benchmark tasks for institutional control.

I am interested in those next.

---

## Open questions

I would love feedback on these:

1. What is the minimal institutional schema that catches most AI-work failures without creating too much overhead?
2. Can no-action be benchmarked well?
3. How should verifier decisions be represented across different domains?
4. When should a replay result mutate doctrine versus stay case-only?
5. Can agent benchmarks include ownership, authority, closure, and replay, not only task success?
6. What does a good “AI organization protocol” look like above MCP, A2A, workflows, and agent SDKs?

---

## Citation

```text
Zheng, Wes. From Agents to Institutions: A Field Study of Institutional Control in an AI-Staffed Prediction-Market Desk. Technical report, 2026.
```

For structured metadata, see [`CITATION.cff`](CITATION.cff).

---

## License

The paper, documentation, written examples, roles and playbooks are licensed under [CC BY 4.0](LICENSE). The original Robot Arm Operations software and tests use the [MIT License](examples/robot_arm_ops_team/LICENSE). The [bundled assets](examples/robot_arm_ops_team/README.md#licenses) retain their own licenses.

---

## The shortest possible summary

Agents produce actions.

Institutions make work accountable.

If we want AI to help humans with real work, we should build the institution around the agent as carefully as we build the agent itself.
