# Claude Code Extensibility Guide

**The Complete Guide to Extending Claude Code with Skills, MCP, Slash Commands, and Subagents**

This guide's detailed tool/configuration examples describe the **Claude edition**.
The same repository supplies a Codex adapter; use [codex/README.md](codex/README.md)
and [the feature matrix](codex/FEATURES.md) rather than sending these Claude APIs to Codex.

## Codex extension points

Shared domain procedures live in `.claude/skills`; provider-dependent Codex procedures
live in `codex/overrides`. Building produces `sdlc-*` skill bundles with YAML name/description,
complete resources and explicit-only policy where present. Skills do not automatically
fork Codex. Native specialists use standalone TOML name/description/developer_instructions
and supported sandbox settings; model/approval policy is inherited. `sdlc-agent-*` guides
are fallbacks when a host does not expose custom agent types, not sandbox enforcement.

Install user-global with `./install-codex.sh --user` and verify with `--user --check`.
Adding a shared skill/role requires checking both editions. Run the Codex acceptance and
mutation suites from CONTRIBUTING.md. Discover MCP/tool schemas before use; configuration,
trust, scheduling and collaboration differ by host. Context isolation does not isolate
files: parallel coding requires disjoint Git worktrees.

Version: 3.2.0
Last Updated: 2026-08-02

---

## Table of Contents

