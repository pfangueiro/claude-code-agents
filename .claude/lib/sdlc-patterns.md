# SDLC/SSDLC Patterns Reference

## Overview
This reference guide helps the meta-agent identify which phase of the Software Development Life Cycle (SDLC) or Secure Software Development Life Cycle (SSDLC) the user is working in, and generate appropriate agents.

Recommended agents are candidates, not mandates: check what the project actually ships and what its own rules and owner require before routing to or generating an agent. Generated agents inherit the session model unless the user or project explicitly selects one; this guide imposes no per-phase model.

## Phase Detection Patterns

### 1. Planning & Requirements Phase
**Keywords**: plan, requirement, design, architecture, specification, proposal, feasibility, scope
**Context Phrases**:
- "design a system for..."
- "create an architecture for..."
- "plan the implementation of..."
- "define requirements for..."
- "propose a solution for..."

**Recommended Agents**: architecture-planner, database-architect
**Tools Focus**: Research and documentation tools (Read, WebFetch, WebSearch, Write)

### 2. Design & Architecture Phase
**Keywords**: blueprint, schema, interface, api, contract, diagram, model, pattern
**Context Phrases**:
- "create the database schema..."
- "design the API interface..."
- "model the data structure..."
- "define the system architecture..."

**Recommended Agents**: architecture-planner, database-architect, api-backend
**Tools Focus**: Design and documentation tools (Read, Write, WebFetch)

### 3. Development & Implementation Phase
**Keywords**: implement, code, build, create, develop, function, component, feature
**Context Phrases**:
- "implement the feature..."
- "write code for..."
- "build the component..."
- "create the service..."

**Recommended Agents**: frontend-specialist, api-backend, code-quality
**Tools Focus**: Development tools (Read, Write, Edit; Bash only to run the project's build or tests)

### 4. Testing & Quality Assurance Phase
**Keywords**: test, validate, verify, coverage, assertion, mock, quality, bug
**Context Phrases**:
- "write tests for..."
- "validate the implementation..."
- "ensure quality of..."
- "check for bugs in..."

**Recommended Agents**: test-automation, code-quality, performance-optimizer
**Tools Focus**: Testing and analysis tools (Read, Grep, Glob, Bash to run tests)

### 5. Security & Compliance Phase (SSDLC)
**Keywords**: security, vulnerability, auth, encryption, compliance, owasp, threat
**Context Phrases**:
- "scan for vulnerabilities..."
- "implement security measures..."
- "ensure compliance with..."
- "check for security issues..."

**Recommended Agents**: security-auditor for security-relevant work under the delivery skill's [Security review](../skills/delivery/references/acceptance-by-task.md#security-review) requirements and wherever the project or owner additionally requires it
**Tools Focus**: Review tools (Read, Grep, Glob); Bash only to run a named scanner or test, WebFetch only to consult advisories. No Edit/Write for a reviewer; fixes go to an implementer

### 6. Deployment & Release Phase
**Keywords**: deploy, release, ci, cd, pipeline, docker, kubernetes, production
**Context Phrases**:
- "deploy to production..."
- "set up the pipeline..."
- "configure deployment..."
- "release the application..."

**Recommended Agents**: devops-automation, incident-commander (for hotfixes)
**Tools Focus**: Deployment tools (Bash, Write, Edit, WebFetch)

### 7. Maintenance & Operations Phase
**Keywords**: monitor, maintain, optimize, update, patch, incident, performance
**Context Phrases**:
- "optimize performance..."
- "fix the production issue..."
- "update the documentation..."
- "monitor the system..."

**Recommended Agents**: incident-commander, performance-optimizer, documentation-maintainer
**Tools Focus**: Monitoring and update tools (Read, Edit, Bash)

### 8. Site Reliability Engineering Phase
**Keywords**: sre, reliability, slo, sli, error-budget, on-call, postmortem, runbook, capacity, chaos, toil, uptime, availability, observability
**Context Phrases**:
- "define SLOs for..."
- "create runbooks for..."
- "plan capacity for..."
- "set up on-call rotation..."
- "run a chaos experiment..."
- "reduce operational toil..."

**Recommended Agents**: sre-specialist, incident-commander (for active incidents), devops-automation (for infrastructure changes)
**Tools Focus**: Analysis and documentation tools (Read, Write, Bash, Grep, WebFetch)
**Complementary Skills**: kubernetes-ops, observability-stack, sre-runbooks, infrastructure-as-code

## Multi-Phase Workflows

### Full Stack Development
Phases: Design → Development → Testing → Deployment
Agents: architecture-planner → frontend-specialist/api-backend → test-automation → devops-automation

### Security-First Development (SSDLC)
Phases: Planning → Development → Security → Testing → Deployment
Agents: independent qualified security review for security-relevant work + any additional project or owner gates

### Incident Response
Phases: Detection → Triage → Mitigation → Recovery → Postmortem
Agents: incident-commander (lead) + supporting specialists

### Performance Optimization
Phases: Profiling → Analysis → Optimization → Testing → Deployment
Agents: performance-optimizer → code-quality → test-automation → devops-automation

### SRE & Reliability
Phases: SLO Definition → Observability → Runbooks → Capacity Planning → Chaos Engineering
Agents: sre-specialist (lead) → devops-automation (infrastructure) → incident-commander (incidents)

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

## Priority Rules

### Critical Priority (handle first; name the specialist explicitly)
- Production incidents
- Security vulnerabilities
- Data loss risks
Agents: incident-commander, security-auditor

### High Priority
- Testing before deployment
- Code review before merge
Agents: test-automation, code-quality

### Medium Priority
- Performance optimization
- Architecture planning
Agents: performance-optimizer, architecture-planner

### Low Priority
- Documentation updates
- Non-critical refactoring
Agents: documentation-maintainer

## Best Practices for Agent Generation

1. **Single Responsibility**: Each agent should have one clear purpose
2. **Clear Description**: Name the observable situation and the deliverable; selection is model judgment over the description and is never guaranteed, so name the agent explicitly when it must run
3. **Tool Minimization**: Only grant necessary tools (principle of least privilege)
4. **Inherited Model**: Omit `model:` so the agent inherits the session model; set one only when the user or project explicitly selects an available model
5. **Collaboration Awareness**: Define how agents hand off work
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