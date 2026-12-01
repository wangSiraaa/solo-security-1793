"""离线藏柜：二值画布的整封/差件、凭单授权与最小舱位规划。

术语对照（题面 -> 本模块）：
- 画布/真图/版：固定二值方格矩阵 :class:`~seal_cabinet.grid.Canvas`。
- 整封：full seal，直接保存一版完整网格，占 ``full_cost`` 个舱位。
- 差件：delta seal，只保存从某个具名源版翻转的格清单，每翻一格占 1 舱。
- 读图凭单：role voucher，HMAC 签名的只读授权，列出本角色可读的具名版。
- 离线藏柜：cabinet，封存件目录 + 清单；回放只凭本角色凭单，不查授权服务器。
"""

from .grid import Canvas, Cell
from .seal import DeltaSeal, FullSeal, SealError, diff_grids, make_delta, make_full
from .voucher import Voucher, VoucherError, issue_voucher, load_voucher
from .cabinet import Cabinet, CabinetError, DrawReport
from .planner import PlanError, PlanRejected, plan_minimum
from .replay import ReplayError, replay

__all__ = [
    "Canvas",
    "Cell",
    "FullSeal",
    "DeltaSeal",
    "SealError",
    "diff_grids",
    "make_full",
    "make_delta",
    "Voucher",
    "VoucherError",
    "issue_voucher",
    "load_voucher",
    "Cabinet",
    "CabinetError",
    "DrawReport",
    "plan_minimum",
    "PlanError",
    "PlanRejected",
    "replay",
    "ReplayError",
]
