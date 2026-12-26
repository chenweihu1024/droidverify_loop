from pathlib import Path

from dvl.init_cmd import init_project
from dvl.studio import studio_setup


def test_init_generates_studio_files_with_project_root_workdir(tmp_path: Path):
    init_project(tmp_path)
    wrapper = tmp_path / ".dvl/studio/dvl-verify.sh"
    tools = tmp_path / ".dvl/studio/external-tools.xml"
    run_cfg = tmp_path / ".dvl/studio/DVL_Verify.run.xml"
    assert wrapper.exists()
    text = wrapper.read_text(encoding="utf-8")
    assert "dvl verify --project" in text
    assert "--mode offline" in text
    assert "--fresh" in text
    xml = tools.read_text(encoding="utf-8")
    assert "$ProjectFileDir$" in xml
    assert str(wrapper.resolve()) in xml
    run_xml = run_cfg.read_text(encoding="utf-8")
    assert "$PROJECT_DIR$" in run_xml
    assert "DVL Verify" in run_xml


def test_studio_setup_write_idea_only_when_idea_exists(tmp_path: Path):
    init_project(tmp_path)
    result = studio_setup(tmp_path, write_idea=True)
    assert result["idea_run_configuration"] is None
    (tmp_path / ".idea").mkdir()
    result = studio_setup(tmp_path, write_idea=True)
    copied = tmp_path / ".idea/runConfigurations/DVL_Verify.xml"
    assert copied.exists()
    assert result["working_directory"] == str(tmp_path.resolve())
