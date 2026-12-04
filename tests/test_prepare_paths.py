import sqlite3
from contextlib import closing

import pytest

from test_prepare_revisions import isolated, raw_row, stored_rows, write_rows


@pytest.mark.parametrize("force", [False, True])
def test_invalid_line_aborts_whole_manifest_before_touching_state(isolated, tmp_path, force, capsys):
    src, dst, state, run = isolated
    write_rows(src / "board=news" / "valid.parquet", [raw_row()])
    write_rows(tmp_path / "outside.parquet", [raw_row()])
    manifest = tmp_path / "selection.txt"
    bad = "../outside.parquet"
    manifest.write_text(f"board=news/valid.parquet\n{bad}\n", encoding="utf-8")
    with pytest.raises(SystemExit) as failure:
        run("--paths", str(manifest), *(["--force"] if force else []))
    assert failure.value.code != 0
    assert bad in capsys.readouterr().err
    assert not state.exists()
    assert not dst.exists()


@pytest.mark.parametrize("kind", ["missing", "outside", "sibling", "directory", "suffix", "bad-footer", "symlink"])
def test_invalid_input_keeps_existing_checkpoint_byte_for_byte(isolated, tmp_path, kind, capsys):
    src, dst, state, run = isolated
    valid = src / "board=news" / "valid.parquet"
    write_rows(valid, [raw_row()])
    run()
    before = state.read_bytes()
    files = list(dst.rglob("*.parquet"))
    bad = src / "invalid.parquet"
    if kind == "outside":
        bad = tmp_path / "outside.parquet"
        write_rows(bad, [raw_row()])
    elif kind == "sibling":
        bad = src.with_name(src.name + "-other") / "sibling.parquet"
        write_rows(bad, [raw_row()])
    elif kind == "directory":
        bad.mkdir()
    elif kind == "suffix":
        bad = src / "not-parquet.txt"
        write_rows(bad, [raw_row()])
    elif kind == "bad-footer":
        bad.write_text("not parquet", encoding="utf-8")
    elif kind == "symlink":
        outside = tmp_path / "outside.parquet"
        write_rows(outside, [raw_row()])
        try:
            bad.symlink_to(outside)
        except OSError as exc:
            pytest.skip(f"Cannot create test symlink: {exc}")
    manifest = tmp_path / "selection.txt"
    manifest.write_text(f"{valid}\n{bad}\n", encoding="utf-8")
    with pytest.raises(SystemExit) as failure:
        run("--paths", str(manifest), "--force")
    assert failure.value.code != 0
    assert str(bad) in capsys.readouterr().err
    assert state.read_bytes() == before
    assert list(dst.rglob("*.parquet")) == files


def test_relative_and_cninfo_absolute_manifest_and_force(isolated, tmp_path, capsys):
    src, dst, state, run = isolated
    news = src / "board=news" / "one.parquet"
    pdf = tmp_path / "cninfo" / "two.parquet"
    write_rows(news, [raw_row()])
    write_rows(pdf, [raw_row(code="pdf", text="Parsed PDF contains an announcement")])
    manifest = tmp_path / "selection.txt"
    run("--dump-paths", str(manifest))
    assert set(manifest.read_text(encoding="utf-8").splitlines()) == {str(news), str(pdf)}
    manifest.write_text(f"board=news/one.parquet\n{pdf}\n", encoding="utf-8")
    run("--paths", str(manifest))
    assert {r["code"] for r in stored_rows(dst)} == {"article", "pdf"}
    capsys.readouterr()
    run("--paths", str(manifest))
    assert "文件未变化" in capsys.readouterr().out
    run("--paths", str(manifest), "--force")
    assert "已读文件但没有新增" in capsys.readouterr().out
    assert len(stored_rows(dst)) == 2
    with closing(sqlite3.connect(state)) as db:
        assert {path for (path,) in db.execute("SELECT path FROM files")} == {str(news), str(pdf)}
