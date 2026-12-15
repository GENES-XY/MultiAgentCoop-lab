def organize(packet):
    best = None
    ids = []
    for item in packet["evidence"]:
        result = item.get("result") or item
        time = result.get("makespan")
        if time != None and (best == None or time < best):
            best = time
            ids = [item["id"]]
    return {"instruction":"说明最快排法和工期", "evidence_ids":ids}
