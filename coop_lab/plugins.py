"""A small interpreted Python subset; submitted source is never exec/eval'd.

No imports, attributes other than dict.get/list.append, filesystem, network,
model calls, dynamic code, recursion, while loops or user-defined helpers.
This is an experimental local strategy interface, not a public code sandbox.
"""
import ast
from copy import deepcopy
from pathlib import Path
import json

from pilot.config import canonical, digest
from .protocol import public_check


class PluginError(ValueError):
    pass


class Returned(Exception):
    def __init__(self, value):
        self.value = value


class Interpreter:
    def __init__(self, packet):
        public_check(packet)
        self.env = {"packet": deepcopy(packet)}
        self.steps = 0

    def tick(self):
        self.steps += 1
        if self.steps > 10000:
            raise PluginError("Plugin instruction limit exceeded")

    def value(self, node):
        self.tick()
        if isinstance(node, ast.Constant) and type(node.value) in (str, int, float, bool, type(None)):
            return node.value
        if isinstance(node, ast.Name):
            return self.env[node.id]
        if isinstance(node, (ast.List, ast.Tuple)):
            return [self.value(x) for x in node.elts]
        if isinstance(node, ast.Dict):
            return {self.value(k): self.value(v) for k, v in zip(node.keys, node.values)}
        if isinstance(node, ast.Subscript):
            return self.value(node.value)[self.value(node.slice)]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            return not self.value(node.operand)
        if isinstance(node, ast.BoolOp):
            for child in node.values:
                value = self.value(child)
                if isinstance(node.op, ast.And) and not value:
                    return value
                if isinstance(node.op, ast.Or) and value:
                    return value
            return value
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            left, right = self.value(node.left), self.value(node.comparators[0])
            op = node.ops[0]
            if isinstance(op, ast.Eq): return left == right
            if isinstance(op, ast.NotEq): return left != right
            if isinstance(op, ast.In): return left in right
            if isinstance(op, ast.NotIn): return left not in right
            if isinstance(op, ast.Lt): return left < right
            if isinstance(op, ast.Gt): return left > right
        if isinstance(node, ast.Call) and not node.keywords:
            args = [self.value(a) for a in node.args]
            if isinstance(node.func, ast.Name) and node.func.id == "len" and len(args) == 1:
                return len(args[0])
            if isinstance(node.func, ast.Attribute):
                obj = self.value(node.func.value)
                if type(obj) is dict and node.func.attr == "get" and len(args) in (1, 2):
                    return obj.get(*args)
                if type(obj) is list and node.func.attr == "append" and len(args) == 1:
                    if len(obj) >= 128:
                        raise PluginError("Plugin collection limit exceeded")
                    # No cyclic structures or aliases that grow recursively.
                    if len(canonical(args[0])) > 12000:
                        raise PluginError("Plugin value too large")
                    obj.append(deepcopy(args[0]))
                    return None
        raise PluginError(f"Unsupported expression: {type(node).__name__}")

    def block(self, nodes):
        for node in nodes:
            self.tick()
            if isinstance(node, ast.Return):
                raise Returned(self.value(node.value))
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                self.env[node.targets[0].id] = self.value(node.value)
            elif isinstance(node, ast.If):
                self.block(node.body if self.value(node.test) else node.orelse)
            elif isinstance(node, ast.For) and isinstance(node.target, ast.Name) and not node.orelse:
                items = self.value(node.iter)
                if not isinstance(items, (list, tuple)) or len(items) > 128:
                    raise PluginError("Only bounded lists can be iterated")
                for item in list(items):
                    self.env[node.target.id] = item
                    self.block(node.body)
            elif isinstance(node, ast.Expr):
                self.value(node.value)
            else:
                raise PluginError(f"Unsupported statement: {type(node).__name__}")


