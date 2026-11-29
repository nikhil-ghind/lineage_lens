"""The six diagnostic tools (BUILD_PLAN.md §5.4) and their registry."""

from lineage_lens.schemas import Tool
from lineage_lens.tools.context import make_context, node_to_table, table_to_node
from lineage_lens.tools.diff import InspectSchemaConfigDiff
from lineage_lens.tools.ledger import EvidenceLedger
from lineage_lens.tools.lineage_tool import QueryLineage
from lineage_lens.tools.logs import SearchTaskLogs
from lineage_lens.tools.retrieve import RetrieveRunbookOrIncident
from lineage_lens.tools.runs import GetFailedRun
from lineage_lens.tools.sql import RunReadonlySql

TOOLS: dict[str, Tool] = {
    t.name: t
    for t in (
        GetFailedRun(), SearchTaskLogs(), QueryLineage(), InspectSchemaConfigDiff(),
        RunReadonlySql(), RetrieveRunbookOrIncident(),
    )
}

__all__ = [
    "TOOLS", "EvidenceLedger", "make_context", "table_to_node", "node_to_table",
    "GetFailedRun", "SearchTaskLogs", "QueryLineage", "InspectSchemaConfigDiff",
    "RunReadonlySql", "RetrieveRunbookOrIncident",
]
