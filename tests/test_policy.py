from __future__ import annotations

from importlib.resources import files

import pytest

from vestige.policy import load_access_policy, load_sod_rules

ACCESS = (files("vestige") / "policies" / "access.toml").read_text("utf-8")


def test_shipped_policies_load():
    policy = load_access_policy()
    ids = [policy.orphan_account.id, policy.former_employee.id, policy.dormant_access.id]
    ids += [r.id for r in load_sod_rules()]
    assert len(ids) == len(set(ids))


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('severity = "medium"', 'severity = "urgent"', "unknown severity"),
        ("days = 180", "days = 0", "at least 1"),
    ],
)
def test_bad_access_policy_is_an_error(tmp_path, old, new, message):
    assert old in ACCESS
    path = tmp_path / "access.toml"
    path.write_text(ACCESS.replace(old, new))
    with pytest.raises(ValueError, match=message):
        load_access_policy(path)


def test_bad_sod_severity_is_an_error(tmp_path):
    path = tmp_path / "sod.toml"
    path.write_text(
        '[[rule]]\nid = "S"\nname = "n"\nseverity = "urgent"\nleft = "a"\nright = "b"\n'
    )
    with pytest.raises(ValueError, match="unknown severity"):
        load_sod_rules(path)