def parse(source, *, name="organize", argument="packet"):
    if not isinstance(source, str) or len(source.encode()) > 16000:
        raise PluginError("Plugin source limit is 16 KB")
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        raise PluginError(f"Invalid Python: line {exc.lineno}") from None
    if len(list(ast.walk(tree))) > 600 or len(tree.body) != 1:
        raise PluginError(f"Exactly one bounded {name}({argument}) function is required")
    func = tree.body[0]
    if (not isinstance(func, ast.FunctionDef) or func.name != name or func.decorator_list or
            len(func.args.args) != 1 or func.args.args[0].arg != argument or func.args.defaults or
            func.args.vararg or func.args.kwarg or func.args.kwonlyargs or func.args.posonlyargs):
        raise PluginError(f"Expected def {name}({argument}), without decorators/defaults")
    forbidden = (ast.Import, ast.ImportFrom, ast.While, ast.With, ast.Try, ast.Lambda,
                 ast.ClassDef, ast.AsyncFunctionDef, ast.Await, ast.Global, ast.Nonlocal,
                 ast.BinOp, ast.ListComp, ast.DictComp, ast.GeneratorExp)
    for node in ast.walk(func):
        if isinstance(node, forbidden) or (isinstance(node, ast.Name) and node.id.startswith("_")):
            raise PluginError("Unsupported Python capability")
        if isinstance(node, ast.Attribute) and node.attr not in {"get", "append"}:
            raise PluginError("Only dict.get and list.append are supported")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id != "len":
            raise PluginError("Only len, dict.get and list.append calls are supported")
    return func


def run_plugin(source, packet):
    func = parse(source)
    interpreter = Interpreter(packet)
    try:
        interpreter.block(func.body)
    except Returned as result:
        value = result.value
    except (KeyError, TypeError, IndexError, RecursionError) as exc:
        raise PluginError(f"Invalid plugin operation: {type(exc).__name__}") from None
    else:
        raise PluginError("Plugin must return a mapping")
    if not isinstance(value, dict) or set(value) != {"instruction", "evidence_ids"}:
        raise PluginError("Return exactly instruction and evidence_ids")
    if not isinstance(value["instruction"], str) or len(value["instruction"]) > 4000:
        raise PluginError("Instruction must be a string of at most 4000 characters")
    ids = value["evidence_ids"]
    allowed = {e["id"] for e in packet["evidence"]}
    if not isinstance(ids, list) or any(not isinstance(x, str) or x not in allowed for x in ids):
        raise PluginError("Plugin referenced unavailable evidence")
    return {**value, "instructions_executed": interpreter.steps}


def register(directory, body):
    if not isinstance(body, dict) or set(body) != {"name", "kind", "source"}:
        raise PluginError("Strategy requires name, kind, source")
    if not isinstance(body["name"], str) or not 1 <= len(body["name"]) <= 80:
        raise PluginError("Strategy name must contain 1..80 characters")
    if body["kind"] not in {"prompt", "python"}:
        raise PluginError("Choose prompt or python")
    if not isinstance(body["source"], str) or not body["source"].strip() or len(body["source"].encode()) > 16000:
        raise PluginError("Source must be nonempty and at most 16 KB")
    if body["kind"] == "python":
        parse(body["source"])
    item = {**body, "id": "user-" + digest(body)[:16], "sha256": digest(body)}
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / (item["id"] + ".json")
    if target.exists() and json.loads(target.read_text(encoding="utf-8")) != item:
        raise PluginError("Strategy hash collision")
    target.write_text(canonical(item), encoding="utf-8")
    return item


EXAMPLE = '''def organize(packet):
    selected = []
    for failed in packet["evidence"]:
        if failed["result"]["valid"] == False:
            selected.append(failed["id"])
            for other in packet["evidence"]:
                if other["action"] == failed["action"] and other["result"]["valid"] == True:
                    selected.append(other["id"])
    return {"instruction": "Contrast each failed trial with a successful trial of the same action. Explain applicability and uncertainty; let the receiver decide.", "evidence_ids": selected}
'''
