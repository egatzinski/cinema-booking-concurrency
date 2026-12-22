from __future__ import annotations

import pytest

from cinema_booking.cli import main


def test_cli_safe_modes_exit_zero(capsys):
    assert main(["--mode", "threads", "--customers", "20", "--seats", "5"]) == 0
    assert main(["--mode", "asyncio", "--customers", "20", "--seats", "5"]) == 0
    out = capsys.readouterr().out
    assert "double-booked seats: none" in out


def test_cli_repeat_reports_counts(capsys):
    main(["--mode", "threads", "--repeat", "3", "--customers", "10", "--seats", "3"])
    assert "double booking in 0 of 3 runs" in capsys.readouterr().out


@pytest.mark.parametrize("bad", [["--seats", "0"], ["--pay-success", "2"], ["--repeat", "0"]])
def test_cli_rejects_bad_arguments_with_a_usage_message(capsys, bad):
    with pytest.raises(SystemExit) as exc:
        main(bad)
    assert exc.value.code == 2
    assert "error:" in capsys.readouterr().err
