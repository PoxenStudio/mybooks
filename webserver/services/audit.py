import json
import logging
from datetime import datetime, timezone

logger = logging.getLogger("mybooks.audit")


def log_event(action: str, *, operator_id: int = 0, book_id: int = 0, ip: str = "", result: str = "ok", **fields) -> None:
    payload = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "event": "mybooks.audit",
        "action": action,
        "operator_id": int(operator_id or 0),
        "book_id": int(book_id or 0),
        "ip": str(ip or "")[:80],
        "result": result,
    }
    payload.update(fields)
    logger.info(json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str))
