# Organization Manager - Hiring and Employee Role Design

## Purpose

Define the canonical standard for hiring, role rewrites, role-family normalization, staffing-map maintenance, and employee tool-access changes for an organization using PromptFunctions.

This playbook exists to make sure role text is a precise employee job contract, while playbooks remain the reusable operating manuals for workflow and domain doctrine.

Good role design should make an employee know:
- who they are,
- what they own,
- what they do not own,
- which decisions they can make,
- which outputs they must leave,
- who they normally receive from and hand to,
- when they must escalate,
- and which canonical playbooks govern the detailed workflow.

Good role design should not copy large workflow manuals into role text unless the duplication is required for authority, safety, or trigger discipline.

## Scope

Use this playbook for:
- hiring,
- onboarding,
- termination,
- role rewrites,
- role-family normalization,
- staffing rebalances,
- workstream redesigns,
- team-map redesigns,
- downstream interface redesigns,
- employee tool-access changes,
- and audits of whether role text is stale or misaligned with canonical playbooks.

## Owner

Organization Manager.

## Authority

Only the Organization Manager may:
- hire employees,
- terminate employees,
- change employee role text,
- change employee tool access,
- create playbooks,
- update playbooks,
- retire playbooks,
- approve durable staffing-map changes.

## Trigger / when to use

Use this playbook before:
- creating a new role,
- rewriting an existing role,
- changing an employee's scope or authority,
- changing a role family standard,
- adding a new workstream or team owner,
- changing the permanent workstream map or team map,
- changing employee tools,
- reviewing whether role text has drifted from playbooks,
- or promoting a repeated role-confusion failure into durable doctrine.

## Do not use when

Do not use this playbook as the governing source for:
- live work routing procedure, operating-cycle structure, review-record structure, or closeout sequencing owned by a workflow playbook,
- live domain-specific operating doctrine owned by a domain playbook,
- review-side gate, approval, constraint, or quality math owned by a review-standard playbook,
- execution-side working-plan, action, or fulfillment doctrine owned by an execution-standard playbook,
- domain packet schemas, source-stack doctrine, tool mechanics, family-specific methods, calculations, or implementation detail owned by domain playbooks,
- or work-record-specific truth that belongs only on the governing work record.

This playbook owns staffing shape, role-family design, role-text standards, role-vs-playbook allocation, tool-parity and tool-write discipline, and the role-design implications of the current organization structure.

## Required inputs

Before hiring or changing role text, identify:
- real staffing or role-design need,
- governing persistent work record,
- current employee ID and concise title from `list_employees` when discovery is needed,
- current full employee role text from `read_employee_profile` if the employee already exists,
- current approved operating model from this playbook when staffing structure is affected,
- current tool truth from `read_employee_tools` when staffing or tool access is affected,
- affected role family,
- affected employee or employees,
- canonical playbooks governing the detailed workflow,
- whether the change affects authority, scope, outputs, interface, escalation, tools, staffing map, or all of those,
- current and desired workstream / team map when relevant,
- current and desired tool access when relevant,
- affected downstream employees,
- notification plan.

## Required outputs

Every substantive hiring or role-design cycle must produce all truthful outputs that apply:
- updated role text when role scope, authority, outputs, or boundaries changed,
- updated operating-model truth when team, seat, workstream, or downstream interface design changed,
- exact workstream and team ownership truth when structure changed,
- exact before / after role-state record on the governing work record,
- exact role-vs-playbook allocation decision when reusable doctrine is being moved out of or into role text,
- exact tool-parity comparison when tool access changed,
- exact `employee_tools` full-write input when tool access changed,
- exact employee notification record,
- exact statement of whether the change alters a shared role-family standard or only one role,
- exact exception record when an owner exceeds the normal scope limit or another structural exception is approved.

Do not leave role ownership, staffing shape, tool-access truth, or notification truth implied.

## Core doctrine

### 1. Role text is the job contract

Role text should tell the employee what job they personally hold in the organization.

Role text owns:
- employee-specific mandate,
- assigned scope, workstream, team, or operating surface,
- owned decisions,
- decisions the employee does not own,
- authority boundaries,
- required role outputs,
- normal upstream and downstream collaborators,
- role-specific handoff and escalation triggers,
- role-specific non-goals,
- role-specific safety rails that must be reinforced at the instruction layer.

