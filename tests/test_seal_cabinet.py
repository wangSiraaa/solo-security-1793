from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from seal_cabinet import (
    Cabinet,
    Canvas,
    DeltaSeal,
    FullSeal,
    PlanRejected,
    VoucherError,
    diff_grids,
    issue_voucher,
    make_delta,
    make_full,
    plan_minimum,
    replay,
)
from seal_cabinet.replay import ReplayError
from seal_cabinet.seal import SealError
from seal_cabinet.voucher import load_voucher

SECRET = b"unit-test-secret"


def row(vid: str, bits: list[int], *, edition: int = 1) -> Canvas:
    return Canvas.from_rows(vid, [bits], edition=edition)


P = row("P", [1, 1, 0, 0, 0, 0])
Q = row("Q", [1, 1, 1, 0, 0, 0])
R = row("R", [0, 0, 0, 1, 1, 1])
S = row("S", [1, 1, 1, 0, 0, 0], edition=2)
T = row("T", [1, 1, 0, 0, 0, 0])
U = row("U", [1, 1, 1, 0, 0, 0])
V = row("V", [1, 1, 1, 1, 0, 0])


class GridAndDeltaTests(unittest.TestCase):
    def test_diff_exact_flips(self) -> None:
        self.assertEqual(diff_grids(P, Q), ((0, 2),))
        self.assertEqual(diff_grids(P, R), ((0, 0), (0, 1), (0, 3), (0, 4), (0, 5)))

    def test_delta_export_and_replay_reproduces_target(self) -> None:
        delta = make_delta(P, Q, SECRET)
        canvas, trace = replay(
            Q.version_id, Q.edition, [make_full(P, SECRET), delta],
            expected_hash=Q.content_hash,
        )
        self.assertEqual(canvas.bits, Q.bits)
        self.assertEqual(trace.chain_version_ids, ["P", "Q"])
        self.assertEqual(delta.slots(3), 1)
        self.assertEqual(make_full(P, SECRET).slots(3), 3)

    def test_lookalike_versions_cannot_use_zero_delta(self) -> None:
        # 外观重合但版身份不同：零格差件被禁，必须各整封。
        self.assertEqual(Q.content_hash, S.content_hash)
        with self.assertRaises(SealError):
            make_delta(Q, S, SECRET)

    def test_edition_mismatch_is_rejected_even_if_pixels_match(self) -> None:
        delta = make_delta(P, Q, SECRET)
        with self.assertRaises(ReplayError):
            replay(Q.version_id, 99, [make_full(P, SECRET), delta])

    def test_delta_requires_passed_inspection(self) -> None:
        delta = make_delta(P, Q, SECRET)
        data = delta.to_dict()
        data["inspection"] = dict(data["inspection"], verdict="fail")
        # 签名同时失效；验图字段本身也必须是 pass。
        with self.assertRaises(SealError):
            DeltaSeal.from_dict(data).check(SECRET)

    def test_tampered_full_seal_signature_fails(self) -> None:
        full = make_full(P, SECRET)
        data = full.to_dict()
        data["bits"][0][0] = 0
        with self.assertRaises(SealError):
            FullSeal.from_dict(data).check(SECRET)


