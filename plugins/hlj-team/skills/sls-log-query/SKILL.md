---
name: sls-log-query
description: Read HLJ backend SLS logs through the shared AgentScope service for traceId or keyword incident investigation.
---

# HLJ SLS Log Query

This worker only investigates logs through the shared AgentScope service. The Router validates the request and runs `scripts/agent_scope_sls_query.py` before Codex starts. The response is masked and stored as `sls-query-result.json` in the current task directory.

The supported environments are `test`, `pre`, and `prod`. Every query must include a service and at least one exact condition (`trace_id` or `keyword`). The query window is at most seven days and the result limit is at most 50. Do not scan logs without a condition.

Use only the query result supplied in the task directory. Do not use Alibaba Cloud SDK credentials, local fallback scripts, cache refresh, write APIs, or other external services. State what the logs prove, distinguish inference from evidence, and mention gaps when the result is incomplete.

## Query key

The AgentScope gateway answers only requests that carry the team's shared query key. The wrapper reads it from `AGENT_SCOPE_SLS_API_KEY`, or else from `~/.config/hlj-ai-agents/agent-scope-sls-key` (directory 700, file 600). Neither is in this repository, so a new machine has to import it once:

```bash
python3 plugins/hlj-team/skills/sls-log-query/scripts/agent_scope_sls_key.py import
```

`./doctor.sh` reports whether the key is present. Without it every query fails with `401 SLS_QUERY_UNAUTHORIZED` and the task stops with `SLS_QUERY_FAILED`. Do not put the key in chat, the repository, a command line or a test.

## Source

The AgentScope wrapper and its key helper are copied from `hlj/ai/hlj-ai-agents/skills/流程agent/sls-log-query/scripts/` (`agent_scope_sls_query.py`, `agent_scope_sls_key.py`). The compatibility helper keeps only time validation and masking; the original local Alibaba Cloud SDK query path is omitted. The shared AgentScope service still holds the SLS credentials; since 2026-11-24 it also checks the shared query key described above.