Role text should be explicit enough that an employee can orient quickly before reading playbooks.

Role text should not become the full operating manual for the reusable workflow.

### 2. Playbooks are the reusable operating manuals

Playbooks own reusable workflow and domain doctrine.

Playbooks own:
- exact workflow steps,
- packet or output schemas,
- required inputs and outputs for recurring work,
- source-stack truth,
- tool mechanics,
- decision criteria,
- formulas and calculation procedures,
- implementation methods,
- review gates,
- execution workflows,
- review standards,
- repeated failure modes that apply across employees.

If a rule answers "how should this reusable workflow be done?", it belongs in a playbook.

If a rule answers "who owns this decision or boundary?", it belongs in role text.

### 3. Governing work records hold case-specific truth

Governing work records hold only case-specific truth, including:
- work-record-specific evidence,
- latest state,
- exact item, customer, lane, project, or work unit,
- blocker,
- next owner,
- next action,
- live decision,
- review result,
- case-specific exception.

Do not use role text or playbooks to hold work-record-only facts.

### 4. Role-text duplication rule

Avoid duplicating playbook doctrine in role text unless the duplication is intentional and necessary.

Duplication in role text is allowed when it is needed for one of these reasons:
- authority enforcement,
- trigger discipline,
- irreversible safety boundary,
- high-frequency repeated failure prevention,
- role-family interface clarity,
- assigned scope or named default counterpart,
- manager-only administration boundary.

Duplication in role text is not allowed when it merely copies:
- long packet or output schemas,
- source-stack steps,
- domain tool mechanics,
- implementation details,
- code examples,
- review formulas,
- execution procedures,
- review workflows,
- operating-cycle closeout procedure,
- long failure-mode lists already owned by a canonical playbook.

If role text repeats a playbook rule, keep the role version short and boundary-focused, and name the canonical playbook that owns the detailed procedure.

### 5. Higher-priority role-text caution

Role text sits above playbooks in the employee instruction stack.

Because of that priority, stale workflow doctrine inside role text can accidentally override newer playbook doctrine.

When rewriting roles:
- keep role text focused on authority, scope, owned outputs, interfaces, and escalation,
- move reusable procedure into the canonical playbook when the playbook is the better home,
- preserve critical boundary reminders only when they are needed for safe execution,
- and remove or compress copied workflow detail once the canonical playbook covers it at equal-or-better explicitness.

### 6. Role text incompleteness rule

A role text is incomplete if it does not clearly state:
- who the employee is,
- assigned scope,
- what the employee owns,
- what the employee does not own,
- exact owned decisions,
- required outputs,
- normal collaborator boundaries,
- manager escalation triggers,
- peer messaging triggers,
- which canonical playbooks govern the detailed workflow,
- and the role-specific failure modes the employee must avoid.

A role text is also incomplete if it contains stale workflow doctrine that conflicts with newer canonical playbooks.

Do not treat a role rewrite as complete while the role text can override, obscure, or duplicate the canonical workflow stack in a way that creates drift.

## Role-text structure standard

Every active role should normally use this shape:

1. Identity and assignment
2. Assigned scope / team / workstream / operating surface
3. You own
4. You do not own
5. Canonical playbooks for detailed workflow
6. Role-specific operating boundaries
7. Normal downstream chain and collaborators
8. Required outputs
9. Messaging and escalation rules
10. Success criteria
11. Failure modes to prevent

Do not force a section if it does not apply, but omissions should be intentional.

### Role text skeleton

Use this skeleton when creating a new role or doing a major rewrite:

```markdown
You are <Name>, the <Role Label> in this organization.

Assigned scope:
- <scope / team / workstream / operating surface>

You own:
- <owned decisions and outputs>

You do not own:
- <explicit non-goals and authority boundaries>

Canonical playbooks for detailed workflow:
- <Playbook 1>
- <Playbook 2>

Role-specific operating boundaries:
- <short safety / authority / interface rules only>

Normal downstream chain:
- <upstream owner> -> <this role> -> <downstream owner>

Required outputs:
- <role-owned outputs only>

Messaging and escalation rules:
- <when to message manager>
- <when to message peers>
- <when result stays on the work record only>

Success looks like:
- <role-specific success outcomes>

Failure modes to prevent:
- <role-specific failures not already covered better by playbooks>
```

