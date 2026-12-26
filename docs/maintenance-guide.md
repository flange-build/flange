# 维护指南：从一个问题找到要改的代码

适合已经完成[第一次使用](first-steps.md)、准备修复问题或参与贡献的读者。
只想使用工具时查[开发指南](development-guide.md)；要增加 App、产品或硬件支持时读[扩展指南](extension-guide.md)。

读完这一页，你应该能回答三个问题：**这件事由哪个模块负责、改完怎样证明有效、哪些文档也要更新。**

## 1. 先分清你在维护什么

```mermaid
flowchart TB
    Request[要改变的行为] --> Choice{属于哪一层}
    Choice -->|软件或硬件配置| Content[components 内容层]
    Choice -->|如何解析和执行| Builder[builder 工具代码]
    Choice -->|本次生成的结果| Output[工作区 .build 产物]
    Content --> Examples[板卡 / 产品 / App / Package]
    Builder --> Services[配置 / 计划 / 构建 / 部署服务]
    Output --> Diagnose[读取日志和清单来定位问题]
```

`components/` 描述“构建什么”；`builder/` 实现“怎样构建”。`.build/` 是输出和缓存，
其中的修改通常会在下次构建消失。修复应落回配置或源码，而不是只修生成文件。
外部 App 则维护在自己的工作区，通常无需改 flange 的工具代码。

