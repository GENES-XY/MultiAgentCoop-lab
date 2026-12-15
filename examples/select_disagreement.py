def select_test(inputs):
    selected = inputs[0]
    for item in inputs:
        if item["disagreement"] > selected["disagreement"]:
            selected = item
    return selected["id"]
