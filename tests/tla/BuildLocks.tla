----------------------------- MODULE BuildLocks -----------------------------
EXTENDS Naturals, Sequences

\* 两个 App 构建共享工具仓库，第三个进程对目标 A 执行 clean。
\* 每次获取都入栈，包括 run_logged 与 AppBuilder.build 对目标锁的重入。
Take(k) == <<"take", k>>
Drop(k) == <<"drop", k>>
Work(action) == <<"work", action>>

App(t) ==
    <<Take(t), Take(t), Take(t \o ".app"), Work("lookup"),
      Take("archives"), Take("lists"), Work("apt"), Drop("lists"), Drop("archives"),
      Work("compile"), Drop(t \o ".app"), Drop(t), Drop(t)>>
Clean(t) == <<Take(t), Work("delete"), Drop(t)>>

VARIABLES second, pc, held
vars == <<second, pc, held>>
Jobs == 1..3
Program == <<App("A"), App(second), Clean("A")>>
Target == <<"A", second, "A">>
End(i) == Len(Program[i]) + 1
Locks(i) == {held[i][n] : n \in DOMAIN held[i]}
At(i, action) == pc[i] \in DOMAIN Program[i] /\ Program[i][pc[i]] = Work(action)
Finished == \A i \in Jobs : pc[i] = End(i)

Init ==
    /\ second \in {"A", "B"}
    /\ pc = [i \in Jobs |-> 1]
    /\ held = [i \in Jobs |-> <<>>]

Pop(s) == SubSeq(s, 1, Len(s) - 1)
Available(i, k) == \A j \in Jobs \ {i} : k \notin Locks(j)
Normal(i, op, k) ==
    /\ pc' = [pc EXCEPT ![i] = @ + 1]
    /\ CASE op = "take" ->
                /\ Available(i, k)
                /\ held' = [held EXCEPT ![i] = Append(@, k)]
         [] op = "drop" ->
                /\ held[i] # <<>> /\ held[i][Len(held[i])] = k
                /\ held' = [held EXCEPT ![i] = Pop(@)]
         [] op = "work" -> UNCHANGED held

\* 部分加锁失败、缓存命中或执行异常都经上下文管理器逐层退出。
\* 只在可运行时选择提前退出，不能以取消动作解救已经死锁的进程。
Unwind(i) ==
    /\ held[i] # <<>>
    /\ held' = [held EXCEPT ![i] = Pop(@)]
    /\ pc' = [pc EXCEPT ![i] = IF Len(held[i]) = 1 THEN End(i) ELSE 0]

Step(i) ==
    /\ UNCHANGED second
    /\ IF pc[i] = 0 THEN Unwind(i)
       ELSE /\ pc[i] < End(i)
            /\ LET cmd == Program[i][pc[i]]
               IN  \/ Normal(i, cmd[1], cmd[2])
                   \/ /\ cmd[1] = "work" \/ (cmd = Take("lists") /\ Available(i, "lists"))
                      /\ Unwind(i)

Move == \E i \in Jobs : Step(i)
Next == Move \/ (Finished /\ UNCHANGED vars)
Spec == Init /\ [][Next]_vars /\ WF_vars(Move)

Exclusive == \A i, j \in Jobs : i # j => Locks(i) \cap Locks(j) = {}
AppLocks(i) == <<Target[i], Target[i], Target[i] \o ".app">>
Guarded ==
    \A i \in Jobs :
        /\ (held[i] # <<>> => held[i][1] = Target[i])
        /\ (At(i, "delete") => Target[i] \in Locks(i))
        /\ (At(i, "apt") => held[i] = AppLocks(i) \o <<"archives", "lists">>)
        /\ (At(i, "lookup") \/ At(i, "compile") => held[i] = AppLocks(i))
        /\ (pc[i] = End(i) => held[i] = <<>>)

CleanExcludesBuild ==
    At(3, "delete") => \A i \in 1..2 : Target[i] = "A" => held[i] = <<>>
Terminates == <>Finished
=============================================================================
