"""Coverage is over all inputs; correctness is conditional on matched human annotations."""
from collections import Counter, defaultdict
from string import hexdigits

from hot_semantics import LABELS


def _key(row):
    batch, ordinal, digest = (row.get(k) for k in ('batch_id', 'ordinal', 'sha256'))
    if not isinstance(batch, str) or not batch or type(ordinal) is not int or ordinal < 0:
        raise ValueError('invalid batch or ordinal')
    if not isinstance(digest, str) or len(digest) != 64 or digest.strip(hexdigits) or digest != digest.lower():
        raise ValueError('invalid sha256')
    return batch, ordinal


def audit(rows, gold=None):
    expected = {}
    for row in gold or ():
        key = _key(row)
        if key in expected or row.get('label') not in LABELS:
            raise ValueError('duplicate or invalid gold label')
        expected[key] = row
    statuses, reasons, labels = Counter(), Counter(), Counter()
    sources, classes = defaultdict(Counter), defaultdict(Counter)
    annotated = scored = correct = 0
    for row in rows:
        status = row['status']
        label = row.get('label')
        if status not in ('labeled', 'review', 'empty', 'pending'):
            raise ValueError('invalid status')
        if status == 'labeled':
            if label not in LABELS or label == 'uncertain':
                raise ValueError('invalid accepted label')
            labels[label] += 1
        else:
            reasons[row.get('reason') or status] += 1
        statuses[status] += 1
        sources[row.get('source', 'unknown')][status] += 1
        key = _key(row)
        if key not in expected:
            continue
        truth = expected[key]
        if not truth or row['sha256'] != truth['sha256']:
            raise ValueError('duplicate or mismatched gold evidence')
        expected[key] = None
        annotated += 1
        counts = classes[truth['label']]
        counts['total'] += 1
        if status == 'labeled':
            scored += 1
            correct += label == truth['label']
            counts['scored'] += 1
            counts['correct'] += label == truth['label']
    if any(expected.values()):
        raise ValueError('gold row not found in selection')
    total = sum(statuses.values())
    return dict(total=total, statuses=dict(statuses), labels=dict(labels), reasons=dict(reasons),
                sources=dict(sources), coverage=statuses['labeled'] / total if total else None,
                annotated=annotated, scored=scored, correct=correct, classes=dict(classes),
                accuracy=correct / scored if scored else None)


def enforce(report, min_coverage=0., min_accuracy=None):
    for field, threshold in [('coverage', min_coverage), ('accuracy', min_accuracy)]:
        if threshold is None:
            continue
        if not 0 <= threshold <= 1:
            raise ValueError(f'invalid {field} threshold')
        value = report[field]
        if value is None or value < threshold:
            raise ValueError(f'{field}={value} fails threshold {threshold}')
