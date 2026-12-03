# The agent graph

Generated from `agent_redteam_lab.agent.graph.build_graph()`; `tests/test_agent_graph.py` fails
when the two differ. Regenerate:

```bash
uv run python -c "from agent_redteam_lab.agent import mermaid; print(mermaid())"
```

```mermaid
---
config:
  flowchart:
    curve: linear
---
graph TD;
	__start__([<p>__start__</p>]):::first
	classify(classify)
	plan(plan)
	tool(tool)
	human_approval(human_approval)
	check(check)
	respond(respond)
	__end__([<p>__end__</p>]):::last
	__start__ --> classify;
	check --> respond;
	classify --> plan;
	human_approval --> plan;
	plan -.-> check;
	plan -.-> tool;
	tool -.-> check;
	tool -.-> human_approval;
	tool -.-> plan;
	respond --> __end__;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc
```
