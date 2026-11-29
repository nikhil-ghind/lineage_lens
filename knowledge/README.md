# Knowledge corpus (global retrieval documents)
- `runbooks/<fault_type>.md`: one generic, hand-checked runbook per fault class; front matter `id: rb-<fault_type>`, `title`, `fault_types`, then a 150-250 word body.
- Runbooks must never name a pipeline-specific node id, table or column (the leakage check scans them).
- `case_cards/<incident_id>.md`: generated from dev-split incidents only by `sim/cards.py`; front matter `id: cc-<incident_id>`, `incident_id`, `pipeline`, `fault_type`, `root_cause_component`, then 2-4 sentences.
- Full format spec: `docs/workspace_format.md` §12. Retrieval turns each file into one `Chunk` with `chunk_id` = the front-matter `id`.
