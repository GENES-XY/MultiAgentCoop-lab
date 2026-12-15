def select_test(inputs):
    selected = inputs[0]
    for item in inputs:
        if item["size"] > selected["size"]:
            selected = item
    return selected["id"]
