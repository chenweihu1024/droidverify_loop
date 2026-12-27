from pathlib import Path

from dvl.cli import main
from dvl.detect import detect_android_project
from dvl.init_cmd import init_project
import yaml

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "sample-android-app"


def test_detect_fixture_application_id_and_launcher():
    detected = detect_android_project(FIXTURE)
    assert detected["application_id"] == "com.example.app"
    assert detected["launch_activity"] == ".MainActivity"
    assert detected["module"] == ":app"
    assert detected["ok"] is True


def test_init_writes_detected_values_not_unrelated_placeholder(tmp_path: Path):
    app = tmp_path / "wallet"
    (app / "app/src/main/java/com/acme/wallet/ui").mkdir(parents=True)
    (app / "settings.gradle").write_text('include ":app"\n', encoding="utf-8")
    (app / "app/build.gradle").write_text(
        """
plugins { id "com.android.application" }
android {
    namespace "com.acme.wallet"
    defaultConfig {
        applicationId "com.acme.wallet"
    }
}
""",
        encoding="utf-8",
    )
    (app / "app/src/main/AndroidManifest.xml").write_text(
        """<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android">
    <application>
        <activity android:name=".ui.HomeActivity" android:exported="true">
            <intent-filter>
                <action android:name="android.intent.action.MAIN" />
                <category android:name="android.intent.category.LAUNCHER" />
            </intent-filter>
        </activity>
    </application>
</manifest>
""",
        encoding="utf-8",
    )
    result = init_project(app)
    config = yaml.safe_load((app / ".dvl/config.yaml").read_text(encoding="utf-8"))
    assert config["project"]["application_id"] == "com.acme.wallet"
    assert config["project"]["launch_activity"] == ".ui.HomeActivity"
    assert result["detection"]["ok"] is True
    assert result["warnings"] == []


def test_init_keeps_placeholder_and_warns_when_undetectable(tmp_path: Path):
    result = init_project(tmp_path)
    config = yaml.safe_load((tmp_path / ".dvl/config.yaml").read_text(encoding="utf-8"))
    assert config["project"]["application_id"] == "com.example.app"
    assert config["project"]["launch_activity"] == ".MainActivity"
    assert result["detection"]["ok"] is False
    assert result["warnings"]
    assert any("applicationId" in w or "LAUNCHER" in w for w in result["warnings"])


def test_cli_init_on_fixture_detects_ids(tmp_path: Path, capsys):
    # 夹具本身可被探测；复制不是必须，直接对 fixture 会写 .dvl，测试后不提交。
    project = tmp_path / "sample"
    import shutil

    shutil.copytree(FIXTURE, project)
    assert main(["init", "--project", str(project)]) == 0
    config = yaml.safe_load((project / ".dvl/config.yaml").read_text(encoding="utf-8"))
    assert config["project"]["application_id"] == "com.example.app"
    assert (project / ".dvl/studio/dvl-verify.sh").exists()
    prompt = (project / ".dvl/AGENT_PROMPT.md").read_text(encoding="utf-8")
    assert "用 L2 权限验收" in prompt
    assert "一次修一个能修的问题" in prompt
    assert "每个问题最多尝试 3 次" in prompt
    assert "dvl gate" in prompt
    assert "用户不必再重复" in prompt
    (project / ".dvl/AGENT_PROMPT.md").write_text("old prompt\n", encoding="utf-8")
    assert main(["init", "--project", str(project)]) == 0
    refreshed = (project / ".dvl/AGENT_PROMPT.md").read_text(encoding="utf-8")
    assert refreshed == prompt