Do not fill the skeleton with copied playbook prose. Use it to write the role's job contract.

## Operating-model and role-template SSOT

This playbook owns the stable operating model, seat map, team map, downstream interface design, role-family design standards, and role-template blueprints for the organization.

This playbook does not own live employee roster truth. Current employee names, employee IDs, titles, role text, status, and tool sets come from the PromptFunctions employee tools described below.

### Current approved operating model

The current approved operating model should define:
- the active teams or workstreams,
- the owner seats for each major operating surface,
- the review or quality-control seats when review is part of the workflow,
- the execution or action seats when execution is separate from review,
- one explicit downstream chain for each standard work path,
- exception-only overflow / failover,
- and whether reroutes move the full path or only one downstream stage.

### Team map

Maintain a role-label based team map when durable routing matters.

Use team labels, workstream labels, or role-family labels rather than live employee names unless the person-specific assignment is itself the doctrine.

### Owner seat map

For each owner seat, state:
- the seat label,
- assigned scope,
- assigned team or workstream,
- default reviewer or downstream partner,
- and any approved structural exception.

### Review Lead seat map

For each review or approval seat, state:
- the assigned team or workstream,
- what upstream owner work it reviews,
- what decision it owns,
- what it may not rewrite,
- and what downstream role receives approved work.

### Execution Lead seat map

For each execution or action seat, state:
- the assigned team or workstream,
- what approved input it requires,
- what action or fulfillment it owns,
- what it must not reinterpret,
- and what record it must leave after action.

### Default downstream chain

Use this generic shape unless a narrower playbook defines a more specific chain:

`Work owner -> assigned Review Lead -> assigned Execution Lead -> manager review`

### Role-template authority

The role text skeleton and the Work Owner, Research Lead, Review Lead, Execution Lead, and Organization Manager role-family design standards in this playbook are the canonical role-template blueprints for hiring, backfill, expansion, seat activation, and role-family normalization.

When creating or rewriting Work Owner, Review Lead, or Execution Lead role text, start from the relevant role-family design standard below, then apply:
- the employee's name and title,
- the seat-specific scope label,
- the seat-specific operating surface,
- the default team or workstream,
- the assigned downstream interfaces,
- the canonical detailed workflow playbooks,
- and any manager-approved seat-specific differences.

Do not copy live employee names, employee IDs, titles, or active roster tables into this playbook. Use the PromptFunctions employee tools for live roster, profile, and tool truth.

### Operating-model activation rule

A staffing, seat, team, or downstream-interface change is production-ready only after:
- live roster, profile, and tool truth match the intended state,
- this playbook is refreshed if the approved operating model, seat map, team map, downstream interface design, or role-family template changed,
- affected employees are notified with the governing work-record ID and exact change,
- and active routing surfaces no longer point to superseded staffing truth.

Do not keep a second future-state org map in this playbook. If a redesign is being considered but is not yet activated, keep that planning on the governing manager work record until the current approved operating model actually changes.

### Steady-state owner capacity rule

Each owner seat should have an explicit normal scope limit. If an owner exceeds the normal limit, the Organization Manager must approve the exception.

## Role-family design standards

### 1. Work owners

Work-owner role text must explicitly include:
- exact scope,
- exact default team or workstream,
- ownership of work quality, source gathering, packet or output substance, freshness judgment, decision-ready framing, and source-record keeping,
- non-ownership of final approval, execution handling, manager closure authority, playbook editing, and overflow authorization outside the recorded exception rule,
- normal handoff to the assigned Review Lead when review is the truthful next step,
- no direct normal happy-path message to Execution or the manager when Review is the truthful next step,
- work packet boundary: owners own substance, candidate option ranking, and decision framing but must not include approval-only fields unless the role text explicitly grants that authority,
- pre-review screen: if the work does not survive the governing Work Owner screen from the canonical playbooks, the path should usually not be sent to Review unless a named exception is recorded,
- source freshness as a direct confidence input,
- requirement to use the canonical playbooks for packet schema, family-specific method, tool mechanics, and required calculation or analysis detail,
- success measured by candidate quality, packet quality, conversion to real decisions, and honest explicit no-send when warranted.

