import pytest

from nmd_runtime.clean_quality import audit, enforce


ROW = dict(batch_id='r', ordinal=0, sha256='0' * 64, source='wire', status='labeled', label='other')
REVIEW = ROW | dict(ordinal=1, status='review', reason='disputed', label=None)


def test_abstentions_do_not_inflate_correctness():
    report = audit([ROW, REVIEW], [ROW | dict(label='promotion'), REVIEW | dict(label='other')])
    assert (report['coverage'], report['accuracy'], report['scored']) == (0.5, 0, 1)
    assert report['reasons'] == {'disputed': 1}
    enforce(report, 0.5, 0)
    with pytest.raises(ValueError, match='coverage'):
        enforce(report, 0.6)
    with pytest.raises(ValueError, match='accuracy'):
        enforce(audit([ROW]), min_accuracy=0)
    assert audit([REVIEW], [REVIEW | dict(label='other')])['accuracy'] is None


@pytest.mark.parametrize('gold', [[ROW, ROW], [ROW | dict(sha256='1' * 64)],
                                  [ROW | dict(ordinal=2)], [ROW | dict(label='wrong')]])
def test_mismatched_gold_rejected(gold):
    with pytest.raises(ValueError):
        audit([ROW], gold)
