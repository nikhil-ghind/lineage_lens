"""The retrieval query built from an alert. Identical for every retrieval config."""


def query_from_alert(alert: dict) -> str:
    lines = [f"Failed run of {alert['dag_id']} for run date {alert['run_date']}."]
    for f in alert["failures"]:
        name = f["node"].split(".")[2] if f["node"].count(".") >= 2 else f["node"]
        lines.append(f"{f['status']} {name}: {f['message'][:300]}")
    return "\n".join(lines)