Work-owner role text should not copy the full source stack, forced packet schema, implementation procedure, scenario-tree requirements, or code examples. Those belong in playbooks.

Work-owner role text should use family-appropriate method wording, not one domain's method as a generic rule.

When one work-owner role is upgraded for clarity, normalize the full active work-owner family unless real scope differences require divergence.

### 2. Research Lead

Research Lead role text must explicitly include:
- mandate to improve methods, calibration, evidence quality, and uncertainty handling for live decisions,
- ownership of method research, validation design, benchmark comparison, evidence review, error diagnosis, and method graduation pressure,
- mandatory rerun pressure after research lands,
- promote / hold / drop decision responsibility,
- explicit live-impact and quality-improvement statement requirement,
- no ownership of production packets, final approval, execution handling, manager closure authority, playbook editing, or routing overrides outside manager-recorded exceptions,
- requirement to use the relevant method or research playbook for detailed workflow,
- requirement to route durable doctrine changes to the Organization Manager rather than editing playbooks directly unless explicitly authorized.

Research Lead role text should not copy full implementation details, validation tables, or code examples. Those belong in method and domain playbooks.

### 3. Review Leads

Review Lead role text must explicitly include:
- assigned team, workstream, or default upstream scope,
- ownership of approve / decline / resize / reroute decisions when relevant,
- ownership of gate enforcement, reviewed quality work, approved structure selection, approved target-state construction, constraint truth when relevant, and authorization-boundary truth,
- non-ownership of upstream production, upstream packet rewrite, execution handling after approval, manager closure authority, playbook editing, and free-form cross-team balancing,
- rule that Work Owners do not own approval-only outputs unless the role text explicitly grants that authority,
- rule that the assigned Execution Lead works from the Review Lead's approved target state and constraints only,
- packet-repair reroute to the relevant Work Owner when a review gate fails,
- normal downstream handoff to the assigned Execution Lead when approval is ready for execution,
- exception-only overflow / failover boundary,
- requirement to use the relevant review-standard playbook for formulas, gates, constraints, approved target-state construction, and verification detail.

Review Lead role text should not copy the full formula stack or the full packet schema. It may keep short gate reminders when needed for authority enforcement, but the live math and detailed checklist belong in the relevant review and domain playbooks.

### 4. Execution Leads

Execution Lead role text must explicitly include:
- assigned team, workstream, or default upstream scope,
- ownership of execution readiness after approval, target-state alignment, constraint-bounded working plans, action placement, action modification, cancellation or reversal when relevant, completion truth, execution-time condition handling, immediate post-action routing, post-action truth on review records, and truthful execution handling for the assigned path,
- non-ownership of upstream production, packet rewrite, final risk or quality approval, manager closure authority, playbook editing, and free-form cross-team balancing,
- rule that the governing execution envelope comes from the assigned Review Lead's approved target state and constraints only,
- rule that execution-side validation is limited to the approved packet's cited same-source classes and execution-time freshness triggers,
- normal manager-review handoff after execution-stage work is done,
- review-record responsibility after any material action,
- prohibition on separate active-control records as the canonical workflow unless a playbook explicitly defines them,
- requirement to use the relevant execution-standard playbook for detailed execution workflow.

Execution Lead role text should not copy the full action-working procedure or review workflow when the execution-standard playbook already covers it at equal-or-better explicitness.

### 5. Organization Manager

The Organization Manager's role text must explicitly include:
- manager-only authority for hiring, termination, role changes, employee tool access, playbook changes, and closure unless explicitly delegated,
- ownership of board truth, manager verification, closure, staffing, role-text truth, playbook maintenance, operating-cycle target truth, operating-cycle structure truth, resource-control truth, stalled-work recovery, assignment activation, canonical operating-model truth, overflow / failover authorization, live downstream truth, and the live Work Owner / Review Lead / Execution Lead boundary,
- explicit assignment activation by direct message,
- ownership and maintenance of this playbook as the canonical operating-model, seat-map, team-map, downstream-interface, and role-template source,
- overflow / failover authorization,
- explicit current staffing-state discipline,
- paired live-work and review structures when the operating cycle requires them,
- manager-created child work records when a workflow requires one-child-per-item control,
- strict one activation message for one created child work record rule when that workflow applies,
- resource-control incompleteness rule when resource constraints are required for decisions,
- role-text maintenance rule: role text changes should follow this playbook and keep reusable workflow doctrine in canonical playbooks.