| 你要改变什么 | 先看这里 | 需要理解的边界 |
| --- | --- | --- |
| App 源码、安装路径或服务行为 | 自己的 `app.yaml`、源码和原生构建文件 | [App 契约](app-architecture.md) |
| 某块板的软件包、产品或设备树选择 | `components/board/<board>/config.jsonnet` | [配置教程](extension-guide.md#2-给现有板卡增加一个产品) |
| 同一芯片或平台共有的硬件事实 | `components/platform/<platform>/<soc>/`、平台配置 | [配置分层](build-system-design.md#41-系统配置求值) |
| 命令参数或错误提示 | `builder/cli.py`、`commands.py`、`presentation.py` | 参数解析、服务编排和呈现各自独立 |
| 字段被接受、拒绝或展开的方式 | `builder/config/schema.py`、`validate.py`、`jsonnet.py` | 字段必须有类型规则和实际消费者 |
| 为什么重建、为什么错误复用 | `graph.py`、`component_plan.py`、`cache.py`、`artifacts.py` | 输入和实际产物共同决定有效性 |
| 容器路径或外部源码找不到 | `workspace.py`、`docker.py`、`oot_mounts.py` | 工具、工作区、产物根分开传递 |
| 某个平台编译/镜像配方 | `builder/platforms/<platform>/` | 平台策略使用通用组件生命周期 |
| 部署、测试或 GDB 调试 | `builder/dev.py`、`deploy.py` | 设备会话消费准确的 App 构建报告 |

表中未写目录前缀的 Python 文件均在 `builder/` 下。[完整模块地图](build-system-design.md#3-模块职责与抽象)
可继续展开，但不需要为了修改一条命令先阅读所有平台。

## 2. 跟着一条命令读代码

以 `flange app build ./apps/hello` 为例，按箭头阅读：

```mermaid
sequenceDiagram
    actor User as 开发者
    participant CLI as cli.py
    participant Workspace as workspace.py
    participant Dev as dev.py
    participant App as AppResolver / AppBuilder
    participant Docker as Docker 构建环境
    User->>CLI: app build ./apps/hello
    CLI->>Workspace: 确定工作区、目标、路径
    CLI->>Dev: 传入意图和上下文
    Dev->>App: 解析 App 及完整依赖
    Dev->>Docker: 请求在容器中执行构建
    Docker->>App: 在隔离目录编译、安装和打包
    App-->>Dev: 已验证的产物清单与报告
    Dev-->>CLI: 本次执行结果
    CLI-->>User: 摘要 / 日志位置 / JSON
```

这里的 **context（上下文）** 是“这次操作属于哪个项目和目标”的值；
**manifest（产物清单）** 是“成功结果包含哪些文件及其身份”的记录。
报告回答本次构建完成了什么，日志回答执行过程中发生了什么。它们用途不同。

系统命令 `flange build kernel` 从 `commands.py` 进入 `engine.py`，通过组件计划调用平台策略。
对照这两条路径，可以理解为什么 CLI 不应另写一套 App 缓存、路径解析或平台构建规则。

## 3. 复现一次问题

先在**发生问题的工作区**运行：

```bash
flange status
flange target show
flange doctor
```

这三条分别确认项目/产物归属、有效目标配置、工具环境。随后选与问题对应的检查：

| 现象 | 下一步 | 你要判断什么 |
| --- | --- | --- |
| 目标不在列表 | `flange target list` | board 的 products/variants 是否声明了它 |
| 系统组件被重建 | `flange why kernel` | 哪个具名输入或产物发生变化 |
| 不清楚将执行什么 | `flange plan image` 或 `flange app plan ./apps/hello` | 依赖闭包和预期输出 |
| 编译失败 | 查看命令报告的 `build.log`，必要时重跑并加 `-v` | 第一处编译错误及其上下文 |
| 设备行为异常 | 查看本次会话报告及设备启动日志 | 是产物、传输、启动还是应用本身的问题 |

准备一个最小复现：完整 target、最少源码/配置、具体命令、预期和实际结果。
`status` 只报告记录位置；目录存在并不能证明结果有效。
不要一开始就清空所有缓存：日志与 `why` 的理由往往正是定位问题需要的证据。

并行工作区若在 `apt-get update` 遇到缓存锁冲突，先检查是否还有旧版本构建或手工 APT 命令。
当前工具通过 `AptCache` 对同一实际缓存串行执行 APT 事务；锁位于目录旁的
`.<目录名>.flange.lock`，各工作区的目标锁不能替代它。更新工具后，已经运行的旧进程仍使用旧规则，
需等待它结束后重跑验收。不要删除 `/var/lib/apt/lists/lock` 或终止不属于当前任务的构建。

## 4. 把修复做成一个可审阅的变更

在**工具 checkout** 中先查看 `git status`，区分自己的修改与已有工作，按
[AGENTS.md 的分支与提交规则](../AGENTS.md)组织改动。
若只修改外部 App，则在该 App 所属仓库维护和提交。

一个适合第一次贡献的例子是“未知参数的错误提示没有给出帮助命令”：

1. 用错误参数复现，记录退出码和终端输出。
2. 从 `cli.py` 找到参数解析，确认提示由 `presentation.py` 的解析器提供。
3. 在负责提示的地方修改，保留参数错误退出码与 JSON 结果契约。
4. 用 CLI 测试验证人类输出、JSON 和无交互场景；不需要启动板卡。
5. 如果改变了公共行为，同步交互说明及对应规格。

**新增配置字段**需要更完整的链条：

```mermaid
flowchart LR
    Field[字段含义与默认值] --> Schema[严格类型和错误提示]
    Schema --> Consumer[实际读取并执行的模块]
    Consumer --> Plan[影响哪些计划输入]
    Plan --> Check[正常与错误场景验证]
    Check --> Docs[示例 / 参考同步]
```

只让 schema 接受新名字还不算实现。必须能追踪到消费者，并证明输入变化后正确重建。
配置解析器自动生成的字段不要让用户在配置里手工填写。

## 5. 选择合适的验证

以下命令在工具 checkout、已执行 `source envsetup.sh` 的环境中运行：

```bash
# 修改期间先跑与你改动相关的用例，例如 CLI
python -m pytest tests/builder/test_workspace_cli.py

# 收尾时运行仓库要求的完整检查
python -m pytest
git diff --check
```

查看[贡献说明](../CONTRIBUTING.md)了解问题报告与提交要求。

| 证据 | 能说明什么 | 不能单独说明什么 |
| --- | --- | --- |
| 配置/单元测试 | 解析、计划和失败分支符合契约 | 编译器实际生成了正确目标程序 |
| Docker 集成编译 | 原生构建工具实际产出对应架构结果 | 你的板卡一定能启动或外设正常 |
| 真机记录 | 指定板卡、介质和版本的实际行为 | 所有产品与变体都已验证 |

改变 App 构建适配器时，可在镜像准备好后运行真实编译矩阵：

```bash
flange docker build
FLANGE_RUN_DOCKER_TESTS=1 python -m pytest tests/integration/test_oot_lifecycle.py
```

默认测试中的 `skipped` 表示没有执行这一层验证，不能写成编译通过。
涉及板级行为时记录板卡版本、介质、target、源码版本、连接方式及观察结果。

### 构建模型验证

在工具仓库根目录运行 [TLA+ 测试](../tests/tla/test_models.py)。准备 Java 21 和
[TLA+ Tools 1.8.0](https://github.com/tlaplus/tlaplus/releases/tag/v1.8.0)，
将校验过的 `tla2tools.jar` 放在仓库外。下例假设它位于仓库的上级目录。

```bash
export TLA2TOOLS_JAR=../tla2tools.jar
python -m pytest -s tests/tla
```

未设置 `TLA2TOOLS_JAR` 时 pytest 跳过这些检查。要验证扩展层，可将 `TLA_WORKSPACE`
设为包含 `flange.toml` 的工作区目录，运行 `python -m pytest -s tests/tla -k image_plans`。
TLC（TLA+ 模型检查器）在 pytest 临时目录中运行，`-s` 显示状态数和反例轨迹。

2026-12-26 在宿主机上检查了以下有限模型。TLC 检查范围不含目标编译或设备操作。

| 模型 | 输入与检查范围 | TLC 结果 |
| --- | --- | --- |
| [ImagePlan](../tests/tla/ImagePlan.tla) | 读取 `BuildEngine.plan("image")`，逐步对照平台依赖图、启用条件和 `TaskPlan.dependencies`，检查顺序、遗漏和重复 | 27 块板、134 个内置目标，共 1,176 个不同状态，通过 |
| [BuildLocks](../tests/tla/BuildLocks.tla) | 两个 App 构建共享 APT 缓存，目标相同或不同，另一个进程清理第一个目标。检查目标锁重入、资源互斥、异常释放和终止 | 814 个不同状态，通过，未发现死锁 |
| [Publication](../tests/tla/Publication.tla) | 一次持锁的非 App 组件发布，包含组件目录和至多 3 个刷写附属文件。各项可有效、缺失或损坏，覆盖强制构建、指纹变化、写清单失败、切换失败与取消 | 480 个初始状态，13,448 个不同状态。命中条件、先校验后发布、刷写清单最后安装、失败恢复与终止均通过 |

启用 Alpine 层后，`ImagePlan` 检查了 136 个目标、1,192 个不同状态，全部通过。
其中 134 个内置目标的执行顺序与依赖未变，新增目标为 `luckfox-pico-pro-max-alpine-debug`
和 `luckfox-pico-pro-max-alpine-release`。

[PreservePrevious](../tests/tla/PreservePrevious.cfg) 要求发布失败时正式路径恢复到本次发布前的状态，包括原来缺失的文件。
它已纳入[常规检查](../tests/tla/Publication.cfg)。在工具仓库根目录运行以下回归测试，
无需 Java 或设备。

```bash
python -m pytest tests/builder/test_engine.py tests/builder/test_image_publication.py
```

[引擎测试](../tests/builder/test_engine.py)重放强制构建 `kernel` 时输入变化的场景。
构建必须报错，原清单和文件仍可校验，输入恢复后可以再次命中。
[镜像测试](../tests/builder/test_image_publication.py)在生成刷写文件、写清单及逐项替换时注入故障，
核对正式路径上的文件内容、清单和缓存状态。模型将一次发布视为一个组件，回滚不跨越已提交的上游任务。

锁和发布模型假设外部操作最终返回、调度满足弱公平、备份恢复自身成功。
它们未覆盖进程崩溃、断电、目标锁外的读写或 App 自身的发布路径。

## 6. 同步文档并提交

| 发生了什么变化 | 更新哪里 |
| --- | --- |
| 首次使用的命令或前提改变 | README、[入门指南](first-steps.md)、[开发指南](development-guide.md) |
| 字段、命令或产物契约改变 | 对应参考页；工程规则改变时更新 AGENTS.md |
| 模块职责改变 | [架构地图](build-system-design.md)、相关组件参考 |
| 新板卡或硬件限制 | 板卡页、平台索引、使用前提和实机记录 |

结果文档同时说明当前行为、必要的设计依据和验证边界。被替代的方案与过程记录由 Git 历史追溯；
贡献方式见[贡献说明](../CONTRIBUTING.md)。

提交前确认：读者能从文档找到新行为、示例使用当前字段、链接可点击，验证记录明确区分软件检查与实机结果。
每个改动保持单一目的，提交描述写清问题、最终行为和证据。