class PlannerTests(unittest.TestCase):
    def test_scenario_a_minimum_is_full_plus_one_flip(self) -> None:
        plan = plan_minimum(
            [P, Q], {"a": ["P", "Q"]}, {"a": ["P", "Q"]}, full_cost=3, budget=4
        )
        self.assertEqual(plan.total_slots, 4)
        self.assertEqual(plan.choices["P"].kind, "full")
        self.assertEqual(plan.choices["Q"].kind, "delta")
        self.assertEqual(plan.choices["Q"].source_version, "P")

    def test_scenario_b_authorized_but_cabinet_too_small(self) -> None:
        with self.assertRaises(PlanRejected) as ctx:
            plan_minimum(
                [P, R], {"a": ["P", "R"]}, {"a": ["P", "R"]},
                full_cost=3, budget=4,
            )
        self.assertEqual(ctx.exception.reason, PlanRejected.INSUFFICIENT_SLOTS)
        self.assertEqual(ctx.exception.details["minimum_required"], 6)

    def test_scenario_c_split_grants_force_two_full_seals(self) -> None:
        with self.assertRaises(PlanRejected) as ctx:
            plan_minimum(
                [P, Q],
                {"kp": ["P"], "kq": ["Q"]},
                {"kp": ["P"], "kq": ["Q"]},
                full_cost=3,
                budget=4,
            )
        self.assertEqual(ctx.exception.reason, PlanRejected.INSUFFICIENT_SLOTS)
        # 放宽舱额后，可行最优是两件整封（共 6 舱），差件链授权走不通。
        plan = plan_minimum(
            [P, Q],
            {"kp": ["P"], "kq": ["Q"]},
            {"kp": ["P"], "kq": ["Q"]},
            full_cost=3,
            budget=6,
        )
        self.assertEqual(plan.total_slots, 6)
        self.assertTrue(all(c.kind == "full" for c in plan.choices.values()))

    def test_scenario_d_cheapest_chain_blocked_by_grant(self) -> None:
        plan = plan_minimum(
            [T, U, V],
            {"tv": ["T", "V"], "all": ["T", "U", "V"]},
            {"tv": ["V"], "all": ["T", "U", "V"]},
            full_cost=3,
            budget=8,
        )
        # tv 无权读 U，V<-U(1舱) 这条看起来最省的链必须被拒；
        # 最优可行落锚在 V：V 整封 + U<-V 差件 + T<-U 差件 = 5 舱。
        self.assertEqual(plan.total_slots, 5)
        self.assertEqual(plan.choices["V"].kind, "full")
        self.assertEqual(plan.choices["U"].source_version, "V")
        self.assertEqual(plan.choices["T"].source_version, "U")
        # tv 重放 V 只需 V 自身；all 能沿 V->U->T 反向逐格复画。
        self.assertEqual(plan.chains["V"], ["V"])
        self.assertEqual(plan.chains["T"], ["T", "U", "V"])
        blocked = [n for n in plan.rejected_chains if n["role_id"] == "tv"]
        self.assertTrue(blocked)
        self.assertEqual(blocked[0]["reason"], PlanRejected.MISSING_GRANT)

    def test_missing_grant_is_distinct_from_slot_failure(self) -> None:
        with self.assertRaises(PlanRejected) as ctx:
            plan_minimum(
                [T, V], {"x": ["T"]}, {"x": ["V"]}, full_cost=3, budget=99
            )
        self.assertEqual(ctx.exception.reason, PlanRejected.MISSING_GRANT)

    def test_lookalike_pair_requires_two_full_seals(self) -> None:
        plan = plan_minimum(
            [Q, S], {"a": ["Q", "S"]}, {"a": ["Q", "S"]}, full_cost=3
        )
        self.assertEqual(plan.total_slots, 6)
        self.assertTrue(all(c.kind == "full" for c in plan.choices.values()))

    def test_mutual_delta_chain_has_no_anchor(self) -> None:
        d_uv = make_delta(U, V, SECRET)
        d_vu = make_delta(V, U, SECRET)
        with self.assertRaises(ReplayError):
            replay(V.version_id, V.edition, [d_uv, d_vu])