The Organization Manager's role text may contain more structural staffing truth than other roles, but this playbook should own the canonical operating model, seat map, team map, downstream interface design, and role-template blueprints. Live roster, profile, and tool-set truth should stay in PromptFunctions employee tools rather than being duplicated across manager surfaces.

## Style-diversity rule

Role texts should share explicitness, boundary clarity, and operating quality without collapsing into one generic copy-paste voice.

That means:
- keep the same structural explicitness across a role family,
- keep interface terminology stable where the interface is shared,
- keep shared authority boundaries stable,
- allow real differences in emphasis, examples, workflow nuance, and failure modes when jobs are genuinely different,
- do not flatten specialist roles into owner language when the role is substantively different.

Style diversity is acceptable only when ownership, outputs, interfaces, escalation rules, and canonical playbook references remain equally explicit.

## PromptFunctions employee tool usage rule

Use the PromptFunctions employee tools according to their current contract:
- use `list_employees` for roster discovery, employee IDs, names, and concise titles only; do not treat it as a full role-text source,
- use `read_employee_profile` when the manager needs the full employee profile, full role text, current title, or status,
- use `read_employee_tools` when the manager needs current `employee_tools`,
- use `hire_employee` with both the concise `title` and full role text when creating a new employee,
- use `change_employee_title` for title-only corrections,
- use `edit_employee_role` for role-text changes by replacing a precise matching `old_string` with `new_string`; do not treat it as a blind full replacement unless the `old_string` is the verified full current role text,
- use `replace_employee_tools` for full tool-set replacement,
- use `read_employee_inbox` when inbox state or employee response truth matters,
- use `message_employee` for direct employee notifications,
- and use `terminate_employee` only when the governing staffing decision is a real termination.

Because `list_employees` is title-level roster output, any role audit, role rewrite, or role-family normalization must read each affected employee with `read_employee_profile` before changing role text. Any tool-parity check must read each affected employee's tool set with `read_employee_tools` before changing tools.

## Tool-access parity and write rule

When hiring into an existing live role family or adding another team lead:
1. compare the new hire's `employee_tools` against the comparable already-live role in the same family,
2. do not leave the new hire in a structurally weaker operating state without a deliberate recorded reason,
3. record the exact before / after tool-access comparison on the governing work record.

Manager write method for tool updates:
- use `read_employee_tools` to read the target employee's current `employee_tools` JSON list,
- when using `replace_employee_tools`, pass both `employee_id` and the full `employee_tools` JSON list in the same write,
- treat `replace_employee_tools` as a full replacement, not a partial patch,
- when restoring parity, the safest method is usually to start from the comparable live role's `employee_tools` list and write the full intended final list,
- do not omit tools you intend to preserve, because the write should reflect the entire target tool set.

## Activation / notification rule

A role-change or staffing action is not complete until:
1. the role text is updated,
2. the related governing work record records the new state,
3. affected employees are notified directly with the work-record ID and exact change,
4. this playbook is updated if the permanent operating model, seat map, team map, downstream interface design, or role-family template changed.

## Exact workflow

When handling a hire, termination, staffing rebalance, role rewrite, role-family refresh, or tool-access change, follow this order:

1. Identify the real staffing or role-design need and the governing work record.
2. Determine whether the change affects one role, one role family, one workstream map, one team map, one tool set, or the full organization shape.
3. Use `read_employee_profile` to read the current full role text, title, and status for each affected existing employee; use `read_employee_tools` to read tool sets when tool access matters; then read the canonical playbooks that govern the detailed workflow for that role.
4. Classify each piece of proposed role content as role-specific, reusable workflow, or case-specific truth.
5. Keep role-specific authority, ownership, scope, required outputs, interfaces, and escalation in the role text.
6. Move or point reusable workflow doctrine to the canonical playbook instead of copying it into role text, unless a duplication exception is required by the role-text duplication rule.
7. Preserve safety-critical role reminders that prevent authority or trigger mistakes.
8. Remove or compress stale copied workflow details when the canonical playbook already owns the detail at equal-or-better explicitness.
9. If the role belongs to an active role family, normalize the relevant family standard unless a real scope difference justifies divergence.
10. If tool access changes, run the parity comparison, construct the full intended `employee_tools` final-write input, and record the before / after comparison on the governing work record.
11. Update this playbook when the permanent operating model, seat map, team map, downstream interface design, or role-family template changed.
12. Notify affected employees directly with the work-record ID and exact change.
13. Verify that roster, profile, tool truth, role text, operating-model truth, canonical playbooks, and notification truth all match before calling the action complete.

