def organize(packet):
    ids = []
    for item in packet["evidence"]:
        result = item.get("result") or {}
        if item.get("condition") == packet["target"].get("state"):
            if result.get("effective"):
                ids.append(item["id"])
    return {"instruction":"优先分享条件匹配的有效优化", "evidence_ids":ids}
