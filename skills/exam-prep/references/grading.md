# 作答、判读与复核

用 `prep round sheet --attempt t1` 取 responses 和 missing，再用 `prep round show --round r1 --internal` 核对原题、采分点和图。内部视图不直接交付。一次作答对应一个 part，每问可有多个动作，每个动作在该 part 上占一个槽位。

逐问按题设核对原答。不同解法可接受，但须满足全部约束。样例结果相同不能证明通用解法等价。对可疑差异，用边界值或反例验证，必要时回看手写原件。仍无法确认就挂待复核。只在影响判定时给出关键验证结果，正确项无需重复验算过程。

- awaiting_response 是待收小问，按 part 收一次原答。
- awaiting_grade 是已收未评的槽位，按 slot 逐个判读。missing 包含两类待办的槽位详情。
- 例如同问考查两个动作，已收答卷且只判了第一个。续评只传第二个槽位的 judgement，不再传 responses，也不提前公布该问解法。

| 实际情况 | response.state | judgement.disposition | result |
|---|---|---|---|
| 独立满足要求 | 已作答 | 有效 | 独立全对 |
| 中途提示后完成 | 已作答 | 有效 | 受提示完成 |
| 猜中或自述有疑 | 已作答 | 有效 | 猜对或有疑 |
| 有独立可归责的偏差 | 已作答 | 有效 | 错或部分错 |
| 已审题并明确表示不会、交白卷 | 交白卷 | 有效 | 程序登记失败 |
| 字迹、条件或判分争议 | 已作答 | 待复核 | 不填 |
| 未做到或主动转阅读 | 未触达或已改阅读 | 同左 | 不填 |
| 未实际考查或题目作废 | 按事实，可缺作答 | 漏出或无效题 | 不填 |

没有收到答卷时保留待办。不要推测学习者不会。answer 保存原答或忠实摘要，locator 可附课程相对路径。仅有附件时页面不公开整份答卷。正常题设提供的数据不算求助，已提供的答案不能证明无提示回忆。

## 提交与更正

1. 只收答卷用 `prep attempt receive --attempt t1`。边收边评用 `prep round grade --attempt t1` 一并提交 responses 与 judgements。计划外动作先用 round grade 的 extra 数组登记 part、action、role、form、reason，辨认补 condition，再取新槽位。分批提交不带 --close。
2. 按首处可归责偏差记录，独立核对后续推演。部分得分不替代达标证据。错误必须给 causes 和 note。原因未明用归因待查。受提示、猜对及非有效处置给 note。实际主辅、形态或条件与计划不符时显式登记。辅点成功不能消除缺口。
3. 每个槽位都有处置才用 round grade --close 或 round close。待复核可以结案，review list 单独跟进。已达标与仍有待复核可并存。
4. 用 correct 或 review resolve 提供当前判读 id、reason 和完整替代 judgement。实测 role、form、condition 未改时沿用。其余按新处置重新给出。纯笔误用排除，不产生成功。更正标答必须给顶层 answer、新的非空 points 数组。原有 check 时同步替换 check 对象（method、result，必要时 counterexample），不得沿用旧 points、check。其他有效槽位转待复核。
5. 改判后重查 review list 和 coverage。复核同问其他动作时用最新判读 ID。用 inspect 查看现行证据，history 仅追溯版本，更正不算新一次尝试。

## 对话与页面

用 `prep export --view feedback --attempt t1` 取公开底稿。paper、feedback 只按整轮导出，不能加章节、主题或动作筛选。学习者只要部分评阅时，从公开结果中选取指定部分并保留共用题干和图。

- 同题所有小问均已作答或明确交白卷，才可公开解法。未触达、已改阅读均不满足此条件。
- 本问全部槽位（含追加动作）均为有效判读，才公开该问标答和评语。留空或暂不判定时只说明待办，不用内部视图补答案。对话可分批反馈，HTML 整轮结案才更新评阅。
- 简报进度，逐问对照原题、原答、标答、必要解法、首处偏差与复测目标。正确项简短确认。仅在明确追问时展开解释。