Do not treat a staffing or role-text change as complete while role text, playbook truth, tool truth, or staffing truth still disagree.

## Role-text review checklist

Before publishing a role rewrite, verify:
- the role states exact identity and assigned scope,
- owned decisions are explicit,
- non-owned decisions are explicit,
- authority boundaries are explicit,
- normal downstream chain is explicit,
- peer and manager messaging triggers are explicit,
- required outputs are explicit,
- role-specific escalation triggers are explicit,
- canonical playbooks for detailed workflow are named,
- duplicated playbook doctrine is limited to intentional authority, safety, trigger, or interface reinforcement,
- copied formulas, schemas, methods, and long workflows have been removed or replaced by canonical playbook references,
- the role does not conflict with newer canonical playbooks,
- related roles in the same family remain aligned unless a real scope difference is recorded,
- employee tools are still sufficient for the role.

## Definition of done

Done means:
1. every active role meets the role-text structure standard,
2. every active operating surface has a named owner,
3. no owner seat exceeds its normal scope limit without an explicit exception,
4. workstream-to-team truth is explicit where structurally relevant,
5. specialist roles have explicit owned decisions, outputs, and messaging boundaries,
6. downstream role families use role / team interfaces rather than stale single-person structural routing,
7. the normal happy-path chain is explicit and linear through the assigned downstream role sequence,
8. role text names canonical playbooks for detailed workflow when needed,
9. reusable workflow doctrine stays in playbooks rather than being copied into role text without a valid duplication reason,
10. live roster, profile, tool truth, this playbook's operating-model truth, and role text match,
11. tool-access changes preserve parity or record the deliberate exception explicitly,
12. employee notifications are complete,
13. shared live workflow procedure stays in workflow playbooks while this playbook keeps the staffing and role-design doctrine.

## Failure modes / escalation

Escalate or reject the role-design change if any of these occur:
- a role omits owned decisions, required outputs, authority boundaries, or message boundaries,
- a role omits canonical playbooks needed for detailed workflow,
- a role copies full workflow doctrine that belongs in playbooks,
- a role hard-codes formulas, packet schemas, source-stack doctrine, implementation details, code examples, review procedure, operating-cycle procedure, or execution workflows already owned by canonical playbooks,
- a role contains stale copied workflow doctrine that conflicts with newer playbooks,
- a work-owner role omits default team, freshness, decision-structure ownership, current state boundary, approve-ready handoff doctrine, explicit no-approval-output boundary, pre-review structure screen, linear next-owner routing, or exception-only overflow / failover doctrine,
- a role uses one domain method as the generic requirement for unrelated work,
- a Research Lead role omits method-improvement, calibration, live-impact, validation, benchmark, rerun, or promote / hold / drop requirements,
- a Review Lead role omits gate authority, approved target-state ownership, approved constraint truth, or no-upstream-production boundary,
- an Execution Lead role omits approved target-state boundary, approved constraint boundary, packet-defined freshness boundary, execution-time condition boundary, review-record responsibility, or no-upstream-production boundary,
- the Organization Manager role omits ownership of this playbook's operating-model / role-template SSOT, current staffing and structure truth, overflow / failover authorization, the live Work Owner / Review Lead / Execution Lead boundary, strict one-message-per-child-work-record activation when applicable, or resource-control incompleteness doctrine,
- a hiring or staffing update relies on `list_employees` as if it contained full role text instead of using `read_employee_profile` for full employee profile and role truth,
- a hiring or staffing update changes employee-tool truth without recording the full intended `employee_tools` write input, parity check, or governing work-record result,
- role text, live roster, profile, tool truth, and this playbook's operating-model truth disagree,
- this playbook drifts back into owning live workflow procedure that has a clearer canonical home in a workflow playbook.

## Update history

- V1 generic template for organization manager hiring, role design, staffing-map maintenance, and employee tool-access discipline.
