"""Replay a topic's evidence in log_id order to derive mastery."""

UNVERIFIED = "未验证"
RECOGNIZED = "仅辨认或猜对"
GAP = "有具体缺口"
INDEPENDENT = "能独立完成"
VARIATION = "通过变式"
EXCLUDED = "不纳入主练"
MASTERED = "已达标"
TODO = "待攻克"


def derive_state(exam_priority, target_level, evidence):
    """Return (fine state, learner state) for log_id-ordered evidence of one topic."""
    if exam_priority in ("了解", "明确不考"):
        return EXCLUDED, EXCLUDED

    state = UNVERIFIED
    main_rounds = set()
    state_before_aux_error = None
    rounds_before_aux_error = set()
    aux_successes = 0

    for log in evidence:
        result = log["result"]
        if log["is_typo"] or result == "未触达":
            continue

        is_aux = log["role"] == "辅"
        meets_target = target_level == "辨认" or log["q_form"] == "手写"

        if result == "错或部分错":
            state_before_aux_error = (
                state if is_aux and state in (INDEPENDENT, VARIATION) else None
            )
            if state_before_aux_error is not None:
                rounds_before_aux_error = set(main_rounds)
            state = GAP
            main_rounds.clear()
            aux_successes = 0
        elif result == "独立全对" and is_aux and meets_target:
            if state_before_aux_error is not None:
                aux_successes += 1
                if aux_successes == 2:
                    state = state_before_aux_error
                    main_rounds = set(rounds_before_aux_error)
                    state_before_aux_error = None
                    aux_successes = 0
        else:
            aux_successes = 0
            if result == "独立全对" and not is_aux and meets_target:
                state_before_aux_error = None
                main_rounds.add(log["round_id"])
                state = VARIATION if len(main_rounds) >= 2 else INDEPENDENT
            elif state == UNVERIFIED and (result != "独立全对" or not is_aux):
                state = RECOGNIZED

    mastered = state == VARIATION or (target_level == "手写输出" and state == INDEPENDENT)
    return state, MASTERED if mastered else TODO