1. [Introduction](#introduction)
2. [The Four Extensibility Mechanisms](#the-four-extensibility-mechanisms)
3. [Skills](#skills)
4. [MCP Servers](#mcp-servers)
5. [Slash Commands](#slash-commands)
6. [Subagents](#subagents)
7. [Integration Patterns](#integration-patterns)
8. [Decision Matrix](#decision-matrix)
9. [Real-World Examples](#real-world-examples)
10. [Best Practices](#best-practices)

---

## Introduction

Claude Code provides four powerful mechanisms for extending its capabilities. Each mechanism serves a different purpose, and they work together to create a comprehensive extensibility system.

```
┌─────────────────────────────────────────────────────────────┐
│                    Claude Code Platform                      │
├─────────────────────────────────────────────────────────────┤
│                                                               │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────┐   │
│  │  Skills  │  │   MCP    │  │  Slash   │  │Subagents │   │
│  │  (Blue)  │  │ (Green)  │  │Commands  │  │ (Orange) │   │
│  │          │  │          │  │  (Red)   │  │          │   │
│  └──────────┘  └──────────┘  └──────────┘  └──────────┘   │
│       │             │              │              │         │
│       └─────────────┴──────────────┴──────────────┘         │
│                         │                                    │
│                   Integration Layer                          │
│                                                               │
└─────────────────────────────────────────────────────────────┘
```

### When to Use Each Mechanism

| Mechanism | Purpose | Loading | Isolation |
|-----------|---------|---------|-----------|
| **Skills** | Knowledge & methodology | Automatic | Shared context |
| **MCP** | External tools & data | On-demand | Host/server permissions; no blanket sandbox guarantee |
| **Slash Commands** | User-triggered workflows | Manual | Shared context |
| **Subagents** | Complex isolated tasks | Agent-triggered | Separate context; files need explicit worktree isolation |

---

## The Four Extensibility Mechanisms

### 1. Skills (Blue) 📘

**What**: Modular knowledge packages that provide expertise, methodologies, and best practices.

**How They Work**:
- Automatically loaded based on relevance
- Progressive disclosure (metadata → SKILL.md → resources)
- Provide knowledge, Claude executes actions

**Key Characteristics**:
- 🔵 Model-selected by relevance, or invoked explicitly
- 🔵 Shared context with main conversation
- 🔵 Knowledge-focused, not execution-focused
- 🔵 Can reference other skills and agents

**Example**: `git-workflow` skill provides Git best practices; Claude applies them.

---

### 2. MCP Servers (Green) 🟢

**What**: Model Context Protocol servers that provide external tools and data sources.

**How They Work**:
- Connect to external services and APIs
- Provide tools that Claude can invoke
- Execution and access boundaries depend on host/server configuration

**Key Characteristics**:
- 🟢 External integrations
- 🟢 Tool-based invocation
- 🟢 Host/server-defined permissions
- 🟢 Can be used by skills and agents

**Example**: `context7` MCP server fetches library documentation; `sequential-thinking` provides deep reasoning.

---

### 3. Slash Commands (Red) 🔴

**What**: User-triggered workflows defined in `.claude/commands/`.

**How They Work**:
- User types `/command-name` to trigger
- Expands into a detailed prompt
- Executes in shared context

**Key Characteristics**:
- 🔴 Manual user activation
- 🔴 Shared context
- 🔴 Workflow orchestration
- 🔴 Can invoke skills, MCP, and agents

**Example**: `/review-pr 123` triggers a comprehensive pull request review workflow.

---

### 4. Subagents (Orange) 🟠

**What**: Specialized agents that handle complex tasks in isolated contexts.

**How They Work**:
- Selected or delegated by model judgment from their descriptions, or named explicitly
- Run in complete isolation
- Return results to parent context

**Key Characteristics**:
- 🟠 Model-selected, delegated or explicitly named
- 🟠 Complete context isolation
- 🟠 Task-focused execution
- 🟠 Can use skills and MCP

**Example**: `architecture-planner` agent designs systems; `security-auditor` scans for vulnerabilities.

---

## Skills

### What Are Skills?

Skills are modular knowledge packages that teach Claude how to handle specific tasks. Unlike agents (which execute in isolation), skills provide knowledge that Claude applies in the main conversation.

### Skill Anatomy

```
.claude/skills/my-skill/
├── SKILL.md              # Required: Core knowledge
├── scripts/              # Optional: Executable tools
│   ├── process.py
│   └── validate.sh
├── references/           # Optional: Deep-dive documentation
│   ├── api_reference.md
│   └── workflow_guide.md
└── assets/               # Optional: Templates, data
    ├── template.json
    └── example_data.csv
```

> **Where skills live:** the framework installs its skills user-global to `~/.claude/skills/`, so they are available in every project. To author your own, create it under `~/.claude/skills/<name>/` (global) or `<project>/.claude/skills/<name>/` (project-local) — Claude Code loads both. The `.claude/skills/` paths shown in the commands below are relative to whichever of those roots you are authoring in.

### Progressive Disclosure

Skills use a three-level loading strategy to optimize context:

1. **Level 1: Metadata** (always loaded)
   - Frontmatter: name, description
   - Enables skill discovery

2. **Level 2: SKILL.md** (loaded when relevant)
   - Core knowledge and methodology
   - Usage examples and patterns

3. **Level 3: Resources** (loaded on-demand)
   - scripts/, references/, assets/
   - Bundled only when needed

### Creating a Skill

Use the skill-creator skill:

```bash
# Initialize a new skill
python3 .claude/skills/skill-creator/scripts/init_skill.py my-skill .claude/skills

# Validate skill structure
python3 .claude/skills/skill-creator/scripts/quick_validate.py .claude/skills/my-skill
```

### Example: git-workflow Skill

```markdown
---
name: git-workflow
description: Git best practices, branching strategies, and commit conventions
---

# Git Workflow

## When to Use This Skill
- Creating commits with conventional commit messages
- Choosing branching strategies
- Managing pull requests
...
```

This skill provides knowledge. Claude applies it by:
- Formatting commit messages correctly
- Suggesting appropriate branching strategies
- Reviewing PRs against best practices

---

## MCP Servers

### What Are MCP Servers?

Model Context Protocol (MCP) servers provide external tools and data sources that Claude can invoke. They run as separate processes and communicate via a standardized protocol.

### How MCP Integration Works

```
┌──────────────┐         ┌──────────────┐         ┌──────────────┐
│ Claude Code  │ ──────> │  MCP Server  │ ──────> │ External API │
│              │ <────── │              │ <────── │  or Service  │
└──────────────┘         └──────────────┘         └──────────────┘
     Uses tools          Provides tools          Data source
```

### Configuring MCP Servers

Add to Claude Code settings:

```json
{
  "mcpServers": {
    "context7": {
      "command": "npx",
      "args": ["-y", "@upstash/context7-mcp"]
    },
    "sequential-thinking": {
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-sequential-thinking"]
    }
  }
}
```

### MCP Tools

MCP servers expose tools that Claude can invoke:

```javascript
// Example: context7 MCP server provides two tools

// Tool 1: Resolve library name to ID
mcp__context7__resolve-library-id({
  libraryName: "react"
})
// Returns: "/facebook/react"

// Tool 2: Get library documentation
mcp__context7__query-docs({
  libraryId: "/facebook/react",
  query: "hooks"
})
// Returns: React hooks documentation
```

### MCP + Skills Integration

Skills can leverage MCP servers to enhance their capabilities:

**Example: library-docs Skill**

The `library-docs` skill uses the `context7` MCP server:

```markdown
---
name: library-docs
description: Quick access to library documentation using MCP
---

# Library Docs

This MCP-powered skill fetches up-to-date documentation for React, Next.js, Vue,
MongoDB, Supabase, and hundreds of other libraries.

## How It Works

1. User asks: "Show me React hooks documentation"
2. The model judges the skill relevant from its description (or the user names it)
3. Skill uses MCP tool to resolve "react" → "/facebook/react"
4. Skill fetches documentation focused on "hooks"
5. Claude presents documentation to user
```

**Why This Works**:
- 🔵 Skill provides the **knowledge** of how to use MCP tools
- 🟢 MCP server provides the **capability** to fetch external data
- Together they create a powerful documentation lookup system

### Available MCP Servers

This project includes two MCP-powered skills:

1. **library-docs** (uses `context7`)
   - Fetch library documentation
   - Support for 100+ popular libraries
   - Version-specific queries

2. **deep-analysis** (uses `sequential-thinking`)
   - Structured multi-step reasoning
   - Hypothesis generation and verification
   - Up to 31,999 thinking tokens

---

## Slash Commands

### What Are Slash Commands?

Slash commands are user-triggered workflows stored in `.claude/commands/`. They expand into detailed prompts when invoked.

### Command Structure

```
.claude/commands/
├── review-pr.md
├── deploy-prod.md
└── analyze-logs.md
```

Each command is a markdown file with frontmatter:

```markdown
---
name: review-pr
description: Comprehensive pull request review
args:
  - name: pr_number
    required: true
---

Please perform a comprehensive review of pull request #{{pr_number}}.

1. Analyze code changes
2. Check for security issues
3. Verify test coverage
4. Review documentation
...
```

### Using Slash Commands

```bash
# User types:
/review-pr 123

# Claude Code expands this to:
# "Please perform a comprehensive review of pull request #123..."
# Then executes the workflow
```

### Slash Commands + Skills

Slash commands can invoke skills:

```markdown
---
name: secure-deploy
description: Deploy with security checks
---

Using the **deployment-runbook** skill and **security-auditor** agent:

1. Run security scan (security-auditor)
2. Check deployment checklist (deployment-runbook skill)
3. Execute deployment
4. Run health checks
...
```

---

## Subagents

### What Are Subagents?

Subagents are specialized agents (defined in `.claude/agents/`) that execute complex tasks in complete isolation. They're part of the Claude Agents system.

### Agent Anatomy

```
.claude/agents/
├── architecture-planner.md
├── security-auditor.md
├── test-automation.md
└── performance-optimizer.md
```

### Selection

The model chooses or delegates to agents by judgment from their descriptions. Activation is
not guaranteed, so name an agent explicitly when you need it:

```
User: "Design a REST API for user authentication"
→ Typically selected: architecture-planner, then api-backend
```

### Agents vs Skills

| Aspect | Skills | Agents |
|--------|--------|--------|
| **Context** | Shared | Isolated |
| **Purpose** | Provide knowledge | Execute tasks |
| **Activation** | Model judgment from description, or explicit | Model judgment from description, delegation, or explicit |
| **Execution** | In main conversation | Separate subprocess |
| **Result** | Knowledge applied | Deliverable returned |

### Example Agent: architecture-planner

```markdown
---
name: architecture-planner
description: "System design and architecture specialist; use for architecture, API contracts and planning."
tools: Read, Write, Grep, Glob, Agent, LSP, TodoWrite
model: sonnet
---

You are an expert software architect specializing in system design,
API specifications, and architectural patterns.

When activated, you should:
1. Understand requirements
2. Design system architecture
3. Create API contracts
4. Document decisions (ADRs)
5. Identify risks and mitigations
...
```

### Agents + Skills Integration

Agents can use skills:

```
┌─────────────────────────────────────┐
│   architecture-planner (Agent)      │
│                                     │
│   Uses:                             │
│   - deployment-runbook (Skill)      │
│   - security-auditor (Agent)        │
│                                     │
│   Result: Secure, deployable design │
└─────────────────────────────────────┘
```

---

## Integration Patterns

These flows are illustrative. The model selects skills and agents by judgment from their
descriptions, so a real session can take a different path. Name a skill, command or agent
explicitly when you need it.

### Pattern 1: Skill + MCP

**Use Case**: Fetching external data with built-in knowledge

**Example**: library-docs skill + context7 MCP

```
User: "Show me Next.js routing docs"
  ↓
library-docs skill activates
  ↓
Skill uses context7 MCP to fetch docs
  ↓
Claude presents formatted documentation
```

**Why**: Skill knows HOW to use MCP, MCP provides the data.

---

### Pattern 2: Skill + Agent

**Use Case**: Providing methodology for agent execution

**Example**: deployment-runbook skill + devops-automation agent

```
User: "Deploy to production"
  ↓
devops-automation agent activates
  ↓
Agent references deployment-runbook skill
  ↓
Agent executes deployment following runbook
```

**Why**: Skill provides best practices, agent executes in isolation.

---

### Pattern 3: Slash Command + Skill + Agent

**Use Case**: User-triggered workflow with specialist execution

**Example**: /secure-deploy command

```
User types: /secure-deploy staging
  ↓
Slash command expands prompt
  ↓
Triggers security-auditor agent
  ↓
Agent uses security best practices (from skill)
  ↓
Returns security report
```

**Why**: Command orchestrates, skill guides, agent executes.

---

### Pattern 4: MCP + Agent

**Use Case**: Agent using external tools

**Example**: deep-analysis skill + architecture-planner agent

```
User: "Design a scalable microservices architecture"
  ↓
architecture-planner agent activates
  ↓
Agent invokes deep-analysis skill
  ↓
Skill uses sequential-thinking MCP for deep reasoning
  ↓
Agent creates architecture based on analysis
```

**Why**: MCP provides advanced reasoning, agent implements design.

---

### Pattern 5: Full Integration

**Use Case**: Complex workflow using all mechanisms

**Example**: Production deployment with security scan

```
User types: /deploy-production v2.1.0
  ↓
Slash command orchestrates workflow
  ↓
1. security-auditor agent (uses OWASP skill)
2. test-automation agent (uses test patterns)
3. devops-automation agent (uses deployment-runbook skill)
4. incident-commander agent (standby for issues)
  ↓
Each agent may use MCP servers for external integrations
  ↓
Results aggregated and returned
```

**Why**: Each mechanism plays its role in a comprehensive workflow.

---

## Decision Matrix

### Before Adding Anything

Choose the smallest suitable extension, in this order (both editions; `meta-agent` and
`skill-creator` follow it):

1. **Explicit request**: build the deliverable the user explicitly asked for when it is
   suitable. If it is not (it duplicates an existing specialist, or needs access the task
   does not), say why and propose the alternative instead of silently substituting.
2. **Reuse or extend**: point to an existing skill, command, agent or tool that covers the
   need, or extend it with a focused reference, step or sharper description. Do not add a
   near-duplicate persona or rename a current specialist.
3. **Focused skill**: new recurring know-how or a repeatable procedure.
4. **Separate agent**: only for a justified execution need — a separate context for large
   reads, a narrower tool boundary, an independent review that must not inherit the
   author's reasoning, or disjoint parallel work.

### When to Use Each Mechanism

#### Use a Skill When:
- ✅ You need to provide methodology or best practices
- ✅ Knowledge should be available across conversations
- ✅ No task isolation required
- ✅ Can be referenced by agents and commands

#### Use an MCP Server When:
- ✅ You need external data or services
- ✅ The capability belongs behind a separate server and host permission boundary
- ✅ Multiple skills/agents need the same capability
- ✅ You want to leverage existing MCP servers

#### Use a Slash Command When:
- ✅ Users need to manually trigger workflows
- ✅ Workflow requires specific parameters
- ✅ Multi-step orchestration needed
- ✅ User confirmation before execution

#### Use a Subagent When:
- ✅ An execution need justifies it: separate context, a narrower tool boundary, independent review or disjoint parallel work
- ✅ No existing agent or skill already covers the work
- ✅ A description clear enough for the model to select it (or users name it)
- ✅ Deliverable needs to be returned

### Combination Decision Tree

```
┌─────────────────────────────────────────────┐
│ What are you trying to achieve?            │
└─────────────────────────────────────────────┘
                    │
        ┌───────────┴───────────┐
        │                       │
    Provide                 Execute
    Knowledge               Task
        │                       │
        ▼                       ▼
    Use Skill           Need Isolation?
                              │
                    ┌─────────┴─────────┐
                    No                  Yes
                    │                   │
                    ▼                   ▼
            User triggers?          Use Agent
                  │
        ┌─────────┴─────────┐
       Yes                  No
        │                   │
        ▼                   ▼
    Use Slash          Use Skill
    Command            (model-selected)

Need external data? → Add MCP Server
```

---

## Real-World Examples

### Example 1: Documentation System

**Goal**: Fetch and maintain documentation

**Implementation**:
1. **library-docs skill** (uses context7 MCP)
   - Fetches external library docs
2. **documentation-maintainer agent**
   - Generates project documentation
3. **Slash command**: `/document-api`
   - Triggers documentation workflow

**Flow**:
```
/document-api auth-service
  ↓
1. library-docs skill fetches auth library docs (via context7 MCP)
2. documentation-maintainer agent generates docs
3. Result: Comprehensive API documentation
```

---

### Example 2: Architecture Decision

**Goal**: Make complex architectural decisions

**Implementation**:
1. **deep-analysis skill** (uses sequential-thinking MCP)
   - Structured reasoning for decisions
2. **architecture-planner agent**
   - Designs system architecture
3. **deployment-runbook skill**
   - Provides deployment guidance

**Flow**:
```
User: "Should we use microservices or monolith?"
  ↓
1. deep-analysis skill activates (uses sequential-thinking MCP)
   - 10-step reasoning process
   - Hypothesis generation and verification
2. architecture-planner agent creates design
3. deployment-runbook skill provides deployment strategy
4. Result: Well-reasoned architecture decision
```

---

### Example 3: Security Audit

**Goal**: Comprehensive security review

**Implementation**:
1. **security-auditor agent** (Opus model for critical tasks)
   - OWASP compliance scanning
2. **code-review-checklist skill**
   - Security review methodology
3. **Slash command**: `/security-scan`
   - Triggers audit workflow

**Flow**:
```
/security-scan src/
  ↓
1. security-auditor agent activates
2. Agent uses code-review-checklist skill for methodology
3. Agent scans for OWASP Top 10 vulnerabilities
4. Result: Security report with remediation steps
```

---

### Example 4: Performance Optimization

**Goal**: Diagnose and fix performance issues

**Implementation**:
1. **deep-analysis skill** (uses sequential-thinking MCP)
   - Root cause analysis
2. **performance-optimizer agent**
   - Implements optimizations
3. **database-architect agent**
   - Query optimization

**Flow**:
```
User: "API response time went from 200ms to 2s"
  ↓
1. deep-analysis skill activates
   - Multi-step hypothesis testing
   - Found: O(n²) algorithm in new feature
2. performance-optimizer agent implements fix
3. database-architect agent optimizes queries
4. Result: Performance restored
```

---

## Best Practices

### Skill Best Practices

1. **Progressive Disclosure**
   - Keep SKILL.md focused and concise
   - Move detailed docs to references/
   - Bundle assets only when needed

2. **Clear Scope**
   - One skill = one domain
   - Avoid overlap with other skills
   - Reference related skills

3. **Examples Over Theory**
   - Provide concrete usage examples
   - Show real-world scenarios
   - Include code snippets

4. **Integration-Aware**
   - Document agent integration points
   - Show MCP server usage
   - Link to related skills

### MCP Best Practices

1. **Tool Design**
   - Clear, descriptive tool names
   - Comprehensive parameter documentation
   - Error handling and validation

2. **Security**
   - Sandbox external calls
   - Validate all inputs
   - Rate limiting for APIs

3. **Performance**
   - Cache results when appropriate
   - Minimize external calls
   - Use token limits wisely

4. **Documentation**
   - Document all available tools
   - Provide usage examples
   - Show integration patterns

### Slash Command Best Practices

1. **User Experience**
   - Clear, descriptive names
   - Required vs optional args
   - Helpful descriptions

2. **Workflow Design**
   - Break into logical steps
   - Show progress to user
   - Handle errors gracefully

3. **Integration**
   - Leverage skills for methodology
   - Use agents for execution
   - Invoke MCP for external data

### Agent Best Practices

1. **Specialization**
   - Clear domain boundaries
   - A focused description of when to use the agent
   - Specific deliverables

2. **Model and Tools**
   - New agents omit `model:` and inherit the session model; set one only when the user
     or project explicitly selects an available model. Shipped specialists keep their
     current settings
   - Grant only the tools the agent's own instructions call; a security reviewer gets
     Read, Grep, Glob (plus Bash only to run a named scanner), and fixes go to an implementer

3. **Context Management**
   - Return concise results
   - Summarize complex analysis
   - Link to detailed artifacts

4. **Collaboration**
   - Reference relevant skills
   - Invoke other agents when needed
   - Follow established patterns

---

## Validation and Testing

### Validating Skills

```bash
# Validate skill structure
python3 .claude/skills/skill-creator/scripts/quick_validate.py \
    .claude/skills/my-skill

# Expected output: "Skill is valid!"
```

### Testing MCP Servers

```bash
# Check if MCP server is configured
claude mcp list

# Test MCP tool invocation
# (done within Claude Code conversation)
```

### Testing Slash Commands

```bash
# Test command expansion
/my-command arg1 arg2

# Verify prompt expansion is correct
```

### Testing Agents

```bash
# Test agent selection: describe a matching task, or name the agent explicitly.
# Selection is model judgment, so a natural-language request may pick another agent.

# Example:
# "Check security of authentication flow"
# → Expected to select security-auditor; "Use security-auditor to ..." names it explicitly
```

---

## Migration Guide

### From Monolithic to Extensible

If you have existing documentation or workflows:

1. **Identify Knowledge vs Execution**
   - Knowledge → Skills
   - Execution → Agents

2. **Extract Methodologies**
   - Create skills for best practices
   - Keep them focused and reusable

3. **Define Workflows**
   - Complex workflows → Agents
   - User-triggered → Slash commands

4. **Add External Integrations**
   - External APIs → MCP servers
   - Connect to existing skills

### Example Migration

**Before**: Monolithic deployment script

**After**:
- **deployment-runbook skill**: Deployment methodology
- **devops-automation agent**: Executes deployments
- **/deploy-production command**: User-triggered workflow
- **Health check script**: Bundled in skill

---

## Appendix: Project Structure

```
claude-code-agents/
├── .claude/
│   ├── skills/                    # Skills (Blue) — 30 total
│   │   ├── skill-creator/
│   │   ├── git-workflow/
│   │   ├── code-review-checklist/
│   │   ├── deployment-runbook/
│   │   ├── security-scan/
│   │   ├── api-contract-testing/
│   │   ├── ui-guidelines/
│   │   ├── ci-cd-templates/
│   │   ├── docker-deployment/
│   │   ├── handoff/
│   │   ├── context-escalation/
│   │   ├── kubernetes-ops/         # SRE/Cloud
│   │   ├── observability-stack/    # SRE/Cloud
│   │   ├── sre-runbooks/           # SRE/Cloud
│   │   ├── infrastructure-as-code/ # SRE/Cloud
│   │   ├── experiment-loop/        # Experimentation
│   │   ├── scheduled-tasks/        # Automation (CronCreate)
│   │   ├── worktree-workflow/      # Automation (EnterWorktree)
│   │   ├── remote-triggers/        # Automation (RemoteTrigger)
│   │   ├── multi-agent-orchestration/ # Automation (teams)
│   │   ├── browser-testing/        # Testing (Playwright MCP)
│   │   ├── execute/               # Orchestration
│   │   ├── investigate/           # Orchestration
│   │   ├── deep-read/             # Orchestration
│   │   ├── diverge/               # Divergence (parallel ideation)
│   │   ├── library-docs/          # MCP-powered
│   │   ├── deep-analysis/         # MCP-powered + Orchestration
│   │   ├── delivery/              # Delivery (provider-neutral outcome contract)
│   │   ├── repo-context/          # Delivery (read-only repo discovery)
│   │   └── verified-handoff/      # Delivery (check receipts bound to a commit)
│   │
│   ├── agents/                    # Agents (Orange) — 13 total
│   │   ├── architecture-planner.md
│   │   ├── security-auditor.md
│   │   ├── test-automation.md
│   │   ├── performance-optimizer.md
│   │   ├── devops-automation.md
│   │   ├── documentation-maintainer.md
│   │   ├── database-architect.md
│   │   ├── frontend-specialist.md
│   │   ├── api-backend.md
│   │   ├── incident-commander.md
│   │   ├── sre-specialist.md
│   │   ├── code-quality.md
│   │   └── meta-agent.md
│   │
│   ├── commands/                  # Slash Commands (Red) — 13 total
│   │   ├── commit-pr.md
│   │   ├── compact.md
│   │   ├── create-jira.md
│   │   ├── new-feature.md
│   │   ├── review-pr.md
│   │   ├── security-scan.md
│   │   ├── build-fix.md
│   │   ├── tdd.md
│   │   ├── quality-gate.md
│   │   ├── checkpoint.md
│   │   ├── save-session.md
│   │   ├── resume-session.md
│   │   └── optimize.md
│   │
│   ├── rules/                     # Instruction rules (guidance) — 7 total
│   │   ├── security.md
│   │   ├── code-quality.md
│   │   ├── fix-quality.md
│   │   ├── verification.md
│   │   ├── framework-integrity.md
│   │   ├── anti-anchoring.md
│   │   └── delivery.md
│   │
│   └── lib/                       # Shared infrastructure
│       ├── agent-templates.json
│       ├── sdlc-patterns.md
│       ├── agent-coordination.md
│       └── mcp-guide.md
│
├── EXTENSIBILITY.md               # This guide
├── CLAUDE.md                      # Claude Code instructions
├── README.md                      # Project overview
├── SKILLS-QUICKSTART.md           # Skills quick start
└── CHANGELOG.md                   # Version history
```

---

## Additional Resources

### Documentation
- [Skills Quickstart](./SKILLS-QUICKSTART.md)
- [Claude Code Documentation](https://docs.claude.com/claude-code)
- [MCP Documentation](https://modelcontextprotocol.io)

### Skills in This Project (30)
- `skill-creator`: Create new skills from templates
- `git-workflow`: Git best practices and conventions
- `code-review-checklist`: Systematic code review framework
- `deployment-runbook`: Deployment strategies and automation
- `api-contract-testing`: OpenAPI validation, PACT testing, mock servers
- `ui-guidelines`: React/Next.js patterns, Ant Design, responsive design
- `ci-cd-templates`: GitHub Actions, GitLab CI, deployment strategies
- `docker-deployment`: Multi-stage builds, Docker Compose, security
- `handoff`: Session continuity via HANDOFF.md
- `context-escalation`: Five-level context-pressure policy (truncate → drop-reads → fork-subagent → /compact → handoff)
- `execute`: Orchestrated task engine with parallel batch execution
- `investigate`: 8-phase root cause analysis protocol
- `deep-read`: 6-phase codebase reading engine
- `library-docs`: MCP-powered library documentation (context7)
- `deep-analysis`: MCP-powered deep reasoning (sequential-thinking)
- `diverge`: Divergent ideation — isolated parallel sub-agents + critic pass (the divergent complement to deep-analysis)
- `security-scan`: Security vulnerability scanning and OWASP checks
- `experiment-loop`: Autonomous metric-driven optimization (modify → measure → keep/discard)
- `scheduled-tasks`: CronCreate/CronDelete/CronList for recurring prompts and polling
- `worktree-workflow`: Git worktree isolation via EnterWorktree/ExitWorktree — explicit-request-only, session-scoped, single-instance (not a parallelism mechanism)
- `remote-triggers`: RemoteTrigger API for cross-session automation and scheduled agents
- `browser-testing`: Playwright MCP for E2E testing, visual regression, responsive design
- `multi-agent-orchestration`: Coordinator pattern, teams, background agents, SendMessage
- `kubernetes-ops`: Kubernetes operations, Helm charts, Karpenter, GitOps
- `observability-stack`: OpenTelemetry, Prometheus/Grafana, RED/USE metrics, SLI/SLO
- `sre-runbooks`: On-call handbook, postmortems, error budgets, chaos engineering
- `infrastructure-as-code`: Terraform/CDK/Pulumi patterns, IaC testing, state management
- `delivery`: Provider-neutral delivery contract, implementer/verifier roles, receipts
- `repo-context`: Read-only repository discovery (Git root, HEAD, dirty state, instructions)
- `verified-handoff`: Check receipts bound to an exact commit, verified against a manifest

### Agents in This Project
- `architecture-planner`: System design and API specifications
- `security-auditor`: Security scanning and OWASP compliance
- `test-automation`: Test generation and coverage analysis
- `performance-optimizer`: Performance analysis and optimization
- `devops-automation`: CI/CD, containerization, deployments
- `documentation-maintainer`: Documentation generation
- `database-architect`: Database design and optimization
- `frontend-specialist`: Frontend development and UI/UX
- `api-backend`: Backend API development
- `incident-commander`: Emergency response and triage
- `sre-specialist`: SRE, SLOs, error budgets, on-call, capacity and chaos engineering
- `code-quality`: Code review and quality assessment
- `meta-agent`: Generates new specialized agents

---

## Conclusion

Claude Code's extensibility system provides four complementary mechanisms:

1. **Skills** (Blue): Knowledge and methodology
2. **MCP** (Green): External tools and data
3. **Slash Commands** (Red): User-triggered workflows
4. **Subagents** (Orange): Isolated task execution

By understanding when and how to use each mechanism, you can create powerful, maintainable extensions that enhance Claude Code's capabilities while following best practices.

**Key Takeaways**:
- Use skills for knowledge, agents for execution
- Leverage MCP servers for external integrations
- Combine mechanisms for complex workflows
- Follow progressive disclosure principles
- Validate and test all extensions

---

**Version**: 3.2.0 - Team-ready: --dry-run/--uninstall, executable gap tests, CI green after 20 red runs, failure-mode docs; User-Global Install + opt-in autonomous cross-system migration; Self-Healing runbook split to SELF-HEALING.md; validate doc-accuracy check (the framework installs once into ~/.claude and applies to every project automatically; per-project fan-out retired; public repositioning + personal-leak scrub)
**License**: MIT
**Maintainer**: Claude Agents Project
