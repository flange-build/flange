---------------------------- MODULE Publication ----------------------------
EXTENDS Naturals

\* 一次目标锁内的发布。第 1 项是组件目录（含清单），其余为可选的 SPI 固件、
\* parameter.txt 和 flash-config.json。若有附属文件，刷写清单总在最后。
VARIABLES count, initial, before, force, pc, dest, backup, after, ready, pos
request == <<count, initial, before, force>>
vars == <<request, pc, dest, backup, after, ready, pos>>

Parts == 1..count
All(value) == [k \in Parts |-> value]
Intact == initial = All("old")

\* 每项可能有旧版、缺失或损坏。0 代表上次清单的指纹，1 代表输入或上游有变化。
Init ==
    /\ count \in 1..4
    /\ initial \in [Parts -> {"old", "none", "bad"}]
    /\ before \in 0..1
    /\ force \in BOOLEAN
    /\ pc = "lookup"
    /\ dest = initial
    /\ backup = All("none")
    /\ after = before
    /\ ready = FALSE
    /\ pos = 0

Lookup ==
    /\ pc = "lookup"
    /\ pc' = IF ~force /\ before = 0 /\ (\A k \in Parts : dest[k] = "old")
             THEN "hit" ELSE "build"
    /\ UNCHANGED <<dest, backup, after, ready, pos>>

\* 构建、生成刷写文件、复核指纹、捕获产物和写清单都不改动正式路径。
Build ==
    /\ pc = "build"
    /\ pc' \in {"stageFailed", "recheck"}
    /\ after' \in 0..1
    /\ UNCHANGED <<dest, backup, ready, pos>>

Recheck ==
    /\ pc = "recheck"
    /\ pc' = IF before = after THEN "store" ELSE "inputChanged"
    /\ UNCHANGED <<dest, backup, after, ready, pos>>

Store ==
    /\ pc = "store"
    /\ pc' \in {"save", "storeFailed"}
    /\ ready' = (pc' = "save")
    /\ pos' = IF ready' THEN count ELSE 0
    /\ UNCHANGED <<dest, backup, after>>

\* 逆序保存，再正序安装。每次 rename 都可失败，已经完成的操作须逆序撤回。
Save ==
    /\ pc = "save"
    /\ UNCHANGED <<after, ready>>
    /\ \/ /\ backup' = [backup EXCEPT ![pos] = dest[pos]]
          /\ dest' = [dest EXCEPT ![pos] = "none"]
          /\ pos' = IF pos = 1 THEN 1 ELSE pos - 1
          /\ pc' = IF pos = 1 THEN "install" ELSE "save"
       \/ /\ dest[pos] # "none"
          /\ UNCHANGED <<dest, backup>>
          /\ pos' = pos + 1
          /\ pc' = "restore"

Install ==
    /\ pc = "install"
    /\ UNCHANGED <<after, ready, backup>>
    /\ \/ /\ dest' = [dest EXCEPT ![pos] = "new"]
          /\ pos' = pos + 1
          /\ pc' = IF pos = count THEN "commit" ELSE "install"
       \/ /\ UNCHANGED dest
          /\ pos' = pos - 1
          /\ pc' = "withdraw"

Withdraw ==
    /\ pc = "withdraw"
    /\ UNCHANGED <<after, ready, backup>>
    /\ IF pos > 0
       THEN /\ dest' = [dest EXCEPT ![pos] = "none"]
            /\ pos' = pos - 1
            /\ UNCHANGED pc
       ELSE /\ pc' = "restore"
            /\ pos' = 1
            /\ UNCHANGED dest

\* 假定恢复用的 rename 成功。缺少旧版的项保持空缺。
Restore ==
    /\ pc = "restore"
    /\ UNCHANGED <<after, ready>>
    /\ IF pos <= count
       THEN /\ dest' = [dest EXCEPT ![pos] = backup[pos]]
            /\ backup' = [backup EXCEPT ![pos] = "none"]
            /\ pos' = pos + 1
            /\ UNCHANGED pc
       ELSE /\ pc' = "renameFailed"
            /\ UNCHANGED <<dest, backup, pos>>

Commit ==
    /\ pc = "commit"
    /\ UNCHANGED <<dest, after, ready>>
    /\ \/ /\ pc' = "stored"
          /\ backup' = All("none")
          /\ UNCHANGED pos
       \* 最后一次 rename 已生效但返回时收到取消，仍能撤回所有新文件。
       \/ /\ pc' = "withdraw"
          /\ pos' = count
          /\ UNCHANGED backup

Failures == {"stageFailed", "inputChanged", "storeFailed", "renameFailed"}
Finished == pc \in Failures \cup {"hit", "stored"}
Step ==
    /\ UNCHANGED request
    /\ (Lookup \/ Build \/ Recheck \/ Store \/ Save \/ Install \/ Withdraw \/ Restore \/ Commit)
Next == Step \/ (Finished /\ UNCHANGED vars)
Spec == Init /\ [][Next]_vars /\ WF_vars(Step)

TypeOK ==
    /\ dest \in [Parts -> {"none", "old", "bad", "new"}]
    /\ backup \in [Parts -> {"none", "old", "bad"}]
    /\ pos \in 0..(count + 1)
    /\ ready \in BOOLEAN
    /\ before \in 0..1 /\ after \in 0..1
ValidHit ==
    /\ (pc = "hit" => dest = initial)
    /\ (pc # "lookup" => ((pc = "hit") <=> (~force /\ before = 0 /\ Intact)))
ValidatedFirst == ~ready => dest = initial
ValidCommit == pc = "stored" => (dest = All("new") /\ ready /\ before = after)
FlashLast == dest[count] = "new" => dest = All("new")
PreservePrevious == pc \in Failures => dest = initial
NoBackupLeft == Finished => backup = All("none")
Terminates == <>Finished
=============================================================================
