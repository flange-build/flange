"""通过 TLC 检查有限模型。只在显式提供工具时运行，状态文件留在测试临时目录。"""

import json
import os
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from builder.config.query import get_valid_targets, parse_target
from builder.config.registry import discover_boards, resolve_config
from builder.engine import BuildEngine
from builder.graph import InputSpec, TaskPlan, component_enabled
from builder.paths import PROJECT_ROOT
from builder.platforms.spec import dependency_graph
from builder.workspace import Target, WorkspaceContext, workspace_settings
from tests.builder.test_engine import setup as setup_engine

MODELS = Path(__file__).parent
pytestmark = pytest.mark.skipif(
    not os.environ.get("TLA2TOOLS_JAR"), reason="设置 TLA2TOOLS_JAR 后运行 TLC"
)


def run_tlc(tmp_path: Path, name: str, *, counterexample: bool = False) -> None:
    config = "PreservePrevious" if counterexample else name
    shutil.copy(MODELS / f"{name}.tla", tmp_path)
    shutil.copy(MODELS / f"{config}.cfg", tmp_path)
    jar = Path(os.environ["TLA2TOOLS_JAR"]).resolve(strict=True)
    command = [
        "java", "-XX:+UseParallelGC", "-Xmx512m", "-jar", str(jar),
        "-workers", "1", "-noGenerateSpecTE", "-config", f"{config}.cfg",
    ]
    if counterexample:
        command.extend(["-dumpTrace", "json", "trace.json"])
    result = subprocess.run([*command, name], cwd=tmp_path, check=not counterexample)
    if counterexample:
        # 此配置仅检查 PreservePrevious。语法、工具和死锁错误不能算作反例。
        assert result.returncode == 12, "未复现 PreservePrevious 反例，请核对模型和实现"


def image_plans(root: Path) -> list[dict]:
    """传入实际执行顺序和指纹依赖，另取平台图与启用条件作为检查依据。"""
    settings = workspace_settings(root)
    stack = settings["layer_stack"]
    boards = discover_boards(settings["tool_root"], layer_stack=stack)
    targets = get_valid_targets(boards)
    assert boards and len(targets) >= len(boards)
    results = []
    for name in targets:
        target = Target(**parse_target(name, boards))
        context = WorkspaceContext(**(settings | {"target": target}))
        config = resolve_config(
            target.board, target.product, target.variant, boards=boards,
            project_root=context.tool_root, layer_stack=stack,
        )
        plans = BuildEngine(config, context=context).plan("image")
        graph = dependency_graph(config)
        results.append({
            "target": name,
            "order": [p.task_id for p in plans if p.enabled],
            "deps": {p.task_id: p.dependencies for p in plans},
            "graph": graph,
            "enabled": [task for task in graph if component_enabled(config, task)],
        })
    return results


def test_image_plans(tmp_path: Path) -> None:
    root = Path(os.environ.get("TLA_WORKSPACE", PROJECT_ROOT))
    plans = image_plans(root)
    (tmp_path / "plans.json").write_text(json.dumps(plans), encoding="utf-8")
    run_tlc(tmp_path, "ImagePlan")


@pytest.mark.parametrize("model", ["BuildLocks", "Publication"])
def test_build_protocols(tmp_path: Path, model: str) -> None:
    run_tlc(tmp_path, model)


def test_preserve_previous_counterexample(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """把 TLC 找到的指纹变化重放给真实引擎，只替换构建配方和计划输入。"""
    run_tlc(tmp_path, "Publication", counterexample=True)
    trace = json.loads((tmp_path / "trace.json").read_text(encoding="utf-8"))
    states = trace["counterexample"]["state"]
    start, failure = states[0][1], states[-1][1]
    assert start["initial"] == {"files": "old", "manifest": "old"}
    assert failure["pc"] == "inputChanged" and failure["after"] != start["before"]

    engine, _ = setup_engine(tmp_path, monkeypatch)
    source = tmp_path / "source"
    source.write_text("0")
    plan = replace(engine._plan_component("kernel"), inputs=(InputSpec.file("source", source),))
    engine._plan_component = lambda _: plan
    engine.build("kernel")
    previous = engine.cache.load("kernel")
    assert previous and previous.validate() and engine.cache.is_up_to_date(plan)

    def rebuild(task: TaskPlan) -> dict[str, Path]:
        source.write_text(str(failure["after"]))
        output = tmp_path / task.outputs[0].path.name
        output.write_text("new")
        return {"kernel": output}

    source.write_text(str(start["before"]))
    engine._get_builder = lambda _: SimpleNamespace(execute=rebuild)
    with pytest.raises(RuntimeError, match="输入发生变化"):
        engine.build("kernel", force="kernel" if start["force"] else None)

    assert plan.outputs[0].path.read_text() == failure["dest"]["files"] == "new"
    assert failure["dest"]["manifest"] == "none" and engine.cache.load("kernel") is None
    assert not previous.validate() and not engine.cache.is_up_to_date(plan)
    assert not (engine.context.target_dir / ".kernel-previous").exists()
