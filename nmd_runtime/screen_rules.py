"""Compile only numeric stock comparisons to SQLite's three-valued predicates."""
import ast
import math
import re

OPS = {ast.Lt:'<', ast.LtE:'<=', ast.Gt:'>', ast.GtE:'>=', ast.Eq:'=', ast.NotEq:'!='}
SCALE = {'k':'e3', 'm':'e6', 'b':'e9', 't':'e12'}


def predicate(text, fields):
    if not text or len(text) > 512 or not re.fullmatch(r'[A-Za-z0-9_.<>=!() +\-]+', text):
        raise ValueError('expected a numeric screening expression (maximum 512 characters)')
    scaled = re.sub(r'\b(\d+(?:\.\d+)?)([kmbt])\b', lambda m: m[1]+SCALE[m[2]], text.strip())
    try:
        tree = ast.parse(scaled, mode='eval')
    except (SyntaxError, RecursionError) as exc:
        raise ValueError('invalid screening expression') from exc
    if sum(1 for _ in ast.walk(tree)) > 100:
        raise ValueError('screening expression too complex')
    params = []
    used = set()

    def operand(node):
        if isinstance(node, ast.Name):
            if node.id not in fields:
                raise ValueError(f'{node.id} is not available; choose from {", ".join(fields)}')
            used.add(node.id)
            return node.id
        sign = 1
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            sign = -1 if isinstance(node.op, ast.USub) else 1
            node = node.operand
        if isinstance(node, ast.Constant) and type(node.value) in (int, float) and abs(node.value) <= 1e30 and math.isfinite(node.value):
            params.append(sign * float(node.value))
            return '?'+str(len(params))
        raise ValueError('expected a field or finite numeric literal')

    def clause(node):
        if isinstance(node, ast.Compare) and all(type(op) in OPS for op in node.ops):
            sides = [operand(x) for x in [node.left, *node.comparators]]
            return '('+' AND '.join(f'{sides[i]} {OPS[type(op)]} {sides[i+1]}' for i,op in enumerate(node.ops))+')'
        if isinstance(node, ast.BoolOp):
            joiner = ' AND ' if isinstance(node.op, ast.And) else ' OR '
            return '('+joiner.join(clause(x) for x in node.values)+')'
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            return '(NOT '+clause(node.operand)+')'
        raise ValueError('expected comparisons joined with and/or/not')

    sql = clause(tree.body)
    if not used:
        raise ValueError('rule must compare at least one stock field')
    return sql, params
