import pytest
import typer
from ocular_implant import BusyError, WriterLock, exclusive, one_writer


class Job:
    def __init__(self, root):
        self.writer = WriterLock(root)

    @exclusive
    def build(self, inner=None):
        return inner() if inner else "built"


def test_one_writer_per_root_and_the_second_names_the_first(tmp_path):
    a, b = Job(tmp_path), Job(tmp_path)
    with a.writer("sync"):
        with pytest.raises(BusyError, match=r"sync, pid \d+, since"):
            b.build()
        assert a.build(a.build) == "built"                   # a job calling its own jobs holds it once
        with pytest.raises(BusyError):
            b.build()                                        # still held after the inner jobs
    assert b.build() == "built"
    assert (tmp_path / "_run" / "writer.lock").read_text() == ""


def test_a_job_that_raises_frees_the_lock(tmp_path):
    a, b = Job(tmp_path), Job(tmp_path)

    def boom():
        raise ValueError("no")

    with pytest.raises(ValueError):
        a.build(boom)
    assert b.build() == "built"


def test_a_command_exits_2_when_busy(tmp_path, capsys):
    with WriterLock(tmp_path)("nightly"), pytest.raises(typer.Exit) as exc:
        one_writer(Job(tmp_path).build)()
    assert exc.value.exit_code == 2 and "nightly, pid" in capsys.readouterr().err
