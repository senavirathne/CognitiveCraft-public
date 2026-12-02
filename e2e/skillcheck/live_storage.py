"""SKILL-STORAGE: repository and retrieval-cache claims checked by changing a stopped world, then playing."""
from __future__ import annotations

import re
import shutil
import uuid

from run import family


def catalog(h) -> str:
    """The catalog line without the counter of recent model calls, which a restart may reset."""
    return re.sub(r"recentModelCalls=\d+", "", h.command("PlayerA", "/aivillage kernel catalog", "catalog="))


@family("SKILL-STORAGE")
def storage(h, checks):
    from suite import delivery, reconnect_players
    h.fresh(known=True)
    before = catalog(h)
    data = h.root / "server/game/world/data/cognitivecraft"
    h.stop("server")
    h.wait(lambda: not h.action("PlayerA", "snapshot")["play"], "Server stop disconnect PlayerA")
    part = data / "skills/v1/staging" / f"{uuid.uuid4()}.part"
    part.write_bytes(b"bytes of an interrupted publication attempt")
    shutil.rmtree(data / "cache/retrieval/v1")
    h.event("fixture-setup", {"stalePart": str(part), "deleted": "cache/retrieval/v1"})
    h.start("server")
    reconnect_players(h, ["PlayerA"])
    after = catalog(h)
    checks.expect("skill-repository/RG-008", not part.exists() and after == before,
                  f"part file present={part.exists()}; catalog unchanged={after == before}: {after[:300]}")
    h.release_gate()
    calls = h.model_calls()
    result = delivery(h)
    reused = h.model_calls() == calls
    checks.expect("skill-repository/RG-009", after == before and reused,
                  f"catalog unchanged={after == before}; model calls {calls} -> {h.model_calls()}; delivery {str(result)[:200]}")
    h.stop("server")
    metadata = data / "cache/retrieval/v1/metadata.bin"
    rebuilt = metadata.is_file() and metadata.read_bytes()[:4] == b"CCRI"
    checks.expect("capability-retrieval/RG-004", after == before and reused and rebuilt,
                  f"catalog unchanged={after == before}; no model call={reused}; metadata.bin rebuilt={rebuilt}")
