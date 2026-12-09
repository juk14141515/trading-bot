import ast


def patch_source(source):
    tree = ast.parse(source)
    if any(isinstance(node, ast.ImportFrom) and node.module == 'watchdog_channels' for node in tree.body):
        raise ValueError('Channel repair already present; review current source')
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'notify']
    if len(calls) != 1:
        raise ValueError('Expected one watchdog notifier call')
    call = calls[0]
    if len(call.args) != 4 or not any(keyword.arg == 'force_test' for keyword in call.keywords):
        raise ValueError('Notifier signature changed')
    lines = source.splitlines(keepends=True)
    if call.lineno != call.end_lineno:
        raise ValueError('Unexpected notifier formatting; review source')
    line = lines[call.lineno - 1]
    replacement = "notify_channels(report, previous, time.time(), os.environ, force_test=args.test_alert or not previous)"
    lines[call.lineno - 1] = line[:call.col_offset] + replacement + line[call.end_col_offset:]
    imports = [node for node in tree.body if isinstance(node, (ast.Import, ast.ImportFrom))]
    lines.insert(max(node.end_lineno for node in imports), 'from watchdog_channels import notify_channels\n')
    result = ''.join(lines)
    compile(result, 'service_runner.py', 'exec')
    return result
