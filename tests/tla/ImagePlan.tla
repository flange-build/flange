----------------------------- MODULE ImagePlan -----------------------------
EXTENDS Naturals, Sequences, FiniteSets, Json

\* 从 BuildEngine.plan("image") 导出实际顺序和 TaskPlan 依赖。
Plans == JsonDeserialize("plans.json")
Members(s) == {s[i] : i \in DOMAIN s}

VARIABLES plan, cursor, done
vars == <<plan, cursor, done>>
Enabled == Members(plan.enabled)
Finished == cursor > Len(plan.order)

Init ==
    /\ plan \in Members(Plans)
    /\ cursor = 1
    /\ done = {}

\* 按给定顺序推进，不以待证的依赖关系作前置条件。
\* 缓存命中与重新构建成功都提供可用清单，失败会直接退出，此处取最长成功路径。
Advance ==
    /\ ~Finished
    /\ done' = done \cup {plan.order[cursor]}
    /\ cursor' = cursor + 1
    /\ UNCHANGED plan

Next == Advance \/ (Finished /\ UNCHANGED vars)
Spec == Init /\ [][Next]_vars

Ready ==
    ~Finished =>
        LET task == plan.order[cursor]
            needed == Members(plan.graph[task]) \cap Enabled
        IN  /\ task \in Enabled \ done
            /\ needed \subseteq done
            /\ Members(plan.deps[task]) = needed
            /\ Cardinality(needed) = Len(plan.deps[task])

Complete ==
    /\ ("image" \in done => Finished)
    /\ (Finished => ("image" \in done /\ done = Enabled))
=============================================================================
