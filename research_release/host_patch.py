import ast


def patch_routes(source):
    tree = ast.parse(source)
    if any(isinstance(node, ast.ImportFrom) and node.module == "ponder_transition.web" for node in ast.walk(tree)):
        raise ValueError("Transition registration already exists")
    functions = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "register"]
    if len(functions) != 1:
        raise ValueError("Unexpected dashboard registration structure")
    calls = [node for node in functions[0].body if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call) and ast.unparse(node.value.func) == "app.register_blueprint"]
    if len(calls) != 1:
        raise ValueError("Expected one host blueprint registration")
    lines = source.splitlines(keepends=True)
    after = calls[0].end_lineno
    addition = "    from .ponder_transition.web import register as register_transition\n    register_transition(app, root)\n"
    result = "".join(lines[:after]) + addition + "".join(lines[after:])
    ast.parse(result)
    return result


def patch_modules(source):
    tree = ast.parse(source)
    assignments = [node for node in tree.body if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == "MODULES" for target in node.targets)]
    if len(assignments) != 1:
        raise ValueError("Unexpected module registry")
    modules = ast.literal_eval(assignments[0].value)
    if any(module["id"] == "transition" for module in modules):
        raise ValueError("Transition module already registered")
    after = assignments[0].end_lineno
    lines = source.splitlines(keepends=True)
    addition = "MODULES.append({'id': 'transition', 'label': 'Account transition', 'description': 'Observation-only account transition and independent strategy lab', 'panels': []})\n"
    result = "".join(lines[:after]) + addition + "".join(lines[after:])
    ast.parse(result)
    return result
