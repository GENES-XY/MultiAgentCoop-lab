def organize(packet):
    ids = []
    for item in packet["evidence"]:
        result = item.get("result") or item
        if result.get("won") and not result.get("timeout"):
            ids.append(item["id"])
    return {"instruction":"说明获胜打法与开局条件", "evidence_ids":ids}
