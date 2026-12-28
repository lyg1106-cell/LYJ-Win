package com.lyjandroid.windows.core.model

/**
 * 三态信号：没探出来（UNKNOWN）不等于失败（NO），更不等于通过（YES）。
 *
 * 全仓口径：未核实一律明示拦截或置灰写原因，禁止把未知判成通过、
 * 禁止假成功。Python 原型各模块的三态判定移植时统一收敛到此类型。
 * [wire] 与 Python 原型/诊断包的落盘字符串一致，改名须同步两边。
 */
enum class TriState(val wire: String) {
    YES("yes"),
    NO("no"),
    UNKNOWN("unknown"),
    ;

    /** 只有明确探到成立才算通过；UNKNOWN 永远不通过。 */
    val isPass: Boolean get() = this == YES

    /** 明确探到不成立；UNKNOWN 不是失败，不要拿它写「不支持」文案。 */
    val isFail: Boolean get() = this == NO

    /** 没探出来：UI 必须明示「未核实」，置灰时写人话原因。 */
    val isUnknown: Boolean get() = this == UNKNOWN

    /**
     * 三态与：任一明确 NO 即 NO；否则任一 UNKNOWN 即 UNKNOWN；
     * 两边都 YES 才 YES。用于「Root 且硬件虚拟化」这类齐备判定，
     * 没探出来的一项不能被另一项的 YES 盖过去。
     */
    infix fun and(other: TriState): TriState = when {
        this == NO || other == NO -> NO
        this == UNKNOWN || other == UNKNOWN -> UNKNOWN
        else -> YES
    }

    /** 三态或：任一明确 YES 即 YES；否则任一 UNKNOWN 即 UNKNOWN。 */
    infix fun or(other: TriState): TriState = when {
        this == YES || other == YES -> YES
        this == UNKNOWN || other == UNKNOWN -> UNKNOWN
        else -> NO
    }

    /** 三态非：UNKNOWN 取反仍是 UNKNOWN，不许把未知翻成结论。 */
    operator fun not(): TriState = when (this) {
        YES -> NO
        NO -> YES
        UNKNOWN -> UNKNOWN
    }

    companion object {
        /** 平台层探针注入：null=没探出来，不许当可用也不许当不可用。 */
        fun of(value: Boolean?): TriState = when (value) {
            true -> YES
            false -> NO
            null -> UNKNOWN
        }

        /** 落盘/诊断包字符串回读；认不出的值一律 UNKNOWN，不猜。 */
        fun fromWire(wire: String?): TriState =
            entries.firstOrNull { it.wire == wire } ?: UNKNOWN
    }
}
