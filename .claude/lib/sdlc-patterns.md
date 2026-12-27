# SDLC/SSDLC Patterns Reference

## Overview
This reference guide helps the meta-agent identify which category of Software Development Life Cycle (SDLC) or Secure Software Development Life Cycle (SSDLC) work a request belongs to, and generate appropriate agents.

Candidate specialists are not mandates: check what the project actually ships and what its own rules and owner require before routing to or generating an agent. Generated agents inherit the session model unless the user or project explicitly selects one; this guide imposes no per-category model. The `model:` line in a shipped Claude agent file is that agent's static native default. Any other model is an explicit request under an approved owner model policy ([model-policy.md](../skills/delivery/references/model-policy.md)), and neither category nor severity forces one.

## Category Mapping

This is the one mapping from category to shipped specialist. The sections after it add detection cues and tools. Categories are not stages to pass through in order, so pick only the ones the task needs.

| Category | Applies | Candidate specialists |
| --- | --- | --- |
| Planning | Lifecycle | architecture-planner |
| Design | Lifecycle | architecture-planner, database-architect, api-backend |
| Development | Lifecycle | api-backend, frontend-specialist, database-architect |
| Testing | Lifecycle | test-automation |
| Deployment | Lifecycle | devops-automation |
| Maintenance | Lifecycle | incident-commander, performance-optimizer, documentation-maintainer |
| Security | Throughout | security-auditor |
| Quality | Throughout | code-quality |
| SRE | Cross-cutting | sre-specialist |
| Capability authoring | On request | meta-agent |

Security and quality apply from planning through maintenance. SRE spans design, deployment and maintenance wherever reliability is at stake. Urgency, leadership and dependency are separate questions, covered in [agent-coordination.md](agent-coordination.md#urgency-leadership-and-dependency).

## Detection Cues

### Planning
**Keywords**: plan, requirement, specification, proposal, feasibility, scope
**Context Phrases**:
- "plan the implementation of..."
- "define requirements for..."
- "propose a solution for..."

**Tools Focus**: Research and documentation tools (Read, WebFetch, WebSearch, Write)

### Design
**Keywords**: design, architecture, blueprint, schema, interface, api, contract, diagram, model, pattern
**Context Phrases**:
- "design a system for..."
- "create an architecture for..."
- "create the database schema..."
- "design the API interface..."
- "model the data structure..."

**Tools Focus**: Design and documentation tools (Read, Write, WebFetch)

### Development
**Keywords**: implement, code, build, create, develop, function, component, feature
**Context Phrases**:
- "implement the feature..."
- "write code for..."
- "build the component..."
- "create the service..."

**Tools Focus**: Development tools (Read, Write, Edit; Bash only to run the project's build or tests)

### Testing
**Keywords**: test, validate, verify, coverage, assertion, mock, bug
**Context Phrases**:
- "write tests for..."
- "validate the implementation..."
- "check for bugs in..."

**Tools Focus**: Testing and analysis tools (Read, Grep, Glob, Bash to run tests)

### Deployment
**Keywords**: deploy, release, ci, cd, pipeline, docker, kubernetes, production
**Context Phrases**:
- "deploy to production..."
- "set up the pipeline..."
- "configure deployment..."
- "release the application..."

**Tools Focus**: Deployment tools (Bash, Write, Edit, WebFetch)

### Maintenance
**Keywords**: monitor, maintain, optimize, update, patch, incident, performance
**Context Phrases**:
- "optimize performance..."
- "fix the production issue..."
- "update the documentation..."
- "monitor the system..."

**Tools Focus**: Monitoring and update tools (Read, Edit, Bash)

### Security
**Keywords**: security, vulnerability, auth, encryption, compliance, owasp, threat
**Context Phrases**:
- "scan for vulnerabilities..."
- "implement security measures..."
- "ensure compliance with..."
- "check for security issues..."

**Review requirement**: security-relevant work follows the delivery skill's [Security review](../skills/delivery/references/acceptance-by-task.md#security-review), plus any review the project or owner additionally requires
**Tools Focus**: Review tools (Read, Grep, Glob); Bash only to run a named scanner or test, WebFetch only to consult advisories. No Edit/Write for a reviewer; fixes go to an implementer

### Quality
**Keywords**: review, quality, refactor, maintainability, lint
**Context Phrases**:
- "review this change..."
- "ensure quality of..."
- "suggest a refactor for..."

**Tools Focus**: Review tools (Read, Grep, Glob); Bash only to run the project's own checks. Fixes go to an implementer

### SRE
**Keywords**: sre, reliability, slo, sli, error-budget, on-call, postmortem, runbook, capacity, chaos, toil, uptime, availability, observability
**Context Phrases**:
- "define SLOs for..."
- "create runbooks for..."
- "plan capacity for..."
- "set up on-call rotation..."
- "run a chaos experiment..."
- "reduce operational toil..."

**Tools Focus**: Analysis and documentation tools (Read, Write, Bash, Grep, WebFetch)
**Complementary Skills**: kubernetes-ops, observability-stack, sre-runbooks, infrastructure-as-code

## Work That Spans Categories

These are common combinations, not pipelines. Order the work by its real dependencies, run independent parts in parallel, and leave out any category the task does not need.

| Work | Categories usually involved |
| --- | --- |
| Full stack feature | Design, development, testing and deployment, with security and quality throughout |
| Security-relevant change | Development and testing, with the independent qualified security review and any additional project or owner gates |
| Incident response | Maintenance and SRE, with whichever specialists the failing system needs |
| Performance work | Maintenance and testing, starting from a measured baseline |
| Reliability program | SRE, with deployment for infrastructure changes |

## Agent Collaboration Patterns

### Sequential Pattern
- Agent A completes → Agent B starts
- Example: architecture-planner → api-backend

### Parallel Pattern
- Multiple agents work simultaneously
- Example: frontend-specialist + api-backend

### Hierarchical Pattern
- Lead agent coordinates sub-agents
- Example: incident-commander coordinates multiple specialists

### Review Pattern
- Main agent → Review agent validates
- Example: Any development agent → code-quality

## Best Practices for Agent Generation

1. **Single Responsibility**: Each agent should have one clear purpose
2. **Clear Description**: Name the observable situation and the deliverable; selection is model judgment over the description and is never guaranteed, so name the agent explicitly when it must run
3. **Tool Minimization**: Only grant necessary tools (principle of least privilege)
4. **Inherited Model**: Omit `model:` so the agent inherits the session model; set one only when the user or project explicitly selects an available model
5. **Collaboration Awareness**: Define how agents hand off work, and point to the shared [Role reporting](../rules/delivery.md#role-reporting) contract without copying it
6. **Observability**: Include success metrics and logging
7. **Security First**: Always consider security implications
8. **Testing Integration**: Encourage test-driven development patterns

## Common Anti-Patterns to Avoid

1. **Over-Engineering**: Don't create complex agents for simple tasks
2. **Tool Overload**: Don't grant all tools to every agent
3. **Imposed Models**: Don't pin a model the user or project did not select
4. **Missing Security**: Never skip security considerations
5. **Poor Handoffs**: Always define clear agent boundaries
6. **No Testing**: Always include testing in workflows
7. **Ignored Documentation**: Keep docs synchronized with code

## Planned: Observability

The following metrics are recommended for future tracking:
- Host-recorded launches (unknown when the host records none; never self-reported)
- Task completion rate
- Reported cost (descriptive only)
- Security issue detection rate
- Collaboration effectiveness

These metrics can inform improvements to:
- Agent descriptions
- Tool assignments
- Collaboration patterns
