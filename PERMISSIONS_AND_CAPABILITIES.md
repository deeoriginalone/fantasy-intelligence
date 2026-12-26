# Permissions and capability audit

**Configuration is not authorization.** `tools` in custom agents requests VS Code tool categories, but actual availability depends on GitHub Copilot/VS Code version, trust, extension, workspace, model, policy, tool approvals, MCP servers and user account. Agent handoff buttons and subagent delegation are distinct features; neither guarantees automatic chaining. `send: false` requires user initiation. Never bypass approval prompts.

| Capability | Intended agents | Default boundary | Verify in VS Code |
|---|---|---|---|
| Search/read files and git status | All | Autonomous within accessible workspace | Agent tools list and actual read |
| Create/edit code and tests | Implementer, specialists, QA, CI | Scoped task only | Test small harmless edit on branch |
| Create/edit docs and reports | Documentation, Continuity, all report authors | Evidence-based, canonical trigger rules | Write test report, inspect diff |
| Execute commands and tests | Implementer, QA, DevOps, CI | Non-destructive, approval where prompted | Run safe `git status`, focused tests |
| Delete obsolete code/files | Implementer with Guardian review | Exact path, impact review, backup and regression; never bulk delete | Review diff before execution |
| Native UI handoffs | Director, Implementer, QA, Guardian, Docs, Release | Manual handoff, `send: false` | Agent picker/handoff button |
| Subagent delegation | Director and specialists | Only when `agent` tool is actually available | Agent tools and trial delegation |
| Browser automation | Browser QA | Only if browser tool/extension exists | Check tools and run harmless page visit |
| MCP, GitHub APIs, issue/PR operations | Capability Auditor, Release | Requires configured trusted connectors and auth | Inspect available MCP tools |
| Docker, runtime, CI, remote SSH | DevOps, CI | Local diagnostics only until approved | Inspect tools, connectivity, command prompts |
| Commit, push, deployment | Release | Commit only if user policy permits; push/deploy explicit authorization | Inspect git permissions and branch protection |
| Schema migrations, destructive DB, secrets | PostgreSQL, Security | Explicit approval, backup, recovery rehearsal | Inspect migration plan, never test destructively |
| Fantasy lineup, waiver, trade, Survivor submission | None | Forbidden: read-only decision support | Check integrations and write endpoints |

## Capability audit checklist
1. Confirm installed VS Code and Copilot Chat versions, repository trust and workspace root.
2. Verify each `.github/agents/*.agent.md` is recognized in the agent selector; check parsing errors and handoff target names.
3. For each agent, inspect tool list. Confirm `read`, `search`, `edit`, `execute`, `agent` are recognized or adapt to supported tool IDs; never claim automatic access from frontmatter alone.
4. Test harmless read, scoped write, terminal test, report write and manual handoff on a temporary branch. Record prompts and failures.
5. Verify any desired browser, MCP, GitHub issue/PR, remote SSH or Docker tool is separately configured. No imaginary connector capability.
6. Produce `reports/agent-capability-audit.md` with columns agent, task, configured tool, observed result, approval needed, remediation. Do not commit generated reports without review.
7. Re-run after VS Code/Copilot updates or extension changes.
