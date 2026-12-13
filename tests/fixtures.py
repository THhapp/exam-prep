"""Fresh synthetic records for each workflow."""


def example():
    catalog = dict(
        chapter="甲",
        source=dict(material="m1", locator="第一节"),
        topics=[
            dict(
                title="基础",
                actions=[
                    dict(
                        key="count",
                        target="应用",
                        requirement="给定闭区间，独立计算整数个数，正确计入两端",
                    ),
                    dict(key="define", target="回忆", requirement="无提示写出端点规则"),
                ],
            )
        ],
    )
    part = dict(
        key="p1",
        prompt="区间内有几个整数？",
        slots=[dict(action="a1", role="主", form="应用")],
        private=dict(
            answer="5 个整数",
            points=["含两端"],
            check=dict(method="枚举", result="2,3,4,5,6"),
        ),
    )
    q = dict(
        phase="首测", questions=[dict(key="Q1", stem="闭区间 [2,6]。", parts=[part])]
    )
    grade = dict(
        responses=[dict(part="p1", state="已作答", answer="6-2+1=5")],
        judgements=[dict(slot="s1", disposition="有效", result="独立全对")],
    )
    return catalog, q, dict(version="v1"), grade
