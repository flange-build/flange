"""通过 TLC 检查有限模型。只在显式提供工具时运行，状态文件留在测试临时目录。"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from builder.config.query import get_valid_targets, parse_target
from builder.config.registry import discover_boards, resolve_config
from builder.engine import BuildEngine
from builder.graph import component_enabled
from builder.paths import PROJECT_ROOT
from builder.platforms.spec import dependency_graph
from builder.workspace import Target, WorkspaceContext, workspace_settings

MODELS = Path(__file__).parent
pytestmark = pytest.mark.skipif(
    not os.environ.get("TLA2TOOLS_JAR"), reason="设置 TLA2TOOLS_JAR 后运行 TLC"
)


def run_tlc(tmp_path: Path, name: str) -> None:
    shutil.copy(MODELS / f"{name}.tla", tmp_path)
    shutil.copy(MODELS / f"{name}.cfg", tmp_path)
    jar = Path(os.environ["TLA2TOOLS_JAR"]).resolve(strict=True)
    command = [
        "java", "-XX:+UseParallelGC", "-Xmx512m", "-jar", str(jar),
        "-workers", "1", "-noGenerateSpecTE", name,
    ]
    subprocess.run(command, cwd=tmp_path, check=True)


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
