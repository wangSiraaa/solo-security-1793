# seal_cabinet：离线藏柜（二值真图的整封、差件与凭单）

仅用 Python 标准库，全程离线。把题面隐喻落成可执行的对象：

| 题面说法 | 代码对象 |
| --- | --- |
| 画布 / 真图 / 版 | `grid.Canvas`：固定二值矩阵，身份是 `version_id + edition` |
| 整封 | `seal.FullSeal`：完整网格，固定占 `full_cost=3` 舱 |
| 差件 | `seal.DeltaSeal`：具名源版 + 目标版 + 确切翻转格清单 + 本馆验图结果，每格 1 舱 |
| 读图凭单 | `voucher.Voucher`：HMAC 签名的角色 grants，离线可验 |
| 离线藏柜 | `cabinet.Cabinet`：封件/凭单/清单目录，只凭本角色凭单取件 |
| 最小舱位方案 | `planner.plan_minimum`：穷举合法保存办法，取舱位最少且全员可重放者 |

## 不变量（都有测试锁定）

1. 差件只允许二值格翻转，必须有源版、目标版、确切格清单和 `verdict=pass` 的验图结果；
   制作时即用回放器从源逐格生成并核回目标哈希与版次。
2. 零格差件被禁止：外观重合的两版（如 Q 与 S）也各有来由，只能各自整封。
3. 每张版只选一个保存办法；沿差件依赖必须**有限次**到达一个实存整封。
   两份互相引用的差件没有锚，回放直接报 `credential_conflict`。
4. 角色只能用凭单内的具名版；差件链上每个基图都必须在 grants 内，
   不能因为“解差件需要”绕读别人归档的图（`_authorize_chain` 先授权后读网格）。
5. 版身份与外观分开：内容哈希只覆盖矩阵，版次在回放链上逐步强校验；
   外观相同但 `version_id/edition` 不同不可互相顶替。
6. 封件与凭单均带 HMAC；改一个格、加塞一个 grant、跨柜用单都会被识破。

## 三类拒收（`PlanRejected.reason`）

- `missing_grant`：缺授权，未签授权不能推作可供合用；
- `credential_conflict`：凭据矛盾（回环无锚、凭单签名/柜号不符、验图记录矛盾）；
- `insufficient_slots`：授权与凭据都成立，但最小可行舱位超过舱额。

## 30 秒验收

```bash
# 单元测试：21 项，覆盖差件导出/回放、三类拒收、环、篡改、同外观异版
python3 -m unittest tests.test_seal_cabinet -v

# 题面四组场景 + 拒收探针，真实落盘到 /tmp/seal-cabinet-demo
python3 -m seal_cabinet demo --out /tmp/seal-cabinet-demo

# 手工 CLI：init -> full -> delta -> manifest -> voucher -> draw -> verify
python3 -m seal_cabinet --store /tmp/cab init demo
```

## 场景结论（1 行 6 列，整封 3 舱、每翻 1 格 1 舱）

- A：P 头两格、Q 头三格。整封 P(3) + 差件 P→Q 翻 `(0,2)`(1) = **4 舱**，恰好装下。
- B：Q 换成 R（三点在第 4-6 格）。P、R 相差 5 格，差件比整封还贵，
  最小可行 **6 舱 > 4 舱** → `insufficient_slots`。
- C：两人分别只能读 P、Q。任何差件链都会要对方的基图，授权走不通，
  只能各整封 = **6 舱 > 4 舱**；放宽舱额后两人可各自独立复画。
- D：T/U/V 相邻各差 1 格。`inspector_tv` 无权读 U，
  看似最省的 `V←U(1舱)` 链走不通（报告写入 `rejected_chains`）；
  最优落锚在 V：整封 V(3) + U←V(1) + T←U(1) = **5 舱**。
