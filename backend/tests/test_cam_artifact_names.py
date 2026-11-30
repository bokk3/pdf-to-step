"""Every Fusion run writes cam_op1_fusion.f3d: the download name carries the time it was made."""

from __future__ import annotations

import datetime as dt

from app.api.cam import _stamped_name


def test_f3d_download_name_has_local_timestamp():
    iso = "2026-11-29T19:31:05+00:00"
    local = dt.datetime.fromisoformat(iso).astimezone()
    assert _stamped_name("cam_op1_fusion.f3d", iso) == f"cam_op1_fusion_{local:%Y-%m-%d_%H%M}.f3d"


def test_missing_or_bad_time_keeps_the_name():
    assert _stamped_name("cam_op1_fusion.f3d", None) == "cam_op1_fusion.f3d"
    assert _stamped_name("cam_op1_fusion.f3d", "gisteren") == "cam_op1_fusion.f3d"
