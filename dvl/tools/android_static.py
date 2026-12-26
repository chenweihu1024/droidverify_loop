"""android_static：本地正则分类 + 构建产物检查。

决策：第 1 步不跑完整 AST 编译器。路径和关键字已经足够把“改了 Compose / Hilt / Manifest”
映射成不同取证要求；真正的对错留给构建产物和运行时证据。
"""

from __future__ import annotations

import re
from pathlib import Path

DI_PATTERNS = re.compile(
    r"@HiltAndroidApp|@AndroidEntryPoint|@Inject|@Module|@InstallIn|dagger\.|hilt",
    re.I,
)
REFLECT_PATTERNS = re.compile(
    r"Gson|Moshi|kotlinx\.serialization|Class\.forName|reflect",
    re.I,
)
INIT_PATTERNS = re.compile(
    r"class\s+\w+\s*:\s*Application|ContentProvider|android:process|multiprocess",
    re.I,
)
COMPOSE_PATTERNS = re.compile(r"@Composable|setContent\s*\{|androidx\.compose", re.I)
ACTIVITY_PATTERNS = re.compile(r"class\s+\w+Activity\b|:\s*AppCompatActivity|:\s*ComponentActivity|:\s*Activity\b")
FRAGMENT_PATTERNS = re.compile(r"class\s+\w+Fragment\b|:\s*Fragment\b|:\s*DialogFragment\b")
LIVEDATA_PATTERNS = re.compile(r"\bLiveData\b|\bMutableLiveData\b|\.observe\s*\(")
FLOW_PATTERNS = re.compile(r"\bStateFlow\b|\bSharedFlow\b|\bFlow<|kotlinx\.coroutines\.flow")
COROUTINE_PATTERNS = re.compile(r"\bsuspend\s+fun\b|\blaunch\s*\{|\basync\s*\{|Dispatchers\.|viewModelScope|lifecycleScope")
DEPENDENCY_PATTERNS = re.compile(r"implementation\s*[\(\"']|api\s*[\(\"']|kapt\s*[\(\"']|libs\.")


def classify_file(path: str, content: str, deleted: bool = False) -> tuple[str, list[str]]:
    p = path.replace("\\", "/")
    tags: list[str] = []
    lower = p.lower()

    if lower.endswith("androidmanifest.xml"):
        category = "manifest"
        tags.append("MANIFEST_CHANGED")
    elif lower.endswith((".gradle", ".gradle.kts")) or lower.endswith("libs.versions.toml"):
        category = "gradle"
        # 工程根上的 Gradle / 版本目录会影响所有模块，在线验收要单独标成高风险。
        if "/" not in p or lower in {"build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts", "gradle/libs.versions.toml"}:
            tags.append("PROJECT_GRADLE_CHANGED")
        if DEPENDENCY_PATTERNS.search(content) or lower.endswith("libs.versions.toml"):
            tags.append("DEPENDENCY_CHANGED")
    elif "proguard" in lower or lower.endswith(("r8-rules.pro", "consumer-rules.pro")):
        category = "r8"
        tags.append("REFLECTION_OR_SERIALIZATION")
    elif "/res/" in f"/{lower}" or lower.startswith("res/"):
        category = "resource"
        if deleted:
            tags.append("RESOURCE_DELETED")
        if "/layout" in lower:
            category = "layout"
    elif lower.endswith((".kt", ".java")):
        if COMPOSE_PATTERNS.search(content) or "/ui/" in lower:
            category = "compose"
        else:
            category = "logic"
    elif lower.endswith(".xml"):
        category = "layout"
    else:
        category = "other"

    blob = f"{p}\n{content}"
    if DI_PATTERNS.search(blob):
        tags.append("DI_CHANGED")
    if REFLECT_PATTERNS.search(blob):
        tags.append("REFLECTION_OR_SERIALIZATION")
    if INIT_PATTERNS.search(blob) or "Application" in Path(p).name:
        tags.append("MULTIPROCESS_OR_INIT")
    if category in {"compose", "layout"}:
        tags.append("UI_CHANGED")
    if ACTIVITY_PATTERNS.search(blob) or lower.endswith("activity.kt") or lower.endswith("activity.java"):
        tags.append("ACTIVITY_CHANGED")
        tags.append("UI_CHANGED")
    if FRAGMENT_PATTERNS.search(blob) or lower.endswith("fragment.kt") or lower.endswith("fragment.java"):
        tags.append("FRAGMENT_CHANGED")
        tags.append("UI_CHANGED")
    if COMPOSE_PATTERNS.search(blob):
        tags.append("COMPOSE_CHANGED")
        tags.append("UI_CHANGED")
    if LIVEDATA_PATTERNS.search(blob):
        tags.append("LIVEDATA_CHANGED")
    if FLOW_PATTERNS.search(blob):
        tags.append("FLOW_CHANGED")
    if COROUTINE_PATTERNS.search(blob):
        tags.append("COROUTINE_CHANGED")
    if deleted and category == "resource":
        tags.append("RESOURCE_DELETED")

    # 去重且保持稳定顺序，方便清单生成做确定性映射。
    uniq: list[str] = []
    for tag in tags:
        if tag not in uniq:
            uniq.append(tag)
    return category, uniq


def classify_files(diff_files: list[dict]) -> list[dict]:
    out = []
    for item in diff_files:
        category, tags = classify_file(
            item["path"], item.get("content", ""), deleted=item.get("status") == "D"
        )
        out.append({**item, "category": category, "risk_tags": tags})
    return out


def inspect_manifest_merge(project_root: Path, variant: str = "debug") -> dict:
    """读取 Manifest Merger 报告。没有产物时如实记录缺失，而不是假装检查过。"""
    candidates = [
        project_root / "app" / "build" / "outputs" / "logs" / f"manifest-merger-{variant}-report.txt",
        project_root / "app" / "build" / "intermediates" / "manifest_merge_blame_file" / f"{variant}",
    ]
    found = [str(p) for p in candidates if p.exists()]
    merged = list(
        (project_root / "app" / "build" / "intermediates").glob(
            f"**/merged_manifest/{variant}/**/AndroidManifest.xml"
        )
    ) if (project_root / "app" / "build" / "intermediates").exists() else []
    return {
        "reports_found": found,
        "merged_manifests": [str(p) for p in merged],
        "available": bool(found or merged),
    }


def inspect_r8_usage(project_root: Path, variant: str = "debug") -> dict:
    mapping_dir = project_root / "app" / "build" / "outputs" / "mapping" / variant
    usage = mapping_dir / "usage.txt"
    mapping = mapping_dir / "mapping.txt"
    return {
        "mapping_txt": str(mapping) if mapping.exists() else None,
        "usage_txt": str(usage) if usage.exists() else None,
        "available": mapping.exists() or usage.exists(),
    }