class CabinetEndToEndTests(unittest.TestCase):
    def test_draw_uses_only_own_voucher_and_verifies(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cabinet = Cabinet(Path(tmp) / "cab", full_cost=3)
            cabinet.init("cab-test")
            full_p = make_full(P, cabinet.secret)
            delta_q = make_delta(P, Q, cabinet.secret)
            cabinet.commit(full_p)
            cabinet.commit(delta_q)
            cabinet.write_manifest(
                "m1", [P, Q],
                {"P": full_p.seal_id, "Q": delta_q.seal_id},
                budget=4,
            )
            voucher = issue_voucher(cabinet.cabinet_id, "lib", ["P", "Q"], cabinet.secret)
            report = cabinet.draw(voucher, "Q", "m1")
            self.assertTrue(report.ok)
            self.assertEqual(report.chain, ["P", "Q"])
            self.assertEqual(report.slots_used_by_chain, 4)
            drawn = json.loads(Path(report.output_path).read_text(encoding="utf-8"))
            self.assertEqual(drawn["matrix"], Q.matrix)
            self.assertEqual(drawn["edition"], Q.edition)
            verify = cabinet.verify_manifest("m1")
            self.assertTrue(verify["all_ok"])

    def test_voucher_without_base_grant_cannot_open_chain(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cabinet = Cabinet(Path(tmp) / "cab", full_cost=3)
            cabinet.init("cab-test2")
            full_p = make_full(P, cabinet.secret)
            delta_q = make_delta(P, Q, cabinet.secret)
            cabinet.commit(full_p)
            cabinet.commit(delta_q)
            cabinet.write_manifest(
                "m1", [P, Q],
                {"P": full_p.seal_id, "Q": delta_q.seal_id},
            )
            # 只授权 Q：解 Q 的差件必须读 P，绕不过去。
            voucher = issue_voucher(cabinet.cabinet_id, "qonly", ["Q"], cabinet.secret)
            with self.assertRaises(VoucherError):
                cabinet.draw(voucher, "Q", "m1")

    def test_tampered_voucher_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cabinet = Cabinet(Path(tmp) / "cab", full_cost=3)
            cabinet.init("cab-test3")
            voucher = issue_voucher(cabinet.cabinet_id, "lib", ["P"], cabinet.secret)
            data = voucher.to_dict()
            data["grants"] = ["P", "Q"]
            with self.assertRaises(VoucherError):
                load_voucher(data, cabinet.secret, cabinet_id=cabinet.cabinet_id)

    def test_voucher_from_another_cabinet_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cabinet = Cabinet(Path(tmp) / "cab", full_cost=3)
            cabinet.init("cab-a")
            foreign = issue_voucher("cab-b", "spy", ["P"], cabinet.secret)
            with self.assertRaises(VoucherError):
                load_voucher(
                    foreign.to_dict(), cabinet.secret, cabinet_id=cabinet.cabinet_id
                )

    def test_delta_rewritten_to_wrong_edition_rejected_on_replay(self) -> None:
        original = make_delta(P, Q, SECRET).to_dict()
        tampered = dict(original, target_edition=2)
        # 改字段后 HMAC 先失效。
        with self.assertRaises(SealError):
            DeltaSeal.from_dict(tampered).check(SECRET)
        # 即便用同密钥重签、并连验图记录一起伪造掩盖改动，
        # 回放版次仍与登记目标版（Q#ed1）对不上。
        from seal_cabinet.canonical import sign

        tampered["inspection"] = dict(
            tampered["inspection"], target_edition=2
        )
        payload = {k: v for k, v in tampered.items() if k != "signature"}
        forged = DeltaSeal.from_dict(
            {**tampered, "signature": sign(payload, SECRET)}
        )
        forged.check(SECRET)
        with self.assertRaises(ReplayError):
            replay(Q.version_id, Q.edition, [make_full(P, SECRET), forged])

    def test_single_locked_version_still_readable_alone(self) -> None:
        # “原先锁定一版并单独读出仍可办理”：柜中只有 P 一件整封。
        with tempfile.TemporaryDirectory() as tmp:
            cabinet = Cabinet(Path(tmp) / "cab", full_cost=3)
            cabinet.init("cab-single")
            seal = make_full(P, cabinet.secret)
            cabinet.commit(seal)
            cabinet.write_manifest("m", [P], {"P": seal.seal_id})
            voucher = issue_voucher(cabinet.cabinet_id, "solo", ["P"], cabinet.secret)
            report = cabinet.draw(voucher, "P", "m")
            self.assertEqual(report.chain, ["P"])
            self.assertTrue(Path(report.pbm_path).read_bytes().startswith(b"P1"))

    def test_tampering_with_committed_seal_file_is_detected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cabinet = Cabinet(Path(tmp) / "cab", full_cost=3)
            cabinet.init("cab-tamper")
            seal = make_full(P, cabinet.secret)
            path = cabinet.commit(seal)
            data = json.loads(path.read_text(encoding="utf-8"))
            data["bits"][0][0] = 0
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(SealError):
                cabinet.load_seal(seal.seal_id)

    def test_split_keepers_each_replay_independently_when_slots_allow(self) -> None:
        from seal_cabinet import plan_minimum as _plan

        plan = _plan(
            [P, Q],
            {"kp": ["P"], "kq": ["Q"]},
            {"kp": ["P"], "kq": ["Q"]},
            full_cost=3,
            budget=6,
        )
        with tempfile.TemporaryDirectory() as tmp:
            cabinet = Cabinet(Path(tmp) / "cab", full_cost=3)
            cabinet.init("cab-split")
            seal_ids = {}
            for vid, choice in plan.choices.items():
                canvas = P if vid == "P" else Q
                seal = make_full(canvas, cabinet.secret)
                cabinet.commit(seal)
                seal_ids[vid] = seal.seal_id
            cabinet.write_manifest("m", [P, Q], seal_ids, budget=6)
            vp = issue_voucher(cabinet.cabinet_id, "kp", ["P"], cabinet.secret)
            vq = issue_voucher(cabinet.cabinet_id, "kq", ["Q"], cabinet.secret)
            rp = cabinet.draw(vp, "P", "m")
            rq = cabinet.draw(vq, "Q", "m")
            self.assertEqual(rp.chain, ["P"])
            self.assertEqual(rq.chain, ["Q"])
            self.assertEqual(json.loads(Path(rq.output_path).read_text())["matrix"], Q.matrix)


if __name__ == "__main__":
    unittest.main()
