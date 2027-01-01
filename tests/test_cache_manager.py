"""CacheManager 失败缓存测试：payload/attempts 持久化、旧格式兼容、损坏容错、截断。"""
from __future__ import annotations

import json
import time

from tests.helpers import make_msg

from dyf_core.cache_manager import CacheManager


def _failed_file(tmp_path):
    return tmp_path / "failed_sends.json"


def test_add_failed_with_payload_persists_and_reloads(tmp_path):
    cm = CacheManager(str(tmp_path))
    msg = make_msg().to_dict()
    payload = {
        "version": 1,
        "items": [
            {
                "kind": "default",
                "card_image": False,
                "media": ["https://img/1.jpg"],
                "with_text": True,
            }
        ],
    }
    before = int(time.time())
    cm.add_failed("qq:group:100", msg, payload)
    after = int(time.time())

    assert _failed_file(tmp_path).exists()
    assert len(cm.get_failed()) == 1

    cm2 = CacheManager(str(tmp_path))
    failed = cm2.get_failed()
    assert len(failed) == 1
    entry = failed[0]
    assert entry["target"] == "qq:group:100"
    assert entry["msg"]["message_id"] == msg["message_id"]
    assert entry["payload"] == payload
    assert entry["attempts"] == 0
    assert before <= entry["ts"] <= after


def test_increment_attempts_only_matches_target_and_msg_id(tmp_path):
    cm = CacheManager(str(tmp_path))
    msg1 = make_msg(message_id="m1").to_dict()
    msg2 = make_msg(message_id="m2").to_dict()
    cm.add_failed("target-a", msg1)
    cm.add_failed("target-a", msg2)
    cm.add_failed("target-b", msg1)

    assert cm.increment_attempts("target-a", "m1") == 1
    assert cm.increment_attempts("target-a", "m1") == 2

    by_key = {
        (e["target"], e["msg"]["message_id"]): e["attempts"] for e in cm.get_failed()
    }
    assert by_key == {
        ("target-a", "m1"): 2,
        ("target-a", "m2"): 0,
        ("target-b", "m1"): 0,
    }

    # 新实例从磁盘读回一致
    cm2 = CacheManager(str(tmp_path))
    by_key2 = {
        (e["target"], e["msg"]["message_id"]): e["attempts"] for e in cm2.get_failed()
    }
    assert by_key2 == by_key


def test_increment_attempts_returns_max_across_duplicate_entries(tmp_path):
    # 预置两条同 (target, msg_id) 条目（attempts 1 与 3），验证各自 +1 且返回最大值
    msg = make_msg(message_id="dup").to_dict()
    entries = [
        {"target": "t", "msg": msg, "ts": 1, "attempts": 1},
        {"target": "t", "msg": make_msg(message_id="other").to_dict(), "ts": 2, "attempts": 0},
        {"target": "t", "msg": msg, "ts": 3, "attempts": 3},
    ]
    _failed_file(tmp_path).write_text(
        json.dumps(entries, ensure_ascii=False), encoding="utf-8"
    )
    cm = CacheManager(str(tmp_path))
    assert cm.increment_attempts("t", "dup") == 4
    attempts = [e["attempts"] for e in cm.get_failed()]
    assert attempts == [2, 0, 4]
    # 持久化后新实例读数一致
    assert [e["attempts"] for e in CacheManager(str(tmp_path)).get_failed()] == [2, 0, 4]


def test_remove_failed_only_removes_matching_entry(tmp_path):
    cm = CacheManager(str(tmp_path))
    msg1 = make_msg(message_id="m1").to_dict()
    msg2 = make_msg(message_id="m2").to_dict()
    cm.add_failed("target-a", msg1)
    cm.add_failed("target-a", msg2)
    cm.add_failed("target-b", msg1)

    cm.remove_failed("target-a", "m1")
    remaining = {
        (e["target"], e["msg"]["message_id"]) for e in cm.get_failed()
    }
    assert remaining == {("target-a", "m2"), ("target-b", "m1")}

    cm2 = CacheManager(str(tmp_path))
    assert {
        (e["target"], e["msg"]["message_id"]) for e in cm2.get_failed()
    } == remaining

    # 删除不存在项不改动缓存
    cm2.remove_failed("target-x", "m9")
    assert len(cm2.get_failed()) == 2


def test_legacy_entries_without_attempts_or_payload_load(tmp_path):
    old_msg = make_msg(message_id="old").to_dict()
    data = [
        "not-a-dict",
        {"target": "qq:group:1", "msg": old_msg, "ts": 123},
    ]
    _failed_file(tmp_path).write_text(
        json.dumps(data, ensure_ascii=False), encoding="utf-8"
    )
    cm = CacheManager(str(tmp_path))
    failed = cm.get_failed()
    assert len(failed) == 1
    entry = failed[0]
    assert entry["target"] == "qq:group:1"
    assert entry["attempts"] == 0
    assert entry.get("payload") is None
    assert entry["ts"] == 123

    # 旧条目可正常累加/删除
    assert cm.increment_attempts("qq:group:1", "old") == 1
    cm.remove_failed("qq:group:1", "old")
    assert cm.get_failed() == []


def test_corrupted_json_returns_empty_without_raising(tmp_path):
    bad_dir = tmp_path / "bad"
    bad_dir.mkdir()
    (bad_dir / "failed_sends.json").write_text("{not valid json", encoding="utf-8")
    cm = CacheManager(str(bad_dir))
    assert cm.get_failed() == []

    non_list_dir = tmp_path / "non_list"
    non_list_dir.mkdir()
    (non_list_dir / "failed_sends.json").write_text(
        json.dumps({"target": "x"}), encoding="utf-8"
    )
    cm2 = CacheManager(str(non_list_dir))
    assert cm2.get_failed() == []


def test_persist_false_does_not_write_file(tmp_path):
    cm = CacheManager(str(tmp_path), persist=False)
    cm.add_failed("qq:group:100", make_msg().to_dict(), {"version": 1, "items": []})
    assert not _failed_file(tmp_path).exists()
    # persist=False 下计数仅内存生效，不落盘
    assert cm.increment_attempts("qq:group:100", "1001") == 1
    cm.remove_failed("qq:group:100", "1001")
    assert not _failed_file(tmp_path).exists()


def test_add_failed_truncates_to_last_500(tmp_path):
    cm = CacheManager(str(tmp_path))
    msg = make_msg().to_dict()
    for i in range(502):
        m = dict(msg)
        m["message_id"] = str(i)
        cm.add_failed(f"target-{i}", m)

    failed = cm.get_failed()
    assert len(failed) == 500
    assert failed[0]["target"] == "target-2"
    assert failed[-1]["target"] == "target-501"

    reloaded = CacheManager(str(tmp_path)).get_failed()
    assert len(reloaded) == 500
    assert reloaded[0]["target"] == "target-2"
    assert reloaded[-1]["target"] == "target-501"
