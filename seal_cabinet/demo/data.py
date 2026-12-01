"""题面四组实际固定画布与角色授权数据。

全部为 1 行 6 列的二值画布，格编号 (行,列)，列从 0 起。
"""
from __future__ import annotations

from ..grid import Canvas


def _row(version_id: str, bits: list[int], edition: int = 1, note: str = "") -> Canvas:
    return Canvas.from_rows(version_id, [bits], edition=edition, note=note)


# 场景 A：P 横排头两格；Q 头三格。P->Q 只差第 3 格。
P = _row("P", [1, 1, 0, 0, 0, 0], note="横排头两格")
Q = _row("Q", [1, 1, 1, 0, 0, 0], note="头三格")

# 场景 B：把 Q 换成获准的另一实际锁版 R，三点落在第 4、5、6 格。
R = _row("R", [0, 0, 0, 1, 1, 1], note="三点落在第4、5、6格")

# 同外观不同版：S 的网格与 Q 完全一样，但具名版与版次不同，各有来由。
S = _row("S", [1, 1, 1, 0, 0, 0], edition=2, note="与Q外观重合但版身份不同")

# 场景 D：三个可相互节省舱位的版。
# T 头两格；U 头三格；V 头四格。相邻版各差 1 格。
T = _row("T", [1, 1, 0, 0, 0, 0], note="相互节省链-头两格")
U = _row("U", [1, 1, 1, 0, 0, 0], note="相互节省链-头三格")
V = _row("V", [1, 1, 1, 1, 0, 0], note="相互节省链-头四格")

SCENARIO_A = {
    "id": "A",
    "title": "原四舱：整封 P + 一格差件 Q",
    "canvases": [P, Q],
    "budget": 4,
    "roles": {
        "librarian_a": {
            "grants": ["P", "Q"],
            "needs": ["P", "Q"],
        }
    },
}

SCENARIO_B = {
    "id": "B",
    "title": "Q 换成 R：三点在第4-6格，四舱装不下",
    "canvases": [P, R],
    "budget": 4,
    "roles": {
        "librarian_b": {
            "grants": ["P", "R"],
            "needs": ["P", "R"],
        }
    },
}

SCENARIO_C = {
    "id": "C",
    "title": "仍用 P、Q，但两位领件人分别只能读一版",
    "canvases": [P, Q],
    "budget": 4,
    "roles": {
        "keeper_p": {
            "grants": ["P"],
            "needs": ["P"],
        },
        "keeper_q": {
            "grants": ["Q"],
            "needs": ["Q"],
        },
    },
}

SCENARIO_D = {
    "id": "D",
    "title": "三个相互节省舱位的版：最省链为何走不通",
    "canvases": [T, U, V],
    "budget": 8,
    "roles": {
        # 只能读 T、V：那条“只翻一格”的 V<-U 链对他走不通。
        "inspector_tv": {
            "grants": ["T", "V"],
            "needs": ["V"],
        },
        # 三版都能读，可沿整封 T 逐差件复画 U、V。
        "inspector_all": {
            "grants": ["T", "U", "V"],
            "needs": ["T", "U", "V"],
        },
    },
}

# 额外单元场景：同外观不同版必须各整封。
SCENARIO_LOOKALIKE = {
    "id": "lookalike",
    "title": "Q 与 S 外观重合但版身份不同",
    "canvases": [Q, S],
    "budget": 6,
    "roles": {
        "librarian_lookalike": {
            "grants": ["Q", "S"],
            "needs": ["Q", "S"],
        }
    },
}

ALL_SCENARIOS = [
    SCENARIO_A,
    SCENARIO_B,
    SCENARIO_C,
    SCENARIO_D,
    SCENARIO_LOOKALIKE,
]
