---------------------------- MODULE Publication ----------------------------
EXTENDS Naturals

\* 一个目标锁内的一次系统组件构建。目录包含产物及其 manifest.json。
Empty == [files |-> "none", manifest |-> "none"]
Old   == [files |-> "old",  manifest |-> "old"]
Bad   == [files |-> "bad",  manifest |-> "old"]
Draft == [files |-> "new",  manifest |-> "none"]
New   == [files |-> "new",  manifest |-> "new"]

VARIABLES initial, before, force, pc, dest, backup, after
request == <<initial, before, force>>
vars == <<request, pc, dest, backup, after>>

\* 0 表示上次清单的指纹。1 代表本次输入或上游身份不同。
Init ==
    /\ initial \in {Empty, Old, Bad}
    /\ before \in 0..1
    /\ force \in BOOLEAN
    /\ pc = "lookup"
    /\ dest = initial
    /\ backup = Empty
    /\ after = before

Lookup ==
    /\ pc = "lookup"
    /\ pc' = IF ~force /\ before = 0 /\ dest.manifest = "old" /\ dest.files = "old"
             THEN "hit" ELSE "build"
    /\ UNCHANGED <<dest, backup, after>>

\* 配方异常、取消和暂存区必需产物缺失都发生在第一次 rename 前。
Build ==
    /\ pc = "build"
    /\ pc' \in {"stageFailed", "save"}
    /\ after' \in 0..1
    /\ UNCHANGED <<dest, backup>>

Save ==
    /\ pc = "save"
    /\ backup' = dest
    /\ dest' = Empty
    /\ pc' = "install"
    /\ UNCHANGED after

\* staging.rename 失败时恢复备份。成功时新目录尚无成功清单。
Install ==
    /\ pc = "install"
    /\ \/ /\ dest' = backup
          /\ backup' = Empty
          /\ pc' = "renameFailed"
       \/ /\ dest' = Draft
          /\ UNCHANGED backup
          /\ pc' = "discard"
    /\ UNCHANGED after

Discard ==
    /\ pc = "discard"
    /\ backup' = Empty
    /\ pc' = "recheck"
    /\ UNCHANGED <<dest, after>>

\* BuildCache.store 在目录替换后重新计算指纹，再捕获产物并原子写入清单。
Recheck ==
    /\ pc = "recheck"
    /\ pc' = IF before = after THEN "store" ELSE "inputChanged"
    /\ UNCHANGED <<dest, backup, after>>

Store ==
    /\ pc = "store"
    /\ pc' \in {"stored", "storeFailed"}
    /\ dest' = IF pc' = "stored" THEN [dest EXCEPT !.manifest = "new"] ELSE dest
    /\ UNCHANGED <<backup, after>>

Failures == {"stageFailed", "renameFailed", "inputChanged", "storeFailed"}
Finished == pc \in Failures \cup {"hit", "stored"}
Step ==
    /\ UNCHANGED request
    /\ (Lookup \/ Build \/ Save \/ Install \/ Discard \/ Recheck \/ Store)

Next == Step \/ (Finished /\ UNCHANGED vars)
Spec == Init /\ [][Next]_vars /\ WF_vars(Step)

TypeOK ==
    /\ pc \in {"lookup", "build", "save", "install", "discard", "recheck", "store",
               "hit", "stored"} \cup Failures
    /\ dest \in {Empty, Old, Bad, Draft, New}
    /\ backup \in {Empty, Old, Bad}
    /\ before \in 0..1 /\ after \in 0..1

ValidHit ==
    /\ (pc = "hit" => dest = Old)
    /\ (pc # "lookup" => ((pc = "hit") <=> (~force /\ before = 0 /\ initial = Old)))
ValidCommit == pc = "stored" => (dest = New /\ before = after)
NoFailedCommit == pc \in Failures => dest.manifest # "new"
EarlyRollback == pc \in {"stageFailed", "renameFailed"} => dest = initial
PreservePrevious == (pc \in Failures /\ initial = Old) => dest = Old
Terminates == <>Finished
=============================================================================
